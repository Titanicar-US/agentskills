"""Acceptance tests for the never-test-twice root gate (scripts/make/gate.py)."""

import os
import re
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import REPO, StubRepo, git  # noqa: E402


class GateCase(unittest.TestCase):
    def setUp(self):
        self.repo = StubRepo()

    def tearDown(self):
        self.repo.cleanup()

    def touch(self, rel, text="# changed\n"):
        path = self.repo.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


class SelectionTest(GateCase):
    def test_one_tool_change_runs_only_that_tool(self):
        """Scenario: A one-tool change runs only that tool"""
        self.touch("tools/a/code.py")
        self.repo.commit()
        r = self.repo.gate()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.repo.ran(), ["a"])
        self.assertIn("skip: tools/b (not affected)", r.stdout)

    def test_uncommitted_change_is_affected(self):
        self.touch("tools/b/code.py")
        r = self.repo.gate()
        self.assertEqual(self.repo.ran(), ["b"], r.stdout)

    def test_untracked_file_is_affected(self):
        self.touch("tools/a/new.py")
        r = self.repo.gate()
        self.assertEqual(self.repo.ran(), ["a"], r.stdout)

    def test_workflow_change_selects_its_tool(self):
        """Scenario: A workflow change selects its tool"""
        self.touch(".github/workflows/b.yml", "name: b2\n")
        self.repo.commit()
        r = self.repo.gate()
        self.assertEqual(self.repo.ran(), ["b"], r.stdout)

    def test_toolchain_change_selects_every_tool(self):
        """Scenario: A toolchain change selects every tool"""
        self.touch("Makefile", "# root changed\n")
        self.repo.commit()
        r = self.repo.gate()
        self.assertEqual(self.repo.ran(), ["a", "b"], r.stdout)

    def test_unchanged_branch_runs_nothing(self):
        """Scenario: An unchanged branch runs nothing"""
        r = self.repo.gate()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.repo.ran(), [])
        self.assertIn("no affected units", r.stdout)

    def test_unrelated_change_runs_nothing(self):
        self.touch("README.md", "hi\n")
        self.repo.commit()
        r = self.repo.gate()
        self.assertEqual(self.repo.ran(), [], r.stdout)

    def test_main_release_and_full_flag_run_everything(self):
        """Scenario: Main and release branches run the full registered set"""
        cases = [
            {"MAKE_BRANCH": "main"},
            {"MAKE_BRANCH": "release/0.1.0"},
            {"MAKE_FULL": "1"},
            {"GITHUB_REF_NAME": "main"},
        ]
        for env in cases:
            with self.subTest(env=env):
                r = self.repo.gate(extra_env={**env, "MAKE_NO_CACHE": "1"})
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(self.repo.ran(), ["a", "b"], r.stdout)
                self.assertIn("mode: full", r.stdout)

    def test_pr_head_ref_wins_over_merge_ref(self):
        r = self.repo.gate(extra_env={"GITHUB_HEAD_REF": "feature", "GITHUB_REF_NAME": "12/merge"})
        self.assertIn("mode: affected", r.stdout)

    def test_unresolvable_base_fails_closed_to_full(self):
        """Scenario: An unresolvable base fails closed to the full set"""
        r = self.repo.gate(extra_env={"MAKE_BASE": "origin/does-not-exist"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.repo.ran(), ["a", "b"], r.stdout)
        self.assertIn("base origin/does-not-exist not found", r.stdout)

    def test_explicit_unit_ignores_diff(self):
        r = self.repo.gate(args=("--unit", "tools/b"))
        self.assertEqual(self.repo.ran(), ["b"], r.stdout)

    def test_unknown_unit_is_an_error(self):
        r = self.repo.gate(args=("--unit", "tools/zzz"))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("unknown unit", r.stderr)

    def test_skip_is_explicit_and_logged(self):
        r = self.repo.gate(extra_env={"MAKE_FULL": "1", "MAKE_SKIP": "tools/a"})
        self.assertEqual(self.repo.ran(), ["b"], r.stdout)
        self.assertIn("skip: tools/a (MAKE_SKIP)", r.stdout)


class PassCacheTest(GateCase):
    def first_pass(self):
        r = self.repo.gate(args=("--unit", "tools/a"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.repo.ran(), ["a"])
        return r

    def assert_runs_again(self, env=None, target="check"):
        r = self.repo.gate(target=target, extra_env=env, args=("--unit", "tools/a"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.repo.ran(), ["a"], r.stdout)
        self.assertNotIn("pass-cache hit", r.stdout)
        return r

    def test_second_run_is_a_fast_hit(self):
        """Scenario: A second run on an unchanged tree is a pass-cache hit"""
        self.first_pass()
        start = time.monotonic()
        r = self.repo.gate(args=("--unit", "tools/a"))
        elapsed = time.monotonic() - start
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.repo.ran(), [])
        self.assertRegex(r.stdout, r"pass-cache hit: tools/a \([0-9a-f]{12}\)")
        self.assertLess(elapsed, 5.0)

    def test_hit_survives_a_new_commit_elsewhere(self):
        self.first_pass()
        self.touch("README.md", "x\n")
        self.repo.commit()
        r = self.repo.gate(args=("--unit", "tools/a"))
        self.assertIn("pass-cache hit", r.stdout)

    def test_quality_gates_reuses_check_pass(self):
        """Scenario: quality-gates reuses a check pass when it is an alias"""
        self.first_pass()
        r = self.repo.gate(target="quality-gates", args=("--unit", "tools/a"))
        self.assertEqual(self.repo.ran(), [], r.stdout)
        self.assertIn("pass-cache hit: tools/a", r.stdout)

    def test_quality_gates_not_alias_reruns(self):
        self.repo.write_units([
            {"name": "tools/a", "make_dir": "tools/a", "paths": ["tools/a"],
             "quality_gates_is_check": False},
        ])
        self.repo.commit()
        self.first_pass()
        self.assert_runs_again(target="quality-gates")
        r = self.repo.gate(target="quality-gates", args=("--unit", "tools/a"))
        self.assertIn("pass-cache hit", r.stdout)

    def test_quality_gates_pass_also_satisfies_check(self):
        r = self.repo.gate(target="quality-gates", args=("--unit", "tools/a"))
        self.assertEqual(self.repo.ran(), ["a"], r.stdout)
        r = self.repo.gate(args=("--unit", "tools/a"))
        self.assertEqual(self.repo.ran(), [], r.stdout)

    def test_fails_closed_on_missing_marker(self):
        """Scenario: The pass cache fails closed"""
        self.first_pass()
        for marker in (self.repo.root / ".cache" / "pass").rglob("check"):
            marker.unlink()
        self.assert_runs_again()

    def test_fails_closed_on_corrupt_marker(self):
        self.first_pass()
        for marker in (self.repo.root / ".cache" / "pass").rglob("check"):
            marker.write_text("not-the-key\n")
        self.assert_runs_again()

    def test_fails_closed_on_unreadable_marker(self):
        self.first_pass()
        for marker in (self.repo.root / ".cache" / "pass").rglob("check"):
            marker.unlink()
            marker.mkdir()
        self.assert_runs_again()

    def test_fails_closed_on_unknown_key(self):
        self.first_pass()
        cache = self.repo.root / ".cache" / "pass"
        for d in [p for p in cache.rglob("*") if p.is_dir() and re.fullmatch(r"[0-9a-f]{64}", p.name)]:
            d.rename(d.with_name("0" * 64))
        self.assert_runs_again()

    def test_dirty_tree_bypasses_cache_and_writes_no_marker(self):
        self.first_pass()
        self.touch("tools/a/code.py", "# dirty\n")
        r = self.assert_runs_again()
        self.assertIn("pass-cache bypass: tools/a (dirty tree: tools/a/code.py)", r.stdout)
        r = self.assert_runs_again()
        self.assertIn("pass-cache bypass", r.stdout)

    def test_untracked_file_bypasses_cache(self):
        self.first_pass()
        self.touch("tools/a/extra.py")
        self.assert_runs_again()

    def test_dirty_toolchain_bypasses_cache(self):
        self.first_pass()
        self.touch("Makefile", "# dirty root\n")
        self.assert_runs_again()

    def test_ignored_file_does_not_dirty_the_tree(self):
        self.first_pass()
        self.touch("tools/a/__pycache__/x.pyc", "junk")
        r = self.repo.gate(args=("--unit", "tools/a"))
        self.assertIn("pass-cache hit", r.stdout)

    def test_committed_tool_edit_changes_key(self):
        self.first_pass()
        self.touch("tools/a/code.py", "# edited\n")
        self.repo.commit()
        self.assert_runs_again()

    def test_committed_tool_makefile_edit_changes_key(self):
        self.first_pass()
        mk = self.repo.root / "tools" / "a" / "Makefile"
        mk.write_text(mk.read_text() + "\n# tweak\n")
        self.repo.commit()
        self.assert_runs_again()

    def test_committed_toolchain_edit_changes_key(self):
        self.first_pass()
        self.touch("Makefile", "# root v2\n")
        self.repo.commit()
        self.assert_runs_again()

    def test_epoch_bump_changes_key(self):
        self.first_pass()
        self.assert_runs_again(env={"PASS_CACHE_EPOCH": "999"})

    def test_no_cache_flag_forces_a_run(self):
        self.first_pass()
        self.assert_runs_again(env={"MAKE_NO_CACHE": "1"})

    def test_git_failure_fails_closed(self):
        self.first_pass()
        env = {"PATH": str(self.repo.root / "nogit")}
        (self.repo.root / "nogit").mkdir()
        os.symlink("/bin/false", self.repo.root / "nogit" / "git")
        for tool in ("make", "sh", "echo", "test"):
            real = subprocess.run(["sh", "-c", f"command -v {tool}"], capture_output=True, text=True).stdout.strip()
            if real.startswith("/"):
                os.symlink(real, self.repo.root / "nogit" / tool)
        r = self.repo.gate(extra_env=env, args=("--unit", "tools/a"))
        self.assertNotIn("pass-cache hit", r.stdout)
        self.assertIn("pass-cache bypass: tools/a", r.stdout)
        self.assertEqual(self.repo.ran(), ["a"], r.stdout + r.stderr)

    def test_key_command_matches_marker(self):
        self.first_pass()
        env = {k: v for k, v in os.environ.items() if not k.startswith("MAKE")}
        out = subprocess.run(
            [sys.executable, "scripts/make/gate.py", "key", "--unit", "tools/a"],
            cwd=self.repo.root, env=env, capture_output=True, text=True, check=True,
        ).stdout.strip()
        self.assertRegex(out, r"^[0-9a-f]{64}$")
        self.assertTrue(list((self.repo.root / ".cache" / "pass").rglob(out)))

    def test_key_command_refuses_dirty_tree(self):
        self.touch("tools/a/code.py", "# dirty\n")
        r = subprocess.run(
            [sys.executable, "scripts/make/gate.py", "key", "--unit", "tools/a"],
            cwd=self.repo.root, capture_output=True, text=True,
        )
        self.assertNotEqual(r.returncode, 0)


class FailureTest(GateCase):
    def test_failed_gate_writes_no_marker(self):
        """Scenario: A failed gate writes no marker"""
        self.touch("tools/a/fail", "")
        self.repo.commit()
        for _ in range(2):
            r = self.repo.gate(args=("--unit", "tools/a"))
            self.assertNotEqual(r.returncode, 0)
            self.assertEqual(self.repo.ran(), ["a"])
            self.assertIn("FAILED: tools/a", r.stdout)

    def test_failure_does_not_stop_other_units(self):
        self.touch("tools/a/fail", "")
        self.repo.commit()
        r = self.repo.gate(extra_env={"MAKE_FULL": "1"})
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.repo.ran(), ["a", "b"])

    def test_missing_required_command_fails_loudly(self):
        """Scenario: A missing required toolchain fails loudly"""
        self.repo.write_units([
            {"name": "tools/a", "make_dir": "tools/a", "paths": ["tools/a"],
             "quality_gates_is_check": True, "requires": ["definitely-not-installed-xyz"]},
        ])
        self.repo.commit()
        r = self.repo.gate(args=("--unit", "tools/a"))
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.repo.ran(), [])
        self.assertIn("definitely-not-installed-xyz", r.stdout)


