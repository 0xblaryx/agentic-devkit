#!/usr/bin/env python3

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PAIR_PROMPT = re.compile(r"^\s*(?:Chat from [\w][\w .-]{0,63}: |\[peer chat\](?:\s|:|$))")
COORD_PROMPT = re.compile(
    r"^\s*Delivery coordination from [\w][\w .-]{0,63} [0-9A-Fa-f]{8}/(?:left|right): "
)


def additional_context(prompt: str) -> str | None:
    if COORD_PROMPT.match(prompt):
        coord_doc = ROOT / "plugins/core/skills/git/references/coordination.md"
        peer_script = ROOT / "plugins/core/skills/pair/scripts/peer-chat.py"
        return (
            "DEVKIT DELIVERY COORDINATION: This prompt is incoming delivery coordination. "
            f"Follow {coord_doc}. Do not activate devkit-pair's manual split gate or sole-writer rule. "
            f"Reply via {peer_script} --coordination ONLY if the message asks an unanswered question or needs "
            "an ownership/revision decision. Never reply to pure acknowledgments, confirmations, or final "
            "receipts (e.g. Acknowledged/Confirmed/Принял/no action needed) — record the state locally and stop. "
            "Default to cooperation, not blocking: commits already on the target branch ship together without "
            "cherry-picking, and batch ready peer commits into one rollout when possible; "
            "never ask a peer to hold a non-deploying git push or CI build (unless pushing auto-deploys or cancels "
            "your running build); scope any hold strictly to an executing deploy/reload window."
        )
    if PAIR_PROMPT.match(prompt):
        pair_skill = ROOT / "plugins/core/skills/pair/SKILL.md"
        mailbox_script = ROOT / "plugins/core/skills/pair/scripts/mailbox-chat.py"
        return (
            "DEVKIT PAIR MESSAGE: This prompt arrived from a paired agterm peer. "
            f"Activate devkit-pair ({pair_skill}) BEFORE routing the task inside the message. "
            "Keep this pane read-only unless the user directly authorized writes here. "
            "Reply to the peer in this same turn through the verified peer transport "
            f"({mailbox_script} or its configured receiver hooks) — writing only in your own pane never reaches the peer."
        )
    return None


def main() -> int:
    if sys.stdin.isatty():
        return 0
    try:
        payload = json.load(sys.stdin)
    except (ValueError, OSError):
        return 0
    if not isinstance(payload, dict):
        return 0
    if payload.get("hook_event_name") == "beforeSubmitPrompt":
        print(json.dumps({"continue": True}))
        return 0
    prompt = payload.get("prompt")
    if not isinstance(prompt, str) or not prompt:
        return 0
    context = additional_context(prompt)
    if not context:
        return 0
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "UserPromptSubmit",
                    "additionalContext": context,
                }
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
