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
        self.assertTrue(command.startswith("cd /tmp/task/checkout && codex login status && AGENT_HANDOFF_PROVIDER=codex exec codex "), command)
        self.assertNotIn("exec codex login status", command)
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

    def test_manual_summary_without_detected_agent(self):
        self.agent.return_value = None
        self.reply = dict(result="answered", id="use", text="Continue tests")
        def ask_reply(*args):
            self.calls.append(args)
            if args[1] == "ask":
                if args[3] == "Handoff summary":
                    return json.dumps(dict(result="answered", id="use", text="Continue tests"))
                return json.dumps(dict(result="answered", id="move"))
            if args[1:3] == ("session", "new"):
                self.event("launch")
                return "dst"
            if args[1] == "tree":
                row = dict(id="dst", presentation=dict(state="connected"))
                return json.dumps(dict(result=dict(tree=dict(workspaces=[dict(sessions=[row])]))))
            if args[0] == "ssh":
                self.event(next((k for k in ("takeover", "verify", "release") if " " + k + " " in args[-1]), "process"))
            return ""
        with patch.dict(action.__globals__, run=ask_reply):
            action()
        self.assertIn("launch", self.events)
        self.assertIn("release", self.events)

    def test_non_codex_launch_and_remote_probe(self):
        self.agent.return_value = {"thread": "11111111-1111-1111-1111-111111111111", "provider": "agy"}
        action()
        launch = next(c for c in self.calls if c[1:3] == ("session", "new"))
        command = launch[launch.index("--command") + 1]
        self.assertIn("AGENT_HANDOFF_PROVIDER=agy", command)
        self.assertIn("agy --add-dir /tmp/task/registration --prompt-interactive ", command)
        verify_cmd = next(c[-1] for c in self.calls if c[0] == "ssh" and " verify " in c[-1])
        self.assertNotIn("-x codex", verify_cmd)
        self.assertIn('-x "$3"', verify_cmd)

    def test_cursor_agent_launches_interactively(self):
        self.agent.return_value = {"thread": "11111111-1111-1111-1111-111111111111", "provider": "cursor-agent"}
        action()
        launch = next(c for c in self.calls if c[1:3] == ("session", "new"))
        command = launch[launch.index("--command") + 1]
        self.assertIn("cursor-agent --add-dir /tmp/task/registration ", command)
        self.assertNotIn(" --print ", command)


class MoveHelperTests(unittest.TestCase):
    def test_source_agent_non_codex_without_agterm_env(self):
        sid = "217ADE16-C64A-45C1-B951-6EF20BE789F0"
        table = {10: (1, 10, "start", "-zsh"), 20: (10, 20, "later", "agy")}
        with patch.dict(os.environ, {}, clear=True), \
                patch("project_manager.watchers._leader", return_value=10), \
                patch("project_manager.watchers._processes", return_value=table), \
                patch("project_manager.watchers._ps", return_value="20 20"), \
                patch("subprocess.check_output", return_value="p20\nfcwd\nn/repo/sub\n"), \
                patch("project_manager.handoff._git", side_effect=lambda p, *a, **kw: "/repo" if str(p).startswith("/repo") else "/other"):
            agent = move.source_agent(sid, "pane-1", "/repo/sub")
        self.assertEqual(agent["provider"], "agy")
        self.assertEqual(agent["thread"], sid.lower())
        self.assertEqual(agent["session"], sid)
        self.assertEqual(agent["pane"], "pane-1")

    def test_source_agent_non_codex_rejects_mismatched_process_cwd(self):
        sid = "217ADE16-C64A-45C1-B951-6EF20BE789F0"
        table = {10: (1, 10, "start", "-zsh"), 20: (10, 20, "later", "agy")}
        with patch.dict(os.environ, {}, clear=True), \
                patch("project_manager.watchers._leader", return_value=10), \
                patch("project_manager.watchers._processes", return_value=table), \
                patch("project_manager.watchers._ps", return_value="20 20"), \
                patch("subprocess.check_output", return_value="p20\nfcwd\nn/other/repo\n"), \
                patch("project_manager.handoff._git", side_effect=lambda p, *a, **kw: "/repo" if str(p).startswith("/repo") else "/other"):
            self.assertIsNone(move.source_agent(sid, "pane-1", "/repo/sub"))

    def test_submit_non_codex_without_codex_thread_id(self):
        sid = "217ADE16-C64A-45C1-B951-6EF20BE789F0"
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "request.json").write_text(json.dumps(dict(
                thread=sid.lower(), pid=20, start="later", pane="pane-1",
                session=sid, root="/repo", provider="agy",
            )))
            with patch.dict(os.environ, {"AGTERM_SESSION_ID": sid, "AGTERM_PANE_ID": "pane-1"}, clear=True), \
                    patch("project_manager.handoff._git", return_value="/repo"):
                move.submit(folder, "Goal and next step")
            self.assertEqual((folder / "summary").read_text(), "Goal and next step")

    def test_request_summary_non_codex_submits_carriage_return(self):
        sid = "217ADE16-C64A-45C1-B951-6EF20BE789F0"
        agent = dict(thread=sid.lower(), pid=20, start="later", pane="pane-1",
                     session=sid, root="/repo", provider="agy")
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append((cmd, kwargs))
            if len(calls) == 2:
                folder = Path(calls[0][0][3].split("--submit ")[1].split()[0])
                (folder / "summary").write_text("Done summary")

        with patch.dict(os.environ, {"AGT_SOCKET": "/tmp/agterm.sock", "AGT_WINDOW_ID": "win-1"}, clear=True), \
                patch("shutil.which", return_value="/usr/local/bin/agtermctl"), \
                patch("subprocess.run", side_effect=fake_run), \
                patch("project_manager.move.time.sleep"):
            result = move.request_summary(agent, Path("/bin/devkit-move-task"))
        self.assertEqual(result, "Done summary")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][0][1:3], ["session", "type"])
        self.assertEqual(calls[1][0][1:4], ["session", "type", "\r"])

    def test_request_summary_retries_carriage_return_without_retyping(self):
        sid = "217ADE16-C64A-45C1-B951-6EF20BE789F0"
        agent = dict(thread=sid.lower(), pid=20, start="later", pane="pane-1",
                     session=sid, root="/repo", provider="agy")
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            if len(calls) == 2:
                raise move.subprocess.CalledProcessError(1, cmd)
            if len(calls) == 3:
                folder = Path(calls[0][3].split("--submit ")[1].split()[0])
                (folder / "summary").write_text("Retried summary")

        with patch.dict(os.environ, {"AGT_SOCKET": "/tmp/agterm.sock"}, clear=True), \
                patch("shutil.which", return_value="/usr/local/bin/agtermctl"), \
                patch("subprocess.run", side_effect=fake_run), \
                patch("project_manager.move.time.sleep"):
            result = move.request_summary(agent, Path("/bin/devkit-move-task"))
        self.assertEqual(result, "Retried summary")
        self.assertEqual(len(calls), 3)
        self.assertEqual([c[3] for c in calls[1:]], ["\r", "\r"])


if __name__ == "__main__":
    unittest.main()
