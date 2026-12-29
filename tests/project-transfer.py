import importlib
import json
import os
import runpy
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from project_manager import core, transfer


fixtures = importlib.import_module("project-handoff")


class TransferTests(unittest.TestCase):
    setUp = fixtures.HandoffTests.setUp
    load = fixtures.HandoffTests.load
    commit = fixtures.HandoffTests.commit

    def prepare(self):
        self.load()
        self.src = self.base / "source"
        fixtures.git(self.base, "clone", self.remote, self.src)
        fixtures.git(self.src, "switch", "-c", "topic")
        self.enterContext(patch.dict(os.environ, DEVKIT_PROJECTS_CONFIG=str(self.config),
                                     XDG_STATE_HOME=str(self.base / "remote state")))
        self.enterContext(patch.object(transfer, "COMMAND", [sys.executable, "-I", "-c", transfer.BOOT]))
        self.note = self.base / "note"
        self.note.write_text("Continue the test")

    def test_switched_workspace_stops_launch(self):
        launch = runpy.run_path(str(Path(__file__).resolve().parents[1] / "bin/devkit-firebat-session"))["main"]
        tree = {"workspaces": [{"id": "other", "active": True}]}
        with patch.dict(os.environ, AGT_WINDOW_ID="window", AGT_SOCKET="sock", AGT_WORKSPACE_ID="source"), \
                patch.dict(launch.__globals__, lookup=lambda _: "/remote/repo"), \
                patch("subprocess.run") as run:
            run.return_value.stdout = json.dumps({"result": {"tree": tree}})
            with self.assertRaisesRegex(core.ProjectError, "workspace"):
                launch("/pinned")
            self.assertEqual(run.call_count, 1)
            tree["workspaces"][0]["id"] = "source"
            run.return_value.stdout = json.dumps({"result": {"tree": tree}})
            launch("/pinned")
            self.assertEqual(run.call_args.args[0][1:7], ["session", "new", "--remote", "dev-blaryx", "--cwd", "/remote/repo"])

    def test_session_uses_development_clone_only(self):
        self.prepare()
        home = self.base / "home"
        self.enterContext(patch.dict(os.environ, HOME=str(home)))
        installed = home / ".local/share/agentic-devkit"
        development = home / "projects/agentic-devkit"
        fixtures.git(self.base, "clone", self.remote, installed)
        self.config.write_text(json.dumps(dict(version=1, projects=[])))
        with self.assertRaisesRegex(core.ProjectError, "No registered repository"):
            transfer.remote({"session_origin": str(self.remote)})
        fixtures.git(self.base, "clone", self.remote, development)
        for request in ({"session_origin": str(self.remote)}, {"session_path": str(installed)},
                        {"session_path": str(development)}):
            self.assertEqual(transfer.remote(request)["root"], str(development))

    def test_move_uses_development_clone_without_services(self):
        self.prepare()
        home = self.base / "home"
        self.enterContext(patch.dict(os.environ, HOME=str(home)))
        development = home / "projects/agentic-devkit"
        fixtures.git(self.base, "clone", self.remote, home / ".local/share/agentic-devkit")
        self.config.write_text(json.dumps(dict(version=1, projects=[])))
        with self.assertRaisesRegex(core.ProjectError, "No registered repository"):
            transfer.run(self.src)
        fixtures.git(self.base, "clone", self.remote, development)
        (self.src / "draft").write_text("unfinished")
        plan = transfer.run(self.src)
        self.assertEqual(plan["project"], "agentic-devkit")
        self.assertTrue(plan["checkout_only"])
        result = transfer.run(self.src, plan["handoff_id"], self.note)
        root = Path(result["root"])
        self.assertEqual((root / "draft").read_text(), "unfinished")
        self.assertIn(str(root), fixtures.git(development, "worktree", "list", "--porcelain"))
        self.assertFalse((development / "draft").exists())

    def test_session_lookup_only(self):
        self.prepare()
        result = transfer.remote({"session_origin": str(self.remote)})
        self.assertEqual(result["root"], str(self.repo))
        self.assertFalse((self.base / "remote state/agentic-devkit/projects/handoffs").exists())
        with self.assertRaisesRegex(core.ProjectError, "No registered repository"):
            transfer.remote({"session_origin": "https://example.org/different/repo"})

    def test_round_trip(self):
        self.prepare()
        (self.src / "nested").mkdir()
        (self.src / "nested/file").write_bytes(b"draft\x00")
        (self.src / ".env").write_text("secret")
        preview = transfer.run(self.src / "nested")
        self.assertIn(".env", preview["excluded"])
        self.assertFalse((self.base / "remote state/agentic-devkit/projects/handoffs").exists())
        args = (self.src, preview["handoff_id"], self.note)
        result = transfer.run(*args)
        root = Path(result["root"])
        self.assertEqual((root / "nested/file").read_bytes(), b"draft\x00")
        self.assertFalse((root / ".env").exists())
        self.assertTrue(transfer.run(*args)["replayed"])
        (root / "nested/file").write_bytes(b"changed")
        with self.assertRaises(core.ProjectError):
            transfer.run(*args)
        self.assertEqual((root / "nested/file").read_bytes(), b"changed")

    def test_checkout_without_service_template(self):
        del self.parent["worktrees"]
        self.prepare()
        plan = transfer.run(self.src)
        self.assertTrue(plan["checkout_only"])
        result = transfer.run(self.src, plan["handoff_id"], self.note)
        self.assertTrue(Path(result["root"], ".git").is_file())
        self.assertIsNone(result["profile"])

    def test_template_history_requires_opt_in(self):
        self.prepare()
        (self.src / ".env.example").write_text("EXAMPLE=")
        fixtures.git(self.src, "add", ".env.example")
        fixtures.git(self.src, "-c", "user.name=Test", "-c", "user.email=test@example.test", "-c",
                     "commit.gpgsign=false", "commit", "-m", "template")
        preview = transfer.run(self.src)
        self.assertTrue(preview["template_history"])
        args = (self.src, preview["handoff_id"], self.note)
        with self.assertRaisesRegex(core.ProjectError, "template"):
            transfer.run(*args)
        self.assertTrue(transfer.run(*args, allow_template_history=True)["created"])

    def test_benchmark_transfer(self):
        self.parent["id"] = "lineika"
        self.prepare()
        name = "bb-2026-12-23T15-44-24-566Z-98765"
        folder = self.src / "apps/api/.local/benchmarks/blackbox-acceptance" / self.initial / name
        (folder / "cases").mkdir(parents=True)
        (self.src / ".git/info/exclude").write_text("apps/api/.local/\n")
        (folder / "run-manifest.json").write_text(json.dumps(dict(schemaVersion=2, gitSha=self.initial, dirty=False)))
        (folder / "cases/test.json").write_text('{"scenarioId":"test","status":"PASS"}')
        self.assertEqual(transfer.run(self.src)["checkpoints"], [name])
        with patch("project_manager.checkpoint.running", return_value=False):
            preview = transfer.run(self.src, benchmark=name)
            self.assertEqual(preview["case_count"], 1)
            result = transfer.run(self.src, preview["handoff_id"], self.note, benchmark=name)
            doc = Path(result["document"])
            self.assertIn("--missing-only", doc.read_text())
            self.assertTrue((doc.parent / "checkpoint/cases/test.json").is_file())
            self.assertFalse((Path(result["root"]) / "apps/api/.local").exists())

    def test_watch_identity_bound_to_preview(self):
        self.prepare()
        jobs = ["team/project/123"]
        preview = transfer.run(self.src, watches=jobs)
        args = (self.src, preview["handoff_id"], self.note)
        with self.assertRaisesRegex(core.ProjectError, "changed"):
            transfer.run(*args, watches=["team/project/456"])
        result = transfer.run(*args, watches=jobs)
        folder = Path(result["document"]).parent
        self.assertIn(jobs[0], (folder / "runs.json").read_text())
        self.assertTrue((folder / "follow.py").is_file())

    def test_interruption_after_remote_success(self):
        self.prepare()
        preview = transfer.run(self.src)
        args = (self.src, preview["handoff_id"], self.note)
        send = transfer.remote

        def disconnect(*args):
            send(*args)
            raise core.ProjectError("disconnected")

        with patch.object(transfer, "remote", disconnect), self.assertRaisesRegex(core.ProjectError, "disconnected"):
            transfer.run(*args)
        self.assertTrue(transfer.run(*args)["replayed"])

    def test_guard_immediately_before_upload(self):
        self.prepare()
        preview = transfer.run(self.src)
        def guard():
            raise core.ProjectError("New runner")
        with patch("subprocess.run", wraps=subprocess.run) as run:
            with self.assertRaisesRegex(core.ProjectError, "New runner"):
                transfer.run(self.src, preview["handoff_id"], self.note, before_upload=guard)
            self.assertFalse(any(c.args[0] == transfer.COMMAND for c in run.call_args_list))

    def test_source_changed_after_attachment(self):
        self.prepare()
        preview = transfer.run(self.src)
        transfer.run(self.src, preview["handoff_id"], self.note)
        transfer.verify_source(self.src, preview["handoff_id"])
        (self.src / "new").write_text("change")
        with self.assertRaises(core.ProjectError):
            transfer.verify_source(self.src, preview["handoff_id"])

    def test_changed_after_preview(self):
        self.prepare()
        draft = self.src / "draft"
        draft.write_text("first")
        plan = transfer.run(self.src)
        draft.write_text("later")
        with self.assertRaisesRegex(core.ProjectError, "changed"):
            transfer.run(self.src, plan["handoff_id"], self.note)
        self.assertFalse((self.base / "remote state/agentic-devkit/projects/handoffs").exists())


if __name__ == "__main__":
    unittest.main()
