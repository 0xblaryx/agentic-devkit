import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from project_manager import core, session_context


class SessionContextTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.codex_home = self.tmp / ".codex"
        self.agy_home = self.tmp / ".gemini/antigravity-cli"
        self.claude_home = self.tmp / ".claude"
        (self.codex_home / "sessions").mkdir(parents=True)
        (self.agy_home / "brain/conv1/.system_generated/logs").mkdir(parents=True)
        (self.claude_home / "projects/repo").mkdir(parents=True)
        self.enterContext(patch.dict(os.environ, {
            "CODEX_HOME": str(self.codex_home),
            "AGY_HOME": str(self.agy_home),
            "CLAUDE_CONFIG_DIR": str(self.claude_home),
        }))

    def test_redact_text_preserves_newlines_and_long_manual_handoff(self):
        long_para = "Line one with api_key=supersecret123\n\n" + ("word " * 250) + "\n<!-- html comment -->"
        redacted = session_context.redact_text(long_para)
        self.assertIn("\n\n", redacted)
        self.assertNotIn("supersecret123", redacted)
        self.assertIn("<!-- html comment -->", redacted)
        self.assertGreater(len(redacted), 1000)

    def test_normalize_summary_enforces_multilingual_utf8_byte_limit(self):
        text = "Привет " * 2000  # >16384 UTF-8 bytes
        with self.assertRaises(core.ProjectError):
            session_context.normalize_summary(text)

    def test_codex_turn_idle_distinguishes_model_waiting_from_completed(self):
        rollout = self.codex_home / "sessions/rollout.jsonl"
        rollout.write_text("\n".join([
            json.dumps({"type": "session_meta", "payload": {"cwd": "/repo"}}),
            json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}),
            json.dumps({"type": "event_msg", "payload": {"type": "user_message", "message": "fix bug"}}),
        ]) + "\n")
        state, _ = session_context.turn_idle("codex", str(rollout))
        self.assertEqual(state, "busy")

        with rollout.open("a") as f:
            f.write(json.dumps({"type": "event_msg", "payload": {"type": "task_complete"}}) + "\n")
        state, mark = session_context.turn_idle("codex", str(rollout))
        self.assertEqual(state, "idle")
        self.assertIsNotNone(mark)

    def test_agy_and_claude_turn_idle_positive_evidence(self):
        agy_log = self.agy_home / "brain/conv1/.system_generated/logs/transcript.jsonl"
        agy_log.write_text("\n".join([
            json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "hi"}),
            json.dumps({"type": "PLANNER_RESPONSE", "source": "MODEL", "tool_calls": [{"name": "bash"}]}),
        ]) + "\n")
        self.assertEqual(session_context.turn_idle("agy", str(agy_log))[0], "busy")
        with agy_log.open("a") as f:
            f.write(json.dumps({"type": "PLANNER_RESPONSE", "source": "MODEL", "content": "Done."}) + "\n")
        self.assertEqual(session_context.turn_idle("agy", str(agy_log))[0], "idle")

        claude_log = self.claude_home / "projects/repo/s1.jsonl"
        claude_log.write_text("\n".join([
            json.dumps({"type": "user", "message": {"role": "user", "content": "go"}}),
            json.dumps({"type": "assistant", "message": {"role": "assistant", "stop_reason": "tool_use"}}),
        ]) + "\n")
        self.assertEqual(session_context.turn_idle("claude", str(claude_log))[0], "busy")
        with claude_log.open("a") as f:
            f.write(json.dumps({"type": "assistant", "message": {"role": "assistant", "stop_reason": "end_turn"}}) + "\n")
            f.write(json.dumps({"type": "cost-state"}) + "\n")
        self.assertEqual(session_context.turn_idle("claude", str(claude_log))[0], "idle")

    def test_symlink_and_untrusted_transcript_rejected(self):
        outside = self.tmp / "outside.jsonl"
        outside.write_text(json.dumps({"type": "event_msg", "payload": {"type": "task_complete"}}) + "\n")
        link = self.codex_home / "sessions/link.jsonl"
        link.symlink_to(outside)
        self.assertFalse(session_context.is_trusted_transcript("codex", link))
        self.assertEqual(session_context.turn_idle("codex", str(link))[0], "unknown")

    def test_extract_excerpt_redacts_and_checks_watermark(self):
        rollout = self.codex_home / "sessions/r2.jsonl"
        rollout.write_text("\n".join([
            json.dumps({"type": "session_meta", "payload": {"cwd": str(self.tmp)}}),
            json.dumps({"type": "event_msg", "payload": {"type": "user_message", "message": "Use Bearer tok123456"}}),
            json.dumps({"type": "event_msg", "payload": {"type": "agent_message", "message": "Finished tests"}}),
            json.dumps({"type": "event_msg", "payload": {"type": "task_complete"}}),
        ]) + "\n")
        mark = session_context.watermark(rollout)
        excerpt, _ = session_context.extract_excerpt("codex", str(rollout), self.tmp, expected_watermark=mark)
        self.assertIsNotNone(excerpt)
        self.assertNotIn("tok123456", excerpt)
        self.assertIn("Finished tests", excerpt)
        mismatch, warnings = session_context.extract_excerpt("codex", str(rollout), self.tmp, expected_watermark=[0, 0, 0, 0])
        self.assertIsNone(mismatch)
        self.assertTrue(warnings)


if __name__ == "__main__":
    unittest.main()
