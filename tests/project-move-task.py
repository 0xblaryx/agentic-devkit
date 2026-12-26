import json
import os
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from project_manager import core, move, session_context, transfer, watchers


action = runpy.run_path(str(Path(__file__).resolve().parents[1] / "bin/devkit-move-task"))["main"]


class ActionTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.events = []
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(core, "STATE_PATH", self.tmp))
        self.jobs = self.enterContext(patch("project_manager.watchers.inventory", return_value=[]))
        self.enterContext(patch("project_manager.watchers.benchmark_pid", return_value=None, create=True))
        self.enterContext(patch("project_manager.watchers.mailbox_busy", return_value=False))
        self.stoppable = self.enterContext(patch("project_manager.watchers.stoppable_jobs", return_value=[]))
        self.stop_local = self.enterContext(patch("project_manager.watchers.stop_local", return_value=dict(stopped=[], interrupted=False)))
        self.cancel = self.enterContext(patch("project_manager.watchers.cancel_github", side_effect=self.retire))
        self.enterContext(patch("project_manager.handoff._git", side_effect=self.fake_git))
        self.enterContext(patch("project_manager.session_context.turn_idle", return_value=("idle", [1, 2, 3, 4])))
        self.reply = dict(result="answered", id="move_replace")
        self.ask_handler = None
        self.result = dict(document="/tmp/task/HANDOFF.md", root="/tmp/task/checkout", replayed=False)
        self.job = dict(kind="github", pid=120, repo="team/project", run="123")
        self.env = dict(AGT_SESSION_ID="src", AGT_SESSION_PWD="/my checkout", AGT_PANE_ID="left",
                        AGT_SOCKET="socket", AGT_WINDOW_ID="window", AGT_SESSION_HOST="")
        self.enterContext(patch.dict(os.environ, self.env))
        self.enterContext(patch.dict(action.__globals__, run=self.run_command))
        self.copy = self.enterContext(patch.object(transfer, "run", side_effect=self.transfer))
        self.enterContext(patch.object(transfer, "verify_source"))
        self.failure = None
        self.verify_fail_after = None
        self.verify_calls = 0
        self.accepted_on_remote = False
        self.tree_sessions = [
            dict(
                id="src", name="Demo Task", cwd="/my checkout", split=False,
                activePanes=[], status=None, overlay=False, scratch=False,
                surfaces=[dict(paneID="left", kind="left", visible=True, pendingMessages=0)],
            ),
            dict(id="dst", name="dst", presentation=dict(state="connected"), surfaces=[]),
        ]
        self.default_agent = dict(
            thread="11111111-1111-1111-1111-111111111111", pid=20, start="t1",
            pane="left", session="src", root="/my checkout", provider="codex",
            transcript="/tmp/codex.jsonl", watermark=[1, 2, 3, 4],
        )
        self.agent = self.enterContext(patch.object(move, "source_agent", return_value=self.default_agent))

    def fake_git(self, root, *args, **kwargs):
        if args[:2] == ("rev-parse", "--show-toplevel"):
            return str(Path(root).resolve()) if str(root) != "/my checkout" else "/my checkout"
        return ""

    def transfer(self, path, handoff_id=None, summary_file=None, **kwargs):
        if handoff_id:
            text = Path(summary_file).read_text()
            self.assertIn("Project: demo", text)
            kwargs["before_upload"]()
            self.event("upload")
            return self.result
        self.event("preview")
        return dict(project="demo", branch="topic", head="abcd1234", base_branch="main", base="00001111",
                    included=[], excluded=[], commits=0, checkout_only=True, handoff_id="example")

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
            if self.ask_handler:
                return json.dumps(self.ask_handler(args))
            return json.dumps(self.reply)
        if args[1:3] == ("session", "new"):
            self.event("launch")
            return "dst"
        if args[1:3] == ("session", "close"):
            self.event("close")
            return ""
        if args[1:3] == ("session", "move"):
            self.event("move_row")
            return ""
        if args[1:3] == ("session", "rename"):
            self.event("rename_row")
            return ""
        if args[1:3] == ("session", "select"):
            self.event("select_row")
            return ""
        if args[1] == "tree":
            return json.dumps(dict(result=dict(tree=dict(workspaces=[dict(id="ws1", sessions=self.tree_sessions)]))))
        if args[0] == "ssh":
            cmd = args[-1]
            if "trustedWorkspaces" in cmd:
                self.event("pretrust")
                return ""
            if " accepted " in cmd:
                self.event("accepted_check")
                if not self.accepted_on_remote:
                    raise RuntimeError("not accepted")
                return ""
            if " verify " in cmd:
                self.verify_calls += 1
                if self.verify_fail_after and self.verify_calls >= self.verify_fail_after:
                    raise RuntimeError("remote writer vanished")
            self.event(next((k for k in ("takeover", "verify", "release") if " " + k + " " in cmd), "process"))
        return ""

    def test_single_session_replaces_row_with_checked_close_and_zero_pty_typing(self):
        action()
        self.assertFalse(any(c[1:3] == ("session", "type") for c in self.calls))
        launches = [c for c in self.calls if c[1:3] == ("session", "new")]
        self.assertEqual(len(launches), 1)
        self.assertIn("--no-select", launches[0])
        command = launches[0][launches[0].index("--command") + 1]
        self.assertTrue(command.startswith("cd /tmp/task/checkout && (codex login status && AGENT_HANDOFF_PROVIDER=codex codex "), command)
        self.assertIn('; exec "${SHELL:-/bin/bash}" -l', command)
        self.assertIn(" bind ", command)
        self.assertIn(" accept ", command)
        self.assertLess(self.events.index("pretrust"), self.events.index("launch"))
        self.assertLess(self.events.index("verify"), self.events.index("release"))
        self.assertLess(self.events.index("release"), self.events.index("move_row"))
        self.assertLess(self.events.index("select_row"), self.events.index("close"))
        close_call = next(c for c in self.calls if c[1:3] == ("session", "close"))
        self.assertIn("--expect-companions", close_call)
        self.assertNotIn("--undoable", close_call)
        self.assertNotIn("--terminate", close_call)

    def test_keep_local_row_when_companions_or_untransferred_surfaces_exist(self):
        self.tree_sessions.append(dict(id="comp1", parent="src", surfaces=[]))
        self.reply = dict(result="answered", id="move_keep")
        action()
        self.assertNotIn("close", self.events)
        ask_call = next(c for c in self.calls if c[1] == "ask")
        self.assertNotIn("move_replace=", " ".join(ask_call))

    def test_vanished_remote_writer_after_acceptance_preserves_mac_row(self):
        self.verify_fail_after = 2  # passes pre-release verify, fails pre-close verify
        action()
        self.assertIn("release", self.events)
        self.assertNotIn("close", self.events)

    def test_completed_handoff_starts_fresh_transfer_in_one_click(self):
        self.reply = dict(result="answered", id="move_keep")
        action()
        self.assertEqual(self.events.count("launch"), 1)
        def handle_second(args):
            if args[3] == "Existing Firebat handoff":
                self.assertIn("new=Start new transfer", args)
                self.assertIn("open=Open Firebat session", args)
                return dict(result="answered", id="new")
            return dict(result="answered", id="move_keep")
        self.ask_handler = handle_second
        action()
        self.assertEqual(self.events.count("launch"), 2)
        self.assertEqual(self.events.count("preview"), 2)
        renames = [c for c in self.calls if c[1:3] == ("session", "rename")]
        self.assertTrue(any("(local)" in " ".join(c) for c in renames))

    def test_new_turn_before_close_preserves_mac_row(self):
        def turn_side_effect(provider, transcript):
            if "release" in self.events:
                return ("idle", [1, 2, 999, 999])
            return ("idle", [1, 2, 3, 4])
        with patch("project_manager.session_context.turn_idle", side_effect=turn_side_effect):
            action()
        self.assertIn("release", self.events)
        self.assertNotIn("close", self.events)

    def test_completed_handoff_starts_fresh_transfer_in_one_click(self):
        self.reply = dict(result="answered", id="move_keep")
        action()
        self.assertEqual(self.events.count("launch"), 1)
        def handle_second(args):
            if args[3] == "Existing Firebat handoff":
                self.assertIn("new=Start new transfer", args)
                self.assertIn("open=Open Firebat session", args)
                return dict(result="answered", id="new")
            return dict(result="answered", id="move_keep")
        self.ask_handler = handle_second
        action()
        self.assertEqual(self.events.count("launch"), 2)
        self.assertEqual(self.events.count("preview"), 2)

    def test_new_turn_before_release_blocks_release(self):
        def turn_side_effect(provider, transcript):
            if "launch" in self.events:
                return ("idle", [1, 2, 999, 999])
            return ("idle", [1, 2, 3, 4])
        with patch("project_manager.session_context.turn_idle", side_effect=turn_side_effect):
            with self.assertRaisesRegex(RuntimeError, "new turn recorded after gate"):
                action()
        self.assertNotIn("release", self.events)
        self.assertNotIn("close", self.events)

    def test_releasing_journal_forces_remote_first_reconcile_even_from_other_pane(self):
        self.failure = "release"
        with self.assertRaisesRegex(RuntimeError, "failed release"):
            action()
        # Now simulate pressing shortcut from the OTHER pane on the same canonical root!
        self.failure = None
        self.accepted_on_remote = True
        self.env["AGT_PANE_ID"] = "right"
        self.reply = dict(result="answered", id="resume")
        with patch.dict(os.environ, self.env):
            action()
        self.assertIn("accepted_check", self.events)
        self.assertEqual(self.events.count("launch"), 1)
        self.assertEqual(self.events.count("release"), 1)

    def test_busy_stop_all_processes_clears_blocker_before_preview(self):
        self.jobs.return_value = [dict(kind="runner", pid=555, target=555)]
        self.stoppable.return_value = [dict(pid=555, label="PID 555: node")]
        def handle_ask(args):
            if args[3] == "Local work still running":
                self.assertIn("--destructive", args)
                self.jobs.return_value = []
                self.stoppable.return_value = []
                return dict(result="answered", id="stop")
            return dict(result="answered", id="move_keep")
        self.ask_handler = handle_ask
        action()
        self.stop_local.assert_called_once()
        self.assertIn("preview", self.events)
        self.assertIn("launch", self.events)

    def test_confirm_includes_transcript_excerpt_by_default_without_extra_buttons(self):
        uploaded = []
        orig_transfer = self.transfer
        def capture_transfer(path, handoff_id=None, summary_file=None, **kwargs):
            if handoff_id:
                uploaded.append(Path(summary_file).read_text())
            return orig_transfer(path, handoff_id, summary_file, **kwargs)
        with patch.object(transfer, "run", side_effect=capture_transfer), \
                patch("project_manager.session_context.extract_excerpt", return_value=("Goal: fix v5 benchmark", [])):
            action()
        ask_call = next(c for c in self.calls if c[1] == "ask")
        joined = " ".join(ask_call)
        self.assertNotIn("Review exact text", joined)
        self.assertNotIn("Edit note", joined)
        self.assertNotIn("Include transcript", joined)
        self.assertEqual(len(uploaded), 1)
        self.assertIn("Goal: fix v5 benchmark", uploaded[0])

    def test_transfer_github_only_after_confirmation(self):
        self.jobs.return_value = [self.job]
        self.reply = dict(result="answered", id="move_keep")
        action()
        self.assertLess(self.events.index("takeover"), self.events.index("verify"))
        self.assertLess(self.events.index("verify"), self.events.index("retire"))
        self.cancel.assert_called_once_with("src", "left", self.job)

    def test_log_under_checkout_blocks_before_preview(self):
        self.jobs.return_value = [dict(kind="pid", pid=120, target=123, log="/my checkout/raw")]
        with self.assertRaisesRegex(core.ProjectError, "Watcher log inside checkout"):
            action()
        self.assertFalse(self.events)

    def test_rejects_scratch_pane_invocation(self):
        self.tree_sessions[0]["surfaces"].append(dict(paneID="scratch-1", kind="scratch", visible=True))
        with patch.dict(os.environ, {**self.env, "AGT_PANE_ID": "scratch-1"}):
            with self.assertRaisesRegex(core.ProjectError, "not scratch"):
                action()
        self.assertFalse(self.events)

    def test_launch_response_lost(self):
        self.failure = "launch"
        with self.assertRaises(RuntimeError):
            action()
        self.failure = None
        self.reply = dict(result="answered", id="resume")
        with self.assertRaisesRegex(RuntimeError, "uncertain"):
            action()
        self.assertEqual(self.events.count("launch"), 1)

    def test_non_codex_launch_and_remote_probe(self):
        self.agent.return_value = dict(self.default_agent, provider="agy")
        self.reply = dict(result="answered", id="move_keep")
        action()
        launch = next(c for c in self.calls if c[1:3] == ("session", "new"))
        command = launch[launch.index("--command") + 1]
        self.assertIn("AGENT_HANDOFF_PROVIDER=agy", command)
        self.assertIn("agy --add-dir /tmp/task/registration --prompt-interactive ", command)
        verify_cmd = next(c[-1] for c in self.calls if c[0] == "ssh" and " verify " in c[-1])
        self.assertIn('-x "$3"', verify_cmd)

    def test_paired_session_transfers_both_panes_and_restarts_peer_by_pane_id(self):
        self.tree_sessions[0]["split"] = True
        self.tree_sessions[0]["splitCwd"] = "/my checkout"
        self.tree_sessions[0]["surfaces"].append(dict(paneID="right", kind="right", visible=True, pendingMessages=0))
        self.tree_sessions[1]["surfaces"] = [dict(paneID="remote-left", kind="left", visible=True)]
        left_agent = dict(self.default_agent, provider="agy", pane="left", pid=20)
        right_agent = dict(self.default_agent, provider="codex", pane="right", pid=21,
                           thread="22222222-2222-2222-2222-222222222222")
        self.agent.side_effect = lambda s, p, path: left_agent if p == "left" else right_agent

        orig_run = self.run_command
        def paired_run(*args):
            if args[1:3] == ("session", "split"):
                self.calls.append(args)
                self.tree_sessions[1]["surfaces"].append(dict(paneID="remote-right", kind="right", visible=True))
                self.event("split_remote")
                return ""
            if args[1:3] == ("session", "restart"):
                self.calls.append(args)
                self.event("restart_peer")
                return ""
            if args[1] == "ask" and args[3] == "Paired session detected":
                self.calls.append(args)
                return json.dumps(dict(result="answered", id="left_writer"))
            return orig_run(*args)

        with patch.dict(action.__globals__, run=paired_run), \
                patch.object(move, "firebat_pair_ready", return_value=(True, "")):
            action()
        self.assertLess(self.events.index("release"), self.events.index("split_remote"))
        self.assertLess(self.events.index("split_remote"), self.events.index("restart_peer"))
        restart_call = next(c for c in self.calls if c[1:3] == ("session", "restart"))
        self.assertIn("--pane-id", restart_call)
        self.assertEqual(restart_call[restart_call.index("--pane-id") + 1], "remote-right")
        peer_cmd = restart_call[restart_call.index("--command") + 1]
        self.assertIn("--no-daemon", peer_cmd)
        self.assertIn("--sandbox read-only", peer_cmd)
        self.assertIn("close", self.events)

    def test_paired_peer_failure_after_accept_preserves_local_row(self):
        self.tree_sessions[0]["split"] = True
        self.tree_sessions[0]["splitCwd"] = "/my checkout"
        self.tree_sessions[0]["surfaces"].append(dict(paneID="right", kind="right", visible=True, pendingMessages=0))
        self.tree_sessions[1]["surfaces"] = [dict(paneID="remote-left", kind="left", visible=True)]
        left_agent = dict(self.default_agent, provider="agy", pane="left", pid=20)
        right_agent = dict(self.default_agent, provider="codex", pane="right", pid=21)
        self.agent.side_effect = lambda s, p, path: left_agent if p == "left" else right_agent

        orig_run = self.run_command
        def failing_peer_run(*args):
            if args[1:3] == ("session", "split"):
                raise RuntimeError("split failed on server")
            if args[1] == "ask" and args[3] == "Paired session detected":
                return json.dumps(dict(result="answered", id="left_writer"))
            return orig_run(*args)

        with patch.dict(action.__globals__, run=failing_peer_run), \
                patch.object(move, "firebat_pair_ready", return_value=(True, "")):
            action()
        self.assertIn("release", self.events)
        self.assertNotIn("close", self.events)

    def test_completed_handoff_starts_fresh_transfer_in_one_click(self):
        self.reply = dict(result="answered", id="move_keep")
        action()
        self.assertEqual(self.events.count("launch"), 1)
        def handle_second(args):
            if args[3] == "Existing Firebat handoff":
                self.assertIn("new=Start new transfer", args)
                self.assertIn("open=Open Firebat session", args)
                return dict(result="answered", id="new")
            return dict(result="answered", id="move_keep")
        self.ask_handler = handle_second
        action()
        self.assertEqual(self.events.count("launch"), 2)
        self.assertEqual(self.events.count("preview"), 2)

    def test_paired_preflight_failure_downgrades_to_single_and_preserves_local_row(self):
        self.tree_sessions[0]["split"] = True
        self.tree_sessions[0]["splitCwd"] = "/my checkout"
        self.tree_sessions[0]["surfaces"].append(dict(paneID="right", kind="right", visible=True, pendingMessages=0))
        left_agent = dict(self.default_agent, provider="agy", pane="left", pid=20)
        right_agent = dict(self.default_agent, provider="codex", pane="right", pid=21)
        self.agent.side_effect = lambda s, p, path: left_agent if p == "left" else right_agent

        def handle_ask(args):
            if args[3] == "Paired session detected":
                return dict(result="answered", id="left_writer")
            if args[3] == "Firebat paired setup incomplete":
                return dict(result="answered", id="downgrade")
            return dict(result="answered", id="move_keep")

        self.ask_handler = handle_ask
        with patch.object(move, "firebat_pair_ready", return_value=(False, "bridge inactive")):
            action()
        self.assertIn("release", self.events)
        self.assertNotIn("close", self.events)

    def test_completed_handoff_starts_fresh_transfer_in_one_click(self):
        self.reply = dict(result="answered", id="move_keep")
        action()
        self.assertEqual(self.events.count("launch"), 1)
        def handle_second(args):
            if args[3] == "Existing Firebat handoff":
                self.assertIn("new=Start new transfer", args)
                self.assertIn("open=Open Firebat session", args)
                return dict(result="answered", id="new")
            return dict(result="answered", id="move_keep")
        self.ask_handler = handle_second
        action()
        self.assertEqual(self.events.count("launch"), 2)
        self.assertEqual(self.events.count("preview"), 2)


