import json
import os
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from project_manager import core, move, transfer


action = runpy.run_path(str(Path(__file__).resolve().parents[1] / "bin/devkit-move-task"))["main"]


class ActionTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.events = []
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(core, "STATE_PATH", self.tmp))
        self.jobs = self.enterContext(patch("project_manager.watchers.inventory", return_value=[]))
        self.enterContext(patch("project_manager.watchers.benchmark_pid", return_value=None, create=True))
        self.cancel = self.enterContext(patch("project_manager.watchers.cancel_github", side_effect=self.retire))
        self.reply = dict(result="answered", id="move", text="Continue tests")
        self.result = dict(document="/tmp/task/HANDOFF.md", root="/tmp/task/checkout", replayed=False)
        self.job = dict(kind="github", pid=120, repo="team/project", run="123")
        self.env = dict(AGT_SESSION_ID="src", AGT_SESSION_PWD="/my checkout", AGT_PANE_ID="left",
                        AGT_SOCKET="socket", AGT_WINDOW_ID="window", AGT_SESSION_HOST="")
        self.enterContext(patch.dict(os.environ, self.env))
        self.enterContext(patch.dict(action.__globals__, run=self.run_command))
        self.copy = self.enterContext(patch.object(transfer, "run", side_effect=self.transfer))
        self.enterContext(patch.object(transfer, "verify_source"))
        self.failure = None
        self.agent = self.enterContext(patch.object(move, "source_agent", return_value={"thread": "primary", "provider": "codex"}, create=True))
        self.summary = self.enterContext(patch.object(move, "request_summary", return_value="Continue tests", create=True))

    def transfer(self, path, handoff_id=None, summary_file=None, **kwargs):
        if handoff_id:
            self.assertEqual(Path(summary_file).read_text(), "Continue tests")
            kwargs["before_upload"]()
            self.event("upload")
            return self.result
        self.event("preview")
        return dict(project="demo", branch="topic", head="abcd", base_branch="main",
                    included=[], excluded=[], commits=1, checkout_only=True, handoff_id="example")

    def event(self, name):
        self.events.append(name)
        if self.failure == name:
            raise RuntimeError("failed " + name)

    def retire(self, source, pane, job):
        self.event("retire")
        self.jobs.return_value = [j for j in self.jobs.return_value if j != job]
        return True

    def run_command(self, *args):
        self.calls.append(args)
        if args[1] == "ask":
            return json.dumps(self.reply)
        if args[1:3] == ("session", "new"):
            self.event("launch")
            return "dst"
        if args[1] == "tree":
            row = dict(id="dst", presentation=dict(state="connected"))
            return json.dumps(dict(result=dict(tree=dict(workspaces=[dict(sessions=[row])]))))
        if args[0] == "ssh":
            self.event(next((k for k in ("takeover", "verify", "release") if " " + k + " " in args[-1]), "process"))
        return ""

    def test_single_session(self):
        action()
        launches = [c for c in self.calls if "new" in c]
        self.assertEqual(len(launches), 1)
        self.assertIn("dev-blaryx", launches[0])
        self.assertIn("window", launches[0])
        command = launches[0][launches[0].index("--command") + 1]
        self.assertIn(" bind ", command)
        self.assertIn("--add-dir /tmp/task/registration ", command)
        self.assertNotIn("--add-dir /tmp/task ", command)
        self.assertIn("takeover", self.events)
        self.assertIn("verify", self.events)

    def test_automatic_summary_and_release(self):
        action()
        ask = next(c for c in self.calls if c[1] == "ask")
        self.assertNotIn("--input", ask)
        self.assertIn("details=Details", ask)
        self.summary.assert_called_once()
        self.assertLess(self.events.index("verify"), self.events.index("release"))
        self.assertIn(" accept ", next(c[c.index("--command")+1] for c in self.calls if "--command" in c))

    def test_release_retry(self):
        self.failure = "release"
        with self.assertRaisesRegex(RuntimeError, "failed release"):
            action()
        self.failure = None
        self.reply["id"] = "resume"
        action()
        self.assertEqual(self.events.count("launch"), 1)
        self.assertEqual(self.events.count("release"), 2)

    def test_block_mac_pid(self):
        self.jobs.return_value = [dict(kind="pid", pid=120, target=123)]
        with self.assertRaisesRegex(RuntimeError, "123"):
            action()
        self.cancel.assert_not_called()
        self.assertFalse(self.events)

    def test_transfer_github_only_after_confirmation(self):
        self.jobs.return_value = [self.job]
        action()
        self.assertLess(self.events.index("takeover"), self.events.index("verify"))
        self.assertLess(self.events.index("verify"), self.events.index("retire"))
        self.cancel.assert_called_once_with("src", "left", self.job)

    def test_failed_takeover_reuses_session(self):
        self.jobs.return_value = [self.job]
        self.failure = "takeover"
        with self.assertRaisesRegex(RuntimeError, "failed takeover"):
            action()
        self.cancel.assert_not_called()
        self.failure = None
        self.reply["id"] = "resume"
        action()
        self.assertEqual(self.events.count("launch"), 1)
        self.assertEqual(self.events.count("upload"), 1)
        self.assertEqual(self.events.count("takeover"), 2)
        self.cancel.assert_called_once()

    def test_new_runner_during_retirement(self):
        self.jobs.return_value = [self.job]
        def changed(*args):
            self.jobs.return_value = [dict(kind="runner", pid=456)]
            return True
        self.cancel.side_effect = changed
        with self.assertRaisesRegex(RuntimeError, "Background work changed"):
            action()

    def test_new_runner_before_upload(self):
        self.jobs.side_effect = [[], [], [], [dict(kind="runner", pid=7)]]
        with self.assertRaisesRegex(RuntimeError, "Background work changed"):
            action()
        self.assertNotIn("upload", self.events)
        self.assertNotIn("launch", self.events)

    def test_log_under_checkout_blocks_before_drain(self):
        self.jobs.return_value = [dict(kind="pid", pid=120, target=123, log="/my checkout/raw")]
        with patch("project_manager.handoff._git", return_value="/my checkout"), self.assertRaisesRegex(
                RuntimeError, "Watcher log inside checkout"):
            action()
        self.assertFalse(self.events)

    def test_verify_failure_does_not_retire(self):
        self.jobs.return_value = [self.job]
        self.failure = "verify"
        with self.assertRaisesRegex(RuntimeError, "failed verify"):
            action()
        self.cancel.assert_not_called()

    def test_resolved_pane_does_not_relaunch(self):
        action()
        self.reply["id"] = "resume"
        action()
        self.assertEqual(self.events.count("launch"), 1)
        self.assertEqual(self.events.count("preview"), 1)

    def test_launch_response_lost(self):
        self.failure = "launch"
        with self.assertRaises(RuntimeError):
            action()
        self.failure = None
        self.reply["id"] = "resume"
        with self.assertRaisesRegex(RuntimeError, "uncertain"):
            action()
        self.assertEqual(self.events.count("launch"), 1)

    def test_cancel(self):
        self.reply = dict(result="cancelled")
        with self.assertRaises(SystemExit):
            action()
        self.assertEqual(["preview"], self.events)

    def test_lost_upload_reply(self):
        self.failure = "upload"
        with self.assertRaises(RuntimeError):
            action()
        self.failure = None
        self.result["replayed"] = True
        self.reply["id"] = "resume"
        action()
        self.assertEqual(self.events.count("preview"), 1)
        self.assertEqual(self.events.count("launch"), 1)


if __name__ == "__main__":
    unittest.main()
