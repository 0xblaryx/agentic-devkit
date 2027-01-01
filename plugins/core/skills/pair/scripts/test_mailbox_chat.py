#!/usr/bin/env python3
"""Regression checks for the mailbox chat transport."""

import importlib.util
import io
import json
import os
import pwd
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

SPEC = importlib.util.spec_from_file_location("mailbox_chat", Path(__file__).with_name("mailbox-chat.py"))
mc = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mc)

SID = "S1"
LEFT = "PL"
RIGHT = "PR"


def done(code=0, out="", err=""):
    return subprocess.CompletedProcess([], code, out, err)


def tree(*surfaces):
    return {"windows": [{"workspaces": [{"sessions": [{"id": SID, "surfaces": list(surfaces)}]}]}]}


SPLIT = tree({"kind": "left", "paneID": LEFT}, {"kind": "right", "paneID": RIGHT})


class FakeRun:
    """records every command and answers agtermctl and codex calls from scripted state."""

    def __init__(self, tree_value=SPLIT, mailboxes=None, queue_code=0, windows=None):
        self.tree = tree_value
        self.windows = windows
        self.mailboxes = mailboxes or {}
        self.queue_code = queue_code
        self.calls = []
        self.sent = []
        self.queued = []
        self.remaining = 0
        self.ack_code = 0
        self.agy_result = done(out="{}")
        self.rang = []

    def __call__(self, args, timeout=30, stdin=None, alive=None, env=None):
        self.calls.append(list(args))
        if os.path.basename(args[0]) == "agy":
            self.rang.append((list(args), env))
            return self.agy_result
        if os.path.basename(args[0]) == "codex":
            if self.queue_code:
                return done(self.queue_code, err="queue refused")
            self.queued.append(args[args.index("--message") + 1])
            return done()
        cmd = args[1:3]
        if cmd == ["tree", "--json"]:
            if self.windows is None:
                return done(out=json.dumps(self.tree))
            window = args[args.index("--window") + 1] if "--window" in args else next(iter(self.windows))
            return done(out=json.dumps(self.windows[window]))
        if cmd == ["window", "list"]:
            listed = [{"id": w, "open": True} for w in self.windows or {}]
            return done(out=json.dumps({"result": {"windows": listed}}))
        identity = args[args.index("--as") + 1] if "--as" in args else ""
        if cmd == ["msg", "send"]:
            to = args[args.index("--to") + 1]
            self.sent.append((to, stdin))
            mid = f"M{len(self.sent)}"
            self.mailboxes.setdefault(to, []).append({"id": mid, "from": f"{SID}:{os.environ['AGTERM_PANE_ID']}",
                                                      "body": stdin})
            return done(out=json.dumps({"result": {"messageID": mid}}))
        if cmd == ["msg", "read"]:
            return done(out=json.dumps({"result": {"messages": list(self.mailboxes.get(identity, [])),
                                                   "remaining": self.remaining}}))
        if cmd == ["msg", "ack"]:
            if self.ack_code:
                return done(self.ack_code, err="ack refused")
            rest = args[args.index("--as") + 2:]
            ids = set(rest[:rest.index("--socket")] if "--socket" in rest else rest)
            self.mailboxes[identity] = [m for m in self.mailboxes.get(identity, []) if m["id"] not in ids]
            return done()
        raise AssertionError(f"unexpected command {args}")


class StateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patches = [
            mock.patch.object(mc, "STATE_DIR", self.tmp.name),
            mock.patch.object(mc, "AGTERMCTL", "agtermctl"),
            mock.patch.dict(os.environ, {"AGTERM_SESSION_ID": SID, "AGTERM_PANE_ID": LEFT}, clear=False),
            mock.patch.object(mc, "find_codex_pid", return_value=None),
            # the real reader calls macOS sysctl, which the Linux CI runner's libc lacks
            mock.patch.object(mc, "process_argv", return_value=None),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        for name in ("AGTERM_SOCKET", "AGTERM_WINDOW_ID", "COPILOT_AGENT_SESSION_ID", "COPILOT_LOADER_PID",
                     "ANTIGRAVITY_CONVERSATION_ID", "ANTIGRAVITY_LS_ADDRESS", "ANTIGRAVITY_CSRF_TOKEN"):
            os.environ.pop(name, None)

    def use(self, fake):
        p = mock.patch.object(mc, "run", fake)
        p.start()
        self.addCleanup(p.stop)
        return fake

    def register_codex(self, pane, pid=None):
        mc.Courier(SID, pane).register("T1", pid or os.getpid())

    def listen_claude(self, pane, pid=None):
        mc.write_json(mc.state_path(f"claude-{pane}.json"), {"pid": pid or os.getpid()})


class StateDirTest(unittest.TestCase):
    def test_state_dir_is_in_the_account_application_support_whatever_home_says(self):
        # regression: a state dir under the temp dir let sandboxed agents plant what unsandboxed hooks act on
        code = ("import importlib.util, sys; s = importlib.util.spec_from_file_location('m', sys.argv[1]); "
                "m = importlib.util.module_from_spec(s); s.loader.exec_module(m); print(m.STATE_DIR)")
        out = subprocess.run([sys.executable, "-c", code, str(SPEC.origin)], capture_output=True, text=True,
                             env={**os.environ, "HOME": "/tmp/elsewhere", "TMPDIR": "/tmp/elsewhere"}, check=True)
        pw_dir = pwd.getpwuid(os.getuid()).pw_dir
        want = (
            os.path.join(pw_dir, "Library", "Application Support", "agterm-mailbox-chat")
            if sys.platform == "darwin"
            else os.path.join(pw_dir, ".local", "state", "agterm-mailbox-chat")
        )
        self.assertEqual(out.stdout.strip(), want)


class ComposeTest(unittest.TestCase):
    def test_compose_adds_label_and_reply_line(self):
        self.assertEqual(mc.compose("  hello\nsecond line  "), f"{mc.LABEL} hello\nsecond line\n\n{mc.REPLY_LINE}")

    def test_compose_does_not_double_label_or_reply_line(self):
        once = mc.compose("hello")
        self.assertEqual(mc.compose(once), once)

    def test_compose_refuses_empty_message(self):
        for text in ("", "   ", mc.LABEL, f"{mc.LABEL}\n\n{mc.REPLY_LINE}"):
            with self.subTest(text=text), self.assertRaises(mc.ChatError):
                mc.compose(text)

    def test_compose_counts_label_and_reply_line_against_limit(self):
        mc.compose("x" * (mc.BODY_LIMIT - len(mc.LABEL) - len(mc.REPLY_LINE) - 3))
        with self.assertRaises(mc.ChatError):
            mc.compose("x" * (mc.BODY_LIMIT - len(mc.LABEL) - len(mc.REPLY_LINE) - 2))

    def test_render_passes_chat_mail_through(self):
        body = mc.compose("hello")
        self.assertEqual(mc.render({"id": "M1", "from": f"{SID}:{LEFT}", "body": body}), body)

    def test_render_marks_other_mail_with_sender(self):
        cases = [({"body": "build done", "from": "S2:P9"}, "from S2:P9:\nbuild done"),
                 ({"body": "build done"}, "from outside agterm:\nbuild done")]
        for message, tail in cases:
            with self.subTest(message=message):
                text = mc.render(message)
                self.assertTrue(text.startswith("[agterm mailbox, not a peer chat message]"))
                self.assertTrue(text.endswith(tail))
                self.assertFalse(text.startswith(mc.LABEL))


class PaneTest(StateTest):
    def test_other_pane_is_across_the_split_both_ways(self):
        self.use(FakeRun())
        self.assertEqual(mc.other_pane(SID, LEFT), RIGHT)
        self.assertEqual(mc.other_pane(SID, RIGHT), LEFT)

    def test_other_pane_finds_session_in_a_background_window(self):
        other = tree({"kind": "left", "paneID": "QL"}, {"kind": "right", "paneID": "QR"})
        other["windows"][0]["workspaces"][0]["sessions"][0]["id"] = "S2"
        self.use(FakeRun(windows={"W1": other, "W2": SPLIT}))
        for window in ("", "W1"):
            with self.subTest(window=window), mock.patch.dict(os.environ, {"AGTERM_WINDOW_ID": window}):
                self.assertEqual(mc.other_pane(SID, LEFT), RIGHT)

    def test_other_pane_refuses_unsplit_session(self):
        self.use(FakeRun(tree_value=tree({"kind": "left", "paneID": LEFT})))
        with self.assertRaisesRegex(mc.ChatError, "no split"):
            mc.other_pane(SID, LEFT)

    def test_other_pane_refuses_pane_outside_session(self):
        self.use(FakeRun())
        with self.assertRaisesRegex(mc.ChatError, "not the left or right pane"):
            mc.other_pane(SID, "PX")

    def test_other_pane_refuses_unknown_session(self):
        self.use(FakeRun())
        with self.assertRaisesRegex(mc.ChatError, "not in any open agterm window"):
            mc.other_pane("S9", LEFT)

    def test_tree_read_names_callers_window_and_socket(self):
        fake = self.use(FakeRun())
        with mock.patch.dict(os.environ, {"AGTERM_WINDOW_ID": "W1", "AGTERM_SOCKET": "/tmp/s.sock"}):
            mc.other_pane(SID, LEFT)
        self.assertEqual(fake.calls[0], ["agtermctl", "tree", "--json", "--window", "W1", "--socket", "/tmp/s.sock"])

    def test_agtermctl_override_is_used(self):
        fake = self.use(FakeRun())
        with mock.patch.object(mc, "AGTERMCTL", "/opt/agterm/agtermctl"):
            mc.other_pane(SID, LEFT)
        self.assertEqual(fake.calls[0][0], "/opt/agterm/agtermctl")

    def test_missing_identity_is_refused(self):
        with mock.patch.dict(os.environ, {"AGTERM_PANE_ID": ""}), self.assertRaisesRegex(mc.ChatError, "Setup"):
            mc.own_identity()


class ReceiverTest(StateTest):
    def test_receiver_by_live_registration(self):
        self.register_codex(RIGHT)
        self.listen_claude(LEFT)
        self.assertEqual(mc.receiver(SID, RIGHT), "codex")
        self.assertEqual(mc.receiver(SID, LEFT), "claude")
        self.assertEqual(mc.receiver(SID, "PX"), "none")

    def test_dead_codex_registration_is_ignored(self):
        with mock.patch.object(mc, "pid_alive", return_value=False):
            self.register_codex(RIGHT, pid=999999)
            self.assertEqual(mc.receiver(SID, RIGHT), "none")

    def test_registration_from_another_session_is_ignored(self):
        mc.write_json(mc.state_path(f"codex-{RIGHT}.json"), {"session": "S2", "thread": "T1", "pid": os.getpid()})
        self.assertIsNone(mc.Courier(SID, RIGHT).registration())

    def test_registration_held_by_the_codex_daemon_is_ignored(self):
        # regression: a thread the shared app-server registered under the pane that started it took that pane's mail
        self.register_codex(RIGHT)
        with mock.patch.object(mc, "is_codex_daemon", return_value=True) as daemon:
            self.assertEqual(mc.receiver(SID, RIGHT), "none")
            self.assertIsNone(mc.Courier(SID, RIGHT).registration())
        daemon.assert_called_with(os.getpid())


class SayTest(StateTest):
    def test_say_to_codex_leaves_delivery_to_the_event_hook(self):
        fake = self.use(FakeRun())
        self.register_codex(RIGHT)
        result = mc.say("check this")
        self.assertEqual(result, {"sent": len(mc.compose("check this").encode("utf-8")), "receiver": "codex"})
        self.assertEqual(fake.queued, [])
        self.assertEqual([m["body"] for m in fake.mailboxes[f"{SID}:{RIGHT}"]], [mc.compose("check this")])

    def test_say_to_claude_reports_listening_peer_state(self):
        fake = self.use(FakeRun())
        self.listen_claude(RIGHT)
        result = mc.say("hello")
        self.assertEqual(result["receiver"], "claude")
        self.assertFalse(result["peerBusy"])
        self.assertEqual(fake.sent, [(f"{SID}:{RIGHT}", mc.compose("hello"))])
        self.assertEqual(fake.queued, [])

    def test_say_from_right_pane_reaches_left(self):
        fake = self.use(FakeRun())
        with mock.patch.dict(os.environ, {"AGTERM_PANE_ID": RIGHT}):
            result = mc.say("hello")
        self.assertEqual(fake.sent[0][0], f"{SID}:{LEFT}")
        self.assertEqual(result["receiver"], "none")

    def test_refused_send_is_an_error(self):
        self.use(lambda args, timeout=30, stdin=None, alive=None: done(out=json.dumps(SPLIT)) if args[1:3] == ["tree", "--json"]
                 else done(1, err="mailbox full"))
        out = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO("hello")), mock.patch("sys.stdout", out):
            self.assertEqual(mc.main(["say", "--stdin"]), 1)
        self.assertIn("mailbox full", json.loads(out.getvalue())["error"])

    def say_file(self, path):
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            code = mc.main(["say", "--file", path])
        return code, json.loads(out.getvalue())

    def test_say_file_sends_its_text_and_keeps_the_file(self):
        fake = self.use(FakeRun())
        path = os.path.join(self.tmp.name, "msg.txt")
        Path(path).write_text("from a file\n", encoding="utf-8")
        code, result = self.say_file(path)
        self.assertEqual(code, 0)
        self.assertEqual(result["receiver"], "none")
        self.assertEqual(fake.sent, [(f"{SID}:{RIGHT}", mc.compose("from a file"))])
        self.assertTrue(os.path.exists(path))

    def test_say_file_keeps_the_file_when_the_send_is_refused(self):
        self.use(lambda args, timeout=30, stdin=None, alive=None: done(out=json.dumps(SPLIT)) if args[1:3] == ["tree", "--json"]
                 else done(1, err="mailbox full"))
        path = os.path.join(self.tmp.name, "msg.txt")
        Path(path).write_text("hello", encoding="utf-8")
        code, result = self.say_file(path)
        self.assertEqual(code, 1)
        self.assertIn("mailbox full", result["error"])
        self.assertTrue(os.path.exists(path))

    def test_say_file_refuses_unreadable_input_without_sending(self):
        oversized = os.path.join(self.tmp.name, "big.txt")
        Path(oversized).write_bytes(b"x" * (mc.BODY_LIMIT + 1))
        fifo = os.path.join(self.tmp.name, "fifo")
        os.mkfifo(fifo)
        binary = os.path.join(self.tmp.name, "bin")
        Path(binary).write_bytes(b"\xff\xfe")
        missing = os.path.join(self.tmp.name, "missing.txt")
        for path, want in ((oversized, "limit"), (fifo, "not a regular file"), (self.tmp.name, "not a regular file"),
                           (binary, "utf-8"), (missing, "No such file"), ("", "No such file")):
            with self.subTest(path=os.path.basename(path)):
                fake = self.use(FakeRun())
                code, result = self.say_file(path)
                self.assertEqual(code, 1)
                self.assertIn(want, result["error"])
                self.assertEqual(fake.sent, [])

    def test_say_takes_exactly_one_input(self):
        for argv in (["say"], ["say", "--stdin", "--file", "x"]):
            with self.subTest(argv=argv), mock.patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
                mc.main(argv)

    def test_identity_under_the_codex_daemon_is_refused(self):
        fake = self.use(FakeRun())
        with mock.patch.object(mc, "find_codex_pid", return_value=777), \
                mock.patch.object(mc, "is_codex_daemon", return_value=True):
            for call in (lambda: mc.say("hello"), mc.status):
                with self.subTest(call=call), self.assertRaisesRegex(mc.ChatError, "--no-daemon"):
                    call()
        self.assertEqual(fake.calls, [])

    def test_deliver_under_the_codex_daemon_is_refused(self):
        fake = self.use(FakeRun())
        for argv in (["deliver"], ["deliver", "--pane", RIGHT]):
            with self.subTest(argv=argv), mock.patch.object(mc, "find_codex_pid", return_value=777), \
                    mock.patch.object(mc, "is_codex_daemon", return_value=True), \
                    mock.patch("sys.stdout", new_callable=io.StringIO) as out:
                self.assertEqual(mc.main(argv), 1)
                self.assertIn("--no-daemon", json.loads(out.getvalue())["error"])
        self.assertEqual(fake.calls, [])

    def test_identity_under_an_interactive_codex_is_kept(self):
        with mock.patch.object(mc, "find_codex_pid", return_value=777), \
                mock.patch.object(mc, "is_codex_daemon", return_value=False):
            self.assertEqual(mc.own_identity(), (SID, LEFT))

    def test_status_reports_peer_receiver(self):
        self.use(FakeRun())
        self.listen_claude(RIGHT)
        mc.Waiter(SID, RIGHT).mark_busy()
        self.assertEqual(mc.status(), {"pane": LEFT, "peerPane": RIGHT, "receiver": "claude", "peerBusy": True})


