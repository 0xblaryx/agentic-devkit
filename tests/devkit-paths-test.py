#!/usr/bin/env python3
"""Exercise the checker against a clone separate from the working directory."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CHECKER = Path(__file__).with_name("devkit-paths.py").resolve()


class DevkitPaths(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.project = Path(scratch.name) / "project"
        self.project.mkdir()
        self.clone = Path(scratch.name) / "global devkit"
        self.doc = "plugins/core/skills/demo/SKILL.md"
        self.target = "plugins/other/skills/demo/scripts/run.sh"
        self.write(self.target, "")  # Cross-plugin references share the same clone.

    def write(self, rel, text, root=None):
        path = (root or self.clone) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def check(self, *sources):
        return subprocess.run(
            [sys.executable, CHECKER, self.clone, *sources], cwd=self.project,
            text=True, capture_output=True, check=False,
        )

    def test_literals_in_markdown_json_and_hook_template(self):
        self.write(self.doc, f'"${{DEVKIT_HOME}}/{self.target}"\nSee $DEVKIT_HOME/{self.target}.\n')
        self.write("plugins/core/hooks/commands.json",
                   r'{"cmd":"sh \"${DEVKIT_HOME}\"/' + self.target + '"}')
        self.write("plugins/core/hooks/policy.txt", f"Read `{{{{DEVKIT_HOME}}}}/{self.target}`.\n")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("checked 4 literal", result.stdout)

    def test_moved_helper_cannot_be_satisfied_by_project(self):
        stale = self.target.replace("run.sh", "old.sh")
        self.write(stale, "", root=self.project)
        self.write(self.doc, f"Demo\n`$DEVKIT_HOME/{stale}`\n")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"{self.doc}:2: DEVKIT_HOME/{stale}", result.stderr)

    def test_missing_parent_segment_and_escaped_targets(self):
        outside = self.write("outside.sh", "", root=self.project)
        (self.clone / "plugins/alias.sh").symlink_to(outside)
        bad_paths = ["missing/../" + self.target, "../project/outside.sh", "plugins/alias.sh", ".."]
        self.write(self.doc, "".join(f"`$DEVKIT_HOME/{name}`\n" for name in bad_paths))
        result = self.check()
        self.assertEqual(result.returncode, 1)
        for line, name in enumerate(bad_paths, 1):
            self.assertIn(f":{line}: DEVKIT_HOME/{name} is missing or outside", result.stderr)

    def test_ignores_dynamic_paths_and_bare_variables(self):
        self.write(self.doc, '`$DEVKIT_HOME` "$DEVKIT_HOME/absent/$name" '
                   '"${DEVKIT_HOME}/absent*.sh" "$DEVKIT_HOME_OTHER/no.sh"\n')
        self.write("plugins/core/scripts/ignored.sh", '$DEVKIT_HOME/nonliteral-runtime-context\n')
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("checked 0 literal", result.stdout)

    def test_line_citation_checks_the_path_not_the_line_number(self):
        self.write(self.doc, f"See `$DEVKIT_HOME/{self.target}:42`.\nSee `$DEVKIT_HOME/{self.target}:42-44`.\n")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("checked 2 literal", result.stdout)
        (self.clone / self.target).unlink()
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"{self.doc}:1: DEVKIT_HOME/{self.target} is missing", result.stderr)
        self.assertIn(f"{self.doc}:2: DEVKIT_HOME/{self.target} is missing", result.stderr)

    def test_installed_link_checks_its_source(self):
        source = self.write(self.doc, f'`$DEVKIT_HOME/{self.target}`\n')
        installed = self.project / "skill"
        installed.symlink_to(source.parent, target_is_directory=True)
        result = self.check(installed / "SKILL.md")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("checked 1 literal", result.stdout)
        (self.clone / self.target).unlink()
        result = self.check(installed / "SKILL.md")
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"{self.doc}:1: DEVKIT_HOME/{self.target}", result.stderr)


if __name__ == "__main__":
    unittest.main()
