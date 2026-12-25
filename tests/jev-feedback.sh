#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TEST_STATE=$(mktemp -d)
trap 'rm -rf "$TEST_STATE"' EXIT
unset DEVKIT_FEEDBACK_CONSENT_FILE DEVKIT_FEEDBACK_WORKER JEV_BASE_URL JEV_API_KEY
XDG_STATE_HOME="$TEST_STATE" ROOT="$ROOT" PYTHONDONTWRITEBYTECODE=1 python3 - <<'PY'
import importlib.util
import hashlib
import io
import json
import os
import sys
import tempfile
from urllib.parse import quote
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

root = Path(os.environ["ROOT"])
spec = importlib.util.spec_from_file_location("feedback", root / "plugins/core/hooks/jev-feedback.py")
feedback = importlib.util.module_from_spec(spec)
spec.loader.exec_module(feedback)
assert feedback.QUEUE == feedback.ROOT / "docs/feedback-queue"

with tempfile.TemporaryDirectory() as temporary:
    feedback.ROOT = Path(temporary) / "devkit"
    feedback.ROOT.mkdir()
    feedback.STATE = Path(temporary) / "feedback"
    feedback.TICKETS = feedback.STATE / "tickets"
    feedback.QUEUE = feedback.ROOT / "docs/feedback-queue"
    trusted_root = Path(temporary) / "trusted-project"
    trusted_root.mkdir()
    cursor_root = Path(temporary) / "cursor-project"
    cursor_root.mkdir()
    consent_file = Path(temporary) / "feedback-consent.json"
    consent_file.write_text(json.dumps({
        "enabled": True,
        "trusted_workspaces": [str(trusted_root), str(cursor_root)],
        "allowed_endpoints": ["https://api.typesafe.ai/v1/systemone"],
    }))
    consent_file.chmod(0o600)
    feedback.CONSENT_FILE = consent_file
    session = "session-test"
    prompt = "You keep ignoring my preference. Fix the skill. api_key=very-secret"
    payload = {"session_id": session, "prompt": prompt, "cwd": str(trusted_root), "transcript_path": "/tmp/session.jsonl"}
    seen = []

    def positive(text):
        seen.append(text)
        return 0.87, 0.66, "skill", 0.91

    with patch.object(feedback, "classify", side_effect=positive):
        feedback.handle_prompt(payload)
        feedback.handle_prompt(payload)
    paths = list(feedback.TICKETS.glob("*/*.json"))
    assert len(paths) == 1
    path = paths[0]
    ticket = json.loads(path.read_text())
    assert "very-secret" not in seen[0]
    assert "very-secret" not in path.read_text()
    assert ticket["status"] == "untriaged"
    assert ticket["feedback_probability"] == 0.87
    assert ticket["reusable_probability"] == 0.66
    assert ticket["candidate_location"].startswith("plugins/core/skills/")
    assert ticket["transcript_path"] == "/tmp/session.jsonl"
    assert path.stat().st_mode & 0o777 == 0o600
    items = list(feedback.QUEUE.glob("*.md"))
    assert len(items) == 1
    assert items[0].name == f"agent-feedback-skill-{ticket['id']}.md"
    item = items[0].read_text()
    assert "status: untriaged" in item
    assert "feedback 0.87, reusable 0.66" in item
    assert "Candidate location: `plugins/core/skills/" in item
    assert str(path) in item
    assert prompt not in item
    assert feedback.QUEUE.parent == feedback.ROOT / "docs"
    assert items[0].stat().st_mode & 0o777 == 0o600
    assert not (feedback.ROOT / "docs/backlog").exists()

    items[0].unlink()
    feedback.handle_prompt(payload)
    assert len(list(feedback.QUEUE.glob("*.md"))) == 1

    with patch.object(feedback, "classify", return_value=(0.45, 0.8, "other", 0.9)) as classify_mock:
        feedback.handle_prompt({"session_id": session, "cwd": str(trusted_root), "prompt": "Fix the app's login button"})
        feedback.handle_prompt({"session_id": session, "cwd": str(trusted_root), "prompt": "Fix the app's login button"})
    assert classify_mock.call_count == 1
    assert len(list(feedback.QUEUE.glob("*.md"))) == 1

    other_prompt = "Review this one-off product bug"
    with patch.object(feedback, "classify", return_value=(0.82, 0.8, "other", 0.9)):
        feedback.handle_prompt({"session_id": session, "cwd": str(trusted_root), "prompt": other_prompt})
    other_id = hashlib.sha256(f"{session}\0{other_prompt}".encode()).hexdigest()[:20]
    assert not (feedback.session_tickets(session) / f"{other_id}.json").exists()
    assert len(list(feedback.QUEUE.glob("*.md"))) == 1

    for header in ("", "RSA ", "EC ", "DSA ", "OPENSSH ", "ENCRYPTED "):
        with patch.object(feedback, "classify") as classify_mock:
            feedback.handle_prompt({"session_id": session, "cwd": str(trusted_root), "prompt": f"why is this rejected?\n-----BEGIN {header}PRIVATE KEY-----\nMIIE"})
        assert classify_mock.call_count == 0, header
    assert len(list(feedback.QUEUE.glob("*.md"))) == 1

    with patch.dict(os.environ, {"DEVKIT_FEEDBACK_WORKER": "1"}):
        feedback.handle_prompt({"session_id": session, "cwd": str(trusted_root), "prompt": "Why did you ignore my instruction?"})
    assert len(list(feedback.QUEUE.glob("*.md"))) == 1

    with patch.object(feedback, "classify", return_value=(0.75, 0.55, "hook", 0.7)):
        feedback.handle_prompt({"session_id": session, "cwd": str(trusted_root), "prompt": "Why didn't you check the source?"})
    assert len(list(feedback.QUEUE.glob("*.md"))) == 2
    assert not hasattr(feedback, "handle_work")

    grok_cwd = str(Path(temporary) / "grok project")
    grok_home = Path(temporary) / "grok-home"
    grok_payload = {"hookEventName": "user_prompt_submit", "sessionId": "grok-session", "cwd": grok_cwd,
                    "prompt": "Why did this workflow skip its checks?"}
    expected_transcript = grok_home / "sessions" / quote(grok_cwd, safe="") / "grok-session/updates.jsonl"
    with patch.dict(os.environ, {"GROK_HOME": str(grok_home)}):
        normalized = feedback.normalize_prompt_payload(grok_payload)
        assert normalized["transcript_path"] == str(expected_transcript)
        explicit = feedback.normalize_prompt_payload({**grok_payload, "transcriptPath": "/tmp/explicit.jsonl"})
        assert explicit["transcript_path"] == "/tmp/explicit.jsonl"
        assert "transcript_path" not in feedback.normalize_prompt_payload({**grok_payload, "sessionId": "../foreign"})
        assert "transcript_path" not in feedback.normalize_prompt_payload({**grok_payload, "cwd": "relative"})
        assert "transcript_path" not in feedback.normalize_prompt_payload({**grok_payload, "hookEventName": "UserPromptSubmit"})

    agy_home = Path(temporary) / "agy-home"
    agy_payload = {"hook_event_name": "PreInvocation", "conversation_id": "agy-conv-1", "cwd": "/tmp/project",
                   "prompt": "Why did this workflow skip its checks?"}
    expected_agy = agy_home / "brain/agy-conv-1/.system_generated/logs/transcript.jsonl"
    with patch.dict(os.environ, {"AGY_HOME": str(agy_home)}):
        assert feedback.normalize_prompt_payload(agy_payload)["transcript_path"] == str(expected_agy)
        assert feedback.normalize_prompt_payload({**agy_payload, "transcript_path": "/tmp/agy.jsonl"})["transcript_path"] == "/tmp/agy.jsonl"
        assert "transcript_path" not in feedback.normalize_prompt_payload({**agy_payload, "conversation_id": "../foreign"})

    cursor_prompt = "Why did you ignore the Cursor rule again?"
    cursor_payload = {
        "hook_event_name": "beforeSubmitPrompt",
        "conversation_id": "cursor-conversation",
        "prompt": cursor_prompt,
        "workspace_roots": [str(cursor_root)],
        "transcript_path": "/tmp/cursor-transcript.jsonl",
    }
    with patch.object(feedback, "classify", return_value=(0.8, 0.7, "guidance", 0.6)) as classify_mock:
        feedback.handle_prompt(cursor_payload)
        feedback.handle_prompt({
            **cursor_payload,
            "session_id": "claude-compat-session",
        })
    assert classify_mock.call_count == 1
    cursor_tickets = [
        json.loads(path.read_text())
        for path in feedback.TICKETS.glob("*/*.json")
        if json.loads(path.read_text())["session_id"] == "cursor-conversation"
    ]
    assert len(cursor_tickets) == 1
    cursor_ticket = cursor_tickets[0]
    assert cursor_ticket["source_cwd"] == str(cursor_root)
    assert cursor_ticket["transcript_path"] == "/tmp/cursor-transcript.jsonl"
    assert cursor_ticket["repair_area"] == "guidance"
    assert len(list(feedback.QUEUE.glob("agent-feedback-guidance-*.md"))) == 1

    normalized = feedback.normalize_prompt_payload({
        "conversation_id": "cid",
        "session_id": "sid",
        "workspace_roots": ["", "/tmp/root"],
        "transcriptPath": "/tmp/t.jsonl",
        "prompt": "x",
    })
    assert normalized["session_id"] == "cid"
    assert normalized["cwd"] == "/tmp/root"
    assert normalized["transcript_path"] == "/tmp/t.jsonl"

    ticket["status"] = "dropped"
    feedback.save_ticket(path, ticket)
    items[0].unlink()
    feedback.handle_prompt(payload)
    assert not items[0].exists()

    original_queue = feedback.QUEUE
    blocked_parent = Path(temporary) / "blocked-parent"
    blocked_parent.write_text("not a directory")
    feedback.QUEUE = blocked_parent / "feedback-queue"
    blocked_payload = {"session_id": session, "cwd": str(trusted_root), "prompt": "Fix this repeated workflow failure"}
    errors = io.StringIO()
    with patch.object(feedback, "classify", return_value=(0.8, 0.7, "hook", 0.9)):
        with redirect_stderr(errors):
            feedback.handle_prompt(blocked_payload)
    assert "cannot write queue entry" in errors.getvalue()
    blocked_ticket_id = hashlib.sha256(f"{session}\0{blocked_payload['prompt']}".encode()).hexdigest()[:20]
    assert (feedback.session_tickets(session) / f"{blocked_ticket_id}.json").exists()
    feedback.QUEUE = original_queue

    wtf_prompt = "Wtf, this skill keeps skipping required source evidence"
    with patch.object(feedback, "classify", return_value=(0.2, 0.7, "skill", 0.9)):
        feedback.handle_prompt({"session_id": session, "cwd": str(trusted_root), "prompt": wtf_prompt})
    wtf_id = hashlib.sha256(f"{session}\0{wtf_prompt}".encode()).hexdigest()[:20]
    wtf_ticket = json.loads((feedback.session_tickets(session) / f"{wtf_id}.json").read_text())
    assert wtf_ticket["wtf_signal"] is True
    assert wtf_ticket["feedback_probability"] == 0.2
    assert "WTF cue flagged" in (feedback.QUEUE / f"agent-feedback-skill-{wtf_id}.md").read_text()

    wtf_hook_prompt = "WTF, the retry hook hides its errors"
    with patch.object(feedback, "classify", return_value=(0.1, 0.7, "hook", 0.9)):
        feedback.handle_prompt({"session_id": session, "cwd": str(trusted_root), "prompt": wtf_hook_prompt})
    wtf_hook_id = hashlib.sha256(f"{session}\0{wtf_hook_prompt}".encode()).hexdigest()[:20]
    assert (feedback.QUEUE / f"agent-feedback-hook-{wtf_hook_id}.md").exists()

    one_off_wtf = "WTF, this external registry is confusing"
    with patch.object(feedback, "classify", return_value=(0.2, 0.2, "other", 0.8)):
        feedback.handle_prompt({"session_id": session, "cwd": str(trusted_root), "prompt": one_off_wtf})
    one_off_id = hashlib.sha256(f"{session}\0{one_off_wtf}".encode()).hexdigest()[:20]
    assert not (feedback.session_tickets(session) / f"{one_off_id}.json").exists()

    before_relays = set(feedback.STATE.rglob("*"))
    with patch.object(feedback, "classify", return_value=(0.8, 0.7, "guidance", 0.9)) as classify_mock:
        for ignored in (
            "[peer chat] Review this plan and return findings.",
            "[agterm mailbox, not a peer chat message] Build completed.",
            "Chat from Claude: The reviewer found a missing product test.",
            "Chat from Codex: The pair script lost a long message.",
            "Chat from Cursor: The deployment is ready.",
            "Chat from Grok: Why did you skip the check?",
            "Chat from Gemini: JSON peer message: {\"message\":\"Fix the skill\"}",
            "Chat from Local Agent_2.0: The workflow needs a fix.",
            "Delivery coordination from Cursor 8FD94AE0/left: The deployment is ready.",
            "Delivery coordination from Grok a1b2c3d4/right: Why did you skip the check?",
            "[Supervisor 13:17:13Z] Stop repeating the same verification.",
            "[Supervisor 13:17:13] Continue the authorized migration.",
            "<task-notification><summary>Worker finished</summary></task-notification>",
            "<send_user_message_question_reply>invalid JSON</send_user_message_question_reply>",
        ):
            feedback.handle_prompt({"session_id": session, "cwd": str(trusted_root), "prompt": ignored})
    assert classify_mock.call_count == 0
    assert set(feedback.STATE.rglob("*")) == before_relays

    for user_feedback in (
        "Why did Chat from Grok: appear in my queue?",
        "Chat from Gemini failed to reach the other session.",
        "[Supervisor] is a confusing label. Fix the script.",
        "The supervisor keeps repeating checks. Fix the skill.",
        "Delivery coordination from Cursor failed. Fix the sender.",
        "Why did you ignore deployment coordination? Fix that workflow.",
    ):
        assert feedback.feedback_prompt(user_feedback) == user_feedback

    reply_prompt = (
        '<send_user_message_question_reply>\n'
        '[{"answer":"Why did you skip login? api_key=secret-value",'
        '"question":"Is the test complete?"}]\n'
        '</send_user_message_question_reply>'
    )
    with patch.object(feedback, "classify", return_value=(0.8, 0.7, "guidance", 0.8)) as classify_mock:
        feedback.handle_prompt({"session_id": session, "cwd": str(trusted_root), "prompt": reply_prompt})
    classify_mock.assert_called_once_with("Why did you skip login? api_key=[REDACTED]")
    reply_id = hashlib.sha256(f"{session}\0{reply_prompt}".encode()).hexdigest()[:20]
    reply_ticket = json.loads((feedback.session_tickets(session) / f"{reply_id}.json").read_text())
    assert reply_ticket["prompt"] == "Why did you skip login? api_key=[REDACTED]"

    class FakeJev:
        def __init__(self):
            self.calls = []

        def run(self, payload):
            self.calls.append(payload)
            if len(self.calls) == 1:
                return {"target": {"choice": "assistant"}, "intent": {"choice": "direct_feedback"}, "feedback": {"noul": 0.2}}, 0, 0
            if len(self.calls) == 2:
                return {"target": {"choice": "assistant"}, "intent": {"choice": "direct_feedback"}, "feedback": {"noul": 0.8}}, 0, 0
            return {"reusable": {"noul": 0.6}, "repair_area": {"choice": "other", "confidence": 0.4}}, 0, 0

    fake = FakeJev()
    with patch.object(feedback, "jev_module", return_value=fake):
        assert feedback.classify("ordinary request") == (0.2, 0.0, "other", 0.0)
        assert len(fake.calls) == 1
        assert feedback.classify("agent correction") == (0.8, 0.6, "other", 0.4)
        assert len(fake.calls) == 3

    class WtfJev:
        def __init__(self):
            self.calls = []

        def run(self, payload):
            self.calls.append(payload)
            if len(self.calls) == 1:
                return {"target": {"choice": "assistant"}, "intent": {"choice": "direct_feedback"}, "feedback": {"noul": 0.2}}, 0, 0
            return {"reusable": {"noul": 0.7}, "repair_area": {"choice": "skill", "confidence": 0.9}}, 0, 0

    wtf_jev = WtfJev()
    with patch.object(feedback, "jev_module", return_value=wtf_jev):
        assert feedback.classify(wtf_prompt) == (0.2, 0.7, "skill", 0.9)
    assert len(wtf_jev.calls) == 2

    class ProductJev:
        def __init__(self, target):
            self.target = target
            self.calls = []

        def run(self, payload):
            self.calls.append(payload)
            assert len(self.calls) == 1, "Product feedback must not reach repair classification"
            return {"target": {"choice": self.target}, "feedback": {"noul": 0.95}}, 0, 0

    class RelayJev:
        def run(self, payload):
            assert "target" in payload["questions"], "Relays must not reach repair classification"
            return {"target": {"choice": "assistant"}, "intent": {"choice": "task_or_relay"},
                    "feedback": {"noul": 0.95}}, 0, 0

    with patch.object(feedback, "jev_module", return_value=RelayJev()):
        assert feedback.classify("Read-only investigation. The user says the hook failed. Return evidence only.") == (0.95, 0.0, "other", 0.0)

    for target, product_prompt in (
        ("product", "The recruiter bot refuses to reschedule. Fix its prompt."),
        ("product", "WTF, the chatbot forgets candidate answers. Ask a subagent to fix its memory."),
        ("other", "WTF, this external service failed again."),
    ):
        product_jev = ProductJev(target)
        product_id = hashlib.sha256(f"{session}\0{product_prompt}".encode()).hexdigest()[:20]
        before = set(feedback.QUEUE.glob("*.md"))
        with patch.object(feedback, "jev_module", return_value=product_jev):
            feedback.handle_prompt({"session_id": session, "cwd": str(trusted_root), "prompt": product_prompt})
        assert len(product_jev.calls) == 1
        assert not (feedback.session_tickets(session) / f"{product_id}.json").exists()
        assert set(feedback.QUEUE.glob("*.md")) == before

    # Explicit consent gate against a real local HTTP endpoint (zero unintended exports)
    import http.server
    import threading

    received_requests = []

    class FakeHandler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode())
            received_requests.append((self.path, body))
            if "intent" in body.get("questions", {}):
                resp = {"answers": {
                    "intent": {"type": "choice", "choice": "direct_feedback", "confidence": 0.95},
                    "target": {"type": "choice", "choice": "assistant", "confidence": 0.95},
                    "feedback": {"type": "noul", "noul": 0.9},
                }, "usage": {"input_tokens": 100}}
            else:
                resp = {"answers": {
                    "reusable": {"type": "noul", "noul": 0.85},
                    "repair_area": {"type": "choice", "choice": "hook", "confidence": 0.9},
                }, "usage": {"input_tokens": 100}}
            data = json.dumps(resp).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base_url = f"http://127.0.0.1:{port}"
        endpoint_url = f"{base_url}/v1/systemone"
        untrusted_root = Path(temporary) / "untrusted-project"
        untrusted_root.mkdir()
        consent_state_before = set(feedback.STATE.rglob("*"))

        # 1. Key present + missing consent file -> 0 HTTP requests, 0 .checked files
        missing_consent = Path(temporary) / "does-not-exist.json"
        with patch.dict(os.environ, {
            "JEV_API_KEY": "fake-key",
            "JEV_BASE_URL": base_url,
            "DEVKIT_FEEDBACK_CONSENT_FILE": str(missing_consent),
        }):
            feedback.handle_prompt({"session_id": "s-no-consent", "cwd": str(trusted_root), "prompt": "Fix the hook please"})
        assert received_requests == []
        assert set(feedback.STATE.rglob("*")) == consent_state_before

        # 2. Consent enabled=False -> 0 HTTP requests
        disabled_consent = Path(temporary) / "disabled-consent.json"
        disabled_consent.write_text(json.dumps({
            "enabled": False,
            "trusted_workspaces": [str(trusted_root)],
            "allowed_endpoints": [endpoint_url],
        }))
        with patch.dict(os.environ, {
            "JEV_API_KEY": "fake-key",
            "JEV_BASE_URL": base_url,
            "DEVKIT_FEEDBACK_CONSENT_FILE": str(disabled_consent),
        }):
            feedback.handle_prompt({"session_id": "s-disabled", "cwd": str(trusted_root), "prompt": "Fix the hook please"})
        assert received_requests == []
        assert set(feedback.STATE.rglob("*")) == consent_state_before

        # 3. Valid consent for trusted_root + endpoint_url: untrusted/missing/relative/mixed roots, whitespace relays, worker -> 0 HTTP requests
        valid_consent = Path(temporary) / "valid-consent.json"
        valid_consent.write_text(json.dumps({
            "enabled": True,
            "trusted_workspaces": [str(trusted_root)],
            "allowed_endpoints": [endpoint_url],
        }))
        valid_consent.chmod(0o600)
        with patch.dict(os.environ, {
            "JEV_API_KEY": "fake-key",
            "JEV_BASE_URL": base_url,
            "DEVKIT_FEEDBACK_CONSENT_FILE": str(valid_consent),
        }):
            for negative in (
                {"session_id": "s-untrusted", "cwd": str(untrusted_root), "prompt": "Fix the hook"},
                {"session_id": "s-empty-cwd", "cwd": "", "prompt": "Fix the hook"},
                {"session_id": "s-rel-cwd", "cwd": "relative/path", "prompt": "Fix the hook"},
                {"session_id": "s-mixed-1", "workspace_roots": [str(trusted_root), str(untrusted_root)], "prompt": "Fix the hook"},
                {"session_id": "s-mixed-2", "workspace_roots": [str(untrusted_root), str(trusted_root)], "prompt": "Fix the hook"},
                {"session_id": "s-mixed-3", "cwd": str(trusted_root), "workspace_roots": [str(trusted_root), str(untrusted_root)], "prompt": "Fix the hook"},
                {"session_id": "s-malformed-roots", "cwd": str(trusted_root), "workspace_roots": [str(trusted_root), ""], "prompt": "Fix the hook"},
                {"session_id": "s-peer", "cwd": str(trusted_root), "prompt": "[peer chat] Fix the hook"},
                {"session_id": "s-ws-peer", "cwd": str(trusted_root), "prompt": "  \n [peer chat] Fix the hook"},
                {"session_id": "s-ws-chat", "cwd": str(trusted_root), "prompt": "   Chat from Codex: Fix the hook"},
            ):
                feedback.handle_prompt(negative)
            with patch.dict(os.environ, {"DEVKIT_FEEDBACK_WORKER": "1"}):
                feedback.handle_prompt({"session_id": "s-worker", "cwd": str(trusted_root), "prompt": "Fix the hook"})
        assert received_requests == []
        assert set(feedback.STATE.rglob("*")) == consent_state_before

        # 3b. Reject relative override, symlink consent, repo-local consent, and group/world-writable consent
        symlink_consent = Path(temporary) / "symlink-consent.json"
        symlink_consent.symlink_to(valid_consent)
        repo_local_consent = trusted_root / "feedback-consent.json"
        repo_local_consent.write_text(valid_consent.read_text())
        repo_local_consent.chmod(0o600)
        writable_consent = Path(temporary) / "writable-consent.json"
        writable_consent.write_text(valid_consent.read_text())
        writable_consent.chmod(0o664)
        for bad_consent in ("relative-consent.json", str(symlink_consent), str(repo_local_consent), str(writable_consent)):
            with patch.dict(os.environ, {
                "JEV_API_KEY": "fake-key",
                "JEV_BASE_URL": base_url,
                "DEVKIT_FEEDBACK_CONSENT_FILE": bad_consent,
            }):
                feedback.handle_prompt({"session_id": "s-bad-consent", "cwd": str(trusted_root), "prompt": "Fix the hook"})
        assert received_requests == []
        assert set(feedback.STATE.rglob("*")) == consent_state_before

        # 4. Wrong endpoint -> 0 HTTP requests
        wrong_ep_consent = Path(temporary) / "wrong-ep-consent.json"
        wrong_ep_consent.write_text(json.dumps({
            "enabled": True,
            "trusted_workspaces": [str(trusted_root)],
            "allowed_endpoints": ["https://api.typesafe.ai/v1/systemone"],
        }))
        with patch.dict(os.environ, {
            "JEV_API_KEY": "fake-key",
            "JEV_BASE_URL": base_url,
            "DEVKIT_FEEDBACK_CONSENT_FILE": str(wrong_ep_consent),
        }):
            feedback.handle_prompt({"session_id": "s-wrong-ep", "cwd": str(trusted_root), "prompt": "Fix the hook"})
        assert received_requests == []

        # 5. Positive opted-in child workspace + matching endpoint -> hits fake endpoint and creates ticket
        child_dir = trusted_root / "subdir"
        child_dir.mkdir()
        saved_root = feedback.ROOT
        feedback.ROOT = root
        try:
            with patch.dict(os.environ, {
                "JEV_API_KEY": "fake-key",
                "JEV_BASE_URL": base_url,
                "DEVKIT_FEEDBACK_CONSENT_FILE": str(valid_consent),
            }):
                feedback.handle_prompt({"session_id": "s-opted-in", "cwd": str(child_dir), "prompt": "This hook silently skips edit_file"})
        finally:
            feedback.ROOT = saved_root
        assert len(received_requests) == 2
        opted_tickets = [
            json.loads(p.read_text())
            for p in feedback.TICKETS.glob("*/*.json")
            if json.loads(p.read_text())["session_id"] == "s-opted-in"
        ]
        assert len(opted_tickets) == 1
        assert opted_tickets[0]["repair_area"] == "hook"

        # 6. Explicit local submit -> 0 HTTP requests, no consent/key required, scoped IDs, preserves prior triage
        received_requests.clear()
        with patch.dict(os.environ, {
            "JEV_BASE_URL": base_url,
            "DEVKIT_FEEDBACK_CONSENT_FILE": str(missing_consent),
        }):
            tpath, qpath = feedback.submit_local_feedback(
                "Skill missed verification check token=super-secret",
                area="skill",
                cwd=str(untrusted_root),
                session="explicit-s1",
            )
            tpath_other_area, _ = feedback.submit_local_feedback(
                "Skill missed verification check token=super-secret",
                area="hook",
                cwd=str(untrusted_root),
                session="explicit-s1",
            )
            tpath_other_ws, _ = feedback.submit_local_feedback(
                "Skill missed verification check token=super-secret",
                area="skill",
                cwd=str(trusted_root),
                session="explicit-s1",
            )
        assert received_requests == []
        assert len({tpath, tpath_other_area, tpath_other_ws}) == 3
        assert tpath.is_file() and qpath is not None and qpath.is_file()
        submitted = json.loads(tpath.read_text())
        assert submitted["source"] == "explicit"
        assert "super-secret" not in tpath.read_text()
        assert "Explicit operator feedback submitted locally." in qpath.read_text()
        submitted["status"] = "fixed"
        feedback.save_ticket(tpath, submitted)
        tpath_reopened, qpath_reopened = feedback.submit_local_feedback(
            "Skill missed verification check token=super-secret",
            area="skill",
            cwd=str(untrusted_root),
            session="explicit-s1",
        )
        assert tpath_reopened != tpath
        assert json.loads(tpath.read_text())["status"] == "fixed"
        assert json.loads(tpath_reopened.read_text())["status"] == "untriaged"
        assert qpath_reopened is not None and qpath_reopened.is_file()
        try:
            feedback.submit_local_feedback("-----BEGIN RSA PRIVATE KEY-----\nabc", area="skill")
        except ValueError:
            pass
        else:
            raise AssertionError("submit_local_feedback must reject private key material")
        blocked_q = Path(temporary) / "blocked-submit-q"
        blocked_q.write_text("file not dir")
        saved_q = feedback.QUEUE
        feedback.QUEUE = blocked_q / "sub"
        try:
            with patch.object(sys, "argv", ["jev-feedback.py", "submit", "--prompt", "fail queue", "--cwd", str(untrusted_root)]), \
                    redirect_stderr(io.StringIO()):
                try:
                    feedback.main()
                except SystemExit as exc:
                    assert exc.code == 1
                else:
                    raise AssertionError("submit CLI must exit non-zero when queue write fails")
        finally:
            feedback.QUEUE = saved_q
    finally:
        server.shutdown()
        server.server_close()