class MoveHelperTests(unittest.TestCase):
    def test_source_agent_non_codex_does_not_reuse_session_uuid_as_thread(self):
        sid = "217ADE16-C64A-45C1-B951-6EF20BE789F0"
        table = {10: (1, 10, "start", "-zsh"), 20: (10, 20, "later", "agy")}
        with patch.dict(os.environ, {}, clear=True), \
                patch("project_manager.watchers._leader", return_value=10), \
                patch("project_manager.watchers._processes", return_value=table), \
                patch("project_manager.watchers._ps", return_value="20 20"), \
                patch("project_manager.watchers._read", return_value={}), \
                patch("subprocess.check_output", return_value="p20\nfcwd\nn/repo/sub\n"), \
                patch("project_manager.handoff._git", side_effect=lambda p, *a, **kw: "/repo" if str(p).startswith("/repo") else "/other"):
            agent = move.source_agent(sid, "pane-1", "/repo/sub")
        self.assertEqual(agent["provider"], "agy")
        self.assertIsNone(agent["thread"])
        self.assertIsNone(agent["transcript"])

    def test_ordered_locks_block_second_session_on_same_canonical_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(core, "STATE_PATH", Path(tmp)), \
                    patch("project_manager.handoff._git", return_value="/repo"):
                with move.journal("session-a", "pane-1", "/repo/sub1"):
                    with self.assertRaises(core.ProjectError):
                        with move.journal("session-b", "pane-2", "/repo/sub2"):
                            pass

    def test_same_root_untransferred_sibling_blocks_idle_gate_without_being_stoppable(self):
        tree = dict(workspaces=[dict(id="ws1", sessions=[dict(
            id="src", name="Pair", cwd="/repo", splitCwd="/repo", split=True,
            activePanes=["right"],
            surfaces=[
                dict(paneID="left", kind="left", visible=True, pendingMessages=0),
                dict(paneID="right", kind="right", visible=True, pendingMessages=0),
            ],
        )])])
        info = move.inspect_session(tree, "src", "left")
        left_agent = dict(provider="agy", pid=20, start="t1", pane="left", session="src", root="/repo",
                          thread="c1", transcript="/tmp/a.jsonl", watermark=[1, 1, 1, 1])
        right_agent = dict(provider="codex", pid=21, start="t2", pane="right", session="src", root="/repo",
                           thread="c2", transcript="/tmp/b.jsonl", watermark=[2, 2, 2, 2])
        with patch("project_manager.handoff._git", return_value="/repo"), \
                patch("project_manager.move.source_agent", side_effect=lambda s, p, path: left_agent if p == "left" else right_agent), \
                patch("project_manager.watchers.inventory", return_value=[]), \
                patch("project_manager.watchers.mailbox_busy", return_value=False), \
                patch("project_manager.session_context.turn_idle", side_effect=lambda prov, tr: ("idle", [1, 1, 1, 1]) if prov == "agy" else ("busy", "open codex turn")):
            ok, blockers, _ = move.check_idle_gate(info, ["left"], path="/repo")
        self.assertFalse(ok)
        self.assertTrue(any(b["pane"] == "right" and not b["stoppable"] for b in blockers))


if __name__ == "__main__":
    unittest.main()
