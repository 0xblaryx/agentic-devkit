#!/usr/bin/env python3
"""Unit tests for tests/devkit-refs.py."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CHECKER = Path(__file__).with_name("devkit-refs.py").resolve()


class DevkitRefsTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name) / "devkit"
        self.write("plugins/core/plugin.json", '{"name":"devkit-core"}')
        self.write(
            "plugins/core/skills/demo/SKILL.md",
            "---\nname: devkit-demo\ndescription: demo\n---\n# Demo\n",
        )
        self.write(
            "plugins/core/conduct/rules.md",
            "# Rules\n\n## Core Gate\n\nBody.\n",
        )

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def run_check(self):
        return subprocess.run(
            [sys.executable, CHECKER, self.root],
            text=True,
            capture_output=True,
            check=False,
        )

    def test_valid_relative_backtick_anchor_and_symbol_pass(self):
        self.write(
            "plugins/core/skills/demo/SKILL.md",
            "---\nname: devkit-demo\ndescription: demo\n---\n"
            "See [Core Gate](../../conduct/rules.md#core-gate).\n"
            "Read `plugins/core/conduct/rules.md:3`.\n"
            "Invoke `Skill(devkit-core--demo)`.\n",
        )
        res = self.run_check()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("checked 3 relative/repo/symbol reference(s)", res.stdout)

    def test_broken_relative_link_and_missing_anchor_fail(self):
        self.write(
            "plugins/core/skills/demo/SKILL.md",
            "---\nname: devkit-demo\ndescription: demo\n---\n"
            "See [Missing](../../conduct/nope.md).\n"
            "See [Bad Anchor](../../conduct/rules.md#does-not-exist).\n",
        )
        res = self.run_check()
        self.assertEqual(res.returncode, 1)
        self.assertIn("broken relative link ../../conduct/nope.md", res.stderr)
        self.assertIn("missing anchor #does-not-exist", res.stderr)

    def test_missing_backtick_repo_path_and_unknown_symbol_fail(self):
        self.write(
            "plugins/core/skills/demo/SKILL.md",
            "---\nname: devkit-demo\ndescription: demo\n---\n"
            "Read `plugins/core/conduct/deleted.md`.\n"
            "Invoke `Skill(devkit-core--ghost)`, `devkit-migrate`, and `devkit-test-case-creator`.\n",
        )
        res = self.run_check()
        self.assertEqual(res.returncode, 1)
        self.assertIn("missing repo path plugins/core/conduct/deleted.md", res.stderr)
        self.assertIn("unresolved skill symbol devkit-core--ghost", res.stderr)
        self.assertIn("unresolved skill symbol devkit-migrate", res.stderr)
        self.assertIn("unresolved skill symbol devkit-test-case-creator", res.stderr)

    def test_ignores_code_fences_and_placeholders(self):
        self.write(
            "plugins/core/skills/demo/SKILL.md",
            "---\nname: devkit-demo\ndescription: demo\n---\n"
            "```md\n[bad](./missing.md) `plugins/core/conduct/fake.md` `devkit-core--fake`\n```\n"
            "Use `plugins/<plugin>/conduct/overview.md` and `devkit-core--<slug>`.\n",
        )
        res = self.run_check()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("checked 0 relative/repo/symbol reference(s)", res.stdout)


if __name__ == "__main__":
    unittest.main()
