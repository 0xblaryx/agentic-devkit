import importlib.util
import json
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "plugins/core/skills/pair/scripts/agterm-mailbox-bridge.py"
SPEC = importlib.util.spec_from_file_location("agterm_mailbox_bridge", SCRIPT)
bridge = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(bridge)


class BridgeTests(unittest.TestCase):
    def test_dispatch_event_sends_single_eof_json_with_agt_socket(self):
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append((cmd, kwargs))
            return bridge.subprocess.CompletedProcess(cmd, 0, "", "")

        event = {"kind": "message", "session": "s1", "payload": {"paneID": "p1", "extra": "ignored"}}
        with patch.object(bridge.subprocess, "run", side_effect=fake_run):
            rc = bridge.dispatch_event(event, mailbox_chat="/bin/mb.py", codex="/bin/codex", socket="/tmp/ag.sock")
        self.assertEqual(rc, 0)
        self.assertEqual(len(calls), 1)
        cmd, kwargs = calls[0]
        self.assertEqual(cmd[1:], ["/bin/mb.py", "agterm-hook", "--codex", "/bin/codex"])
        self.assertEqual(kwargs["env"]["AGT_SOCKET"], "/tmp/ag.sock")
        sent = json.loads(kwargs["input"])
        self.assertEqual(sent, {"kind": "message", "session": "s1", "payload": {"paneID": "p1"}})

    def test_reconcile_pending_dispatches_only_surfaces_with_pending_messages(self):
        tree = {
            "result": {
                "tree": {
                    "workspaces": [{
                        "sessions": [{
                            "id": "s1",
                            "surfaces": [
                                {"paneID": "p1", "pendingMessages": 0},
                                {"paneID": "p2", "pendingMessages": 2},
                            ],
                        }],
                    }],
                }
            }
        }
        dispatched = []
        with patch.object(bridge.subprocess, "run",
                          return_value=bridge.subprocess.CompletedProcess([], 0, json.dumps(tree), "")), \
                patch.object(bridge, "dispatch_event", side_effect=lambda e, **kw: dispatched.append(e) or 0):
            count = bridge.reconcile_pending(agtermctl="/bin/ctl", mailbox_chat="/bin/mb.py",
                                             codex="/bin/codex", socket="/tmp/ag.sock")
        self.assertEqual(count, 1)
        self.assertEqual(dispatched[0]["payload"]["paneID"], "p2")

    def test_serve_once_polls_pending_mailboxes_when_events_stream_is_quiet(self):
        import io
        class FakeProc:
            def __init__(self):
                self.stdout = io.StringIO("")
                self._polls = 0
            def poll(self):
                self._polls += 1
                return None if self._polls == 1 else 0
            def terminate(self):
                pass
            def wait(self, timeout=None):
                return 0
            def kill(self):
                pass

        reconciles = []
        with patch.object(bridge.subprocess, "Popen", return_value=FakeProc()), \
                patch.object(bridge.select, "select", return_value=([], [], [])), \
                patch.object(bridge, "has_codex_registrations", return_value=True), \
                patch.object(bridge, "reconcile_pending", side_effect=lambda **kw: reconciles.append(kw) or 0):
            bridge.serve_once(agtermctl="/bin/ctl", mailbox_chat="/bin/mb.py",
                              codex="/bin/codex", socket="/tmp/ag.sock", poll_interval=0.01)
        # Once on startup + once on quiet select timeout!
        self.assertEqual(len(reconciles), 2)


if __name__ == "__main__":
    unittest.main()
