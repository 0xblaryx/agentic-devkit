import json
import os
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from project_manager import core, move, session_context, state, transfer, watchers


action = runpy.run_path(str(Path(__file__).resolve().parents[1] / "bin/devkit-move-task"))["main"]


class ActionTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.events = []
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(state, "STATE_PATH", self.tmp))
        self.jobs = self.enterContext(patch("project_manager.watchers.inventory", return_value=[]))
        self.enterContext(patch("project_manager.watchers.benchmark_pid", return_value=None, create=True))
        self.enterContext(patch("project_manager.watchers.mailbox_busy", return_value=False))
        self.stoppable = self.enterContext(patch("project_manager.watchers.stoppable_jobs", return_value=[]))
        self.stop_local = self.enterContext(patch("project_manager.watchers.stop_local", return_value=dict(stopped=[], interrupted=False)))
        self.cancel = self.enterContext(patch("project_manager.watchers.cancel_github", side_effect=self.retire))
        self.github_retired = self.enterContext(patch("project_manager.watchers.github_retired", return_value=True))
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
        self.writer_checks = 0
        self.writer_fail_until = 0
        self.writer_fail_always = False
        self.writer_fail_on_second = False
        self.gate_fail_after = None
        self.gate_calls = 0
        self.accepted_on_remote = False
        self.released_on_remote = False
        self.ssh_status_error = False
        self.remote_pane_is_idle = True
        self.remote_bound_origin = "srv-left"
        self.pinned_ok = True
        self.peer_running_on_remote = True
        self.rollout_verify_ok = True
        self.codex_hook_ready = True
        self.tree_sessions = [
            dict(
                id="src", name="Demo Task", cwd="/my checkout", split=False,
                activePanes=[], status=None, overlay=False, scratch=False,
                surfaces=[dict(paneID="left", kind="left", visible=True, pendingMessages=0)],
            ),
            dict(id="dst", name="dst", presentation=dict(state="connected"),
                 surfaces=[dict(paneID="remote-left", originPaneID="srv-left", kind="left", visible=True)]),
        ]
        self.default_agent = dict(
            thread="11111111-1111-1111-1111-111111111111", pid=20, start="t1",
            pane="left", session="src", root="/my checkout", provider="codex",
            transcript="/tmp/codex.jsonl", watermark=[1, 2, 3, 4],
        )
        self.agent = self.enterContext(patch.object(move, "source_agent", return_value=self.default_agent))
        self.pair_ready = self.enterContext(patch.object(move, "firebat_pair_ready", return_value=(True, "")))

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
            if "has_accepted" in cmd and "pre_release" in cmd:
                self.event("release_status_check")
                if self.ssh_status_error:
                    raise RuntimeError("ssh: connection timed out")
                if self.accepted_on_remote:
                    return "has_accepted"
                return "released" if self.released_on_remote else "pre_release"
            if "occupied:" in cmd and "SHELLS" in cmd:
                self.event("pane_idle_check")
                if self.ssh_status_error:
                    raise RuntimeError("ssh: connection timed out")
                return "idle" if self.remote_pane_is_idle else "occupied:codex"
            if "binding.json" in cmd and "d.get('pane')" in cmd:
                return self.remote_bound_origin or ""
            if " accepted " in cmd and "AGENT_HANDOFF_ROLE" in cmd:
                self.verify_calls += 1
                self.writer_checks += 1
                if self.writer_fail_always or self.writer_checks <= self.writer_fail_until:
                    raise RuntimeError("Could not verify the launched writer process in its worktree.")
                if self.writer_fail_on_second and self.writer_checks >= 2:
                    raise RuntimeError("remote writer vanished")
                if self.verify_fail_after and self.verify_calls >= self.verify_fail_after:
                    raise RuntimeError("remote writer vanished")
                self.event("verify_live_agent")
                return "501:12345"
            if " accepted " in cmd:
                self.event("accepted_check")
                if not self.accepted_on_remote:
                    raise RuntimeError("not accepted")
                return ""
            if " verify " in cmd:
                self.verify_calls += 1
                self.gate_calls += 1
                if self.gate_fail_after and self.gate_calls >= self.gate_fail_after:
                    raise RuntimeError("Could not verify the launched handoff accept gate process in its worktree.")
                if self.verify_fail_after and self.verify_calls >= self.verify_fail_after:
                    raise RuntimeError("remote gate vanished")
                self.event("verify")
                return "401:12000"
            if "codex-hook" in cmd and "config.toml" in cmd:
                if not self.codex_hook_ready:
                    raise RuntimeError("codex-hook missing")
                return ""
            if "Uploaded Codex rollout modified before release" in cmd:
                self.event("verify_rollout")
                if not self.rollout_verify_ok:
                    raise RuntimeError("Uploaded Codex rollout modified before release")
                return ""
            if " pinned " in cmd:
                self.event("pinned_check")
                if not self.pinned_ok:
                    raise RuntimeError("Remote watcher receiver not pinned yet")
                return ""
            if "AGENT_HANDOFF_ROLE" in cmd and "Read-only paired peer" in cmd:
                self.event("verify_peer")
                if not self.peer_running_on_remote:
                    raise RuntimeError("peer not running")
                return ""
            self.event(next((k for k in ("takeover", "verify", "release") if " " + k + " " in cmd), "process"))
        return ""

    def test_single_session_replaces_row_with_checked_close_and_zero_pty_typing(self):
        action()
        self.assertFalse(any(c[1:3] == ("session", "type") for c in self.calls))
        launches = [c for c in self.calls if c[1:3] == ("session", "new")]
        self.assertEqual(len(launches), 1)
        self.assertIn("--no-select", launches[0])
        command = launches[0][launches[0].index("--command") + 1]
        self.assertTrue(command.startswith("cd /tmp/task/checkout && (codex login status && AGENT_HANDOFF_SHELL_BIND=1 AGENT_HANDOFF_PROVIDER=codex "), command)
        self.assertIn('; exec "${SHELL:-/bin/bash}" -l', command)
        self.assertIn(" bind ", command)
        self.assertIn(" accept ", command)
        self.assertNotIn("Before reading the task or acting", command)
        self.assertNotIn("--add-dir", command)
        self.assertIn("Read /tmp/task/HANDOFF.md and continue the task here.", command)
        self.assertLess(self.events.index("pretrust"), self.events.index("launch"))
        self.assertLess(self.events.index("verify"), self.events.index("release"))
        self.assertLess(self.events.index("release"), self.events.index("verify_live_agent"))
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
        # Writer boots (check #1 passes), then vanishes before checked close (check #2 fails).
        self.writer_fail_on_second = True
        with patch.object(action.__globals__["time"], "sleep"):
            action()
        self.assertIn("release", self.events)
        self.assertNotIn("close", self.events)
        renames = [c for c in self.calls if c[1:3] == ("session", "rename")]
        self.assertTrue(any("(local)" in " ".join(c) for c in renames))
        # Must remain recoverable (phase=accepted, NOT swapped/complete).
        with move.journal("src", "left", "/my checkout") as (st, _):
            self.assertEqual(st["phase"], "accepted")
            self.assertFalse(st.get("complete"))
            self.assertFalse(st.get("writer_ready"))

    def test_failed_writer_start_exit_127_blocks_peer_and_stays_recoverable_on_replace_and_keep_local(self):
        for reply_id in ("move_replace", "move_keep"):
            with self.subTest(mode=reply_id):
                self.setUp()
                self.reply = dict(result="answered", id=reply_id)
                self.writer_fail_always = True
                with patch.object(action.__globals__["time"], "sleep"):
                    with self.assertRaisesRegex(RuntimeError, "did not start"):
                        action()
                self.assertIn("release", self.events)
                self.assertNotIn("close", self.events)
                self.assertNotIn("split_remote", self.events)
                with move.journal("src", "left", "/my checkout") as (st, _):
                    self.assertEqual(st["phase"], "accepted")
                    self.assertFalse(st.get("complete"))
                # Resume after writer becomes alive: does not replay launch or release!
                self.writer_fail_always = False
                self.reply = dict(result="answered", id="resume")
                with patch.object(action.__globals__["time"], "sleep"):
                    action()
                self.assertEqual(self.events.count("launch"), 1)
                self.assertEqual(self.events.count("release"), 1)
                if reply_id == "move_replace":
                    self.assertIn("close", self.events)
                else:
                    self.assertNotIn("close", self.events)

    def test_delayed_writer_startup_succeeds_before_peer_and_swap(self):
        self.writer_fail_until = 2
        with patch.object(action.__globals__["time"], "sleep"):
            action()
        self.assertEqual(self.writer_checks, 4)  # 2 fails + 1 boot verify + 1 pre-close verify
        self.assertIn("close", self.events)

    def test_expired_gate_after_watcher_retire_with_duplicate_runs_withholds_abort(self):
        # Local jobs [B, A, A] -> deduplicated runs [A, B]; retiring B leaves 2 jobs so len(runs)-len(jobs)==0,
        # yet abort MUST still be withheld!
        job_b = dict(kind="github", pid=120, repo="team/project", run="124")
        job_a1 = dict(kind="github", pid=121, repo="team/project", run="123")
        job_a2 = dict(kind="github", pid=122, repo="team/project", run="123")
        self.jobs.return_value = [job_b, job_a1, job_a2]
        self.reply = dict(result="answered", id="move_keep")
        # 1st verify passes (retires B), 2nd verify fails (accept gate expired).
        self.gate_fail_after = 2
        restarts = []

        orig_run = self.run_command
        def gate_run(*args):
            if args[1] == "ask" and args[3] == "Firebat handoff gate exited":
                self.calls.append(args)
                joined = " ".join(args)
                self.assertIn("restart=Restart Firebat gate", joined)
                self.assertNotIn("abort=", joined)
                return json.dumps(dict(result="answered", id="restart"))
            if args[1:3] == ("session", "restart"):
                self.calls.append(args)
                restarts.append(args)
                self.gate_fail_after = None
                self.event("restart_gate")
                return ""
            return orig_run(*args)

        with patch.dict(action.__globals__, run=gate_run), \
                patch.object(action.__globals__["time"], "sleep"):
            action()
        self.assertEqual(len(restarts), 1)
        self.assertIn("--pane-id", restarts[0])
        self.assertEqual(restarts[0][restarts[0].index("--pane-id") + 1], "remote-left")
        self.assertLess(self.events.index("retire"), self.events.index("restart_gate"))
        self.assertLess(self.events.index("restart_gate"), self.events.index("release"))

    def test_ssh_error_during_missing_gate_recovery_returns_unknown_and_keeps_journal_intact(self):
        self.reply = dict(result="answered", id="move_keep")
        self.gate_fail_after = 1
        self.ssh_status_error = True
        with patch.object(action.__globals__["time"], "sleep"):
            with self.assertRaisesRegex(RuntimeError, "Cannot verify Firebat release state"):
                action()
        self.assertFalse(any(c[1:3] == ("session", "restart") for c in self.calls))
        # Journal MUST still exist intact!
        with move.journal("src", "left", "/my checkout") as (st, _):
            self.assertIsNotNone(st)
            self.assertEqual(st["session"], "dst")

    def test_pane_occupied_while_gate_dialog_open_refuses_restart(self):
        self.reply = dict(result="answered", id="move_keep")
        self.gate_fail_after = 1
        orig_run = self.run_command
        def occupy_during_dialog(*args):
            if args[1] == "ask" and args[3] == "Firebat handoff gate exited":
                self.calls.append(args)
                # Pane becomes occupied while operator clicks Restart!
                self.remote_pane_is_idle = False
                return json.dumps(dict(result="answered", id="restart"))
            return orig_run(*args)
        with patch.dict(action.__globals__, run=occupy_during_dialog), \
                patch.object(action.__globals__["time"], "sleep"):
            with self.assertRaisesRegex(RuntimeError, "became occupied"):
                action()
        self.assertFalse(any(c[1:3] == ("session", "restart") for c in self.calls))
        with move.journal("src", "left", "/my checkout") as (st, _):
            self.assertIsNotNone(st)

    def test_watched_agy_rejected_before_retirement(self):
        self.agent.return_value = dict(self.default_agent, provider="agy")
        self.jobs.return_value = [self.job]
        with self.assertRaisesRegex(RuntimeError, "agy does not auto-register its idle doorbell endpoint"):
            action()
        self.assertFalse(self.events)

    def test_paired_delayed_surfaces_and_preexisting_split_never_restart_writer(self):
        # Case A: Delayed surfaces (empty at attach, populated before split) -> maps primary cleanly and restarts peer only.
        self.tree_sessions[0]["split"] = True
        self.tree_sessions[0]["splitCwd"] = "/my checkout"
        self.tree_sessions[0]["surfaces"].append(dict(paneID="right", kind="right", visible=True, pendingMessages=0))
        self.tree_sessions[1]["surfaces"] = []  # empty at attach!
        left_agent = dict(self.default_agent, provider="agy", pane="left", pid=20)
        right_agent = dict(self.default_agent, provider="codex", pane="right", pid=21)
        self.agent.side_effect = lambda s, p, path: left_agent if p == "left" else right_agent

        orig_run = self.run_command
        restarted_panes = []
        def delayed_run(*args):
            if args[1] == "ask" and args[3] == "Paired session detected":
                return json.dumps(dict(result="answered", id="left_writer"))
            if args[0] == "ssh" and " release " in args[-1]:
                # Surface arrives after attach, before split!
                self.tree_sessions[1]["surfaces"] = [
                    dict(paneID="remote-writer", originPaneID="srv-left", kind="left", visible=True)
                ]
            if args[1:3] == ("session", "split"):
                self.tree_sessions[1]["surfaces"].append(
                    dict(paneID="remote-peer", originPaneID="srv-right", kind="right", visible=True)
                )
                self.event("split_remote")
                return ""
            if args[1:3] == ("session", "restart"):
                restarted_panes.append(args[args.index("--pane-id") + 1])
                self.event("restart_peer")
                return ""
            return orig_run(*args)

        with patch.dict(action.__globals__, run=delayed_run):
            action()
        self.assertEqual(restarted_panes, ["remote-peer"])
        self.assertIn("close", self.events)

        # Case B: Pre-existing split on remote before launch_peer -> refuses to overwrite, preserves Mac row, zero restarts!
        self.setUp()
        self.tree_sessions[0]["split"] = True
        self.tree_sessions[0]["splitCwd"] = "/my checkout"
        self.tree_sessions[0]["surfaces"].append(dict(paneID="right", kind="right", visible=True, pendingMessages=0))
        self.tree_sessions[1]["surfaces"] = [
            dict(paneID="remote-writer", originPaneID="srv-left", kind="left", visible=True),
            dict(paneID="preexisting-other", originPaneID="srv-other", kind="right", visible=True),
        ]
        self.agent.side_effect = lambda s, p, path: left_agent if p == "left" else right_agent
        restarted_panes.clear()
        orig_run2 = self.run_command
        def preexisting_run(*args):
            if args[1] == "ask" and args[3] == "Paired session detected":
                return json.dumps(dict(result="answered", id="left_writer"))
            if args[1:3] == ("session", "restart"):
                restarted_panes.append(args[args.index("--pane-id") + 1])
            return orig_run2(*args)

        with patch.dict(action.__globals__, run=preexisting_run):
            action()
        self.assertEqual(restarted_panes, [])
        self.assertNotIn("close", self.events)

    def test_single_watched_codex_forces_no_daemon_and_checks_receiver_preflight(self):
        self.jobs.return_value = [self.job]
        self.pair_ready.return_value = (False, "agterm-mailbox-bridge inactive")
        with self.assertRaisesRegex(RuntimeError, "mailbox receiver setup incomplete"):
            action()
        self.assertFalse(self.events)  # failed before preview/upload/retire!

        self.pair_ready.return_value = (True, "")
        self.reply = dict(result="answered", id="move_keep")
        action()
        launch = next(c for c in self.calls if c[1:3] == ("session", "new"))
        command = launch[launch.index("--command") + 1]
        self.assertIn("codex --no-daemon ", command)
        self.assertIn("AGENT_HANDOFF_ROLE=writer", command)

    def test_preflight_covers_all_supported_providers(self):
        for prov, expected in (
            ("cursor-agent", "command -v cursor-agent >/dev/null && "),
            ("grok", "command -v grok >/dev/null && "),
            ("qwen", "command -v qwen >/dev/null && "),
        ):
            with self.subTest(provider=prov):
                self.setUp()
                self.agent.return_value = dict(self.default_agent, provider=prov)
                self.reply = dict(result="answered", id="move_keep")
                action()
                launch = next(c for c in self.calls if c[1:3] == ("session", "new"))
                command = launch[launch.index("--command") + 1]
                self.assertIn(expected, command)

    def test_same_provider_split_rejects_surviving_reviewer_when_writer_dies(self):
        # Execute the REAL REMOTE_PROCESS_PROBE against a fake /proc containing only a same-provider reviewer!
        probe_src = action.__globals__["REMOTE_PROCESS_PROBE"]
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        handoff_dir = tmp / "handoff"
        (handoff_dir / "registration").mkdir(parents=True)
        root = tmp / "checkout"
        root.mkdir()
        doc = handoff_dir / "HANDOFF.md"
        doc.write_text("handoff")
        token = "a" * 32
        (handoff_dir / "registration/binding.json").write_text(json.dumps(dict(
            token=token, provider="codex", session="S-REM", pane="P-WRITER", shell_bind=True,
        )))

        proc_dir = tmp / "proc"
        # Fake reviewer PID 9001: SAME provider (codex), SAME cwd, doc in cmdline, but peer role + peer pane!
        rev = proc_dir / "9001"
        rev.mkdir(parents=True)
        (rev / "cwd").symlink_to(root)
        (rev / "exe").symlink_to("/usr/local/bin/codex")
        (rev / "comm").write_text("codex\n")
        (rev / "cmdline").write_bytes(
            f"codex\0--no-daemon\0--sandbox\0read-only\0Read-only paired peer in {root}. {doc}\0".encode()
        )
        (rev / "environ").write_bytes(
            f"AGTERM_SESSION_ID=S-REM\0AGTERM_PANE_ID=P-PEER\0AGENT_HANDOFF_ROLE=peer\0AGENT_HANDOFF_TOKEN={token}\0".encode()
        )
        (rev / "stat").write_text("9001 (codex) S " + "0 " * 18 + "55555 0\n")

        # Fake bind PID 9002: python3 -I follow.py bind <token> must NOT pass mode="gate"!
        bindp = proc_dir / "9002"
        bindp.mkdir(parents=True)
        (bindp / "cwd").symlink_to(root)
        (bindp / "exe").symlink_to("/usr/bin/python3")
        (bindp / "comm").write_text("python3\n")
        (bindp / "cmdline").write_bytes(
            f"python3\0-I\0{handoff_dir / 'follow.py'}\0bind\0{token}\0".encode()
        )
        (bindp / "environ").write_bytes(
            f"AGTERM_SESSION_ID=S-REM\0AGTERM_PANE_ID=P-WRITER\0AGENT_HANDOFF_SHELL_BIND=1\0".encode()
        )
        (bindp / "stat").write_text("9002 (python3) S " + "0 " * 18 + "55556 0\n")

        patched_probe = probe_src.replace('pathlib.Path("/proc")', f'pathlib.Path({str(proc_dir)!r})')
        # 1. Only reviewer alive -> writer mode MUST fail!
        import subprocess, sys
        res_writer = subprocess.run(
            [sys.executable, "-I", "-c", patched_probe, str(root), str(doc), token, "codex", "writer", "P-WRITER", "", ""],
            capture_output=True, text=True,
        )
        self.assertNotEqual(res_writer.returncode, 0, res_writer.stdout)
        # 2. Only bind alive -> gate mode MUST fail!
        res_gate = subprocess.run(
            [sys.executable, "-I", "-c", patched_probe, str(root), str(doc), token, "codex", "gate", "P-WRITER", "", ""],
            capture_output=True, text=True,
        )
        self.assertNotEqual(res_gate.returncode, 0, res_gate.stdout)
        # 3. Real writer alive -> writer mode MUST succeed and return generation 9003:77777!
        wr = proc_dir / "9003"
        wr.mkdir(parents=True)
        (wr / "cwd").symlink_to(root)
        (wr / "exe").symlink_to("/usr/local/bin/codex")
        (wr / "comm").write_text("codex\n")
        (wr / "cmdline").write_bytes(f"codex\0--no-daemon\0Read {doc} and continue.\0".encode())
        (wr / "environ").write_bytes(
            f"AGTERM_SESSION_ID=S-REM\0AGTERM_PANE_ID=P-WRITER\0AGENT_HANDOFF_ROLE=writer\0AGENT_HANDOFF_TOKEN={token}\0".encode()
        )
        (wr / "stat").write_text("9003 (codex) S " + "0 " * 18 + "77777 0\n")
        res_ok = subprocess.run(
            [sys.executable, "-I", "-c", patched_probe, str(root), str(doc), token, "codex", "writer", "P-WRITER", "", ""],
            capture_output=True, text=True,
        )
        self.assertEqual(res_ok.returncode, 0, res_ok.stderr)
        self.assertEqual(res_ok.stdout.strip(), "9003:77777")
        # 4. Wrong expected_gen -> MUST fail!
        res_bad_gen = subprocess.run(
            [sys.executable, "-I", "-c", patched_probe, str(root), str(doc), token, "codex", "writer", "P-WRITER", "9003:99999", ""],
            capture_output=True, text=True,
        )
        self.assertNotEqual(res_bad_gen.returncode, 0)
        # 5. Native resume expected_thread checks: unready (no registration), wrong thread T2, and exact T1!
        t1 = "01a2b293-2b26-756d-98e7-3308e84e08a1"
        t2 = "01a2b293-2b26-756d-98e7-3308e84e08a2"
        mailbox_dir = tmp / "mailbox"
        mailbox_dir.mkdir()
        (wr / "cmdline").write_bytes(f"codex\0resume\0--no-daemon\0-C\0{root}\0{t1}\0Moved {doc}\0".encode())
        probe_env = dict(os.environ, MAILBOX_STATE_DIR=str(mailbox_dir))
        # Unready (no SessionStart registration yet) -> MUST fail even without watchers!
        res_unready = subprocess.run(
            [sys.executable, "-I", "-c", patched_probe, str(root), str(doc), token, "codex", "writer", "P-WRITER", "", t1],
            capture_output=True, text=True, env=probe_env,
        )
        self.assertNotEqual(res_unready.returncode, 0)
        # Wrong thread T2 registered -> MUST fail!
        (mailbox_dir / "codex-P-WRITER.json").write_text(json.dumps(dict(session="S-REM", thread=t2, pid=9003)))
        res_wrong_tid = subprocess.run(
            [sys.executable, "-I", "-c", patched_probe, str(root), str(doc), token, "codex", "writer", "P-WRITER", "", t1],
            capture_output=True, text=True, env=probe_env,
        )
        self.assertNotEqual(res_wrong_tid.returncode, 0)
        # Exact T1 registered on matching writer PID -> PASSES!
        (mailbox_dir / "codex-P-WRITER.json").write_text(json.dumps(dict(session="S-REM", thread=t1, pid=9003)))
        res_tid_ok = subprocess.run(
            [sys.executable, "-I", "-c", patched_probe, str(root), str(doc), token, "codex", "writer", "P-WRITER", "", t1],
            capture_output=True, text=True, env=probe_env,
        )
        self.assertEqual(res_tid_ok.returncode, 0, res_tid_ok.stderr)
        self.assertEqual(res_tid_ok.stdout.strip(), "9003:77777")

    def test_watched_move_requires_receiver_pin_and_rechecks_before_close(self):
        # 1. Unpinned at wait_for_writer -> fails and keeps phase=accepted.
        self.jobs.return_value = [self.job]
        self.reply = dict(result="answered", id="move_keep")
        self.pinned_ok = False
        with patch.object(action.__globals__["time"], "sleep"):
            with self.assertRaisesRegex(RuntimeError, "did not start.*not pinned"):
                action()
        self.assertIn("pinned_check", self.events)
        with move.journal("src", "left", "/my checkout") as (st, _):
            self.assertEqual(st["phase"], "accepted")
            self.assertFalse(st.get("complete"))

        # 2. Pinned at wait_for_writer, then /clear invalidates pin before checked close -> preserves Mac row!
        self.setUp()
        self.jobs.return_value = [self.job]
        self.reply = dict(result="answered", id="move_replace")
        pinned_calls = [0]
        orig_run = self.run_command
        def stale_pin_on_second(*args):
            if args[0] == "ssh" and " pinned " in args[-1]:
                pinned_calls[0] += 1
                self.event("pinned_check")
                if pinned_calls[0] >= 2:
                    raise RuntimeError("Remote watcher receiver no longer matches pinned conversation")
                return ""
            return orig_run(*args)
        with patch.dict(action.__globals__, run=stale_pin_on_second):
            action()
        self.assertEqual(pinned_calls[0], 2)
        self.assertNotIn("close", self.events)
        with move.journal("src", "left", "/my checkout") as (st, _):
            self.assertEqual(st["phase"], "accepted")
            self.assertFalse(st.get("complete"))

    def test_resume_after_peer_restart_adopts_live_peer_with_zero_extra_restarts_and_refuses_occupied(self):
        left_agent = dict(self.default_agent, provider="agy", pane="left", pid=20)
        right_agent = dict(self.default_agent, provider="codex", pane="right", pid=21)
        self.tree_sessions[0]["split"] = True
        self.tree_sessions[0]["splitCwd"] = "/my checkout"
        self.tree_sessions[0]["surfaces"].append(dict(paneID="right", kind="right", visible=True, pendingMessages=0))
        self.tree_sessions[1]["surfaces"] = [
            dict(paneID="remote-left", originPaneID="srv-left", kind="left", visible=True),
            dict(paneID="remote-right", originPaneID="srv-right", kind="right", visible=True),
        ]
        self.agent.side_effect = lambda s, p, path: left_agent if p == "left" else right_agent

        # Case A: Crashed after session restart succeeded (peer_state="restarting"), peer IS live -> adopt with 0 restarts!
        with move.journal("src", "left", "/my checkout") as (_, save):
            save(dict(
                path="/my checkout", jobs=[], agent=left_agent, peer_agent=right_agent, paired=True,
                writer_pane="left", peer_pane="right", target_panes=["left", "right"], split_axis="vertical",
                pinned_agents={"left": left_agent, "right": right_agent}, allow_unverified_idle=False,
                gated=True, shell_bind=True, id="peer-resume-1", token="f" * 32, benchmark=None, runs=[],
                templates=False, source_name="Demo Task", want_replace=True, phase="accepted",
                peer_state="restarting", session="dst", result=self.result,
                remote_primary_pane="remote-left", remote_origin_pane="srv-left",
                remote_peer_pane="remote-right", remote_peer_origin_pane="srv-right",
            ))
        self.reply = dict(result="answered", id="resume")
        self.peer_running_on_remote = True
        action()
        self.assertFalse(any(c[1:3] == ("session", "restart") for c in self.calls))
        self.assertIn("verify_peer", self.events)
        self.assertIn("close", self.events)

        # Cases B/C/D: Saved peer pane in splitting, restarting, failed (occupied), OR ready (vanished)
        # MUST all preserve Mac row with ZERO destructive restarts!
        for saved_peer_state in ("splitting", "restarting", "failed", "ready"):
            with self.subTest(saved_peer_state=saved_peer_state):
                self.setUp()
                self.tree_sessions[0]["split"] = True
                self.tree_sessions[0]["splitCwd"] = "/my checkout"
                self.tree_sessions[0]["surfaces"].append(dict(paneID="right", kind="right", visible=True, pendingMessages=0))
                self.tree_sessions[1]["surfaces"] = [
                    dict(paneID="remote-left", originPaneID="srv-left", kind="left", visible=True),
                    dict(paneID="remote-right", originPaneID="srv-right", kind="right", visible=True),
                ]
                self.agent.side_effect = lambda s, p, path: left_agent if p == "left" else right_agent
                with move.journal("src", "left", "/my checkout") as (_, save):
                    save(dict(
                        path="/my checkout", jobs=[], agent=left_agent, peer_agent=right_agent, paired=True,
                        writer_pane="left", peer_pane="right", target_panes=["left", "right"], split_axis="vertical",
                        pinned_agents={"left": left_agent, "right": right_agent}, allow_unverified_idle=False,
                        gated=True, shell_bind=True, id=f"peer-resume-{saved_peer_state}", token="e" * 32,
                        benchmark=None, runs=[], templates=False, source_name="Demo Task", want_replace=True,
                        phase="accepted", peer_state=saved_peer_state, session="dst", result=self.result,
                        remote_primary_pane="remote-left", remote_origin_pane="srv-left",
                        remote_peer_pane="remote-right", remote_peer_origin_pane="srv-right",
                    ))
                self.reply = dict(result="answered", id="resume")
                self.peer_running_on_remote = False
                self.remote_pane_is_idle = False
                action()
                self.assertFalse(any(c[1:3] == ("session", "restart") for c in self.calls))
                self.assertNotIn("close", self.events)

    def test_remote_pane_idle_probe_requires_positive_fallback_shell_and_rejects_scripts_and_empty(self):
        import subprocess, sys
        probe_src = action.__globals__["REMOTE_PANE_IDLE_PROBE"]
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        binding_file = tmp / "binding.json"
        binding_file.write_text(json.dumps(dict(session="S-REM", pane="P-WRITER")))
        proc_dir = tmp / "proc"
        proc_dir.mkdir()
        patched = probe_src.replace('pathlib.Path("/proc")', f'pathlib.Path({str(proc_dir)!r})')

        def run_probe():
            res = subprocess.run([sys.executable, "-I", "-c", patched, str(binding_file), ""],
                                 capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            return res.stdout.strip()

        # 1. Zero matching processes -> no_shell (NOT idle).
        self.assertEqual(run_probe(), "no_shell")

        # 2. Running bash script (bash run.sh) -> occupied:bash (NOT idle).
        p1 = proc_dir / "8001"
        p1.mkdir()
        (p1 / "comm").write_text("bash\n")
        (p1 / "cmdline").write_bytes(b"bash\0run.sh\0")
        (p1 / "environ").write_bytes(b"AGTERM_SESSION_ID=S-REM\0AGTERM_PANE_ID=P-WRITER\0")
        (p1 / "stat").write_text("8001 (bash) S 1 8001 8001 0 8001 0\n")
        self.assertTrue(run_probe().startswith("occupied:"))

        # 3. Login shell with a foreground job (tpgid != pgrp) -> occupied (NOT idle).
        (p1 / "cmdline").write_bytes(b"-bash\0")
        (p1 / "stat").write_text("8001 (bash) S 1 8001 8001 0 9999 0\n")
        self.assertTrue(run_probe().startswith("occupied:"))

        # 4. Clean idle fallback login shell owning foreground pgrp (tpgid == pgrp) -> idle!
        (p1 / "stat").write_text("8001 (bash) S 1 8001 8001 0 8001 0\n")
        self.assertEqual(run_probe(), "idle")

    def test_interruption_after_cancel_github_before_save_reconciles_and_guards_clear(self):
        # Simulate crash right after cancel_github succeeded (local watcher gone), BEFORE jobs.pop/save!
        job_with_pane = dict(self.job, _pane="left", child=121, lstart="Mon")
        with move.journal("src", "left", "/my checkout") as (_, save):
            save(dict(
                path="/my checkout", jobs=[job_with_pane], agent=self.default_agent, paired=False,
                writer_pane="left", peer_pane=None, target_panes=["left"],
                pinned_agents={"left": self.default_agent}, allow_unverified_idle=False,
                gated=True, shell_bind=True, id="retire-crash-1", token="c" * 32,
                benchmark=None, runs=["team/project/123"], templates=False,
                source_name="Demo Task", want_replace=False, phase="staging",
                peer_state="skipped", session="dst", result=self.result,
                retiring_watchers=True, retiring_job=job_with_pane,
            ))
        self.jobs.return_value = []  # local watcher already exited!
        self.github_retired.return_value = True

        seen_dialog = []
        orig_run = self.run_command
        def resume_dialog(*args):
            if args[1] == "ask" and args[3] == "Existing Firebat handoff":
                seen_dialog.append(" ".join(args))
                return json.dumps(dict(result="answered", id="resume"))
            return orig_run(*args)

        with patch.dict(action.__globals__, run=resume_dialog):
            action()
        # Dialog MUST withhold Clear & start new when retiring_watchers is unresolved!
        self.assertEqual(len(seen_dialog), 1)
        self.assertNotIn("new=Clear & start new", seen_dialog[0])
        self.assertIn("Local GitHub watcher retirement is in flight", seen_dialog[0])
        # Reconciliation proved watcher retired, verified remote monitor, and completed release + pinned check!
        self.github_retired.assert_called_once()
        self.assertIn("release", self.events)
        self.assertIn("pinned_check", self.events)

    def test_delayed_worker_exit_keeps_retiring_job_marker_and_failed_release_still_guards_clear(self):
        # 1. Delayed worker exit: worker is still in inventory on first check_local (before launch/verify),
        # then exits right before the second check_local -> retiring_job MUST still be kept and reconcile!
        clean_job = dict(self.job, child=121, lstart="Mon")
        job_with_pane = dict(clean_job, _pane="left")
        with move.journal("src", "left", "/my checkout") as (_, save):
            save(dict(
                path="/my checkout", jobs=[job_with_pane], agent=self.default_agent, paired=False,
                writer_pane="left", peer_pane=None, target_panes=["left"],
                pinned_agents={"left": self.default_agent}, allow_unverified_idle=False,
                gated=True, shell_bind=True, id="retire-delay-1", token="c" * 32,
                benchmark=None, runs=["team/project/123"], templates=False,
                source_name="Demo Task", want_replace=False, phase="staging",
                peer_state="skipped", session="dst", result=self.result,
                retiring_watchers=True, retiring_job=job_with_pane,
            ))
        inv_calls = [0]
        def delayed_inventory(s, p):
            inv_calls[0] += 1
            # Still alive on first check_local (reconcile + unchanged + idle_gate), then exited on next check!
            return [clean_job] if inv_calls[0] <= 3 else []
        self.jobs.side_effect = delayed_inventory
        self.github_retired.return_value = True
        self.reply = dict(result="answered", id="resume")
        action()
        self.github_retired.assert_called_once()
        self.assertIn("release", self.events)

        # 2. Failed release before SSH dispatch (releasing=True, phase="staging", retiring_watchers=True):
        # main dialog MUST STILL withhold Clear & start new and warn about unresolved watchers!
        self.setUp()
        with move.journal("src", "left", "/my checkout") as (_, save):
            save(dict(
                path="/my checkout", jobs=[], agent=self.default_agent, paired=False,
                writer_pane="left", peer_pane=None, target_panes=["left"],
                pinned_agents={"left": self.default_agent}, allow_unverified_idle=False,
                gated=True, shell_bind=True, id="retire-rel-fail", token="c" * 32,
                benchmark=None, runs=["team/project/123"], templates=False,
                source_name="Demo Task", want_replace=False, phase="staging",
                releasing=True, peer_state="skipped", session="dst", result=self.result,
                retiring_watchers=True,
            ))
        seen = []
        orig_run = self.run_command
        def cancel_dialog(*args):
            if args[1] == "ask" and args[3] == "Existing Firebat handoff":
                seen.append(" ".join(args))
                return json.dumps(dict(result="answered", id="cancel"))
            return orig_run(*args)
        with patch.dict(action.__globals__, run=cancel_dialog):
            action()
        self.assertEqual(len(seen), 1)
        self.assertNotIn("new=Clear & start new", seen[0])
        self.assertIn("Local GitHub watcher retirement is in flight", seen[0])

    def test_codex_native_resume_uploads_rewritten_rollout_and_launches_codex_resume(self):
        import hashlib, shlex, subprocess, sys
        codex_home = self.tmp / ".codex"
        day_dir = codex_home / "sessions/2026/12/26"
        day_dir.mkdir(parents=True)
        src_tid = "01a2b28b-ac7a-73d1-99c9-2fed2ff0031a"
        rollout = day_dir / f"rollout-2026-12-26T16-30-27-{src_tid}.jsonl"
        rollout.write_text("\n".join([
            json.dumps({"type": "session_meta", "payload": {
                "id": src_tid, "session_id": src_tid, "cwd": "/my checkout",
                "runtime_workspace_roots": ["/my checkout"],
            }}),
            json.dumps({"type": "turn_context", "payload": {"cwd": "/my checkout"}}),
            json.dumps({"type": "event_msg", "payload": {"type": "task_complete"}}),
        ]) + "\n")
        mark = session_context.watermark(rollout)
        self.default_agent = dict(self.default_agent, thread=src_tid, transcript=str(rollout), watermark=mark)
        self.agent.return_value = self.default_agent
        self.jobs.return_value = [self.job]
        self.reply = dict(result="answered", id="move_keep")
        uploads = []

        def fake_upload(cmd, data):
            self.event("upload_rollout")
            uploads.append((cmd, data))
            return ""

        with patch.dict(os.environ, {"CODEX_HOME": str(codex_home)}), \
                patch("project_manager.session_context.turn_idle", return_value=("idle", mark)), \
                patch.dict(action.__globals__, ssh_upload=fake_upload):
            action()

        ask_call = next(c for c in self.calls if c[1] == "ask")
        self.assertIn("codex · native resume", " ".join(ask_call))
        self.assertIn("retained on cancel", " ".join(ask_call))
        self.assertIn("move_summary=", " ".join(ask_call))
        self.assertEqual(len(uploads), 1)
        self.assertLess(self.events.index("pretrust"), self.events.index("upload_rollout"))
        self.assertLess(self.events.index("upload_rollout"), self.events.index("launch"))
        self.assertLess(self.events.index("verify_rollout"), self.events.index("retire"))
        self.assertLess(self.events.index("verify_rollout"), self.events.index("release"))

        # Assert exact UUID equality across uploaded relpath, rewritten session_meta, launch argv, bind env, and verify!
        upload_argv = shlex.split(uploads[0][0])
        actual_relpath = upload_argv[-2]
        actual_sha = upload_argv[-1]
        uploaded_meta = json.loads(uploads[0][1].decode("utf-8").split("\n")[0])
        reminted_id = uploaded_meta["payload"]["id"]
        self.assertNotEqual(reminted_id, src_tid)
        self.assertIn(reminted_id, actual_relpath)
        self.assertEqual(hashlib.sha256(uploads[0][1]).hexdigest(), actual_sha)
        launch = next(c for c in self.calls if c[1:3] == ("session", "new"))
        command = launch[launch.index("--command") + 1]
        self.assertIn(f"AGENT_HANDOFF_EXPECTED_THREAD={reminted_id}", command)
        self.assertIn(f"codex resume --no-daemon -C /tmp/task/checkout {reminted_id} ", command)
        self.assertIn("/tmp/task/HANDOFF.md", command)
        verify_writer_cmd = next(c[-1] for c in self.calls if c[0] == "ssh" and " accepted " in c[-1] and "AGENT_HANDOFF_ROLE" in c[-1])
        self.assertIn(reminted_id, verify_writer_cmd)

        # Verify CODEX_ROLLOUT_UPLOAD & CODEX_ROLLOUT_VERIFY directly against the ACTUAL relpath/UUID:
        upload_src = action.__globals__["CODEX_ROLLOUT_UPLOAD"]
        verify_src = action.__globals__["CODEX_ROLLOUT_VERIFY"]
        fake_home = self.tmp / "remote-home"
        fake_home.mkdir()
        payload = uploads[0][1]
        env = dict(os.environ, CODEX_UPLOAD_HOME=str(fake_home))
        r1 = subprocess.run([sys.executable, "-I", "-c", upload_src, actual_relpath, actual_sha],
                            input=payload, capture_output=True, env=env)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        dest = fake_home / ".codex/sessions" / actual_relpath
        self.assertTrue(dest.is_file())
        self.assertEqual(dest.stat().st_mode & 0o777, 0o600)
        # Pre-release verify passes on intact 0600 file.
        rv1 = subprocess.run([sys.executable, "-I", "-c", verify_src, actual_relpath, actual_sha, reminted_id],
                             capture_output=True, env=env)
        self.assertEqual(rv1.returncode, 0, rv1.stderr)
        # Idempotent retry on 0600 identical bytes passes.
        r2 = subprocess.run([sys.executable, "-I", "-c", upload_src, actual_relpath, actual_sha],
                            input=payload, capture_output=True, env=env)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        # Non-private existing 0644 target MUST fail!
        dest.chmod(0o644)
        r_mode = subprocess.run([sys.executable, "-I", "-c", upload_src, actual_relpath, actual_sha],
                                input=payload, capture_output=True, env=env)
        self.assertNotEqual(r_mode.returncode, 0)
        rv_mode = subprocess.run([sys.executable, "-I", "-c", verify_src, actual_relpath, actual_sha, reminted_id],
                                 capture_output=True, env=env)
        self.assertNotEqual(rv_mode.returncode, 0)
        dest.chmod(0o600)
        # Concurrent different winner MUST NOT be overwritten!
        other = b'{"different":true}\n'
        r3 = subprocess.run([sys.executable, "-I", "-c", upload_src, actual_relpath, hashlib.sha256(other).hexdigest()],
                            input=other, capture_output=True, env=env)
        self.assertNotEqual(r3.returncode, 0)
        self.assertEqual(dest.read_bytes(), payload)  # untouched!
        # Tampered rollout pre-release MUST fail verify!
        dest.write_bytes(payload + b'{"tampered":true}\n')
        rv_tamper = subprocess.run([sys.executable, "-I", "-c", verify_src, actual_relpath, actual_sha, reminted_id],
                                   capture_output=True, env=env)
        self.assertNotEqual(rv_tamper.returncode, 0)
        # Redirected symlink at .codex/sessions MUST fail!
        sym_home = self.tmp / "sym-home"
        outside_dir = self.tmp / "outside-sessions"
        outside_dir.mkdir()
        (sym_home / ".codex").mkdir(parents=True)
        (sym_home / ".codex/sessions").symlink_to(outside_dir)
        r_sym = subprocess.run([sys.executable, "-I", "-c", upload_src, actual_relpath, actual_sha],
                               input=payload, capture_output=True, env=dict(os.environ, CODEX_UPLOAD_HOME=str(sym_home)))
        self.assertNotEqual(r_sym.returncode, 0)

    def test_codex_summary_only_skips_rollout_upload_and_tampered_rollout_blocks_watcher_retire(self):
        codex_home = self.tmp / ".codex"
        day_dir = codex_home / "sessions/2026/12/26"
        day_dir.mkdir(parents=True)
        src_tid = "01a2b28b-ac7a-73d1-99c9-2fed2ff0031a"
        rollout = day_dir / f"rollout-2026-12-26T16-30-27-{src_tid}.jsonl"
        rollout.write_text("\n".join([
            json.dumps({"type": "session_meta", "payload": {"id": src_tid, "cwd": "/my checkout"}}),
            json.dumps({"type": "event_msg", "payload": {"type": "task_complete"}}),
        ]) + "\n")
        mark = session_context.watermark(rollout)
        self.default_agent = dict(self.default_agent, thread=src_tid, transcript=str(rollout), watermark=mark)
        self.agent.return_value = self.default_agent
        # 1. Choosing Summary only skips upload and launches fresh codex without codex resume!
        self.reply = dict(result="answered", id="move_summary")
        uploads = []
        with patch.dict(os.environ, {"CODEX_HOME": str(codex_home)}), \
                patch("project_manager.session_context.turn_idle", return_value=("idle", mark)), \
                patch.dict(action.__globals__, ssh_upload=lambda c, d: uploads.append((c, d)) or ""):
            action()
        self.assertEqual(uploads, [])
        launch = next(c for c in self.calls if c[1:3] == ("session", "new"))
        command = launch[launch.index("--command") + 1]
        self.assertNotIn("codex resume", command)
        self.assertNotIn("close", self.events)

        # 2. Tampered rollout on Firebat before release blocks watcher retirement and release!
        self.setUp()
        self.default_agent = dict(self.default_agent, thread=src_tid, transcript=str(rollout), watermark=mark)
        self.agent.return_value = self.default_agent
        self.jobs.return_value = [self.job]
        self.reply = dict(result="answered", id="move_keep")
        self.rollout_verify_ok = False
        with patch.dict(os.environ, {"CODEX_HOME": str(codex_home)}), \
                patch("project_manager.session_context.turn_idle", return_value=("idle", mark)), \
                patch.dict(action.__globals__, ssh_upload=lambda c, d: ""):
            with self.assertRaisesRegex(RuntimeError, "modified before release"):
                action()
        self.assertNotIn("retire", self.events)
        self.assertNotIn("release", self.events)

    def test_legacy_journal_uses_legacy_verification_and_refuses_unlaunched_legacy(self):
        # 1. In-flight legacy journal (no shell_bind, session set) uses legacy_gate mode, not shell gate.
        with move.journal("src", "left", "/my checkout") as (_, save):
            save(dict(
                path="/my checkout", jobs=[], agent=self.default_agent, paired=False,
                writer_pane="left", peer_pane=None, target_panes=["left"],
                pinned_agents={"left": self.default_agent}, allow_unverified_idle=False,
                gated=True, id="legacy-1", token="b" * 32, benchmark=None, runs=[],
                templates=False, source_name="Demo Task", want_replace=False,
                phase="staging", peer_state="skipped", session="dst",
                result=self.result,
            ))
        self.reply = dict(result="answered", id="resume")
        action()
        verify_cmds = [c[-1] for c in self.calls if c[0] == "ssh" and " verify " in c[-1]]
        self.assertTrue(any("legacy_gate" in cmd for cmd in verify_cmds))

        # 2. Unlaunched legacy journal (no shell_bind, no session) is refused before any upload or launch side effects!
        self.setUp()
        with move.journal("src", "left", "/my checkout") as (_, save):
            save(dict(
                path="/my checkout", jobs=[], summary="Project: demo", agent=self.default_agent, paired=False,
                writer_pane="left", peer_pane=None, target_panes=["left"],
                pinned_agents={"left": self.default_agent}, allow_unverified_idle=False,
                gated=True, id="legacy-2", token="d" * 32, benchmark=None, runs=[],
                templates=False, source_name="Demo Task", want_replace=False,
                phase="staging", peer_state="skipped",
            ))
        self.reply = dict(result="answered", id="resume")
        with self.assertRaisesRegex(RuntimeError, "Legacy pre-shell-bind handoff legacy-2.*Clear record only"):
            action()
        self.assertFalse(self.events)

    def test_new_turn_before_close_preserves_mac_row(self):
        def turn_side_effect(provider, transcript):
            if "release" in self.events:
                return ("idle", [1, 2, 999, 999])
            return ("idle", [1, 2, 3, 4])
        with patch("project_manager.session_context.turn_idle", side_effect=turn_side_effect):
            action()
        self.assertIn("release", self.events)
        self.assertNotIn("close", self.events)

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
        self.assertIn("AGENT_HANDOFF_SHELL_BIND=1 AGENT_HANDOFF_PROVIDER=agy", command)
        self.assertIn("AGENT_HANDOFF_ROLE=writer", command)
        self.assertIn("agy --prompt-interactive ", command)
        self.assertNotIn("--add-dir", command)
        verify_cmd = next(c[-1] for c in self.calls if c[0] == "ssh" and " verify " in c[-1])
        self.assertIn("AGENT_HANDOFF_SHELL_BIND", verify_cmd)
        self.assertIn("gate", verify_cmd)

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
        self.assertNotIn("--sandbox read-only", peer_cmd)
        self.assertIn("Read-only paired peer", peer_cmd)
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

    def test_completed_handoff_auto_clears_when_remote_session_closed(self):
        self.reply = dict(result="answered", id="move_keep")
        action()
        self.assertEqual(self.events.count("launch"), 1)
        # Simulate closing the remote Firebat session row in agterm
        self.tree_sessions = [s for s in self.tree_sessions if s["id"] != "dst"]
        orig_run = self.run_command
        def reopen_run(*args):
            if args[1:3] == ("session", "new"):
                self.tree_sessions.append(dict(id="dst", name="dst", presentation=dict(state="connected"), surfaces=[]))
            if args[1] == "ask":
                self.assertNotEqual(args[3], "Existing Firebat handoff")
            return orig_run(*args)
        with patch.dict(action.__globals__, run=reopen_run):
            action()
        self.assertEqual(self.events.count("launch"), 2)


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
            with patch.object(state, "STATE_PATH", Path(tmp)), \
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

    def test_v050_reviews_block_checked_close_and_idle_gate(self):
        cases = [
            ("open", [dict(id="r1", open=True, kind="document", notes=0)], None),
            ("later", [dict(id="r2", open=False, later=1798552000, kind="document", notes=1)], None),
            ("hidden", [dict(id="r3", open=False, hidden=True, kind="diff", notes=0)], None),
            ("moved_out", [dict(id="r4", open=True, shownOver="other", kind="document", notes=0)], None),
            ("moved_over_src", [], [dict(id="r5", open=True, shownOver="src", kind="document", notes=0)]),
        ]
        for label, src_reviews, other_reviews in cases:
            with self.subTest(label):
                sessions = [dict(
                    id="src", name="Task", cwd="/repo", split=False,
                    status="blocked", reportedStatus="idle", reportedStatusPane="left",
                    reviews=src_reviews,
                    surfaces=[dict(paneID="left", kind="left", visible=True, pendingMessages=0)],
                )]
                if other_reviews is not None:
                    sessions.append(dict(
                        id="other", name="Other", cwd="/other", split=False,
                        reviews=other_reviews,
                        surfaces=[dict(paneID="o-left", kind="left", visible=True, pendingMessages=0)],
                    ))
                tree = dict(workspaces=[dict(id="ws1", sessions=sessions)])
                info = move.inspect_session(tree, "src", "left")
                eligible, reason = move.can_checked_close(info, ["left"])
                self.assertFalse(eligible)
                self.assertIn("review", reason)
                with patch("project_manager.handoff._git", return_value="/repo"), \
                        patch("project_manager.move.source_agent", return_value=None), \
                        patch("project_manager.watchers.inventory", return_value=[]), \
                        patch("project_manager.watchers.mailbox_busy", return_value=False):
                    ok, blockers, _ = move.check_idle_gate(info, ["left"], path="/repo")
                self.assertFalse(ok)
                self.assertTrue(any(b["kind"] in ("review", "review_over") and not b["stoppable"] for b in blockers))

    def test_closed_v050_review_does_not_block_checked_close(self):
        tree = dict(workspaces=[dict(id="ws1", sessions=[dict(
            id="src", name="Task", cwd="/repo", split=False,
            reviews=[dict(id="r-done", open=False, kind="document", notes=2)],
            surfaces=[dict(paneID="left", kind="left", visible=True, pendingMessages=0)],
        )])])
        info = move.inspect_session(tree, "src", "left")
        eligible, reason = move.can_checked_close(info, ["left"])
        self.assertTrue(eligible, reason)


if __name__ == "__main__":
    unittest.main()