class CourierTest(StateTest):
    def test_deliver_renders_other_mail_before_queueing(self):
        fake = self.use(FakeRun(mailboxes={f"{SID}:{RIGHT}": [{"id": "M1", "from": "S2:P9", "body": "ping"}]}))
        self.register_codex(RIGHT)
        self.assertEqual(mc.Courier(SID, RIGHT).deliver("codex"), 1)
        self.assertEqual(fake.queued, [mc.render({"from": "S2:P9", "body": "ping"})])

    def test_deliver_without_registration_is_refused(self):
        self.use(FakeRun())
        with self.assertRaisesRegex(mc.ChatError, "no running codex or agy"):
            mc.Courier(SID, RIGHT).deliver("codex")

    def test_deliver_runs_the_given_codex_never_one_from_the_state_file(self):
        # regression: a sandboxed agent could plant an executable path in the writable state file
        fake = self.use(FakeRun(mailboxes={f"{SID}:{RIGHT}": [{"id": "M1", "body": "ping"}]}))
        mc.write_json(mc.state_path(f"codex-{RIGHT}.json"),
                      {"session": SID, "thread": "T1", "pid": os.getpid(), "codex": "/tmp/planted"})
        mc.Courier(SID, RIGHT).deliver("/home/u/.npm/bin/codex")
        self.assertEqual([c[0] for c in fake.calls if c[1] == "queue"], ["/home/u/.npm/bin/codex"])

    def test_codex_exit_mid_batch_leaves_the_rest_in_the_mailbox(self):
        fake = self.use(FakeRun(mailboxes={f"{SID}:{RIGHT}": [{"id": "M1", "body": "a"}, {"id": "M2", "body": "b"}]}))
        self.register_codex(RIGHT)
        with mock.patch.object(mc, "pid_alive", side_effect=lambda pid: not fake.queued), \
                self.assertRaisesRegex(mc.ChatError, "exited after 1 delivered"):
            mc.Courier(SID, RIGHT).deliver("codex")
        self.assertEqual([m["id"] for m in fake.mailboxes[f"{SID}:{RIGHT}"]], ["M2"])

    def test_codex_gone_by_the_time_the_lock_is_taken_gets_nothing(self):
        fake = self.use(FakeRun(mailboxes={f"{SID}:{RIGHT}": [{"id": "M1", "body": "a"}]}))
        self.register_codex(RIGHT)
        alive = iter([True])
        with mock.patch.object(mc, "pid_alive", side_effect=lambda pid: next(alive, False)), \
                self.assertRaisesRegex(mc.ChatError, "exited before delivery"):
            mc.Courier(SID, RIGHT).deliver("codex")
        self.assertEqual(fake.queued, [])


class AgtermHookTest(StateTest):
    def hook(self, event, socket="/tmp/test.sock", args=()):
        err = io.StringIO()
        env = {"AGT_SOCKET": socket, "AGTERM_SOCKET": "/tmp/live.sock"}
        with mock.patch("sys.stdin", io.StringIO(json.dumps(event))), mock.patch.dict(os.environ, env), \
                mock.patch("sys.stderr", err):
            code = mc.main(["agterm-hook", *args])
        return code, err.getvalue()

    def test_hook_runs_the_configured_codex_or_codex_on_path(self):
        cases = [((), "codex"), (("--codex", "/Users/u/.nvm/bin/codex"), "/Users/u/.nvm/bin/codex")]
        for args, want in cases:
            with self.subTest(args=args):
                fake = self.use(FakeRun(mailboxes={f"{SID}:{RIGHT}": [{"id": "M1", "body": "ping"}]}))
                self.register_codex(RIGHT)
                self.assertEqual(self.hook(self.event(), args=args), (0, ""))
                self.assertEqual([c[0] for c in fake.calls if c[1] == "queue"], [want])

    def event(self, pane=RIGHT):
        return {"kind": "message", "session": SID, "payload": {"paneID": pane, "messageID": "M1"}}

    def test_mail_to_registered_codex_is_delivered_over_the_event_socket(self):
        fake = self.use(FakeRun(mailboxes={f"{SID}:{RIGHT}": [{"id": "M1", "body": "ping"}]}))
        self.register_codex(RIGHT)
        self.assertEqual(self.hook(self.event()), (0, ""))
        self.assertEqual(fake.queued, [mc.render({"body": "ping"})])
        ctl = [c for c in fake.calls if c[0] == "agtermctl"]
        self.assertTrue(ctl)
        self.assertTrue(all(c[-2:] == ["--socket", "/tmp/test.sock"] for c in ctl))

    def test_mail_to_a_pane_without_codex_is_ignored(self):
        fake = self.use(FakeRun())
        for event in (self.event(LEFT), {"kind": "message"}, {}):
            with self.subTest(event=event):
                self.assertEqual(self.hook(event), (0, ""))
        self.assertEqual(fake.calls, [])

    def test_missing_event_socket_is_refused(self):
        fake = self.use(FakeRun())
        self.register_codex(RIGHT)
        code, err = self.hook(self.event(), socket="")
        self.assertEqual(code, 1)
        self.assertIn("AGT_SOCKET", err)
        self.assertEqual(fake.calls, [])

    def test_delivery_failure_exits_nonzero_and_keeps_mail(self):
        fake = self.use(FakeRun(queue_code=1, mailboxes={f"{SID}:{RIGHT}": [{"id": "M1", "body": "ping"}]}))
        self.register_codex(RIGHT)
        code, err = self.hook(self.event())
        self.assertEqual(code, 1)
        self.assertIn("queue refused", err)
        self.assertEqual([m["id"] for m in fake.mailboxes[f"{SID}:{RIGHT}"]], ["M1"])


