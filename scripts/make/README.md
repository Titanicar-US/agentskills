# Root gate (`make check`, `make quality-gates`)

`gate.py` runs each unit in `units.json` only when needed and skips a unit that
already passed for the same inputs. Behaviour is specified by `tests/make/`.

## Selection

- Feature branch: units whose paths changed against `origin/main`
  (`MAKE_BASE` overrides), including uncommitted and untracked files.
- A change to the root `Makefile` or `scripts/make/` selects every unit.
- `main`, `release/*`, or `MAKE_FULL` set to `1`, `true`, `yes` or `on`
  (full mode): every unit runs and **stored markers are never read**.
- An unresolvable base fails closed to every unit.
- `MAKE_SKIP=<unit,...>` skips units explicitly (logged).

## Pass cache

A unit that passes on a clean tree writes `.cache/pass/<unit>/<key>/<target>`
(gitignored). The next run with the same key prints `pass-cache hit` and skips
the unit. The key is a SHA-256 of:

- the committed git object ids (HEAD) of the unit's paths and the toolchain
  (`Makefile`, `scripts/make`);
- Python implementation and version, `git --version`, and `$MAKE --version`;
- `PASS_CACHE_EPOCH` (bump it to invalidate every marker);
- the environment allowlist below.

### Environment allowlist

Names and values of these variables, when set, are part of the key, so changing
one is a miss:

| Hashed | Why |
|---|---|
| `TZ`, `LANG`, `LANGUAGE`, `LC_ALL`, `LC_*` | time zone and locale change test results |
| `PYTHON*` | interpreter behaviour (for example `PYTHONHASHSEED`, `PYTHONUTF8`, `PYTHONPATH`) |
| `CI` | CI-only code paths |
| `MAKEFLAGS`, `MAKE` | how and with which make the gate runs |

Not hashed:

- `PYTHONDONTWRITEBYTECODE`: cannot change a result, and the root Makefile sets it.
- `MAKE_FULL`, `MAKE_BASE`, `MAKE_BRANCH`, `MAKE_SKIP`, `MAKE_NO_CACHE`: choose
  which units run or whether the cache is read; they never change a unit's result.

### Fails closed (the unit runs)

- uncommitted or untracked files under the unit or toolchain;
- any index entry marked skip-worktree or assume-unchanged (`git ls-files -v`
  tag other than `H`), even if its file is unchanged;
- a missing, corrupt, unreadable, directory, or symlink-escaping marker; an unknown key;
- git or make version unavailable.

A dirty or failed run writes no marker. `MAKE_NO_CACHE=1` forces a run.

## Flaky quarantine

`flaky-quarantine.txt` is report-only: entries are printed and the unit still
runs, and a failing unit still fails and writes no marker.
