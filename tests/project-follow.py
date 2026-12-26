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
        (self.root / "agtermctl").write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> agterm-received\n')
        (self.root / "agtermctl").chmod(0o700)
        session = "217ADE16-C64A-45C1-B951-6EF20BE789F0"
        pane = "18E24AB0-D6CE-4587-80D3-C467257326A1"
        bind_env = dict(PATH=str(self.root), AGENT_HANDOFF_PROVIDER="agy",
                        AGTERM_SESSION_ID=session, AGTERM_PANE_ID=pane)
        res = subprocess.run([sys.executable, "-I", self.helper, "bind", self.token],
                             env=bind_env, cwd=self.checkout, start_new_session=True, timeout=8, capture_output=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        ssh_env = dict(PATH=str(self.root))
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
        for _ in range(40):
            if log.exists() and "msg send " in log.read_text():
                break
            time.sleep(0.1)
        text = log.read_text()
        self.assertIn("msg send ", text)
        self.assertIn("[background done]", text)
        self.assertIn(f"--to {session}:{pane}", text)
        self.assertNotIn("session type", text)

    def test_notify_non_codex_uses_mailbox_not_pty_typing(self):
        calls = []
        binding = {"provider": "agy", "session": "s1", "pane": "p1"}
        with patch.object(follow, "command", side_effect=lambda *a: calls.append(a) or ""), \
                patch("shutil.which", return_value="/usr/local/bin/agtermctl"):
            follow.notify(binding, "hello")
        self.assertEqual(calls[0][1:4], ("msg", "send", "hello"))
        self.assertEqual(calls[0][4:6], ("--to", "s1:p1"))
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


if __name__ == "__main__":
    unittest.main()