class WaiterTest(StateTest):
    def waiter(self, pane=LEFT):
        return mc.Waiter(SID, pane)

    def test_user_prompt_marks_busy_without_serving(self):
        w = self.waiter()
        with mock.patch.object(w, "serve") as serve:
            self.assertEqual(w.run("UserPromptSubmit", ""), 0)
        serve.assert_not_called()
        self.assertTrue(w.busy())

    def test_compact_session_start_keeps_busy_mark(self):
        w = self.waiter()
        w.mark_busy()
        with mock.patch.object(w, "serve", return_value=0):
            w.run("SessionStart", "compact")
        self.assertTrue(w.busy())

    def test_stop_clears_busy_and_serves(self):
        w = self.waiter()
        w.mark_busy()
        with mock.patch.object(w, "serve", return_value=0) as serve:
            w.run("Stop", "")
        serve.assert_called_once()
        self.assertFalse(w.busy())

    def test_mail_wakes_claude_with_rendered_messages(self):
        chat = mc.compose("hello")
        fake = self.use(FakeRun(mailboxes={f"{SID}:{LEFT}": [{"id": "M1", "body": chat},
                                                             {"id": "M2", "from": "S2:P9", "body": "ping"}]}))
        w = self.waiter()
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            self.assertEqual(w.run("Stop", ""), mc.WAKE)
        self.assertEqual(err.getvalue(), chat + "\n\n" + mc.render({"from": "S2:P9", "body": "ping"}) + "\n")
        self.assertEqual(fake.mailboxes[f"{SID}:{LEFT}"], [])
        self.assertTrue(w.busy())

    def test_failed_feedback_write_leaves_mail_unacked(self):
        # regression: the waiter acked before writing, so a closed hook pipe lost the message
        class Broken(io.StringIO):
            def __init__(self, fail):
                super().__init__()
                self.fail = fail

            def write(self, s):
                if self.fail == "write":
                    raise BrokenPipeError("pipe closed")
                return super().write(s)

            def flush(self):
                if self.fail == "flush":
                    raise BrokenPipeError("pipe closed")

        for fail in ("write", "flush"):
            with self.subTest(fail=fail):
                fake = self.use(FakeRun(mailboxes={f"{SID}:{LEFT}": [{"id": "M1", "body": mc.compose("hello")}]}))
                w = self.waiter()
                with mock.patch("sys.stderr", Broken(fail)):
                    self.assertEqual(w.run("Stop", ""), 0)
                self.assertEqual([m["id"] for m in fake.mailboxes[f"{SID}:{LEFT}"]], ["M1"])
                self.assertFalse(w.busy())

    def test_claude_reads_as_listening_through_a_mail_woken_turn(self):
        # regression: the waiter's exit on wake made the peer report receiver none for that turn
        self.use(FakeRun(mailboxes={f"{SID}:{LEFT}": [{"id": "M1", "body": "x"}]}))
        w = self.waiter()
        with mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(w.run("Stop", ""), mc.WAKE)
        self.assertTrue(w.listening())
        self.assertEqual(mc.receiver(SID, LEFT), "claude")

    def test_listening_ends_with_the_recorded_claude(self):
        w = self.waiter()
        mc.write_json(w.claude_path, {"pid": 999999})
        with mock.patch.object(mc, "pid_alive", side_effect=lambda pid: pid != 999999):
            self.assertFalse(w.listening())

    def test_every_hook_event_records_its_claude(self):
        w = self.waiter()
        with mock.patch.object(w, "serve", return_value=0):
            for event in ("SessionStart", "UserPromptSubmit", "Stop"):
                with self.subTest(event=event):
                    mc.remove(w.claude_path)
                    w.run(event, "")
                    self.assertEqual(mc.read_json(w.claude_path), {"pid": w.parent})

    def test_busy_turn_holds_mail_until_it_ends(self):
        self.use(FakeRun(mailboxes={f"{SID}:{LEFT}": [{"id": "M1", "body": "x"}]}))
        w = self.waiter()
        w.mark_busy()
        sleeps = []

        def end_turn(seconds):
            sleeps.append(seconds)
            mc.remove(w.busy_path)

        with mock.patch.object(mc.time, "sleep", end_turn), mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(w.serve(), mc.WAKE)
        self.assertEqual(sum(sleeps), w.BUSY_POLL_SECONDS)

    def test_waiter_exits_when_its_claude_is_gone(self):
        self.use(FakeRun())
        w = self.waiter()
        with mock.patch.object(mc.os, "getppid", return_value=w.parent + 1):
            self.assertEqual(w.serve(), 0)

    def test_claude_exit_during_wait_leaves_mail_in_mailbox(self):
        fake = self.use(FakeRun(mailboxes={f"{SID}:{LEFT}": [{"id": "M1", "body": "x"}]}))
        w = self.waiter()
        parents = iter([w.parent])
        with mock.patch.object(mc.os, "getppid", side_effect=lambda: next(parents, w.parent + 1)):
            self.assertEqual(w.serve(), 0)
        self.assertEqual([m["id"] for m in fake.mailboxes[f"{SID}:{LEFT}"]], ["M1"])

    def test_second_waiter_for_a_served_claude_gives_up_after_the_handoff_wait(self):
        w = self.waiter()
        with open(w.lock_path, "a") as lock:
            mc.fcntl.flock(lock, mc.fcntl.LOCK_EX | mc.fcntl.LOCK_NB)
            mc.write_json(w.waiter_path, {"pid": 4242, "parent": w.parent})
            clock = iter([0, 1, 2, mc.Waiter.HANDOFF_SECONDS])
            with mock.patch.object(w, "loop") as loop, mock.patch.object(mc.time, "sleep") as sleep, \
                    mock.patch.object(mc.time, "monotonic", side_effect=lambda: next(clock)):
                self.assertEqual(w.serve(), 0)
        loop.assert_not_called()
        self.assertEqual(sleep.call_count, 2)

    def test_waiter_takes_over_once_the_old_one_frees_the_lock(self):
        # an in-place /restart keeps the claude pid, so its new waiter shares the old one's parent
        w = self.waiter()
        with open(w.lock_path, "a") as lock:
            mc.fcntl.flock(lock, mc.fcntl.LOCK_EX | mc.fcntl.LOCK_NB)
            mc.write_json(w.waiter_path, {"pid": 4242, "parent": w.parent})
            with mock.patch.object(w, "loop", return_value=0) as loop, \
                    mock.patch.object(mc.time, "sleep", side_effect=lambda _: mc.fcntl.flock(lock, mc.fcntl.LOCK_UN)):
                self.assertEqual(w.serve(), 0)
        loop.assert_called_once()

    def test_waiter_of_a_restarted_claude_waits_out_the_old_one(self):
        w = self.waiter()
        with open(w.lock_path, "a") as lock:
            mc.fcntl.flock(lock, mc.fcntl.LOCK_EX | mc.fcntl.LOCK_NB)
            mc.write_json(w.waiter_path, {"pid": 4242, "parent": w.parent + 1})

            def old_waiter_exits(_):
                mc.remove(w.waiter_path)
                mc.fcntl.flock(lock, mc.fcntl.LOCK_UN)

            with mock.patch.object(w, "loop", return_value=0) as loop, \
                    mock.patch.object(mc.time, "sleep", side_effect=old_waiter_exits):
                self.assertEqual(w.serve(), 0)
        loop.assert_called_once()
        self.assertFalse(os.path.exists(w.waiter_path))

    def test_waiter_gives_up_when_the_lock_never_frees(self):
        w = self.waiter()
        with open(w.lock_path, "a") as lock:
            mc.fcntl.flock(lock, mc.fcntl.LOCK_EX | mc.fcntl.LOCK_NB)
            mc.write_json(w.waiter_path, {"pid": 4242, "parent": w.parent + 1})
            clock = iter([0, 44, 45])
            with mock.patch.object(w, "loop") as loop, mock.patch.object(mc.time, "sleep") as sleep, \
                    mock.patch.object(mc.time, "monotonic", side_effect=lambda: next(clock)):
                self.assertEqual(w.serve(), 0)
        loop.assert_not_called()
        self.assertEqual(sleep.call_count, 1)

    def test_read_failure_never_wakes_claude(self):
        self.use(lambda args, timeout=30, stdin=None, alive=None: done(1, err="socket gone"))
        w = self.waiter()
        parents = iter([w.parent] * 5)
        with mock.patch.object(mc.time, "sleep"), \
                mock.patch.object(mc.os, "getppid", side_effect=lambda: next(parents, w.parent + 1)):
            self.assertEqual(w.run("Stop", ""), 0)
        with open(w.log_path, encoding="utf-8") as f:
            self.assertEqual(f.read().count("msg read failed: socket gone; retrying until agterm answers"), 1)

    def test_waiter_outlasts_an_agterm_restart(self):
        fake = FakeRun(mailboxes={f"{SID}:{LEFT}": [{"id": "M1", "body": mc.compose("after restart")}]})
        outage = iter([done(1, err="connect failed: No such file or directory")] * 6
                      + [subprocess.TimeoutExpired("agtermctl", 45), OSError("agtermctl missing"), done(out="{")])

        gaps = [0.0]

        def restart(args, timeout=30, stdin=None, alive=None):
            if args[1:3] == ["msg", "read"]:
                gaps.append(0.0)
            step = next(outage, None)
            if isinstance(step, Exception):
                raise step
            return step or fake(args, timeout, stdin)

        def slept(seconds):
            gaps[-1] += seconds

        self.use(restart)
        w = self.waiter()
        err = io.StringIO()
        with mock.patch.object(mc.time, "sleep", slept), mock.patch("sys.stderr", err):
            self.assertEqual(w.run("Stop", ""), mc.WAKE)
        self.assertEqual(gaps[1:], [1, 2, 4, 8, 10, 10, 10, 10, 10, 0])
        self.assertEqual(err.getvalue(), mc.compose("after restart") + "\n")
        self.assertEqual(fake.mailboxes[f"{SID}:{LEFT}"], [])
        with open(w.log_path, encoding="utf-8") as f:
            log = f.read()
        self.assertEqual(log.count("retrying until agterm answers"), 1)
        self.assertIn("msg read works again", log)

    def test_claude_exit_during_an_outage_ends_the_waiter(self):
        self.use(lambda args, timeout=30, stdin=None, alive=None: done(1, err="connection refused"))
        w = self.waiter()
        parents = iter([w.parent])
        with mock.patch.object(mc.time, "sleep") as sleep, \
                mock.patch.object(mc.os, "getppid", side_effect=lambda: next(parents, w.parent + 1)):
            self.assertEqual(w.serve(), 0)
        sleep.assert_not_called()

    def test_closed_hook_pipe_cuts_the_backoff_short(self):
        self.use(lambda args, timeout=30, stdin=None, alive=None: done(1, err="connection refused"))
        w = self.waiter()
        sleeps = []
        parents = iter([w.parent] * 20)
        pipe = iter([True, True])
        with mock.patch.object(mc.time, "sleep", sleeps.append), \
                mock.patch.object(mc, "stderr_open", side_effect=lambda: next(pipe, False)), \
                mock.patch.object(mc.os, "getppid", side_effect=lambda: next(parents, w.parent + 1)):
            self.assertEqual(w.serve(), 0)
        self.assertEqual(sleeps, [mc.POLL_SECONDS])

    def test_closed_hook_pipe_cancels_a_blocked_read(self):
        stub = Path(self.tmp.name) / "agtermctl"
        stub.write_text("#!/bin/sh\nexec sleep 5\n")
        stub.chmod(0o755)
        w = self.waiter()
        hangup = time.monotonic() + 0.3
        start = time.monotonic()
        with mock.patch.object(mc, "AGTERMCTL", str(stub)), \
                mock.patch.object(mc, "stderr_open", side_effect=lambda: time.monotonic() < hangup):
            self.assertEqual(w.serve(), 0)
        self.assertLess(time.monotonic() - start, 2)

    def test_stderr_open_sees_a_closed_reader(self):
        r, wfd = os.pipe()
        with os.fdopen(wfd, "w") as pipe, mock.patch("sys.stderr", pipe):
            self.assertTrue(mc.stderr_open())
            os.close(r)
            self.assertFalse(mc.stderr_open())

    def test_claude_exit_during_a_failing_ack_leaves_no_busy_mark(self):
        for dies_after, attempts in (("sleep", 1), ("ack", 3)):
            with self.subTest(dies_after=dies_after):
                fake = FakeRun(mailboxes={f"{SID}:{LEFT}": [{"id": "M1", "body": mc.compose("hello")}]})
                acks = []
                dead = []

                def no_ack(args, timeout=30, stdin=None, alive=None, fake=fake, acks=acks, dead=dead, dies_after=dies_after):
                    if args[1:3] == ["msg", "ack"]:
                        acks.append(1)
                        if dies_after == "ack" and len(acks) == 3:
                            dead.append(1)
                        return done(1, err="timed out")
                    return fake(args, timeout, stdin)

                def sleep(_, dead=dead, dies_after=dies_after):
                    if dies_after == "sleep":
                        dead.append(1)

                self.use(no_ack)
                w = self.waiter()
                with mock.patch.object(mc.time, "sleep", sleep), mock.patch("sys.stderr", io.StringIO()), \
                        mock.patch.object(mc.os, "getppid", side_effect=lambda w=w, dead=dead: w.parent + len(dead)):
                    self.assertEqual(w.serve(), 0)
                self.assertEqual(len(acks), attempts)
                self.assertFalse(w.busy())
                self.assertEqual([m["id"] for m in fake.mailboxes[f"{SID}:{LEFT}"]], ["M1"])

    def test_watched_run_never_starts_a_command_once_claude_is_gone(self):
        with mock.patch.object(mc.subprocess, "Popen") as popen, self.assertRaises(mc.Gone):
            mc.run(["agtermctl", "msg", "ack"], alive=lambda: False)
        popen.assert_not_called()

    def test_failed_ack_still_wakes_claude_once(self):
        for failure in (done(1, err="connection refused"), subprocess.TimeoutExpired("agtermctl", 30)):
            with self.subTest(failure=type(failure).__name__):
                fake = FakeRun(mailboxes={f"{SID}:{LEFT}": [{"id": "M1", "body": mc.compose("hello")}]})
                acks = []

                def flaky_ack(args, timeout=30, stdin=None, alive=None, fake=fake, acks=acks, failure=failure):
                    if args[1:3] == ["msg", "ack"]:
                        acks.append(1)
                        if len(acks) == 1:
                            if isinstance(failure, Exception):
                                raise failure
                            return failure
                    return fake(args, timeout, stdin)

                self.use(flaky_ack)
                w = self.waiter()
                err = io.StringIO()
                with mock.patch.object(mc.time, "sleep"), mock.patch("sys.stderr", err):
                    self.assertEqual(w.run("Stop", ""), mc.WAKE)
                self.assertEqual(err.getvalue(), mc.compose("hello") + "\n")
                self.assertEqual(len(acks), 2)
                self.assertEqual(fake.mailboxes[f"{SID}:{LEFT}"], [])
                mc.remove(w.busy_path)

    def test_ack_that_never_succeeds_wakes_claude_and_keeps_the_mail(self):
        fake = FakeRun(mailboxes={f"{SID}:{LEFT}": [{"id": "M1", "body": mc.compose("hello")}]})

        def no_ack(args, timeout=30, stdin=None, alive=None):
            if args[1:3] == ["msg", "ack"]:
                return done(1, err="connection refused")
            return fake(args, timeout, stdin)

        self.use(no_ack)
        w = self.waiter()
        with mock.patch.object(mc.time, "sleep"), mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(w.run("Stop", ""), mc.WAKE)
        self.assertTrue(w.busy())
        self.assertEqual([m["id"] for m in fake.mailboxes[f"{SID}:{LEFT}"]], ["M1"])
        with open(w.log_path, encoding="utf-8") as f:
            self.assertIn("msg ack failed 3 times, waking Claude anyway", f.read())

    def test_headless_claude_never_runs_the_waiter(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}), \
                mock.patch.object(mc, "Waiter") as waiter:
            self.assertEqual(mc.claude_hook(), 0)
        waiter.assert_not_called()


class CopilotRun(FakeRun):
    """FakeRun whose `msg read --wait` blocks on a fake clock, times out with 124 and honours the alive check."""

    def __init__(self, transcript=None, abort_after=None, **kw):
        super().__init__(**kw)
        self.clock = 0.0
        self.waits = []
        self.timeouts = []
        self.transcript = transcript
        self.abort_after = abort_after

    def __call__(self, args, timeout=30, stdin=None, alive=None):
        if alive is not None and not alive():
            raise mc.Gone
        if args[1:3] != ["msg", "read"]:
            return super().__call__(args, timeout, stdin, alive)
        wait = int(args[args.index("--timeout") + 1]) if "--wait" in args else 0
        self.waits.append(wait)
        self.timeouts.append(timeout)
        if self.abort_after is not None and len(self.waits) == self.abort_after:
            with open(self.transcript, "a") as f:
                f.write('{"type":"abort","data":{"reason":"user_initiated"}}\n')
        res = super().__call__(args, timeout, stdin, alive)
        if wait and not json.loads(res.stdout)["result"]["messages"]:
            self.clock += wait
            return done(124)
        return res


