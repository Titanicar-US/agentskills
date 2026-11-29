"""Shared fixtures for root make gate tests: throwaway git repos with stub tools."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
GATE = REPO / "scripts" / "make" / "gate.py"

GIT_ENV = {
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}

STUB_MAKEFILE = """\
check:
\t@echo $(notdir $(CURDIR)) >> $(LOG)
\t@test ! -f fail
quality-gates: check
"""


def git(cwd, *args):
    env = {**os.environ, **GIT_ENV}
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True
    ).stdout


class StubRepo:
    """A temp git repo with tools/a and tools/b, the real gate, and a main branch."""

    def __init__(self, units=None):
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        self.log = self.root.parent / (self.root.name + ".log")
        git(self.root, "init", "-q", "-b", "main")
        (self.root / "scripts" / "make").mkdir(parents=True)
        shutil.copy(GATE, self.root / "scripts" / "make" / "gate.py")
        (self.root / ".gitignore").write_text(".cache/\n__pycache__/\n")
        (self.root / "Makefile").write_text("# root\n")
        (self.root / ".github" / "workflows").mkdir(parents=True)
        for name in ("a", "b"):
            d = self.root / "tools" / name
            d.mkdir(parents=True)
            (d / "Makefile").write_text(STUB_MAKEFILE)
            (d / "code.py").write_text(f"# {name}\n")
            (self.root / ".github" / "workflows" / f"{name}.yml").write_text(f"name: {name}\n")
        if units is None:
            units = [
                {"name": f"tools/{n}", "make_dir": f"tools/{n}",
                 "paths": [f"tools/{n}", f".github/workflows/{n}.yml"],
                 "quality_gates_is_check": True}
                for n in ("a", "b")
            ]
        self.write_units(units)
        (self.root / "scripts" / "make" / "flaky-quarantine.txt").write_text("# unit test-id reason\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "init")
        git(self.root, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(self.root, "checkout", "-q", "-b", "feature")

    def write_units(self, units):
        (self.root / "scripts" / "make" / "units.json").write_text(
            json.dumps({"toolchain": ["Makefile", "scripts/make"], "units": units}, indent=2)
        )

    def commit(self, msg="change"):
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", msg)

    def gate(self, target="check", extra_env=None, args=()):
        env = {**os.environ, **GIT_ENV}
        for k in ("MAKE_FULL", "MAKE_BASE", "MAKE_BRANCH", "MAKE_NO_CACHE", "MAKE_SKIP",
                  "GITHUB_HEAD_REF", "GITHUB_REF_NAME", "MAKEFLAGS", "MFLAGS", "MAKELEVEL"):
            env.pop(k, None)
        env["LOG"] = str(self.log)
        env.update(extra_env or {})
        if self.log.exists():
            self.log.unlink()
        return subprocess.run(
            [sys.executable, "scripts/make/gate.py", "run", "--target", target, *args],
            cwd=self.root, env=env, capture_output=True, text=True,
        )

    def ran(self):
        """Tool directories whose stub gate actually executed, in order."""
        if not self.log.exists():
            return []
        return self.log.read_text().split()

    def cleanup(self):
        if self.log.exists():
            self.log.unlink()
        self._td.cleanup()
