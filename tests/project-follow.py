import os
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from project_manager import follow


class FollowTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.checkout = self.root / "checkout"
        self.checkout.mkdir()
        (self.root / "registration").mkdir(mode=0o700)
        self.helper = self.root / "follow.py"
        source = Path(follow.__file__).read_text().replace("POLL_SECONDS = 30", "POLL_SECONDS = 0.1")
        self.helper.write_text(source)
        (self.root / "runs.json").write_text('["team/project/123"]')
        (self.root / "gh").write_text("""#!/bin/sh
if test -e complete; then
    echo '{"status":"completed","conclusion":"success"}'
else
    echo '{"status":"in_progress"}'
fi
""")
        (self.root / "codex").write_text('#!/bin/sh\necho "$@" >> received\n')
        for cli in ("gh", "codex"):
            (self.root / cli).chmod(0o700)
        self.thread = "aa0efaf6-2e99-4447-a36c-ff4bff1b5479"
        self.token = "c" * 32

    def cli(self, action, success=True, cwd=None, thread=None, token=None):
        result = subprocess.run([sys.executable, "-I", self.helper, action, token or self.token],
                                env=dict(PATH=str(self.root), CODEX_THREAD_ID=thread or self.thread),
                                cwd=cwd or self.checkout, start_new_session=True, timeout=8, capture_output=True)
        self.assertEqual(result.returncode == 0, success, (action, result.stderr))

    def test_release_and_single_acceptance(self):
        (self.root / "runs.json").write_text("[]")
        self.cli("bind")
        with ThreadPoolExecutor(2) as pool:
            accepting = pool.submit(self.cli, "accept")
            time.sleep(0.2)
            self.assertFalse(accepting.done())
            self.assertFalse((self.root / "registration/accepted.json").exists())
            self.cli("release", cwd=self.root)
            accepting.result()
        self.cli("release", cwd=self.root)
        self.cli("accept", False)

    def test_release_requires_monitor(self):
        self.cli("bind")
        self.cli("release", False)
        self.assertFalse((self.root / "release.json").exists())

    def test_accept_requires_identity_and_authorization(self):
        (self.root / "runs.json").write_text("[]")
        self.cli("bind")
        self.cli("accept", False, cwd=self.root)
        self.cli("accept", False, thread="1" * 32)
        self.cli("accept", False, token="1" * 32)
        with patch.object(follow, "ROOT", self.root), patch.object(follow.time, "sleep"):
            with patch.object(Path, "cwd", return_value=self.checkout), patch.dict(os.environ, CODEX_THREAD_ID=self.thread):
                with self.assertRaisesRegex(ValueError, "authorization"):
                    follow.accept(self.token)
            self.assertFalse((self.root / "registration/accepted.json").exists())
            with self.assertRaisesRegex(ValueError, "acceptance"):
                follow.release(self.token)
        self.cli("accept", False, thread="1" * 32)
        self.cli("accept")
        self.cli("release")
        (self.root / "registration/accepted.json").write_text("{}")
        self.cli("release", False)

    def test_detached_worker(self):
        self.cli("bind")
        try:
            self.cli("takeover")
            self.cli("verify")
            self.cli("takeover")
            log = self.root / "received"
            # No pre-release codex queue injection before accepted.json exists.
            self.assertFalse(log.exists())
            with ThreadPoolExecutor(2) as pool:
                accepting = pool.submit(self.cli, "accept")
                time.sleep(0.15)
                self.cli("release", cwd=self.root)
                accepting.result()
            self.cli("accepted", cwd=self.root)
        finally:
            (self.root / "complete").touch()
        for _ in range(40):
            if log.exists() and len(log.read_text().splitlines()) >= 1:
                break
            time.sleep(0.1)
        self.cli("verify")
        self.cli("takeover")
        replies = log.read_text().splitlines()
        self.assertEqual(len(replies), 1)
        self.assertIn("success", replies[-1])
        self.assertIn(self.thread, replies[-1])
        (self.root / "runs.json").write_text('["team/project/456"]')
        self.cli("verify", False)

    def test_crashed_monitor_loses_lease_and_can_be_restarted(self):
        self.cli("bind")
        with subprocess.Popen([sys.executable, "-I", self.helper, "supervise", self.token],
                              cwd=self.root, env=dict(PATH=str(self.root))) as worker:
            try:
                for _ in range(40):
                    if (self.root / "monitor.json").exists():
                        break
                    time.sleep(0.1)
                self.cli("verify")
            finally:
                worker.kill()
        self.cli("verify", False)
        (self.root / "complete").touch()
        (self.root / "registration/accepted.json").write_text("{}")
        self.cli("takeover")
        for _ in range(40):
            if (self.root / "received").exists() and "[background done]" in (self.root / "received").read_text():
                break
            time.sleep(0.1)
        self.cli("verify")
        self.assertEqual((self.root / "received").read_text().count("[background done]"), 1)

    def test_stale_markers_cannot_retire_watcher(self):
        self.cli("bind")
        for marker in ("ready", "done"):
            (self.root / marker).touch()
        (self.root / "gh").unlink()
        self.cli("takeover", False)
        self.cli("verify", False)

    def test_bind_required_even_without_jobs(self):
        (self.root / "runs.json").write_text("[]")
        self.cli("verify", False)
        self.cli("bind", False, cwd=self.root)
        self.cli("bind")
        self.cli("bind")
        self.assertTrue((self.root / "registration/binding.json").is_file())
        self.assertFalse((self.root / "bind.lock").exists())
        self.cli("bind", False, thread="1" * 32)
        self.cli("verify", False, token="a" * 32)
        self.cli("takeover")
        self.cli("verify")
        self.assertFalse((self.root / "received").exists())
        self.checkout.rename(self.root / "old")
        self.checkout.mkdir()
        self.cli("verify", False)

    def test_validation(self):
        self.assertEqual(follow.parse("team/project/123"), ("team/project", "123"))
        for job in ["--config/file/1", "owner/repo/1;id", "owner/../1", "owner/repo/0", "bad"]:
            with self.assertRaises(ValueError):
                follow.parse(job)

    def test_status_only(self):
        with patch.object(follow, "command", return_value='{"status":"completed","conclusion":"success"}') as call:
            self.assertEqual(follow.status("team/project/123"), "success")
            self.assertEqual(call.call_args.args[:4], ("gh", "run", "view", "123"))
        with patch.object(follow, "command", return_value='{"status":"in_progress"}'):
            self.assertIsNone(follow.status("team/project/123"))

    def test_queue_failure_keeps_pending(self):
        pending = ["team/project/123"]
        with patch.object(follow, "status", return_value="failure"), patch.object(follow, "notify", side_effect=OSError):
            follow.check(pending, "thread")
        self.assertEqual(len(pending), 1)
        with patch.object(follow, "status", return_value="failure"), patch.object(follow, "notify") as notify:
            follow.check(pending, "thread")
            self.assertFalse(pending)
            self.assertIn("failure", notify.call_args.args[-1])

    def test_non_codex_detached_worker_uses_msg_send_never_session_type(self):
        mailbox_dir = self.root / "mailbox"
        mailbox_dir.mkdir(mode=0o700)
        session = "217ADE16-C64A-45C1-B951-6EF20BE789F0"
        pane = "18E24AB0-D6CE-4587-80D3-C467257326A1"
        child_env = dict(
            os.environ,
            AGTERM_SESSION_ID=session,
            AGTERM_PANE_ID=pane,
            AGENT_HANDOFF_ROLE="writer",
            AGENT_HANDOFF_TOKEN=self.token,
        )
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], env=child_env)
        self.addCleanup(lambda: (child.kill(), child.wait()))
        (mailbox_dir / f"agy-{pane}.json").write_text(
            f'{{"session":"{session}","conversation":"conv-1","pid":{child.pid},"endpoint":{{"address":"127.0.0.1:9999","token":"tok"}}}}'
        )
        (self.root / "agtermctl").write_text(f"""#!{sys.executable}
import json, pathlib, sys
root = pathlib.Path({str(self.root)!r})
args = sys.argv[1:]
with (root / "agterm-received").open("a") as f:
    f.write(" ".join(args) + "\\n")
q = root / "msg-queued"
if args[:2] == ["msg", "send"]:
    q.write_text("M1")
    print(json.dumps({{"result": {{"messageID": "M1"}}}}))
elif args[:2] == ["msg", "read"]:
    msgs = [{{"id": "M1", "body": "done"}}] if q.exists() else []
    print(json.dumps({{"result": {{"messages": msgs, "remaining": 0}}}}))
""")
        (self.root / "mailbox-chat.py").write_text(f"""#!{sys.executable}
import json, pathlib, sys
root = pathlib.Path({str(self.root)!r})
with (root / "deliver-received").open("a") as f:
    f.write(" ".join(sys.argv[1:]) + "\\n")
if (root / "allow-ack").exists():
    (root / "msg-queued").unlink(missing_ok=True)
print(json.dumps({{"doorbell": "rang"}}))
""")
        for name in ("agtermctl", "mailbox-chat.py"):
            (self.root / name).chmod(0o700)
        bind_env = dict(PATH=str(self.root), AGENT_HANDOFF_PROVIDER="agy",
                        AGTERM_SESSION_ID=session, AGTERM_PANE_ID=pane)
        res = subprocess.run([sys.executable, "-I", self.helper, "bind", self.token],
                             env=bind_env, cwd=self.checkout, start_new_session=True, timeout=8, capture_output=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        ssh_env = dict(PATH=str(self.root), MAILBOX_STATE_DIR=str(mailbox_dir))
        try:
            res = subprocess.run([sys.executable, "-I", self.helper, "takeover", self.token],
                                 env=ssh_env, cwd=self.root, start_new_session=True, timeout=8, capture_output=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            res = subprocess.run([sys.executable, "-I", self.helper, "verify", self.token],
                                 env=ssh_env, cwd=self.root, start_new_session=True, timeout=8, capture_output=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            (self.root / "registration/accepted.json").write_text("{}")
        finally:
            (self.root / "complete").touch()
        log = self.root / "agterm-received"
        dlog = self.root / "deliver-received"
        for _ in range(40):
            if log.exists() and dlog.exists() and "msg send " in log.read_text():
                break
            time.sleep(0.1)
        # Before simulated ack, monitor.json MUST still hold the job in pending!
        before_ack = follow.json.loads((self.root / "monitor.json").read_text())
        self.assertEqual(before_ack["pending"], ["team/project/123"])
        self.assertEqual(before_ack["sent"]["team/project/123"]["id"], "M1")
        # Now allow simulated ack and wait for monitor to clear pending.
        (self.root / "allow-ack").touch()
        for _ in range(40):
            after_ack = follow.json.loads((self.root / "monitor.json").read_text())
            if not after_ack["pending"]:
                break
            time.sleep(0.1)
        self.assertEqual(after_ack["pending"], [])
        text = log.read_text()
        self.assertEqual(text.count("msg send "), 1)
        self.assertIn("[background done]", text)
        self.assertIn(f"--to {session}:{pane}", text)
        self.assertNotIn("session type", text)
        self.assertIn(f"deliver --pane {pane}", dlog.read_text())

    def test_notify_non_codex_uses_mailbox_not_pty_typing(self):
        calls = []
        binding = {"provider": "agy", "session": "s1", "pane": "p1"}
        def fake_cmd(*a, **kw):
            calls.append(a)
            if a[1:3] == ("msg", "send"):
                return '{"result":{"messageID":"M99"}}'
            return ""
        with patch.object(follow, "command", side_effect=fake_cmd), \
                patch("shutil.which", return_value="/usr/local/bin/agtermctl"):
            mid = follow.notify(binding, "hello")
        self.assertEqual(mid, "M99")
        self.assertEqual(calls[0][1:4], ("msg", "send", "hello"))
        self.assertEqual(calls[0][4:7], ("--to", "s1:p1", "--json"))
        self.assertFalse(any(c[1:3] == ("session", "type") for c in calls))

    def test_bind_uses_external_checkout_recorded_in_request(self):
        external = self.root.parent / (self.root.name + "-wt")
        external.mkdir()
        self.addCleanup(lambda: external.rmdir() if external.exists() else None)
        (self.root / "runs.json").write_text("[]")
        (self.root / "request").write_text(f'{{"checkout": "{external}"}}')
        self.cli("bind", False, cwd=self.checkout)
        self.cli("bind", True, cwd=external)
        self.cli("verify", True, cwd=self.root)

    def test_shell_bind_codex_records_shell_bind_and_uses_agterm_msg_send(self):
        session = "217ADE16-C64A-45C1-B951-6EF20BE789F0"
        pane = "18E24AB0-D6CE-4587-80D3-C467257326A1"
        bind_env = dict(PATH=str(self.root), AGENT_HANDOFF_PROVIDER="codex", AGENT_HANDOFF_SHELL_BIND="1",
                        AGTERM_SESSION_ID=session, AGTERM_PANE_ID=pane)
        res = subprocess.run([sys.executable, "-I", self.helper, "bind", self.token],
                             env=bind_env, cwd=self.checkout, start_new_session=True, timeout=8, capture_output=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        with patch.object(follow, "ROOT", self.root), \
                patch.object(follow, "command", return_value='{"result":{"messageID":"M7"}}') as cmd, \
                patch("shutil.which", return_value="/usr/local/bin/agtermctl"):
            binding = follow.registration(self.token)
            self.assertTrue(binding.get("shell_bind"))
            mid = follow.notify(binding, "[background done] ok")
        self.assertEqual(mid, "M7")
        self.assertEqual(cmd.call_args_list[0].args[1:4], ("msg", "send", "[background done] ok"))
        self.assertEqual(cmd.call_args_list[0].args[4:7], ("--to", f"{session}:{pane}", "--json"))

    def test_pane_delivery_holds_completion_on_absent_receiver_then_delivers_directly_to_codex_thread(self):
        mailbox_dir = self.root / "mailbox"
        mailbox_dir.mkdir(mode=0o700)
        session, pane = "S1", "P1"
        binding = {"provider": "codex", "session": session, "pane": pane, "token": self.token, "shell_bind": True}
        pending = ["team/project/123"]
        completed, sent, receiver_box = {}, {}, {}
        queued = []
        mailbox_sends = []

        def fake_cmd(*args, env=None):
            if args[0] == "codex" and args[1] == "queue":
                queued.append(args)
                return ""
            if len(args) > 2 and args[1:3] == ("msg", "send"):
                mailbox_sends.append(args)
                return '{"result":{"messageID":"M1"}}'
            return ""

        writer_env = {
            "AGTERM_SESSION_ID": session, "AGTERM_PANE_ID": pane,
            "AGENT_HANDOFF_ROLE": "writer", "AGENT_HANDOFF_TOKEN": self.token,
        }
        with patch.dict(os.environ, {"MAILBOX_STATE_DIR": str(mailbox_dir)}), \
                patch.object(follow, "status", return_value="success"), \
                patch.object(follow, "command", side_effect=fake_cmd), \
                patch.object(follow, "_proc_env", return_value=writer_env), \
                patch("shutil.which", side_effect=lambda name: f"/bin/{name}"):
            # 1. Absent receiver: completion is held durably, zero sends, pending NOT cleared.
            follow.check(pending, binding, completed=completed, sent=sent, receiver_box=receiver_box)
            self.assertEqual(pending, ["team/project/123"])
            self.assertEqual(completed, {"team/project/123": "success"})
            self.assertEqual(queued, [])
            self.assertEqual(mailbox_sends, [])

            # 2. Delayed registration arrives: delivers directly to pinned thread T1 via codex queue (never pane mailbox).
            (mailbox_dir / f"codex-{pane}.json").write_text(
                f'{{"session":"{session}","thread":"T1","pid":{os.getpid()}}}'
            )
            follow.check(pending, binding, completed=completed, sent=sent, receiver_box=receiver_box)
            self.assertEqual(len(queued), 1)
            self.assertEqual(queued[0][:4], ("codex", "queue", "--thread", "T1"))
            self.assertEqual(mailbox_sends, [])
            self.assertEqual(pending, [])
            self.assertEqual(receiver_box["pinned"]["id"], "T1")

    def test_failed_codex_queue_then_clear_to_t2_never_leaks_unread_mail_to_t2(self):
        mailbox_dir = self.root / "mailbox"
        mailbox_dir.mkdir(mode=0o700)
        session, pane = "S1", "P1"
        (mailbox_dir / f"codex-{pane}.json").write_text(
            f'{{"session":"{session}","thread":"T1","pid":{os.getpid()}}}'
        )
        binding = {"provider": "codex", "session": session, "pane": pane, "token": self.token, "shell_bind": True}
        pending = ["team/project/123"]
        completed, sent, receiver_box = {}, {}, {}
        calls = []

        def failing_queue(*args, env=None):
            calls.append(args)
            if args[0] == "codex" and args[1] == "queue":
                raise OSError("temporary queue failure")
            return ""

        writer_env = {
            "AGTERM_SESSION_ID": session, "AGTERM_PANE_ID": pane,
            "AGENT_HANDOFF_ROLE": "writer", "AGENT_HANDOFF_TOKEN": self.token,
        }
        with patch.dict(os.environ, {"MAILBOX_STATE_DIR": str(mailbox_dir)}), \
                patch.object(follow, "status", return_value="success"), \
                patch.object(follow, "command", side_effect=failing_queue), \
                patch.object(follow, "_proc_env", return_value=writer_env):
            # First attempt pins T1 and tries codex queue --thread T1, which fails; zero pane mailbox sends!
            follow.check(pending, binding, completed=completed, sent=sent, receiver_box=receiver_box)
            self.assertEqual(receiver_box["pinned"]["id"], "T1")
            self.assertEqual(pending, ["team/project/123"])
            self.assertFalse(any(len(c) > 2 and c[1:3] == ("msg", "send") for c in calls))

        # Now /clear replaces T1 with T2 in the same PID; nothing sits in pane mailbox, and T2 is rejected!
        (mailbox_dir / f"codex-{pane}.json").write_text(
            f'{{"session":"{session}","thread":"T2","pid":{os.getpid()}}}'
        )
        with patch.dict(os.environ, {"MAILBOX_STATE_DIR": str(mailbox_dir)}), \
                patch.object(follow, "command") as cmd, \
                patch.object(follow, "_proc_env", return_value=writer_env):
            follow.check(pending, binding, completed=completed, sent=sent, receiver_box=receiver_box)
        self.assertEqual(pending, ["team/project/123"])
        cmd.assert_not_called()

    def test_pinned_command_requires_receiver_pin_for_watched_pane_handoff(self):
        mailbox_dir = self.root / "mailbox"
        mailbox_dir.mkdir(mode=0o700)
        session = "217ADE16-C64A-45C1-B951-6EF20BE789F0"
        pane = "18E24AB0-D6CE-4587-80D3-C467257326A1"
        bind_env = dict(PATH=str(self.root), AGENT_HANDOFF_PROVIDER="codex", AGENT_HANDOFF_SHELL_BIND="1",
                        AGTERM_SESSION_ID=session, AGTERM_PANE_ID=pane)
        res = subprocess.run([sys.executable, "-I", self.helper, "bind", self.token],
                             env=bind_env, cwd=self.checkout, start_new_session=True, timeout=8, capture_output=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        writer_env = {
            "AGTERM_SESSION_ID": session, "AGTERM_PANE_ID": pane,
            "AGENT_HANDOFF_ROLE": "writer", "AGENT_HANDOFF_TOKEN": self.token,
        }
        with patch.object(follow, "ROOT", self.root), \
                patch.dict(os.environ, {"MAILBOX_STATE_DIR": str(mailbox_dir)}), \
                patch.object(follow, "_proc_env", return_value=writer_env):
            binding = follow.registration(self.token)
            gen = "d" * 32
            (self.root / gen).write_text("")
            with (self.root / gen).open("r+") as lease:
                follow.fcntl.flock(lease, follow.fcntl.LOCK_EX)
                follow.write("monitor.json", dict(binding=binding, generation=gen, pending=["team/project/123"]))
                rel = dict(binding=binding, nonce="e" * 32)
                follow.write("release.json", rel)
                follow.write("registration/accepted.json", rel)
                with self.assertRaisesRegex(ValueError, "not pinned"):
                    follow.pinned(self.token)
                follow.write("monitor.json", dict(
                    binding=binding, generation=gen, pending=["team/project/123"],
                    receiver=dict(provider="codex", id="T1", pid=os.getpid()),
                ))
                # Live thread matches pinned T1 -> passes.
                (mailbox_dir / f"codex-{pane}.json").write_text(
                    f'{{"session":"{session}","thread":"T1","pid":{os.getpid()}}}'
                )
                self.assertEqual(follow.pinned(self.token), binding)
                # /clear switches live thread to T2 -> pinned() rejects AND keeps original T1 pin!
                (mailbox_dir / f"codex-{pane}.json").write_text(
                    f'{{"session":"{session}","thread":"T2","pid":{os.getpid()}}}'
                )
                with self.assertRaisesRegex(ValueError, "no longer matches pinned"):
                    follow.pinned(self.token)
                stored = follow.json.loads((self.root / "monitor.json").read_text())
                self.assertEqual(stored["receiver"]["id"], "T1")

    def test_expected_thread_rejects_wrong_thread_t2_registering_before_t1(self):
        mailbox_dir = self.root / "mailbox"
        mailbox_dir.mkdir(mode=0o700)
        session = "217ADE16-C64A-45C1-B951-6EF20BE789F0"
        pane = "18E24AB0-D6CE-4587-80D3-C467257326A1"
        t1 = "01a2b293-2b26-756d-98e7-3308e84e08a1"
        t2 = "01a2b293-2b26-756d-98e7-3308e84e08a2"
        bind_env = dict(
            PATH=str(self.root), AGENT_HANDOFF_PROVIDER="codex", AGENT_HANDOFF_SHELL_BIND="1",
            AGENT_HANDOFF_EXPECTED_THREAD=t1, AGTERM_SESSION_ID=session, AGTERM_PANE_ID=pane,
        )
        res = subprocess.run([sys.executable, "-I", self.helper, "bind", self.token],
                             env=bind_env, cwd=self.checkout, start_new_session=True, timeout=8, capture_output=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        writer_env = {
            "AGTERM_SESSION_ID": session, "AGTERM_PANE_ID": pane,
            "AGENT_HANDOFF_ROLE": "writer", "AGENT_HANDOFF_TOKEN": self.token,
        }
        with patch.object(follow, "ROOT", self.root), \
                patch.dict(os.environ, {"MAILBOX_STATE_DIR": str(mailbox_dir)}), \
                patch.object(follow, "_proc_env", return_value=writer_env):
            binding = follow.registration(self.token)
            self.assertEqual(binding["expected_thread"], t1)
            # T2 registers first -> must NOT be pinned or receive completion!
            (mailbox_dir / f"codex-{pane}.json").write_text(
                f'{{"session":"{session}","thread":"{t2}","pid":{os.getpid()}}}'
            )
            pending = ["team/project/123"]
            completed, sent, receiver_box = {}, {}, {}
            with patch.object(follow, "status", return_value="success"), \
                    patch.object(follow, "command") as cmd:
                follow.check(pending, binding, completed=completed, sent=sent, receiver_box=receiver_box)
            self.assertEqual(pending, ["team/project/123"])
            self.assertIsNone(receiver_box.get("pinned"))
            cmd.assert_not_called()

            # Once expected T1 registers -> pins T1 and delivers directly to T1!
            (mailbox_dir / f"codex-{pane}.json").write_text(
                f'{{"session":"{session}","thread":"{t1}","pid":{os.getpid()}}}'
            )
            with patch.object(follow, "command", return_value="") as cmd:
                follow.check(pending, binding, completed=completed, sent=sent, receiver_box=receiver_box)
            self.assertEqual(pending, [])
            self.assertEqual(receiver_box["pinned"]["id"], t1)
            self.assertEqual(cmd.call_args_list[0].args[:4], ("codex", "queue", "--thread", t1))

    def test_pane_delivery_retains_sent_id_without_duplicate_send_and_rings_agy_doorbell(self):
        mailbox_dir = self.root / "mailbox"
        mailbox_dir.mkdir(mode=0o700)
        session, pane = "S1", "P2"
        (mailbox_dir / f"agy-{pane}.json").write_text(
            f'{{"session":"{session}","conversation":"C1","pid":{os.getpid()},"endpoint":{{"address":"127.0.0.1:9999","token":"tok"}}}}'
        )
        binding = {"provider": "agy", "session": session, "pane": pane, "token": self.token, "shell_bind": True}
        pending = ["team/project/123"]
        completed, sent, receiver_box = {}, {}, {}
        unread = []
        sends = []
        wakes = []

        def fake_cmd(*args, env=None):
            if args[1:3] == ("msg", "send"):
                sends.append(args)
                unread.append({"id": "M42", "body": args[3]})
                return '{"result":{"messageID":"M42"}}'
            if args[1:3] == ("msg", "read"):
                return f'{{"result":{{"messages":{follow.json.dumps(unread)},"remaining":0}}}}'
            if os.path.basename(args[0]) == "mailbox-chat.py" and args[1] == "deliver":
                wakes.append((args, env))
                if len(wakes) >= 2:
                    unread.clear()
                return '{"doorbell":"rang"}'
            return ""

        writer_env = {
            "AGTERM_SESSION_ID": session, "AGTERM_PANE_ID": pane,
            "AGENT_HANDOFF_ROLE": "writer", "AGENT_HANDOFF_TOKEN": self.token,
        }
        with patch.dict(os.environ, {"MAILBOX_STATE_DIR": str(mailbox_dir)}), \
                patch.object(follow, "status", return_value="success"), \
                patch.object(follow, "command", side_effect=fake_cmd), \
                patch.object(follow, "_proc_env", return_value=writer_env), \
                patch("shutil.which", side_effect=lambda name: f"/bin/{name}"):
            # First tick: sends once, rings doorbell, still unacked -> stays pending with retained sent ID.
            follow.check(pending, binding, completed=completed, sent=sent, receiver_box=receiver_box)
            self.assertEqual(len(sends), 1)
            self.assertEqual(len(wakes), 1)
            self.assertEqual(pending, ["team/project/123"])
            self.assertEqual(sent["team/project/123"], {"id": "M42", "receiver": "C1"})

            # Second tick: does NOT resend msg send; rings doorbell again; once acked -> clears pending.
            follow.check(pending, binding, completed=completed, sent=sent, receiver_box=receiver_box)
            self.assertEqual(len(sends), 1)
            self.assertEqual(len(wakes), 2)
            self.assertEqual(pending, [])

    def test_pane_restarted_with_different_thread_or_missing_writer_token_refuses_delivery(self):
        mailbox_dir = self.root / "mailbox"
        mailbox_dir.mkdir(mode=0o700)
        session, pane = "S1", "P3"
        (mailbox_dir / f"codex-{pane}.json").write_text(
            f'{{"session":"{session}","thread":"T-OTHER","pid":{os.getpid()}}}'
        )
        binding = {"provider": "codex", "session": session, "pane": pane, "token": self.token, "shell_bind": True}
        pending = ["team/project/123"]
        completed = {"team/project/123": "success"}
        sent = {}
        # Case A: pane restarted with unrelated Codex lacking AGENT_HANDOFF_TOKEN.
        restarted_env = {"AGTERM_SESSION_ID": session, "AGTERM_PANE_ID": pane}
        with patch.dict(os.environ, {"MAILBOX_STATE_DIR": str(mailbox_dir)}), \
                patch.object(follow, "_proc_env", return_value=restarted_env), \
                patch.object(follow, "command") as cmd:
            follow.check(pending, binding, completed=completed, sent=sent, receiver_box={})
        self.assertEqual(pending, ["team/project/123"])
        cmd.assert_not_called()

        # Case B: T1 registered while job is still running (in_progress), then same PID switches to T2 (/clear)
        # BEFORE first completion (no pre-seeded pin!).
        (mailbox_dir / f"codex-{pane}.json").write_text(
            f'{{"session":"{session}","thread":"T1","pid":{os.getpid()}}}'
        )
        writer_env = {
            "AGTERM_SESSION_ID": session, "AGTERM_PANE_ID": pane,
            "AGENT_HANDOFF_ROLE": "writer", "AGENT_HANDOFF_TOKEN": self.token,
        }
        pending2 = ["team/project/123"]
        completed2, sent2, receiver_box2 = {}, {}, {}
        with patch.dict(os.environ, {"MAILBOX_STATE_DIR": str(mailbox_dir)}), \
                patch.object(follow, "_proc_env", return_value=writer_env), \
                patch.object(follow, "status", return_value=None), \
                patch.object(follow, "command") as cmd:
            # While job is still in_progress, T1 gets pinned immediately.
            follow.check(pending2, binding, completed=completed2, sent=sent2, receiver_box=receiver_box2)
            self.assertEqual(receiver_box2["pinned"]["id"], "T1")
            cmd.assert_not_called()

        # Now same PID runs /clear -> thread becomes T2 before job completes.
        (mailbox_dir / f"codex-{pane}.json").write_text(
            f'{{"session":"{session}","thread":"T2","pid":{os.getpid()}}}'
        )
        with patch.dict(os.environ, {"MAILBOX_STATE_DIR": str(mailbox_dir)}), \
                patch.object(follow, "_proc_env", return_value=writer_env), \
                patch.object(follow, "status", return_value="success"), \
                patch.object(follow, "command") as cmd:
            follow.check(pending2, binding, completed=completed2, sent=sent2, receiver_box=receiver_box2)
        self.assertEqual(pending2, ["team/project/123"])
        self.assertEqual(completed2, {"team/project/123": "success"})
        self.assertEqual(sent2, {})
        cmd.assert_not_called()

    def test_idle_agy_without_endpoint_holds_completion_until_endpoint_registered(self):
        mailbox_dir = self.root / "mailbox"
        mailbox_dir.mkdir(mode=0o700)
        session, pane = "S1", "P4"
        (mailbox_dir / f"agy-{pane}.json").write_text(
            f'{{"session":"{session}","conversation":"C-IDLE","pid":{os.getpid()}}}'
        )
        binding = {"provider": "agy", "session": session, "pane": pane, "token": self.token, "shell_bind": True}
        pending = ["team/project/123"]
        completed, sent, receiver_box = {}, {}, {}
        unread, sends, wakes = [], [], []
        writer_env = {
            "AGTERM_SESSION_ID": session, "AGTERM_PANE_ID": pane,
            "AGENT_HANDOFF_ROLE": "writer", "AGENT_HANDOFF_TOKEN": self.token,
        }

        def fake_cmd(*args, env=None):
            if args[1:3] == ("msg", "send"):
                sends.append(args)
                unread.append({"id": "M88", "body": args[3]})
                return '{"result":{"messageID":"M88"}}'
            if args[1:3] == ("msg", "read"):
                return f'{{"result":{{"messages":{follow.json.dumps(unread)},"remaining":0}}}}'
            if os.path.basename(args[0]) == "mailbox-chat.py" and args[1] == "deliver":
                wakes.append(args)
                unread.clear()
                return '{"doorbell":"rang"}'
            return ""

        with patch.dict(os.environ, {"MAILBOX_STATE_DIR": str(mailbox_dir)}), \
                patch.object(follow, "status", return_value="success"), \
                patch.object(follow, "command", side_effect=fake_cmd), \
                patch.object(follow, "_proc_env", return_value=writer_env), \
                patch("shutil.which", side_effect=lambda name: f"/bin/{name}"):
            # Live idle AgY with no endpoint: must hold durably and NOT send.
            follow.check(pending, binding, completed=completed, sent=sent, receiver_box=receiver_box)
            self.assertEqual(pending, ["team/project/123"])
            self.assertEqual(completed, {"team/project/123": "success"})
            self.assertEqual(sends, [])
            self.assertEqual(wakes, [])

            # Once endpoint is registered: sends once, rings doorbell, confirms ack, clears pending.
            (mailbox_dir / f"agy-{pane}.json").write_text(
                f'{{"session":"{session}","conversation":"C-IDLE","pid":{os.getpid()},"endpoint":{{"address":"127.0.0.1:9999","token":"tok"}}}}'
            )
            follow.check(pending, binding, completed=completed, sent=sent, receiver_box=receiver_box)
            self.assertEqual(len(sends), 1)
            self.assertEqual(len(wakes), 1)
            self.assertEqual(pending, [])


if __name__ == "__main__":
    unittest.main()
