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

    def test_uuidv7_and_prepare_codex_rollout_rewrites_paths_and_mints_new_thread(self):
        src_tid = "01a2b28b-ac7a-73d1-99c9-2fed2ff0031a"
        dst_tid = session_context.uuidv7()
        self.assertEqual(dst_tid[14], "7")
        self.assertIn(dst_tid[19], "89ab")
        day_dir = self.codex_home / "sessions/2026/12/26"
        day_dir.mkdir(parents=True)
        rollout = day_dir / f"rollout-2026-12-26T16-30-27-{src_tid}.jsonl"
        mac_root = "/Users/blaryx/www/demo"
        fb_root = "/home/dev/projects/.worktrees/demo/feat-1234567890"
        records = [
            {"type": "session_meta", "payload": {
                "id": src_tid, "session_id": src_tid, "cwd": mac_root,
                "runtime_workspace_roots": [mac_root, mac_root + "/sub"],
            }},
            {"type": "turn_context", "payload": {"cwd": mac_root + "/apps/api"}},
            {"type": "event_msg", "payload": {
                "type": "thread_settings_applied", "thread_id": src_tid,
                "thread_settings": {"permission_profile": {"entries": [{"path": mac_root}]}},
            }},
            {"type": "response_item", "payload": {
                "type": "message", "role": "user",
                "content": [{"type": "input_text", "text": f"<environment_context>\n  <cwd>{mac_root}</cwd>\n</environment_context>"}],
            }},
            {"type": "response_item", "payload": {
                "type": "message", "role": "user",
                "content": [{"type": "input_text", "text": f"Example with U+2028\u2028 and quoted <environment_context><cwd>{mac_root}</cwd></environment_context>"}],
            }},
            {"type": "response_item", "payload": {
                "type": "custom_tool_call_output",
                "output": f"cwd={mac_root} thread={src_tid}",
            }},
            {"type": "event_msg", "payload": {
                "type": "user_message",
                "message": f"Keep prose note about {mac_root} intact.",
            }},
        ]
        # Write raw UTF-8 including literal U+2028 (ensure_ascii=False) to verify LF-only splitting!
        rollout.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", encoding="utf-8")
        mark = session_context.watermark(rollout)
        agent = {"provider": "codex", "thread": src_tid, "transcript": str(rollout), "root": mac_root, "watermark": mark}
        self.assertTrue(session_context.can_resume_codex(agent))
        self.assertFalse(session_context.can_resume_codex({**agent, "watermark": None}))
        self.assertFalse(session_context.can_resume_codex({**agent, "thread": "11111111-1111-1111-1111-111111111111"}))

        relpath, data, digest = session_context.prepare_codex_rollout(
            str(rollout), source_thread=src_tid, target_thread=dst_tid,
            source_root=mac_root, target_root=fb_root, expected_watermark=mark,
        )
        self.assertEqual(relpath, f"2026/12/26/rollout-2026-12-26T16-30-27-{dst_tid}.jsonl")
        self.assertEqual(len(digest), 64)
        parsed = [json.loads(line) for line in data.decode("utf-8").split("\n") if line]
        self.assertEqual(parsed[0]["payload"]["id"], dst_tid)
        self.assertEqual(parsed[0]["payload"]["session_id"], dst_tid)
        self.assertEqual(parsed[0]["payload"]["forked_from_id"], src_tid)
        self.assertEqual(parsed[0]["payload"]["cwd"], fb_root)
        self.assertEqual(parsed[0]["payload"]["runtime_workspace_roots"], [fb_root, fb_root + "/sub"])
        self.assertEqual(parsed[1]["payload"]["cwd"], fb_root + "/apps/api")
        self.assertEqual(parsed[2]["payload"]["thread_id"], dst_tid)
        self.assertEqual(parsed[2]["payload"]["thread_settings"]["permission_profile"]["entries"][0]["path"], fb_root)
        self.assertIn(f"<cwd>{fb_root}</cwd>", parsed[3]["payload"]["content"][0]["text"])
        # Quoted <environment_context> in user prose, literal U+2028, tool output, and user_message stay untouched!
        self.assertIn(f"<cwd>{mac_root}</cwd>", parsed[4]["payload"]["content"][0]["text"])
        self.assertIn("\u2028", parsed[4]["payload"]["content"][0]["text"])
        self.assertIn(mac_root, parsed[5]["payload"]["output"])
        self.assertIn(src_tid, parsed[5]["payload"]["output"])
        self.assertIn(mac_root, parsed[6]["payload"]["message"])

        # Missing or drifted watermark must fail.
        with self.assertRaisesRegex(core.ProjectError, "watermark"):
            session_context.prepare_codex_rollout(
                str(rollout), source_thread=src_tid, target_thread=dst_tid,
                source_root=mac_root, target_root=fb_root, expected_watermark=None,
            )
        with self.assertRaisesRegex(core.ProjectError, "changed since idle gate"):
            session_context.prepare_codex_rollout(
                str(rollout), source_thread=src_tid, target_thread=dst_tid,
                source_root=mac_root, target_root=fb_root, expected_watermark=[0, 0, 0, 0],
            )

        # Malformed JSONL line makes rollout ineligible (falls back cleanly to summary path).
        with rollout.open("a", encoding="utf-8") as fh:
            fh.write("{broken json\n")
        bad_mark = session_context.watermark(rollout)
        self.assertFalse(session_context.can_resume_codex({**agent, "watermark": bad_mark}))


if __name__ == "__main__":
    unittest.main()