class QuarantineTest(GateCase):
    def test_quarantine_is_report_only(self):
        """Scenario: The flaky quarantine list is report-only"""
        (self.repo.root / "scripts" / "make" / "flaky-quarantine.txt").write_text(
            "# unit test-id reason\ntools/a tests.test_x.T.test_y flaky on slow disks\n"
        )
        self.repo.commit()
        r = self.repo.gate(args=("--unit", "tools/a"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.repo.ran(), ["a"])
        self.assertIn("quarantine (report-only): tools/a tests.test_x.T.test_y", r.stdout)

    def test_quarantine_rejects_unknown_unit(self):
        (self.repo.root / "scripts" / "make" / "flaky-quarantine.txt").write_text("tools/zzz t reason\n")
        self.repo.commit()
        r = self.repo.gate(args=("--unit", "tools/a"))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("flaky-quarantine.txt", r.stderr)


class RealRegistryTest(unittest.TestCase):
    """The checked-in registry and Makefile wire the real tools."""

    def test_registry_lists_the_six_gated_units_and_root_tests(self):
        import json
        data = json.loads((REPO / "scripts" / "make" / "units.json").read_text())
        names = [u["name"] for u in data["units"]]
        for expected in ("root-make", "tools/decide", "tools/turn-cost-ledger", "tools/codex-grok-bridge",
                         "tools/flux-age-keychain", "tools/codex-turn-events",
                         "skills/feature-status-matrix"):
            self.assertIn(expected, names)
        self.assertNotIn("skills/portfolio-alpha-manager", names)
        self.assertNotIn("skills/x-api-research", names)
        for unit in data["units"]:
            for path in unit["paths"]:
                self.assertTrue((REPO / path).exists(), path)

    def test_root_makefile_has_both_targets(self):
        out = subprocess.run(["make", "-n", "check", "quality-gates"], cwd=REPO,
                             capture_output=True, text=True, check=True).stdout
        self.assertIn("gate.py run --target check", out)
        self.assertIn("gate.py run --target quality-gates", out)


class FeatureCoverageTest(unittest.TestCase):
    def test_every_scenario_has_a_test(self):
        feature = (Path(__file__).parent / "features" / "root_gate.feature").read_text()
        scenarios = re.findall(r"^\s*Scenario: (.+)$", feature, re.M)
        self.assertTrue(scenarios)
        docs = set()
        for path in Path(__file__).parent.glob("test_*.py"):
            docs.update(re.findall(r'"""Scenario: (.+?)"""', path.read_text()))
        self.assertEqual(sorted(set(scenarios) - docs), [])


if __name__ == "__main__":
    unittest.main()