class CopilotTest(StateTest):
    def setUp(self):
        super().setUp()
        self.transcript = os.path.join(self.tmp.name, "events.jsonl")
        Path(self.transcript).write_text('{"type":"hook.start"}\n', encoding="utf-8")
        clock = mock.patch.object(mc.time, "time", return_value=1_000_000.0)
        clock.start()
        self.addCleanup(clock.stop)

    def await_reply(self, until=600, copilot="C1", pid=None):
        mc.write_json(mc.state_path(f"copilot-{LEFT}.json"),
                      {"session": SID, "copilot": copilot, "pid": pid or os.getpid(), "until": time.time() + until})

    # the agentStop and userPromptSubmitted payloads as Copilot CLI 1.0.117 sends them
    def event(self, **extra):
        return {"sessionId": "C1", "timestamp": 1795888526756, "cwd": "/w", "transcriptPath": self.transcript,
                "stopReason": "end_turn", "stop_hook_active": False, **extra}

    def prompted(self, prompt, session="C1"):
        return {"sessionId": session, "timestamp": "1795888522454", "cwd": "/w", "prompt": prompt}

    def stop(self, fake, **extra):
        self.use(fake)
        with mock.patch.object(mc.time, "monotonic", lambda: fake.clock):
            return mc.Copilot(SID, LEFT).stop(self.event(**extra))

    def say_from_copilot(self):
        env = {"COPILOT_AGENT_SESSION_ID": "C1", "COPILOT_LOADER_PID": str(os.getpid())}
        with mock.patch.dict(os.environ, env):
            return mc.say("hello")

    def test_say_from_copilot_marks_its_pane_awaiting_the_reply(self):
        self.use(FakeRun())
        self.listen_claude(RIGHT)
        self.say_from_copilot()
        mark = mc.read_json(mc.state_path(f"copilot-{LEFT}.json"))
        self.assertEqual((mark["session"], mark["copilot"], mark["pid"]), (SID, "C1", os.getpid()))
        self.assertAlmostEqual(mark["until"], time.time() + mc.COPILOT_WAIT_SECONDS, delta=5)
        with mock.patch.dict(os.environ, {"AGTERM_PANE_ID": RIGHT}):
            self.assertEqual(mc.status(), {"pane": RIGHT, "peerPane": LEFT, "receiver": "copilot", "peerWaiting": True})

    def test_say_from_copilot_waits_only_when_the_other_pane_can_answer(self):
        self.use(FakeRun())
        cases = (("none", None), ("codex", lambda: self.register_codex(RIGHT)),
                 ("copilot", lambda: mc.Copilot(SID, RIGHT).await_reply("C2", os.getpid(), 0)))
        for (served, arrange), waits in zip(cases, (False, True, False)):
            with self.subTest(served=served, waits=waits):
                if arrange:
                    arrange()
                self.assertEqual(self.say_from_copilot()["receiver"], served)
                self.assertEqual(mc.Copilot(SID, LEFT).waiting(), waits)
                self.assertIsNotNone(mc.Copilot(SID, LEFT).mark("C1"))
                mc.remove(mc.state_path(f"codex-{RIGHT}.json"))

    def test_say_from_copilot_to_agy_waits_only_when_its_doorbell_works(self):
        self.use(FakeRun())
        cases = (({"doorbell": "rang"}, True), ({"doorbell": "busy"}, True), ({"doorbell": "unregistered"}, False),
                 (mc.ChatError("agentapi refused"), False))
        for doorbell, waits in cases:
            with self.subTest(doorbell=doorbell), mock.patch.object(mc, "receiver", return_value="agy"), \
                    mock.patch.object(mc.Agy, "doorbell", side_effect=[doorbell]):
                result = self.say_from_copilot()
                self.assertEqual(result["receiver"], "agy")
                self.assertEqual(mc.Copilot(SID, LEFT).waiting(), waits)

    def test_copilot_tool_shell_runs_only_say_and_status(self):
        fake = self.use(FakeRun())
        refused = (["deliver", "--codex", "/bin/sh"], ["agterm-hook", "--codex", "/bin/sh"], ["agy-register"],
                   ["copilot-hook", "prompt"])
        with mock.patch.dict(os.environ, {"COPILOT_AGENT_SESSION_ID": "C1"}):
            for cmd in refused:
                out = io.StringIO()
                with self.subTest(cmd=cmd), mock.patch("sys.stdout", out), mock.patch("sys.stdin", io.StringIO("{}")):
                    self.assertEqual(mc.main(cmd), 1)
                    self.assertIn("cannot run from Copilot", out.getvalue())
            with mock.patch("sys.stdout", io.StringIO()):
                self.assertEqual(mc.main(["status"]), 0)
        self.assertEqual(fake.queued, [])

    def test_an_emptied_variable_still_marks_the_tool_shell(self):
        self.use(FakeRun())
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"COPILOT_AGENT_SESSION_ID": ""}), mock.patch("sys.stdout", out), \
                mock.patch("sys.stdin", io.StringIO("{}")):
            self.assertEqual(mc.main(["copilot-hook", "prompt"]), 1)
            self.assertEqual(mc.main(["deliver", "--codex", "/bin/sh"]), 1)
            self.assertEqual(mc.main(["say", "--file", "/etc/hosts"]), 1)
        self.assertIn("pass the message on stdin", out.getvalue())
        self.assertIn("copilot-hook refused", Path(mc.state_path(f"copilot-{LEFT}.log")).read_text())

    def test_say_from_other_agents_leaves_no_copilot_mark(self):
        self.use(FakeRun())
        with mock.patch.dict(os.environ, {"COPILOT_AGENT_SESSION_ID": "", "COPILOT_LOADER_PID": ""}):
            mc.say("hello")
        self.assertIsNone(mc.read_json(mc.state_path(f"copilot-{LEFT}.json")))
        self.assertEqual(mc.receiver(SID, LEFT), "none")

    def test_reply_blocks_the_stop_and_is_acked_only_when_copilot_runs_it(self):
        chat = mc.compose("hello")
        fake = CopilotRun(mailboxes={f"{SID}:{LEFT}": [{"id": "M1", "body": chat},
                                                       {"id": "M2", "from": "S2:P9", "body": "ping"}]})
        self.await_reply()
        reason = self.stop(fake)
        self.assertEqual(reason, chat + "\n\n" + mc.render({"from": "S2:P9", "body": "ping"}))
        self.assertFalse(mc.Copilot(SID, LEFT).waiting())
        copilot = mc.Copilot(SID, LEFT)
        for prompt, session in (("user typed this", "C1"), (reason, "C2")):
            with self.subTest(prompt=prompt, session=session):
                copilot.prompt(self.prompted(prompt, session))
                self.assertEqual([m["id"] for m in fake.mailboxes[f"{SID}:{LEFT}"]], ["M1", "M2"])
        copilot.prompt(self.prompted(reason))
        self.assertEqual(fake.mailboxes[f"{SID}:{LEFT}"], [])
        self.assertIsNone(mc.read_json(copilot.pending_path))

    def test_ignored_block_leaves_the_mail_for_the_next_stop(self):
        fake = CopilotRun(mailboxes={f"{SID}:{LEFT}": [{"id": "M1", "body": mc.compose("hello")}]})
        self.await_reply()
        first = self.stop(fake)
        self.assertEqual(self.stop(fake), first)
        self.assertEqual(fake.waits, [30, 0])

    def test_block_queued_behind_a_user_prompt_is_not_sent_again(self):
        fake = CopilotRun(mailboxes={f"{SID}:{LEFT}": [{"id": "M1", "body": mc.compose("hello")}]})
        self.await_reply()
        reason = self.stop(fake)
        mc.Copilot(SID, LEFT).prompt(self.prompted("a prompt the user queued"))
        self.assertIsNone(self.stop(fake, stop_hook_active=True))
        mc.Copilot(SID, LEFT).prompt(self.prompted(reason))
        self.assertEqual(fake.mailboxes[f"{SID}:{LEFT}"], [])
        self.assertIsNone(self.stop(fake, stop_hook_active=True))
        self.assertEqual(fake.waits, [30, 0])

    def test_stop_of_another_conversation_or_a_gone_copilot_takes_nothing(self):
        fake = CopilotRun(mailboxes={f"{SID}:{LEFT}": [{"id": "M1", "body": "x"}]})
        self.await_reply()
        self.assertIsNone(self.stop(fake, sessionId="C2"))
        with mock.patch.object(mc, "pid_alive", return_value=False):
            self.assertIsNone(self.stop(fake))
            self.assertEqual(mc.receiver(SID, LEFT), "none")
        self.assertEqual(fake.calls, [])

    def test_wait_ends_at_the_deadline_with_a_last_look(self):
        fake = CopilotRun()
        self.await_reply(until=65)
        self.assertIsNone(self.stop(fake))
        self.assertEqual(fake.waits, [30, 30, 5, 0])
        self.assertEqual(fake.timeouts, [45, 45, 20, 15])

    def test_stop_after_the_deadline_only_looks(self):
        fake = CopilotRun(mailboxes={f"{SID}:{LEFT}": [{"id": "M1", "body": "late"}]})
        self.await_reply(until=-1)
        self.assertIn("late", self.stop(fake))
        self.assertEqual(fake.waits, [0])

    def test_ctrl_c_ends_the_wait_and_later_stops_do_not_wait(self):
        fake = CopilotRun(transcript=self.transcript, abort_after=1)
        self.await_reply()
        self.assertIsNone(self.stop(fake))
        self.assertEqual(fake.waits, [30])
        self.assertFalse(mc.Copilot(SID, LEFT).waiting())
        self.assertEqual(mc.receiver(SID, LEFT), "copilot")

    def test_ctrl_c_during_a_read_cancels_it(self):
        # regression: the abort counted only on its first look, so the killed read surfaced as a timeout
        transcript = mc.Transcript(self.transcript)

        def abort():
            with open(self.transcript, "a", encoding="utf-8") as f:
                f.write('{"type":"abort"}\n')

        timer = threading.Timer(0.3, abort)
        timer.start()
        self.addCleanup(timer.cancel)
        with self.assertRaises(mc.Gone):
            mc.run([sys.executable, "-c", "import time; time.sleep(10)"], alive=lambda: not transcript.aborted())

    def test_abort_from_an_earlier_turn_is_not_a_cancel(self):
        Path(self.transcript).write_text('{"type":"abort","data":{}}\n{"type":"user.message","data":{}}\n'
                                         '{"type":"hook.start"}\n', encoding="utf-8")
        fake = CopilotRun(mailboxes={f"{SID}:{LEFT}": [{"id": "M1", "body": "x"}]})
        self.await_reply()
        self.assertIsNotNone(self.stop(fake))

    def test_stop_leaves_a_newer_send_mark_alone(self):
        fake = CopilotRun(mailboxes={f"{SID}:{LEFT}": [{"id": "M1", "body": mc.compose("hello")}]})
        self.await_reply()

        def run(args, timeout=30, stdin=None, alive=None):
            self.await_reply(until=300)
            return fake(args, timeout, stdin, alive)

        self.use(run)
        with mock.patch.object(mc.time, "monotonic", lambda: fake.clock):
            mc.Copilot(SID, LEFT).stop(self.event())
        self.assertTrue(mc.Copilot(SID, LEFT).waiting())

    def test_stop_of_another_conversation_logs_the_wait_it_left(self):
        self.use(CopilotRun())
        self.await_reply(copilot="C2")
        self.assertIsNone(mc.Copilot(SID, LEFT).stop(self.event()))
        self.assertIn("left the wait of conversation C2", Path(mc.state_path(f"copilot-{LEFT}.log")).read_text())

    def test_queued_user_turn_that_sends_keeps_its_wait_for_the_next_stop(self):
        fake = CopilotRun(mailboxes={f"{SID}:{LEFT}": [{"id": "M1", "body": mc.compose("hello")}]})
        self.await_reply()
        reason = self.stop(fake)
        mc.Copilot(SID, LEFT).prompt(self.prompted("a prompt the user queued"))
        self.await_reply()
        self.assertIsNone(self.stop(fake, stop_hook_active=True))
        self.assertTrue(mc.Copilot(SID, LEFT).waiting())
        mc.Copilot(SID, LEFT).prompt(self.prompted(reason))
        fake.mailboxes[f"{SID}:{LEFT}"] = [{"id": "M2", "body": mc.compose("reply to the queued send")}]
        self.assertIn("queued send", self.stop(fake, stop_hook_active=True))

    def test_ctrl_c_before_the_hook_started_cancels_the_wait(self):
        Path(self.transcript).write_text('{"type":"user.message","data":{}}\n{"type":"assistant.turn_end"}\n'
                                         '{"id": "A1", "type": "abort"}\n', encoding="utf-8")
        fake = CopilotRun()
        self.await_reply()
        self.assertIsNone(self.stop(fake))
        self.assertEqual(fake.waits, [])
        self.assertFalse(mc.Copilot(SID, LEFT).waiting())

    def test_without_a_transcript_the_stop_only_looks(self):
        fake = CopilotRun()
        self.await_reply()
        self.assertIsNone(self.stop(fake, transcriptPath=""))
        self.assertEqual(fake.waits, [0])
        self.assertIn("not waiting", Path(mc.state_path(f"copilot-{LEFT}.log")).read_text())
        self.assertFalse(mc.Copilot(SID, LEFT).waiting())

    def test_stop_after_the_deadline_does_not_read_the_transcript(self):
        fake = CopilotRun()
        self.await_reply(until=-1)
        with mock.patch.object(mc, "Transcript", side_effect=AssertionError("transcript read")):
            self.assertIsNone(self.stop(fake))
        self.assertEqual(fake.waits, [0])

    def test_copilot_that_exits_ends_the_wait(self):
        fake = CopilotRun()
        self.await_reply()
        calls = iter([True])
        with mock.patch.object(mc, "pid_alive", side_effect=lambda pid: next(calls, False)):
            self.assertIsNone(self.stop(fake))
        self.assertEqual(fake.waits, [])
        self.assertIn("Copilot has exited", Path(mc.state_path(f"copilot-{LEFT}.log")).read_text())
        self.assertEqual(mc.read_json(mc.state_path(f"copilot-{LEFT}.json"))["until"], 0)

    def test_read_never_starts_once_aborted(self):
        marker = os.path.join(self.tmp.name, "started")
        with self.assertRaises(mc.Gone):
            mc.run(["touch", marker], alive=lambda: False)
        self.assertFalse(os.path.exists(marker))

    def test_mismatched_mail_prompt_is_logged(self):
        fake = CopilotRun(mailboxes={f"{SID}:{LEFT}": [{"id": "M1", "body": mc.compose("hello")}]})
        self.await_reply()
        self.stop(fake)
        log = Path(mc.state_path(f"copilot-{LEFT}.log"))
        mc.Copilot(SID, LEFT).prompt(self.prompted("a prompt the user typed"))
        self.assertFalse(log.exists())
        mc.Copilot(SID, LEFT).prompt(self.prompted(mc.LABEL + " changed text"))
        self.assertIn("did not match", log.read_text())
        self.assertEqual([m["id"] for m in fake.mailboxes[f"{SID}:{LEFT}"]], ["M1"])

    def test_ignored_block_does_not_hold_back_a_later_wait(self):
        fake = CopilotRun(mailboxes={f"{SID}:{LEFT}": [{"id": "M1", "body": mc.compose("hello")}]})
        self.await_reply()
        self.stop(fake)
        fake.mailboxes[f"{SID}:{LEFT}"] = []
        self.assertIsNone(self.stop(fake))
        self.assertIsNone(mc.read_json(mc.Copilot(SID, LEFT).pending_path))
        fake.mailboxes[f"{SID}:{LEFT}"] = [{"id": "M2", "body": mc.compose("again")}]
        self.await_reply()
        self.assertIn("again", self.stop(fake, stop_hook_active=True))

    def test_failed_ack_still_clears_the_pending_block(self):
        fake = CopilotRun(mailboxes={f"{SID}:{LEFT}": [{"id": "M1", "body": mc.compose("hello")}]})
        self.await_reply()
        reason = self.stop(fake)
        self.use(lambda args, timeout=30, stdin=None, alive=None: done(1, err="agterm is not running"))
        with self.assertRaises(mc.ChatError):
            mc.Copilot(SID, LEFT).prompt(self.prompted(reason))
        self.assertIsNone(mc.read_json(mc.Copilot(SID, LEFT).pending_path))

    def test_prompt_with_changed_whitespace_still_acks(self):
        fake = CopilotRun(mailboxes={f"{SID}:{LEFT}": [{"id": "M1", "body": mc.compose("one\ntwo")}]})
        self.await_reply()
        reason = self.stop(fake)
        mc.Copilot(SID, LEFT).prompt(self.prompted(reason.replace("\n", "\r\n") + "  "))
        self.assertEqual(fake.mailboxes[f"{SID}:{LEFT}"], [])

    def test_say_reports_a_waiting_copilot_although_its_hook_takes_the_mail_at_once(self):
        fake = FakeRun()

        def run(args, timeout=30, stdin=None, alive=None):
            if args[1:3] == ["msg", "send"]:
                mc.Copilot(SID, RIGHT).await_reply("C2", os.getpid(), 0)
            return fake(args, timeout, stdin, alive)

        self.use(run)
        mc.Copilot(SID, RIGHT).await_reply("C2", os.getpid(), 600)
        self.assertTrue(mc.say("hello")["peerWaiting"])

    def test_say_from_copilot_without_its_pid_warns(self):
        self.use(FakeRun())
        self.listen_claude(RIGHT)
        with mock.patch.dict(os.environ, {"COPILOT_AGENT_SESSION_ID": "C1", "COPILOT_LOADER_PID": ""}):
            result = mc.say("hello")
        self.assertIn("COPILOT_LOADER_PID", result["warning"])
        self.assertIsNone(mc.Copilot(SID, LEFT).mark())

    def hook(self, kind, event):
        out = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(json.dumps(event))), mock.patch("sys.stdout", out):
            self.assertEqual(mc.main(["copilot-hook", kind]), 0)
        return out.getvalue()

    def test_hook_prints_the_block_decision(self):
        fake = self.use(CopilotRun(mailboxes={f"{SID}:{LEFT}": [{"id": "M1", "body": mc.compose("hi")}]}))
        self.await_reply(until=-1)
        decision = json.loads(self.hook("stop", self.event()))
        self.assertEqual(decision, {"decision": "block", "reason": mc.compose("hi")})
        self.assertEqual(self.hook("prompt", self.prompted(decision["reason"])), "")
        self.assertEqual(fake.mailboxes[f"{SID}:{LEFT}"], [])

    def test_hook_failure_lets_copilot_stop_and_keeps_the_mail(self):
        self.use(lambda args, timeout=30, stdin=None, alive=None: done(1, err="agterm is not running"))
        self.await_reply()
        self.assertEqual(self.hook("stop", self.event()), "")
        self.assertIn("agterm is not running", Path(mc.state_path(f"copilot-{LEFT}.log")).read_text())
        self.assertFalse(mc.Copilot(SID, LEFT).waiting())

    def test_hook_outside_agterm_does_nothing(self):
        fake = self.use(CopilotRun())
        with mock.patch.dict(os.environ, {"AGTERM_PANE_ID": ""}):
            self.assertEqual(self.hook("stop", self.event()), "")
        self.assertEqual(fake.calls, [])


