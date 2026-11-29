#!/usr/bin/env python3
"""Never-test-twice root gate for this repository.

Runs each registered unit's gate (``make -C <dir> check|quality-gates`` or a
fixed command) only when needed:

* Selection: on a feature branch only units whose paths changed against the
  base (default ``origin/main``) run. A toolchain change (root Makefile or
  ``scripts/make/``) selects every unit. ``main``, ``release/*`` and
  ``MAKE_FULL=1`` select every unit. An unresolvable base selects every unit.
* Pass cache: after a unit passes on a clean tree, a marker is written under
  ``.cache/pass/<unit>/<key>/<target>``. The key hashes the committed git tree
  of the unit's paths and the toolchain, the Python, git and make versions, an
  environment allowlist (see ENV_NAMES, ENV_PREFIXES, scripts/make/README.md)
  and ``PASS_CACHE_EPOCH``. The next run with the same key prints
  ``pass-cache hit`` and skips the unit. Full mode (``main``, ``release/*``,
  ``MAKE_FULL``) never reads markers.
* Fail closed: a dirty unit (uncommitted or untracked files under its paths
  or the toolchain, or any index entry marked skip-worktree or
  assume-unchanged), a missing, corrupt, unreadable or symlinked marker, an
  unknown key, or any git or make version error means the unit's gate runs.
  A dirty run writes no marker.

Standard library only. See tests/make/ for the behaviour contract.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

PASS_CACHE_EPOCH = "1"
TARGETS = ("check", "quality-gates")
TRUTHY = {"1", "true", "yes", "on"}

# Environment hashed into the pass-cache key. Names and values of every set
# variable that matches are included, so a different TZ or locale is a miss.
ENV_NAMES = ("TZ", "LANG", "LANGUAGE", "LC_ALL", "CI", "MAKEFLAGS", "MAKE")
ENV_PREFIXES = ("LC_", "PYTHON")
# Matched by the prefixes above but not hashed: it cannot change a result, and
# the root Makefile sets it, so hashing it would split make from direct runs.
ENV_EXCLUDED = ("PYTHONDONTWRITEBYTECODE",)
# MAKE_FULL, MAKE_BASE, MAKE_BRANCH, MAKE_SKIP and MAKE_NO_CACHE choose which
# units run or whether the cache is read; they never change a unit's result,
# so they are not hashed. PASS_CACHE_EPOCH is hashed separately.


class GateError(Exception):
    pass


def git(root: Path, *args: str) -> str:
    try:
        r = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    except OSError as exc:
        raise GateError(f"git unavailable: {exc}") from exc
    if r.returncode != 0:
        raise GateError(f"git {' '.join(args)} failed: {r.stderr.strip()}")
    return r.stdout


def repo_root() -> Path:
    here = Path(__file__).resolve().parent
    try:
        return Path(git(here, "rev-parse", "--show-toplevel").strip())
    except GateError:
        return here.parents[1]


def load_registry(root: Path) -> dict:
    data = json.loads((root / "scripts" / "make" / "units.json").read_text(encoding="utf-8"))
    names = [u["name"] for u in data["units"]]
    if len(names) != len(set(names)):
        raise GateError("units.json: duplicate unit names")
    return data


def load_quarantine(root: Path, names: set[str]) -> list[tuple[str, str, str]]:
    path = root / "scripts" / "make" / "flaky-quarantine.txt"
    entries = []
    if not path.exists():
        return entries
    for n, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 2)
        if len(parts) < 3 or parts[0] not in names:
            raise GateError(f"flaky-quarantine.txt:{n}: want '<registered unit> <test-id> <reason>'")
        entries.append((parts[0], parts[1], parts[2]))
    return entries


def under(path: str, prefixes: list[str]) -> bool:
    return any(path == p or path.startswith(p.rstrip("/") + "/") for p in prefixes)


def current_branch(root: Path) -> str:
    for var in ("MAKE_BRANCH", "GITHUB_HEAD_REF", "GITHUB_REF_NAME"):
        if os.environ.get(var):
            return os.environ[var]
    try:
        return git(root, "rev-parse", "--abbrev-ref", "HEAD").strip()
    except GateError:
        return ""


def changed_paths(root: Path, base: str) -> list[str] | None:
    """Paths changed against merge-base(base, HEAD), including the worktree. None = unknown."""
    try:
        git(root, "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}")
        mb = git(root, "merge-base", base, "HEAD").strip()
        diff = git(root, "diff", "--name-only", "-z", mb).split("\0")
        untracked = git(root, "ls-files", "--others", "--exclude-standard", "-z").split("\0")
    except GateError:
        return None
    return [p for p in diff + untracked if p]


def dirty_paths(root: Path, paths: list[str]) -> list[str]:
    """Modified, untracked, or hidden-from-status paths under `paths`.

    ``git status`` cannot see an edit to a skip-worktree or assume-unchanged
    entry, so any such entry (``git ls-files -v`` tag other than ``H``) counts
    as dirty even when its file is unchanged.
    """
    out = git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--", *paths)
    dirty = [entry[3:] for entry in out.split("\0") if len(entry) > 3]
    flags = git(root, "ls-files", "-v", "-z", "--", *paths)
    for entry in flags.split("\0"):
        if len(entry) > 2 and entry[0] != "H":
            dirty.append(entry[2:])
    return dirty


def tree_ids(root: Path, paths: list[str]) -> dict[str, str]:
    """Committed object id for each path at HEAD ('absent' when not in HEAD)."""
    out = git(root, "ls-tree", "-z", "HEAD", "--", *paths)
    ids = {}
    for entry in out.split("\0"):
        if entry:
            meta, path = entry.split("\t", 1)
            ids[path] = meta.split()[2]
    return {p: ids.get(p.rstrip("/"), "absent") for p in paths}


def tool_version(argv: list[str], what: str) -> str:
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        raise GateError(f"{what} version unavailable: {exc}") from exc
    first = (r.stdout.splitlines() or [""])[0].strip()
    if r.returncode != 0 or not first:
        raise GateError(f"{what} version unavailable (exit {r.returncode})")
    return first


def env_inputs() -> list[str]:
    names = {
        n for n in os.environ
        if n not in ENV_EXCLUDED and (n in ENV_NAMES or n.startswith(ENV_PREFIXES))
    }
    return [f"env:{n}={os.environ[n]}" for n in sorted(names)]


def unit_key(root: Path, unit: dict, toolchain: list[str]) -> str:
    inputs = sorted(set(unit["paths"]) | set(toolchain))
    ids = tree_ids(root, inputs)
    h = hashlib.sha256()
    h.update(f"epoch={os.environ.get('PASS_CACHE_EPOCH', PASS_CACHE_EPOCH)}\n".encode())
    h.update(f"python={platform.python_implementation()} {platform.python_version()}\n".encode())
    h.update(f"git={tool_version(['git', '--version'], 'git')}\n".encode())
    h.update(f"make={tool_version([os.environ.get('MAKE', 'make'), '--version'], 'make')}\n".encode())
    for line in env_inputs():
        h.update((line + "\n").encode())
    h.update(f"unit={unit['name']}\n".encode())
    for p in inputs:
        h.update(f"{p}={ids[p]}\n".encode())
    return h.hexdigest()


def marker(root: Path, unit: dict, key: str, target: str) -> Path:
    return root / ".cache" / "pass" / unit["name"].replace("/", "__") / key / target


def marker_ok(root: Path, path: Path, key: str) -> bool:
    """True only for a regular marker file inside .cache/pass whose contents are the key."""
    try:
        base = (root / ".cache" / "pass").resolve()
        real = path.resolve(strict=True)
        if base not in real.parents or not real.is_file():
            return False
        return real.read_text(encoding="utf-8").strip() == key
    except (OSError, UnicodeDecodeError, RuntimeError):
        return False


def write_marker(path: Path, key: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(key + "\n", encoding="utf-8")
    os.replace(tmp, path)


def satisfying_targets(unit: dict, target: str) -> list[str]:
    """Markers that prove `target` already passed for this key.

    A quality-gates pass always implies a check pass. A check pass satisfies
    quality-gates only when the unit's quality-gates is exactly its check.
    """
    if target == "check" or unit.get("quality_gates_is_check"):
        return ["quality-gates", "check"]
    return ["quality-gates"]


def command(unit: dict, target: str) -> list[str]:
    if "make_dir" in unit:
        return [os.environ.get("MAKE", "make"), "--no-print-directory", "-C", unit["make_dir"], target]
    return [sys.executable if c == "{python}" else c for c in unit["command"]]


def full_lane(root: Path) -> bool:
    branch = current_branch(root)
    return (os.environ.get("MAKE_FULL", "").strip().lower() in TRUTHY
            or branch == "main" or branch.startswith("release/"))


def select(root: Path, reg: dict, explicit: list[str]) -> tuple[list[dict], str]:
    units = reg["units"]
    by_name = {u["name"]: u for u in units}
    if explicit:
        missing = [n for n in explicit if n not in by_name]
        if missing:
            raise GateError(f"unknown unit: {', '.join(missing)}")
        return [by_name[n] for n in explicit], "explicit"
    if full_lane(root):
        return list(units), f"full (branch {current_branch(root) or '?'})"
    base = os.environ.get("MAKE_BASE", "origin/main")
    changed = changed_paths(root, base)
    if changed is None:
        print(f"gate: base {base} not found or diff failed; failing closed to all units")
        return list(units), "full (no base)"
    if any(under(p, reg["toolchain"]) for p in changed):
        return list(units), f"affected vs {base} (toolchain changed: all units)"
    picked = [u for u in units if any(under(p, u["paths"]) for p in changed)]
    for u in units:
        if u not in picked:
            print(f"skip: {u['name']} (not affected)")
    return picked, f"affected vs {base}"


def run(target: str, explicit: list[str]) -> int:
    root = repo_root()
    reg = load_registry(root)
    names = {u["name"] for u in reg["units"]}
    quarantine = load_quarantine(root, names)
    units, mode = select(root, reg, explicit)
    print(f"gate: {target}, mode: {mode}")
    skip = {s for s in os.environ.get("MAKE_SKIP", "").split(",") if s}
    use_cache = os.environ.get("MAKE_NO_CACHE") != "1"
    read_cache = use_cache and not full_lane(root)
    if not units:
        print("gate: no affected units; nothing to run")
        return 0
    failed = []
    for unit in units:
        name = unit["name"]
        if name in skip:
            print(f"skip: {name} (MAKE_SKIP)")
            continue
        for q_unit, test_id, reason in quarantine:
            if q_unit == name:
                print(f"quarantine (report-only): {name} {test_id} ({reason}); still runs")
        key = None
        if use_cache:
            try:
                dirty = dirty_paths(root, unit["paths"] + reg["toolchain"])
                if dirty:
                    more = " ..." if len(dirty) > 1 else ""
                    print(f"pass-cache bypass: {name} (dirty tree: {dirty[0]}{more})")
                else:
                    key = unit_key(root, unit, reg["toolchain"])
            except GateError as exc:
                print(f"pass-cache bypass: {name} ({exc})")
            if key and not read_cache:
                print(f"pass-cache ignored: full mode runs {name} ({key[:12]})")
            elif key and any(marker_ok(root, marker(root, unit, key, t), key)
                             for t in satisfying_targets(unit, target)):
                print(f"pass-cache hit: {name} ({key[:12]})")
                continue
            elif key:
                print(f"pass-cache miss: {name} ({key[:12]})")
        missing = [c for c in unit.get("requires", []) if shutil.which(c) is None]
        if missing:
            print(f"FAILED: {name} needs {', '.join(missing)} on PATH "
                  f"(or set MAKE_SKIP={name} to skip it explicitly)")
            failed.append(name)
            continue
        cmd = command(unit, target)
        print(f"run: {name}: {' '.join(cmd)}", flush=True)
        try:
            rc = subprocess.run(cmd, cwd=root).returncode
        except OSError as exc:
            print(f"FAILED: {name} ({exc})")
            failed.append(name)
            continue
        if rc != 0:
            print(f"FAILED: {name} (exit {rc})")
            failed.append(name)
        elif key:
            try:
                write_marker(marker(root, unit, key, target), key)
            except OSError as exc:
                print(f"pass-cache: could not record {name} pass ({exc}); next run will re-run it")
    if failed:
        print(f"gate: {target} failed: {', '.join(failed)}")
        return 1
    print(f"gate: {target} ok")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run affected unit gates with the pass cache")
    r.add_argument("--target", choices=TARGETS, required=True)
    r.add_argument("--unit", action="append", default=[], help="run this unit regardless of the diff")
    k = sub.add_parser("key", help="print a clean unit's pass-cache key (fails on a dirty tree)")
    k.add_argument("--unit", required=True)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "run":
            return run(args.target, args.unit)
        root = repo_root()
        reg = load_registry(root)
        unit = next((u for u in reg["units"] if u["name"] == args.unit), None)
        if unit is None:
            raise GateError(f"unknown unit: {args.unit}")
        if dirty_paths(root, unit["paths"] + reg["toolchain"]):
            raise GateError(f"{args.unit} has uncommitted changes; no cache key")
        print(unit_key(root, unit, reg["toolchain"]))
        return 0
    except GateError as exc:
        print(f"gate: error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