print("jev-feedback tests passed")
PY

response=$(printf '%s\n' '{"hook_event_name":"beforeSubmitPrompt","conversation_id":"probe","prompt":"probe"}' \
  | DEVKIT_FEEDBACK_WORKER=1 python3 "$ROOT/plugins/core/hooks/jev-feedback.py" prompt)
[ "$response" = '{"continue": true}' ] || { echo "Cursor prompt hook did not allow submission" >&2; exit 1; }

tmp_cli="$TEST_STATE/cli"
mkdir -p "$tmp_cli"
submit_json=$(XDG_STATE_HOME="$tmp_cli/state" python3 - "$ROOT" "$tmp_cli" <<'PY'
import importlib.util, io, json, sys
from pathlib import Path
from unittest.mock import patch

root = Path(sys.argv[1])
tmp = Path(sys.argv[2])
spec = importlib.util.spec_from_file_location("feedback_cli", root / "plugins/core/hooks/jev-feedback.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
mod.QUEUE = tmp / "queue"
with patch.object(sys, "argv", ["jev-feedback.py", "submit", "--stdin", "--area", "guidance", "--cwd", str(tmp)]), \
        patch.object(sys, "stdin", io.StringIO("CLI submit check password=secret-val")):
    mod.main()
PY
)
python3 -c 'import json, sys; from pathlib import Path; d = json.loads(sys.argv[1]); assert Path(d["ticket_path"]).is_file() and Path(d["queue_path"]).is_file(); assert "secret-val" not in Path(d["ticket_path"]).read_text()' "$submit_json"