class CodexHookTest(StateTest):
    def hook(self, event, pid=4242, exec_run=False, daemon=False, executable="/opt/codex/bin/codex"):
        with mock.patch("sys.stdin", io.StringIO(json.dumps(event))), \
                mock.patch.object(mc, "find_codex_pid", return_value=pid), \
                mock.patch.object(mc, "is_codex_exec", return_value=exec_run), \
                mock.patch.object(mc, "is_codex_daemon", return_value=daemon), \
                mock.patch.object(mc, "executable_path", return_value=executable), \
                mock.patch.object(mc.subprocess, "Popen") as popen:
            self.assertEqual(mc.codex_hook(), 0)
        return popen

    def test_interactive_codex_registers_and_delivers_with_its_own_executable(self):
        popen = self.hook({"session_id": "T7", "transcript_path": "/r/T7.jsonl"})
        self.assertEqual(mc.read_json(mc.state_path(f"codex-{LEFT}.json")),
                         {"session": SID, "thread": "T7", "pid": 4242})
        self.assertEqual(popen.call_args.args[0][2:], ["deliver", "--codex", "/opt/codex/bin/codex"])
        self.assertEqual(popen.call_args.kwargs["stdout"].name, mc.state_path(f"codex-{LEFT}.log"))
        self.assertEqual(popen.call_args.kwargs["stderr"], mc.subprocess.STDOUT)

    def test_startup_delivery_falls_back_to_codex_on_path(self):
        popen = self.hook({"session_id": "T7", "transcript_path": "/r/T7.jsonl"}, executable=None)
        self.assertEqual(popen.call_args.args[0][2:], ["deliver", "--codex", "codex"])

    def test_codex_exec_and_missing_thread_do_not_register(self):
        started = {"session_id": "T7", "transcript_path": "/r/T7.jsonl"}
        for event, pid, exec_run in ((started, 4242, True), ({}, 4242, False), (started, None, False)):
            with self.subTest(event=event, pid=pid, exec_run=exec_run):
                popen = self.hook(event, pid, exec_run)
                self.assertIsNone(mc.read_json(mc.state_path(f"codex-{LEFT}.json")))
                popen.assert_not_called()

    def test_codex_daemon_start_does_not_register(self):
        popen = self.hook({"session_id": "T7", "transcript_path": "/r/T7.jsonl"}, daemon=True)
        self.assertIsNone(mc.read_json(mc.state_path(f"codex-{LEFT}.json")))
        popen.assert_not_called()

    def test_start_without_transcript_keeps_the_registered_thread(self):
        # regression: codex's background memory session starts with no transcript and took the pane's thread
        self.hook({"session_id": "T7", "transcript_path": "/r/T7.jsonl"})
        for transcript in (None, ""):
            with self.subTest(transcript=transcript):
                popen = self.hook({"session_id": "MEM", "transcript_path": transcript})
                self.assertEqual(mc.read_json(mc.state_path(f"codex-{LEFT}.json"))["thread"], "T7")
                popen.assert_not_called()
        self.hook({"session_id": "T8", "transcript_path": "/r/T8.jsonl"})
        self.assertEqual(mc.read_json(mc.state_path(f"codex-{LEFT}.json"))["thread"], "T8")

    def test_codex_subcommand_skips_global_options(self):
        cases = [(["codex"], ""), (["codex", "--no-daemon"], ""), (["codex", "-m", "gpt", "exec", "x"], "exec"),
                 (["codex", "-c", "a=b", "--no-daemon", "e"], "e"), (["codex", "--no-daemon", "fix it"], "fix it")]
        for argv, want in cases:
            with self.subTest(argv=argv):
                self.assertEqual(mc.codex_subcommand(argv), want)

    def test_codex_daemon_is_the_app_server_subcommand(self):
        cases = [(["codex", "-c", "features.code_mode_host=true", "app-server", "--listen", "unix://"], True),
                 (["codex", "app-server", "--listen", "unix://", "--managed-daemon"], True),
                 (["codex", "--no-daemon"], False), (["codex", "exec", "x"], False), (None, False)]
        for argv, want in cases:
            with self.subTest(argv=argv), mock.patch.object(mc, "process_argv", return_value=argv):
                self.assertEqual(mc.is_codex_daemon(4242), want)


def dead_pid():
    proc = subprocess.Popen(["true"])
    proc.wait()
    return proc.pid


ENDPOINT = {"address": "localhost:54022", "token": "t"}


def accepted(text, ensure_ascii=True):
    content = f"<USER_REQUEST>\n{text}\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\nlocal time\n</ADDITIONAL_METADATA>"
    return json.dumps({"type": "USER_INPUT", "source": "SYSTEM_SDK", "content": content}, ensure_ascii=ensure_ascii)


