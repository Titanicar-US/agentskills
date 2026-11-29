"""The decide workflow keeps the approved concurrency pattern and its path filter."""

import re
import subprocess
import unittest
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "decide.yml"
MAKE_WORKFLOW = WORKFLOW.with_name("make.yml")


def block(text, key):
    """Return the top-level YAML block for key (its header line plus indented lines)."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.startswith(f"{key}:"):
            out = [line]
            for nxt in lines[i + 1:]:
                if nxt and not nxt.startswith((" ", "\t")):
                    break
                out.append(nxt)
            return "\n".join(out)
    raise AssertionError(f"no top-level {key} block")


APPROVED_GROUP = "${{ github.workflow }}-${{ github.event.pull_request.number || github.run_id }}"
APPROVED_CANCEL = "${{ github.event_name == 'pull_request' }}"


class ConcurrencyTest(unittest.TestCase):
    def assert_approved(self, path):
        conc = block(path.read_text(), "concurrency")
        self.assertIn(f"group: {APPROVED_GROUP}", conc)
        self.assertIn(f"cancel-in-progress: {APPROVED_CANCEL}", conc)
        self.assertNotIn("github.ref", conc)

    def test_decide_uses_approved_concurrency(self):
        """Scenario: The decide workflow uses the approved concurrency pattern"""
        self.assert_approved(WORKFLOW)

    def test_make_workflow_uses_approved_concurrency(self):
        self.assert_approved(MAKE_WORKFLOW)

    def test_push_stays_main_only(self):
        for path in (WORKFLOW, MAKE_WORKFLOW):
            on = block(path.read_text(), "on")
            push = on.split("push:", 1)[1]
            self.assertRegex(push, r"branches:\s*\[main\]")
            self.assertNotIn("release", on)

    def test_actions_are_sha_pinned_without_credentials(self):
        for path in (WORKFLOW, MAKE_WORKFLOW):
            text = path.read_text()
            for ref in re.findall(r"uses:\s*(\S+)", text):
                self.assertRegex(ref, r"@[0-9a-f]{40}$", ref)
            self.assertEqual(text.count("actions/checkout@"), text.count("persist-credentials: false"))

    def test_cache_restore_is_exact_key_only(self):
        text = WORKFLOW.read_text()
        self.assertIn("actions/cache@", text)
        self.assertNotIn("restore-keys", text)


class HardeningTest(unittest.TestCase):
    """S3: both workflows are read-only, fork-safe and secret-free."""

    def test_permissions_are_contents_read_only(self):
        """Scenario: Workflows are read-only and secret-free"""
        for path in (WORKFLOW, MAKE_WORKFLOW):
            with self.subTest(path=path.name):
                perms = [ln.strip() for ln in block(path.read_text(), "permissions").splitlines()[1:] if ln.strip()]
                self.assertEqual(perms, ["contents: read"])
                self.assertNotRegex(path.read_text(), r"(?m)^\s+permissions:")

    def test_no_pull_request_target_and_no_secrets(self):
        for path in (WORKFLOW, MAKE_WORKFLOW):
            with self.subTest(path=path.name):
                text = path.read_text()
                self.assertNotIn("pull_request_target", block(text, "on"))
                self.assertNotRegex(text, r"(?i)secrets")
                self.assertNotIn("GITHUB_TOKEN", text)


class PathFilterTest(unittest.TestCase):
    def regex(self):
        m = re.search(r"grep -Eq '([^']+)'", WORKFLOW.read_text())
        self.assertIsNotNone(m, "decide path-filter grep not found")
        return m.group(1)

    def selects(self, paths):
        r = subprocess.run(["grep", "-Eq", self.regex()], input="\n".join(paths) + "\n", text=True)
        return r.returncode == 0

    def test_path_filter(self):
        """Scenario: The decide path filter is unchanged"""
        cases = [
            (["tools/decide/decide.py"], True),
            ([".github/workflows/decide.yml"], True),
            (["README.md"], False),
            (["tools/turn-cost-ledger/turn_cost_ledger.py"], False),
            (["tools/decidex/x.py"], False),
            ([".github/workflows/decide.yml.bak"], False),
            (["archive/tools/decide/x.py"], False),
            (["README.md", "tools/decide/tests/test_cli.py"], True),
        ]
        for paths, expected in cases:
            with self.subTest(paths=paths):
                self.assertEqual(self.selects(paths), expected)

    def test_regex_is_unchanged(self):
        self.assertEqual(self.regex(), r"^(tools/decide/|\.github/workflows/decide\.yml$)")


if __name__ == "__main__":
    unittest.main()
