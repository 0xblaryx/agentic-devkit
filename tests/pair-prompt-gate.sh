#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HOOK="$ROOT/plugins/core/hooks/pair-prompt-gate.py"

python3 - "$HOOK" "$ROOT" <<'PY'
import json
import subprocess
import sys

hook, root = sys.argv[1], sys.argv[2]


def run(payload):
    raw = payload if isinstance(payload, str) else json.dumps(payload)
    proc = subprocess.run(
        ["python3", hook],
        input=raw,
        text=True,
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0, (proc.returncode, proc.stderr)
    return proc.stdout


for silent in (
    {"prompt": "Review this PR"},
    {"prompt": "Please fix the bug. Earlier someone sent Chat from Agy: hello"},
    {"prompt": "[agterm mailbox, not a peer chat message] hello"},
    {"prompt": ""},
    {},
    "not valid json",
):
    out = run(silent)
    assert out.strip() == "", f"expected silent output for {silent!r}, got {out!r}"

for incoming in (
    {"prompt": "Chat from Agy: Please review our implementation plan."},
    {"prompt": "  Chat from Codex: Check the migration."},
    {"prompt": "[peer chat] Please review our plan."},
):
    out = run(incoming)
    data = json.loads(out)
    specific = data["hookSpecificOutput"]
    assert specific["hookEventName"] == "UserPromptSubmit", data
    ctx = specific["additionalContext"]
    assert "devkit-pair" in ctx, ctx
    assert f"{root}/plugins/core/skills/pair/SKILL.md" in ctx, ctx
    assert f"{root}/plugins/core/skills/pair/scripts/mailbox-chat.py" in ctx, ctx
    assert "same turn" in ctx, ctx

coord_out = run({"prompt": "Delivery coordination from Agy 5b065f0d/left: pushing master"})
coord = json.loads(coord_out)["hookSpecificOutput"]
assert coord["hookEventName"] == "UserPromptSubmit", coord
coord_ctx = coord["additionalContext"]
assert f"{root}/plugins/core/skills/git/references/coordination.md" in coord_ctx, coord_ctx
assert "devkit-pair" in coord_ctx and "do not activate" in coord_ctx.lower(), coord_ctx
assert "never reply to" in coord_ctx.lower() and "acknowledg" in coord_ctx.lower(), coord_ctx
assert "only if" in coord_ctx.lower() or "only when" in coord_ctx.lower(), coord_ctx
assert "non-deploying" in coord_ctx.lower() and "hold" in coord_ctx.lower(), coord_ctx
assert "already on the target branch" in coord_ctx.lower() and "cherry-picking" in coord_ctx.lower(), coord_ctx

cursor_out = run({"hook_event_name": "beforeSubmitPrompt", "prompt": "Chat from Agy: hi"})
assert json.loads(cursor_out) == {"continue": True}, cursor_out
PY

echo "pair-prompt-gate tests passed"