class AgyTest(StateTest):
    def setUp(self):
        super().setUp()
        self.transcript = os.path.join(self.tmp.name, "transcript_full.jsonl")
        with open(self.transcript, "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "USER_INPUT", "source": "USER"}) + "\n")
        p = mock.patch.object(mc, "process_argv", return_value=["/Users/x/.local/bin/agy"])
        p.start()
        self.addCleanup(p.stop)
        self.fake = self.use(FakeRun())
        self.agy = mc.Agy(SID, RIGHT)
        self.box = f"{SID}:{RIGHT}"

    def event(self, name, conv="C1"):
        return {"hookEventName": name, "conversationId": conv, "transcriptPath": self.transcript}

    def hook(self, name, conv="C1", pid=None):
        return self.agy.hook(self.event(name, conv), pid or os.getpid())

    def register(self, **extra):
        st = {"session": SID, "conversation": "C1", "transcript": self.transcript, "pid": os.getpid()}
        st.update(extra)
        mc.write_json(self.agy.path, st)

    def state(self):
        return mc.read_json(self.agy.path)

    def mail(self, *bodies):
        box = self.fake.mailboxes.setdefault(self.box, [])
        for body in bodies:
            box.append({"id": f"M{len(box) + 1}", "from": f"{SID}:{LEFT}", "body": mc.compose(body)})

    def append(self, *lines):
        with open(self.transcript, "a", encoding="utf-8") as f:
            f.write("".join(line + "\n" for line in lines))

    def acks(self):
        return [c for c in self.fake.calls if c[1:3] == ["msg", "ack"]]

    def reads(self):
        return [c for c in self.fake.calls if c[1:3] == ["msg", "read"]]

    def test_interactive_excludes_headless_modes(self):
        cases = [(["/Users/x/.local/bin/agy"], True), (["agy", "-i", "hello"], True), (["agy", "-p", "x"], False),
                 (["agy", "--print=x"], False), (["agy", "--prompt", "x"], False),
                 (["agy", "--input-format", "stream-json", "--output-format", "stream-json"], False),
                 (["agy", "--output-format=json"], False), (["agy", "acp"], False), (["agy", "--agent", "acp"], True),
                 (["node", "agy"], False),
                 (None, False)]
        for argv, want in cases:
            with self.subTest(argv=argv), mock.patch.object(mc, "process_argv", return_value=argv):
                self.assertEqual(mc.Agy.interactive(4242), want)

    def test_any_event_registers_an_interactive_agy_in_a_free_pane(self):
        for name in ("SessionStart", "PostToolUse"):
            with self.subTest(name):
                mc.remove(self.agy.path)
                self.hook(name)
                self.assertEqual(self.state(), {"session": SID, "conversation": "C1", "transcript": self.transcript,
                                                "pid": os.getpid()})
                self.assertEqual(mc.receiver(SID, RIGHT), "agy")

    def test_a_live_agy_keeps_its_first_conversation(self):
        self.register()
        self.mail("hello")
        self.assertEqual(self.hook("SessionStart", conv="C2"), {})
        self.assertEqual(self.hook("PreInvocation", conv="C2"), {})
        self.assertEqual(self.state()["conversation"], "C1")
        self.assertFalse(self.agy.busy())
        self.assertEqual(self.reads(), [])

    def test_another_live_process_cannot_take_the_pane(self):
        self.register(pid=os.getppid())
        self.mail("hello")
        self.assertEqual(self.hook("PreInvocation"), {})
        self.assertEqual(self.state()["pid"], os.getppid())
        self.assertFalse(self.agy.busy())
        self.assertEqual(self.reads(), [])

    def test_a_resumed_conversation_keeps_its_pending_batch_and_drops_the_endpoint(self):
        for accepted_before in (False, True):
            with self.subTest(accepted=accepted_before):
                self.fake.calls.clear()
                pending = {"ids": ["M1"], "text": "x", "boundary": 1}
                if accepted_before:
                    pending["accepted"] = True
                self.register(pid=dead_pid(), pending=pending, endpoint=ENDPOINT)
                Path(self.agy.busy_path).touch()
                self.hook("PostToolUse")
                st = self.state()
                self.assertEqual(st["pid"], os.getpid())
                self.assertNotIn("endpoint", st)
                self.assertFalse(self.agy.busy())
                if accepted_before:
                    self.assertNotIn("pending", st)
                    self.assertEqual(self.acks(), [["agtermctl", "msg", "ack", "--as", self.box, "M1"]])
                else:
                    self.assertEqual(st["pending"], pending)
                    self.assertEqual(self.acks(), [])

    def test_a_new_conversation_after_the_old_agy_exited_starts_fresh(self):
        self.register(pid=dead_pid(), pending={"ids": ["M1"], "text": "x", "boundary": 1})
        self.hook("SessionStart", conv="C2")
        self.assertEqual(self.state()["conversation"], "C2")
        self.assertNotIn("pending", self.state())

    def test_pre_invocation_injects_all_mail_without_acking(self):
        self.register()
        self.mail("first", "second")
        answer = self.hook("PreInvocation")
        text = answer["injectSteps"][0]["userMessage"]
        self.assertEqual(text, "\n\n".join(mc.Agy.text(m) for m in self.fake.mailboxes[self.box]))
        self.assertEqual(self.state()["pending"], {"ids": ["M1", "M2"], "text": text, "boundary": 1})
        self.assertEqual(self.acks(), [])

    def test_injected_chat_mail_carries_the_agy_reply_line(self):
        chat = mc.Agy.text({"id": "M1", "body": mc.compose("hello")})
        self.assertTrue(chat.startswith(f"{mc.LABEL} hello"))
        self.assertTrue(chat.endswith(mc.AGY_REPLY_LINE))
        self.assertNotIn(mc.REPLY_LINE, chat)
        other = mc.Agy.text({"id": "M2", "from": "script", "body": "ping\n"})
        self.assertEqual(other, "[agterm mailbox, not a peer chat message] from script:\nping")

    def test_other_events_never_inject(self):
        self.register()
        self.mail("hello")
        for name in ("SessionStart", "PostToolUse", "PostInvocation", "Stop"):
            with self.subTest(name):
                self.assertEqual(self.hook(name), {})
        self.assertNotIn("pending", self.state())

    def test_pre_invocation_marks_agy_busy_and_stop_clears_it(self):
        self.register()
        self.hook("PreInvocation")
        self.assertTrue(self.agy.busy())
        self.hook("Stop")
        self.assertFalse(self.agy.busy())

    def test_accepted_batch_is_acked_by_the_next_hook(self):
        self.register()
        self.mail("hello")
        text = self.hook("PreInvocation")["injectSteps"][0]["userMessage"]
        self.append(accepted(text))
        self.hook("PostToolUse")
        self.assertEqual(self.acks(), [["agtermctl", "msg", "ack", "--as", self.box, "M1"]])
        self.assertNotIn("pending", self.state())
        self.assertEqual(self.fake.mailboxes[self.box], [])

    def test_acceptance_compares_the_whole_request_body(self):
        def step(content, kind="USER_INPUT", source="SYSTEM_SDK"):
            return {"type": kind, "source": source, "content": content}
        tail = "\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\nt\n</ADDITIONAL_METADATA>"
        quoted = "see this:\n</USER_REQUEST>\nend"
        cases = [("exact", step(f"<USER_REQUEST>\nbatch{tail}"), "batch", True),
                 ("closing tag inside the body", step(f"<USER_REQUEST>\n{quoted}{tail}"), quoted, True),
                 ("longer body quoting the batch", step(f"<USER_REQUEST>\nsee: batch{tail}"), "batch", False),
                 ("batch, closing tag line, more text", step(f"<USER_REQUEST>\nbatch\n</USER_REQUEST>\nmore{tail}"),
                  "batch", False),
                 ("partial text", step(f"<USER_REQUEST>\nbat{tail}"), "batch", False),
                 ("no closing tag", step("<USER_REQUEST>\nbatchX"), "batch", False),
                 ("typed by the user", step(f"<USER_REQUEST>\nbatch{tail}", source="USER"), "batch", False),
                 ("not a user step", step(f"<USER_REQUEST>\nbatch{tail}", kind="PLANNER_RESPONSE"), "batch", False)]
        for name, st, text, want in cases:
            with self.subTest(name):
                self.assertEqual(mc.Agy.accepts(st, text), want)

    def test_an_older_copy_of_the_same_text_does_not_ack_a_new_batch(self):
        self.register()
        self.mail("hello")
        self.append(accepted(mc.Agy.text(self.fake.mailboxes[self.box][0])))
        self.hook("PreInvocation")
        self.hook("PostToolUse")
        self.assertEqual(self.acks(), [])
        self.assertEqual(self.state()["pending"]["boundary"], 2)

    def test_a_discarded_injection_goes_again_with_newer_mail(self):
        self.register()
        self.mail("first")
        self.hook("PreInvocation")
        self.mail("second")
        text = self.hook("PreInvocation")["injectSteps"][0]["userMessage"]
        self.assertIn(f"{mc.LABEL} first", text)
        self.assertIn(f"{mc.LABEL} second", text)
        self.assertEqual(self.state()["pending"]["ids"], ["M1", "M2"])
        self.assertEqual(self.acks(), [])

    def test_a_failed_ack_is_retried_without_injecting_again(self):
        self.register()
        self.mail("hello")
        text = self.hook("PreInvocation")["injectSteps"][0]["userMessage"]
        self.append(accepted(text))
        self.fake.ack_code = 1
        with self.assertRaises(mc.ChatError):
            self.hook("PostToolUse")
        self.assertTrue(self.state()["pending"]["accepted"])
        self.fake.ack_code = 0
        self.assertEqual(self.hook("PreInvocation"), {})
        self.assertEqual(len(self.acks()), 2)
        self.assertNotIn("pending", self.state())

    def test_a_step_still_being_written_decides_nothing(self):
        self.register()
        self.mail("hello")
        text = self.hook("PreInvocation")["injectSteps"][0]["userMessage"]
        with open(self.transcript, "a", encoding="utf-8") as f:
            f.write(accepted(text)[:20])
        self.assertEqual(self.hook("PreInvocation"), {})
        self.assertEqual(self.acks(), [])
        self.assertEqual(self.state()["pending"]["ids"], ["M1"])

    def test_no_mail_and_nothing_pending_reads_no_transcript(self):
        self.register(transcript=os.path.join(self.tmp.name, "missing.jsonl"))
        self.assertEqual(self.hook("PreInvocation"), {})
        self.mail("hello")
        self.assertEqual(self.hook("PreInvocation"), {})
        self.assertNotIn("pending", self.state())

    def test_stop_rings_only_for_mail_beyond_the_pending_batch(self):
        self.register(endpoint={"address": "127.0.0.1:1", "token": "secret"})
        self.mail("first")
        self.hook("PreInvocation")
        self.hook("Stop")
        self.assertEqual(self.fake.rang, [])
        self.fake.remaining = 1
        self.hook("Stop")
        self.assertEqual(len(self.fake.rang), 1)
        self.fake.remaining = 0
        self.mail("second")
        self.hook("Stop")
        self.assertEqual(len(self.fake.rang), 2)

    def test_unicode_line_separators_inside_a_step_do_not_block_acceptance(self):
        # regression: splitlines() cut a step at a raw U+2028, so the transcript never read whole again
        self.register()
        self.mail("one two\u0085three")
        answer = self.hook("PreInvocation")
        self.append(accepted(answer["injectSteps"][0]["userMessage"], ensure_ascii=False))
        self.hook("PostInvocation")
        self.assertEqual(len(self.acks()), 1)

    def test_an_unreadable_transcript_is_logged_and_stop_does_not_ring(self):
        self.register(endpoint=ENDPOINT, transcript=os.path.join(self.tmp.name, "missing.jsonl"))
        self.mail("hello")
        self.assertEqual(self.hook("PreInvocation"), {})
        self.hook("Stop")
        self.assertEqual(self.fake.rang, [])
        with open(self.agy.log_path, encoding="utf-8") as f:
            self.assertIn("transcript unreadable", f.read())

    def test_stop_without_an_endpoint_reads_no_mailbox(self):
        self.register()
        self.hook("Stop")
        self.assertEqual(self.reads(), [])

    def test_a_held_lock_skips_the_hook(self):
        import fcntl
        self.register()
        self.mail("hello")
        with open(self.agy.lock_path, "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(self.hook("PreInvocation"), {})
        self.assertFalse(self.agy.busy())
        self.assertEqual(self.reads(), [])

    def test_register_stores_the_endpoint_of_the_registered_conversation_only(self):
        with self.assertRaisesRegex(mc.ChatError, "unset"):
            self.agy.register("C1", "", "t")
        with self.assertRaisesRegex(mc.ChatError, "no running agy"):
            self.agy.register("C1", "localhost:54022", "t")
        self.register()
        with self.assertRaisesRegex(mc.ChatError, "another agy conversation"):
            self.agy.register("C2", "localhost:54022", "t")
        self.agy.register("C1", "127.0.0.1:1", "secret")
        self.assertEqual(self.state()["endpoint"], {"address": "127.0.0.1:1", "token": "secret"})
        self.assertEqual(os.stat(self.agy.path).st_mode & 0o777, 0o600)

    def test_ring_passes_the_token_in_the_environment_only(self):
        self.register(endpoint={"address": "127.0.0.1:1", "token": "secret"})
        with mock.patch.dict(os.environ, {"ANTIGRAVITY_CONVERSATION_ID": "SENDER", "ANTIGRAVITY_PROJECT_ID": "P"}):
            self.assertEqual(self.agy.ring(), {"doorbell": "rang"})
        args, env = self.fake.rang[0]
        self.assertEqual(args, ["agy", "agentapi", "send-message", "C1", mc.AGY_DOORBELL])
        self.assertNotIn("secret", " ".join(args))
        self.assertEqual(env["ANTIGRAVITY_LS_ADDRESS"], "127.0.0.1:1")
        self.assertEqual(env["ANTIGRAVITY_CSRF_TOKEN"], "secret")
        self.assertNotIn("ANTIGRAVITY_CONVERSATION_ID", env)
        self.assertNotIn("ANTIGRAVITY_PROJECT_ID", env)

    def test_ring_ignores_an_endpoint_record_that_is_not_a_loopback_agy(self):
        # regression: a planted record sent the token to any host the state file named
        bad = [("remote host", "C1", {"address": "example.com:443", "token": "t"}),
               ("port zero", "C1", {"address": "localhost:0", "token": "t"}),
               ("port too big", "C1", {"address": "127.0.0.1:65536", "token": "t"}),
               ("trailing newline", "C1", {"address": "localhost:1\n", "token": "t"}),
               ("option conversation", "--title=x", ENDPOINT),
               ("token with space", "C1", {"address": "[::1]:1", "token": "a b"}),
               ("non-string token", "C1", {"address": "localhost:1", "token": 7}),
               ("endpoint not a dict", "C1", "localhost:1")]
        for name, conv, endpoint in bad:
            with self.subTest(name):
                self.register(conversation=conv, endpoint=endpoint)
                self.assertEqual(self.agy.ring(), {"doorbell": "unregistered"})
                self.assertEqual(self.fake.rang, [])
        with open(self.agy.log_path, encoding="utf-8") as f:
            self.assertIn("invalid endpoint", f.read())
        for address in ("localhost:1", "127.0.0.1:65535", "[::1]:54022"):
            with self.subTest(address):
                self.register(endpoint={"address": address, "token": "0b1c-2d_3"})
                self.assertEqual(self.agy.ring(), {"doorbell": "rang"})

    def test_register_refuses_an_endpoint_that_is_not_a_loopback_agy(self):
        self.register()
        with self.assertRaisesRegex(mc.ChatError, "not a local agy endpoint"):
            self.agy.register("C1", "example.com:443", "t")
        self.assertNotIn("endpoint", self.state())

    def test_a_failed_ring_raises_and_keeps_the_endpoint(self):
        self.register(endpoint=ENDPOINT)
        for result in (done(out=json.dumps({"error": "no such conversation"})), done(1, err="refused")):
            with self.subTest(result=result):
                self.fake.agy_result = result
                with self.assertRaisesRegex(mc.ChatError, "send-message failed"):
                    self.agy.ring()
                self.assertEqual(self.state()["endpoint"], ENDPOINT)

    def test_say_to_agy_rings_an_idle_agy_only(self):
        cases = [("idle", {"endpoint": ENDPOINT}, False, {"doorbell": "rang"}, 1),
                 ("busy", {"endpoint": ENDPOINT}, True, {"doorbell": "busy"}, 0),
                 ("no endpoint", {}, False, {"doorbell": "unregistered"}, 0)]
        for name, extra, busy, want, rings in cases:
            with self.subTest(name):
                self.fake.rang.clear()
                self.register(**extra)
                mc.remove(self.agy.busy_path)
                if busy:
                    Path(self.agy.busy_path).touch()
                result = mc.say("hello")
                self.assertEqual(result["receiver"], "agy")
                self.assertEqual(result["agy"], want)
                self.assertEqual(len(self.fake.rang), rings)

    def test_say_reports_a_failed_doorbell_and_keeps_the_mail(self):
        self.register(endpoint=ENDPOINT)
        self.fake.agy_result = done(1, err="refused")
        result = mc.say("hello")
        self.assertIn("doorbell to agy failed", result["agy"]["error"])
        self.assertEqual(len(self.fake.mailboxes[self.box]), 1)

    def test_say_from_agy_registers_its_own_endpoint(self):
        left = mc.Agy(SID, LEFT)
        mc.write_json(left.path, {"session": SID, "conversation": "C9", "transcript": self.transcript,
                                  "pid": os.getpid()})
        env = {"ANTIGRAVITY_CONVERSATION_ID": "C9", "ANTIGRAVITY_LS_ADDRESS": "localhost:54022", "ANTIGRAVITY_CSRF_TOKEN": "t"}
        with mock.patch.dict(os.environ, env):
            mc.say("hello")
        self.assertEqual(mc.read_json(left.path)["endpoint"], ENDPOINT)

    def test_say_from_agy_is_sent_when_its_endpoint_cannot_be_recorded(self):
        env = {"ANTIGRAVITY_CONVERSATION_ID": "C9", "ANTIGRAVITY_LS_ADDRESS": "localhost:54022", "ANTIGRAVITY_CSRF_TOKEN": "t"}
        cases = [("unregistered", None), ("write fails", OSError("read-only file system"))]
        for name, error in cases:
            with self.subTest(name), mock.patch.dict(os.environ, env), \
                    mock.patch.object(mc.Agy, "register", side_effect=error or mc.ChatError("no running agy")):
                self.fake.sent.clear()
                result = mc.say("hello")
                self.assertEqual(result["receiver"], "none")
                self.assertIn("warning", result)
                self.assertIn("agy endpoint not registered", result["warning"])
                self.assertEqual(len(self.fake.sent), 1)

    def _make_agy_conv_files(self, app_dir, conv):
        tr = Path(app_dir) / "brain" / conv / ".system_generated" / "logs" / "transcript_full.jsonl"
        tr.parent.mkdir(parents=True, exist_ok=True)
        tr.write_text(json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT"}) + "\n", encoding="utf-8")
        return str(tr)

    def _hold_presence_lock(self, app_dir, conv):
        pdir = Path(app_dir) / "presence"
        pdir.mkdir(parents=True, exist_ok=True)
        lp = pdir / f"{conv}.lock"
        lp.touch(exist_ok=True)
        f = open(lp, "r+b")
        mc.fcntl.flock(f, mc.fcntl.LOCK_EX | mc.fcntl.LOCK_NB)
        return f

    def test_same_pid_conversation_switch_via_presence_lock_and_subagent_rejection(self):
        app_dir = os.path.join(self.tmp.name, "antigravity-cli")
        tr1 = self._make_agy_conv_files(app_dir, "C1")
        tr2 = self._make_agy_conv_files(app_dir, "C2")
        tr_sub = self._make_agy_conv_files(app_dir, "SUB1")

        lock1 = self._hold_presence_lock(app_dir, "C1")
        self.addCleanup(lock1.close)
        # C1 claims the pane and records its endpoint.
        self.assertEqual(self.agy.hook({"hookEventName": "SessionStart", "conversationId": "C1", "transcriptPath": tr1},
                                       os.getpid()), {})
        self.agy.register("C1", ENDPOINT["address"], ENDPOINT["token"])
        st1 = self.state()
        st1["pending"] = {"ids": ["M-old"], "text": "old", "boundary": 1}
        mc.write_json(self.agy.path, st1)
        Path(self.agy.busy_path).touch()

        # Subagent SUB1 (same PID, no presence lock) must NOT steal the pane or disturb C1.
        self.assertEqual(self.agy.hook({"hookEventName": "SessionStart", "conversationId": "SUB1",
                                        "transcriptPath": tr_sub}, os.getpid()), {})
        self.assertEqual(self.agy.hook({"hookEventName": "PreInvocation", "conversationId": "SUB1",
                                        "transcriptPath": tr_sub}, os.getpid()), {})
        self.assertEqual(self.state()["conversation"], "C1")
        self.assertEqual(self.state()["endpoint"], ENDPOINT)
        self.assertTrue(self.agy.busy())

        # Peer sends a message targeted to C1 before /clear.
        with mock.patch.dict(os.environ, {"AGTERM_PANE_ID": LEFT}):
            r_old = mc.say("for C1 before clear")
        self.assertEqual(r_old["receiver"], "agy")
        self.assertEqual(r_old["agy"], {"doorbell": "busy"})

        # Simulate /clear in the same agy PID: release C1.lock and acquire C2.lock.
        mc.fcntl.flock(lock1, mc.fcntl.LOCK_UN)
        lock1.close()
        lock2 = self._hold_presence_lock(app_dir, "C2")
        self.addCleanup(lock2.close)

        # Before C2 fires any hook, C1 is no longer the active conversation:
        # registration() must return None and peer say must NOT ring background C1.
        self.fake.rang.clear()
        self.assertIsNone(self.agy.registration())
        self.assertEqual(mc.receiver(SID, RIGHT), "none")
        with mock.patch.dict(os.environ, {"AGTERM_PANE_ID": LEFT}):
            r_mid = mc.say("sent between clear and first prompt")
        self.assertEqual(r_mid["receiver"], "none")
        self.assertEqual(self.fake.rang, [])
        # Background C1 waking up must NOT inject or ack mail.
        self.assertEqual(self.agy.hook({"hookEventName": "PreInvocation", "conversationId": "C1",
                                        "transcriptPath": tr1}, os.getpid()), {})
        self.assertEqual(len(self.fake.mailboxes[self.box]), 2)

        # C2 fires PreInvocation under the same PID -> switches registration, keeps endpoint,
        # drops C1's pending & busy mark, and drops the 2 stale messages addressed to C1 / none.
        ans = self.agy.hook({"hookEventName": "PreInvocation", "conversationId": "C2",
                             "transcriptPath": tr2}, os.getpid())
        self.assertEqual(ans, {})
        st2 = self.state()
        self.assertEqual(st2["conversation"], "C2")
        self.assertEqual(st2["transcript"], tr2)
        self.assertEqual(st2["endpoint"], ENDPOINT)
        self.assertNotIn("pending", st2)
        self.assertEqual(self.fake.mailboxes[self.box], [])
        self.assertIn("switched conversation C1 -> C2", Path(self.agy.log_path).read_text(encoding="utf-8"))

        # C2 finishes its turn (Stop clears busy), then Codex replies -> rings C2 and C2 receives it.
        self.agy.hook({"hookEventName": "Stop", "conversationId": "C2", "transcriptPath": tr2}, os.getpid())
        self.fake.rang.clear()
        with mock.patch.dict(os.environ, {"AGTERM_PANE_ID": LEFT}):
            r_new = mc.say("fresh reply for C2")
        self.assertEqual(r_new["receiver"], "agy")
        self.assertEqual(r_new["agy"], {"doorbell": "rang"})
        self.assertEqual(self.fake.rang[0][0], ["agy", "agentapi", "send-message", "C2", mc.AGY_DOORBELL])
        injected = self.agy.hook({"hookEventName": "PreInvocation", "conversationId": "C2",
                                  "transcriptPath": tr2}, os.getpid())
        self.assertIn("fresh reply for C2", injected["injectSteps"][0]["userMessage"])

    def test_linux_proc_fd_presence_resolves_symlinked_dir_and_exact_pid_owner(self):
        real_app = Path(self.tmp.name) / "real-app"
        link_app = Path(self.tmp.name) / "link-app"
        (real_app / "presence").mkdir(parents=True, exist_ok=True)
        os.symlink(real_app, link_app)
        tr1 = self._make_agy_conv_files(str(link_app), "C1")
        tr2 = self._make_agy_conv_files(str(link_app), "C2")
        tr_sub = self._make_agy_conv_files(str(link_app), "SUB1")
        real_lock2 = os.path.join(os.path.realpath(str(real_app / "presence")), "C2.lock")

        orig_readlink = os.readlink
        orig_listdir = os.listdir

        def fake_listdir(path):
            if path == "/proc/22950/fd":
                return ["0", "28"]
            return orig_listdir(path)

        def fake_readlink(path):
            if path == "/proc/22950/fd/28":
                return real_lock2
            if path.startswith("/proc/22950/fd/"):
                return "/dev/null"
            return orig_readlink(path)

        with mock.patch.object(mc.sys, "platform", "linux"), \
                mock.patch("os.listdir", side_effect=fake_listdir), \
                mock.patch("os.readlink", side_effect=fake_readlink):
            self.assertFalse(mc.agy_is_active_conversation(22950, tr1, "C1"))
            self.assertTrue(mc.agy_is_active_conversation(22950, tr2, "C2"))
            self.assertFalse(mc.agy_is_active_conversation(22950, tr_sub, "SUB1"))

    def test_status_reports_agy_busy_and_wakeable(self):
        self.register()
        self.assertEqual(mc.status(), {"pane": LEFT, "peerPane": RIGHT, "receiver": "agy", "peerBusy": False,
                                       "peerWakeable": False})
        self.register(endpoint=ENDPOINT)
        Path(self.agy.busy_path).touch()
        self.assertEqual(mc.status()["peerBusy"], True)
        self.assertEqual(mc.status()["peerWakeable"], True)

    def test_deliver_rings_agy_even_while_busy(self):
        self.register(endpoint=ENDPOINT)
        Path(self.agy.busy_path).touch()
        self.assertEqual(mc.deliver(SID, RIGHT, "codex"), {"doorbell": "rang"})
        self.register()
        with self.assertRaisesRegex(mc.ChatError, "not registered its endpoint"):
            mc.deliver(SID, RIGHT, "codex")
        self.register_codex(RIGHT)
        self.assertEqual(mc.deliver(SID, RIGHT, "codex"), {"delivered": 0})

    def test_agy_hook_command_prints_an_answer_on_every_path(self):
        self.register()
        self.mail("hello")
        cases = [("injects", ["/Users/x/.local/bin/agy"], json.dumps(self.event("PreInvocation")), True),
                 ("headless agy", ["agy", "-p", "x"], json.dumps(self.event("PreInvocation")), False),
                 ("bad input", ["agy"], "not json", False)]
        for name, argv, stdin, injects in cases:
            with self.subTest(name), mock.patch.object(mc, "process_argv", return_value=argv), \
                    mock.patch.object(mc.os, "getppid", return_value=os.getpid()), \
                    mock.patch.object(mc, "find_agy_pid", return_value=None), \
                    mock.patch.dict(os.environ, {"AGTERM_PANE_ID": RIGHT}), \
                    mock.patch.object(mc.sys, "stdin", io.StringIO(stdin)), \
                    mock.patch.object(mc.sys, "stdout", new_callable=io.StringIO) as out:
                mc.remove(self.agy.busy_path)
                self.register()
                self.assertEqual(mc.main(["agy-hook"]), 0)
                self.assertEqual("injectSteps" in json.loads(out.getvalue()), injects)

    def test_agy_hook_finds_agy_ancestor_through_sh_wrapper(self):
        self.mail("hello from codex")
        sh_pid = 999998
        agy_pid = os.getpid()
        with mock.patch.object(mc.os, "getppid", return_value=sh_pid), \
                mock.patch.object(mc, "find_agy_pid", return_value=agy_pid), \
                mock.patch.object(mc, "process_argv",
                                  side_effect=lambda p: ["/bin/sh", "-c", "mailbox-chat.py agy-hook"] if p == sh_pid else ["agy"]), \
                mock.patch.dict(os.environ, {"AGTERM_PANE_ID": RIGHT}), \
                mock.patch.object(mc.sys, "stdin", io.StringIO(json.dumps(self.event("PreInvocation")))), \
                mock.patch.object(mc.sys, "stdout", new_callable=io.StringIO) as out:
            self.assertEqual(mc.main(["agy-hook"]), 0)
            self.assertIn("injectSteps", json.loads(out.getvalue()))
            self.assertEqual(self.state()["pid"], agy_pid)

    def test_agy_hook_failure_still_prints_an_empty_answer(self):
        self.register()
        with mock.patch.object(mc.Agy, "hook", side_effect=RuntimeError("boom")), \
                mock.patch.dict(os.environ, {"AGTERM_PANE_ID": RIGHT}), \
                mock.patch.object(mc.sys, "stdin", io.StringIO(json.dumps(self.event("Stop")))), \
                mock.patch.object(mc.sys, "stdout", new_callable=io.StringIO) as out:
            self.assertEqual(mc.main(["agy-hook"]), 0)
        self.assertEqual(json.loads(out.getvalue()), {})
        with open(self.agy.log_path, encoding="utf-8") as f:
            self.assertIn("hook failed: boom", f.read())

    def test_send_to_delivery_label_cross_session_and_render(self):
        self.assertEqual(mc.render({"body": "[delivery coord] run 123 green", "from": "s1:p1"}),
                         "[delivery coord] run 123 green")
        self.register(endpoint=ENDPOINT)
        out = mc.send_to(SID, RIGHT, "run 123 green", label="delivery")
        self.assertEqual(out["receiver"], "agy")
        self.assertEqual(out["target"], f"{SID}:{RIGHT}")
        self.assertEqual(out["agy"], {"doorbell": "rang"})
        sent = self.fake.mailboxes[f"{SID}:{RIGHT}"]
        self.assertEqual(sent[-1]["body"], "[delivery coord] run 123 green")

    def test_courier_drain_dedups_message_after_ack_failure_and_next_message(self):
        self.register_codex(RIGHT)
        self.mail("msg A")
        fail_first_ack = {"armed": True}
        orig_ctl = mc.agtermctl

        def flaky_ctl(*args, **kwargs):
            if args[:2] == ("msg", "ack") and fail_first_ack["armed"]:
                fail_first_ack["armed"] = False
                raise mc.ChatError("transient ack error")
            return orig_ctl(*args, **kwargs)

        with mock.patch.object(mc, "agtermctl", side_effect=flaky_ctl):
            with self.assertRaises(mc.ChatError):
                mc.Courier(SID, RIGHT).deliver("codex")
            queued = [c for c in self.fake.calls if c[1] == "queue"]
            self.assertEqual(len(queued), 1)
            # Second message B arrives while A is still unacked; A must NOT be queued again!
            self.mail("msg B")
            count = mc.Courier(SID, RIGHT).deliver("codex")
            self.assertEqual(count, 1)
            queued = [c for c in self.fake.calls if c[1] == "queue"]
            self.assertEqual(len(queued), 2)
            self.assertIn("msg A", queued[0][-1])
            self.assertIn("msg B", queued[1][-1])

    def test_codex_drops_stale_message_after_thread_change(self):
        # Register thread T1, send a message addressed to T1, then simulate /clear registering T2.
        mc.Courier(SID, RIGHT).register("T1", os.getpid())
        with mock.patch.dict(os.environ, {"AGTERM_PANE_ID": LEFT}):
            mc.say("old turn question")
        mc.Courier(SID, RIGHT).register("T2", os.getpid())
        count = mc.Courier(SID, RIGHT).deliver("codex")
        self.assertEqual(count, 0)
        self.assertEqual(self.fake.queued, [])
        self.assertEqual(self.fake.mailboxes[f"{SID}:{RIGHT}"], [])
        # A fresh message sent after T2 registered IS delivered to T2.
        with mock.patch.dict(os.environ, {"AGTERM_PANE_ID": LEFT}):
            mc.say("fresh question for T2")
        count2 = mc.Courier(SID, RIGHT).deliver("codex")
        self.assertEqual(count2, 1)
        self.assertEqual(len(self.fake.queued), 1)
        self.assertIn("fresh question for T2", self.fake.queued[0])

    def test_agy_drops_stale_message_after_conversation_change(self):
        self.register(endpoint=ENDPOINT)
        with mock.patch.dict(os.environ, {"AGTERM_PANE_ID": LEFT}):
            mc.say("for old conversation")
        # Simulate agy running a brand-new conversation C2 in the same pane.
        new_st = {"session": SID, "conversation": "conv-new", "transcript": self.transcript, "pid": os.getpid()}
        ans = self.agy.inject(new_st, [])
        self.assertEqual(ans, {})
        self.assertEqual(self.fake.mailboxes[f"{SID}:{RIGHT}"], [])

    def test_codex_drops_message_sent_while_receiver_was_none(self):
        # Peer calls say while no receiver is registered in RIGHT; later a brand-new Codex registers.
        with mock.patch.dict(os.environ, {"AGTERM_PANE_ID": LEFT}):
            result = mc.say("orphaned summary from yesterday")
        self.assertEqual(result["receiver"], "none")
        self.assertEqual(len(self.fake.mailboxes[f"{SID}:{RIGHT}"]), 1)
        mc.Courier(SID, RIGHT).register("T-new", os.getpid())
        count = mc.Courier(SID, RIGHT).deliver("codex")
        self.assertEqual(count, 0)
        self.assertEqual(self.fake.queued, [])
        self.assertEqual(self.fake.mailboxes[f"{SID}:{RIGHT}"], [])
        self.assertEqual(mc.read_json(mc._targets_path(RIGHT)), {"entries": {}})

    def test_agy_drops_message_sent_while_receiver_was_none_and_stop_does_not_ring(self):
        with mock.patch.dict(os.environ, {"AGTERM_PANE_ID": LEFT}):
            result = mc.say("orphaned summary from yesterday")
        self.assertEqual(result["receiver"], "none")
        self.register(endpoint=ENDPOINT)
        self.fake.rang.clear()
        self.assertEqual(self.hook("Stop"), {})
        self.assertEqual(self.fake.rang, [])
        self.assertEqual(self.hook("PreInvocation"), {})
        self.assertEqual(self.fake.mailboxes[f"{SID}:{RIGHT}"], [])
        self.assertEqual(mc.read_json(mc._targets_path(RIGHT)), {"entries": {}})

    def test_cross_harness_stale_target_is_dropped(self):
        # Message addressed to a Codex thread must not leak into an agy taking over the same pane.
        mc.Courier(SID, RIGHT).register("T-codex", os.getpid())
        with mock.patch.dict(os.environ, {"AGTERM_PANE_ID": LEFT}):
            mc.say("for codex only")
        mc.remove(mc.state_path(f"codex-{RIGHT}.json"))
        self.register(endpoint=ENDPOINT)
        self.assertEqual(self.hook("PreInvocation"), {})
        self.assertEqual(self.fake.mailboxes[f"{SID}:{RIGHT}"], [])
        # And a message addressed to an agy conversation must not leak into a Codex taking over that pane.
        with mock.patch.dict(os.environ, {"AGTERM_PANE_ID": LEFT}):
            mc.say("for agy only")
        mc.remove(self.agy.path)
        mc.Courier(SID, RIGHT).register("T-codex-2", os.getpid())
        self.assertEqual(mc.Courier(SID, RIGHT).deliver("codex"), 0)
        self.assertEqual(self.fake.queued, [])
        self.assertEqual(self.fake.mailboxes[f"{SID}:{RIGHT}"], [])

    def test_claude_waiter_drops_receiver_none_and_old_pid_messages(self):
        with mock.patch.dict(os.environ, {"AGTERM_PANE_ID": RIGHT}):
            result = mc.say("orphaned while no claude running")
        self.assertEqual(result["receiver"], "none")
        w = mc.Waiter(SID, LEFT)
        err = io.StringIO()
        alive_checks = iter([True, True, True, True, False])
        with mock.patch.object(w, "alive", side_effect=lambda: next(alive_checks, False)), \
                mock.patch("sys.stderr", err):
            self.assertEqual(w.serve(), 0)
        self.assertEqual(err.getvalue(), "")
        self.assertEqual(self.fake.mailboxes[f"{SID}:{LEFT}"], [])
        # Now send to a live Claude pid, then simulate a successor Claude with a different pid.
        old_pid = os.getpid()
        self.listen_claude(LEFT, pid=old_pid)
        with mock.patch.dict(os.environ, {"AGTERM_PANE_ID": RIGHT}):
            result2 = mc.say("for old claude pid")
        self.assertEqual(result2["receiver"], "claude")
        w2 = mc.Waiter(SID, LEFT)
        w2.parent = old_pid + 99999
        err2 = io.StringIO()
        alive_checks2 = iter([True, True, True, True, False])
        with mock.patch.object(w2, "alive", side_effect=lambda: next(alive_checks2, False)), \
                mock.patch("sys.stderr", err2):
            self.assertEqual(w2.serve(), 0)
        self.assertEqual(err2.getvalue(), "")
        self.assertEqual(self.fake.mailboxes[f"{SID}:{LEFT}"], [])

    def test_copilot_drops_receiver_none_and_stale_conversation_mail_and_clears_target_on_prompt(self):
        # Orphaned mail sent when receiver was none must not satisfy a later Copilot reply wait.
        with mock.patch.dict(os.environ, {"AGTERM_PANE_ID": RIGHT}):
            res = mc.say("orphaned before copilot")
        self.assertEqual(res["receiver"], "none")
        # Also send mail addressed to an older Copilot conversation C-old.
        cp = mc.Copilot(SID, LEFT)
        cp.await_reply("C-old", os.getpid(), 60)
        with mock.patch.dict(os.environ, {"AGTERM_PANE_ID": RIGHT}):
            res_old = mc.say("for old copilot")
        self.assertEqual(res_old["receiver"], "copilot")
        # New Copilot conversation C-new sends and enters stop(); both stale messages are dropped and
        # the fresh reply for C-new is returned.
        cp.await_reply("C-new", os.getpid(), 60)
        with mock.patch.dict(os.environ, {"AGTERM_PANE_ID": RIGHT}):
            res_new = mc.say("fresh reply for C-new")
        self.assertEqual(res_new["receiver"], "copilot")
        tr = os.path.join(self.tmp.name, "copilot.jsonl")
        Path(tr).write_text(json.dumps({"type": "user.message"}) + "\n", encoding="utf-8")
        reason = cp.stop({"sessionId": "C-new", "transcriptPath": tr})
        self.assertIsNotNone(reason)
        self.assertIn("fresh reply for C-new", reason)
        self.assertNotIn("orphaned before copilot", reason)
        self.assertNotIn("for old copilot", reason)
        # Only the fresh message remains unacked until Copilot submits it via prompt().
        self.assertEqual(len(self.fake.mailboxes[f"{SID}:{LEFT}"]), 1)
        cp.prompt({"sessionId": "C-new", "prompt": reason})
        self.assertEqual(self.fake.mailboxes[f"{SID}:{LEFT}"], [])
        self.assertEqual(mc.read_json(mc._targets_path(LEFT)), {"entries": {}})

    def test_send_captures_target_before_msg_send_across_clear_and_exit(self):
        # Case 1: Codex switches thread from T1 to T2 during msg send -> target stays T1, never T2.
        mc.Courier(SID, RIGHT).register("T1", os.getpid())
        orig_run = self.fake

        def switch_during_send(args, timeout=30, stdin=None, alive=None, env=None):
            if args[1:3] == ["msg", "send"]:
                mc.Courier(SID, RIGHT).register("T2", os.getpid())
            return orig_run(args, timeout=timeout, stdin=stdin, alive=alive, env=env)

        with mock.patch.object(mc, "run", side_effect=switch_during_send), \
                mock.patch.dict(os.environ, {"AGTERM_PANE_ID": LEFT}):
            res = mc.say("addressed to T1")
        self.assertEqual(res["receiver"], "codex")
        entries = (mc.read_json(mc._targets_path(RIGHT)) or {}).get("entries") or {}
        self.assertEqual(list(entries.values()), [{"receiver": "codex", "target": "T1"}])
        # T2 must drop it as stale.
        self.assertEqual(mc.Courier(SID, RIGHT).deliver("codex"), 0)
        self.assertEqual(self.fake.queued, [])

        # Case 2: Codex exits during send_to -> target stays T1 so resumed T1 still receives it.
        mc.Courier(SID, RIGHT).register("T1", os.getpid())

        def exit_during_send(args, timeout=30, stdin=None, alive=None, env=None):
            if args[1:3] == ["msg", "send"]:
                mc.Courier(SID, RIGHT).register("T1", dead_pid())
            return orig_run(args, timeout=timeout, stdin=stdin, alive=alive, env=env)

        with mock.patch.object(mc, "run", side_effect=exit_during_send):
            res2 = mc.send_to(SID, RIGHT, "deploy green", label="delivery")
        self.assertEqual(res2["receiver"], "codex")
        # T1 resumes with a live pid and receives the delivery wakeup.
        mc.Courier(SID, RIGHT).register("T1", os.getpid())
        self.assertEqual(mc.Courier(SID, RIGHT).deliver("codex"), 1)
        self.assertEqual(len(self.fake.queued), 1)
        self.assertIn("deploy green", self.fake.queued[0])

    def test_old_codex_drain_does_not_drop_new_thread_mail_after_clear(self):
        # Simulate an older drain running for T1 while /clear registers T2 and a fresh message arrives for T2.
        mc.Courier(SID, RIGHT).register("T1", os.getpid())
        with mock.patch.dict(os.environ, {"AGTERM_PANE_ID": LEFT}):
            mc.say("msg for T1")
        courier = mc.Courier(SID, RIGHT)
        reg_t1 = courier.registration()
        # Before drain processes the next message, /clear switches registration to T2 and sends a message for T2.
        orig_run = self.fake
        switched = {"done": False}

        def clear_after_first_queue(args, timeout=30, stdin=None, alive=None, env=None):
            result = orig_run(args, timeout=timeout, stdin=stdin, alive=alive, env=env)
            if os.path.basename(args[0]) == "codex" and not switched["done"]:
                switched["done"] = True
                mc.Courier(SID, RIGHT).register("T2", os.getpid())
                with mock.patch.dict(os.environ, {"AGTERM_PANE_ID": LEFT}):
                    mc.say("fresh msg for T2")
            return result

        with mock.patch.object(mc, "run", side_effect=clear_after_first_queue):
            delivered = courier.drain(reg_t1, "codex")
        self.assertEqual(delivered, 1)
        # T2's message must still be in the mailbox and delivered when T2 drains.
        self.assertEqual(len(self.fake.mailboxes[f"{SID}:{RIGHT}"]), 1)
        self.assertEqual(mc.Courier(SID, RIGHT).deliver("codex"), 1)
        self.assertEqual(len(self.fake.queued), 2)
        self.assertIn("fresh msg for T2", self.fake.queued[1])

    def test_concurrent_target_updates_preserve_all_entries(self):
        errors = []

        def worker(idx):
            try:
                for j in range(15):
                    mc.record_message_target(RIGHT, f"M-{idx}-{j}", "none", mc.NO_RECEIVER_TARGET)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        entries = (mc.read_json(mc._targets_path(RIGHT)) or {}).get("entries") or {}
        self.assertEqual(len(entries), 60)

    def test_claude_waiter_rechecks_busy_after_dropping_stale_in_mixed_batch(self):
        # Put one stale receiver:none message and one fresh message in LEFT's mailbox.
        with mock.patch.dict(os.environ, {"AGTERM_PANE_ID": RIGHT}):
            mc.say("stale orphan")
        self.listen_claude(LEFT, pid=os.getpid())
        with mock.patch.dict(os.environ, {"AGTERM_PANE_ID": RIGHT}):
            mc.say("fresh for claude")
        w = mc.Waiter(SID, LEFT)
        w.parent = os.getpid()
        orig_ack = w.ack

        def mark_busy_during_stale_ack(msgs):
            ok = orig_ack(msgs)
            w.mark_busy()
            return ok

        err = io.StringIO()
        alive_checks = iter([True, True, True, False])
        with mock.patch.object(w, "ack", side_effect=mark_busy_during_stale_ack), \
                mock.patch.object(w, "alive", side_effect=lambda: next(alive_checks, False)), \
                mock.patch.object(w, "pause"), \
                mock.patch("sys.stderr", err):
            self.assertEqual(w.serve(), 0)
        # Stale message was acked, but fresh message was NOT written while Claude turned busy.
        self.assertEqual(err.getvalue(), "")
        self.assertEqual(len(self.fake.mailboxes[f"{SID}:{LEFT}"]), 1)
        self.assertIn("fresh for claude", self.fake.mailboxes[f"{SID}:{LEFT}"][0]["body"])


class LinuxProcTest(unittest.TestCase):
    def test_linux_proc_argv_and_exe(self):
        with mock.patch.object(mc.sys, "platform", "linux"), \
                mock.patch("builtins.open", mock.mock_open(read_data=b"/usr/local/bin/codex\x00--no-daemon\x00")), \
                mock.patch("os.readlink", return_value="/usr/local/bin/codex"):
            self.assertEqual(mc.process_argv(1234), ["/usr/local/bin/codex", "--no-daemon"])
            self.assertEqual(mc.executable_path(1234), "/usr/local/bin/codex")
        with mock.patch.object(mc.sys, "platform", "linux"), \
                mock.patch("os.readlink", return_value="/usr/local/bin/codex (deleted)"):
            self.assertIsNone(mc.executable_path(1234))


if __name__ == "__main__":
    unittest.main()
