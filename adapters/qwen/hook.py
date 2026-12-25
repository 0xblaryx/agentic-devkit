#!/usr/bin/env python3
import argparse
import json
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
ALIASES = {
    "read_file": "Read",
    "edit": "Edit",
    "edit_file": "Edit",
    "notebook_edit": "Edit",
    "write_file": "Write",
    "run_shell_command": "Bash",
}
EDITS = {"Edit", "Write", "MultiEdit", "apply_patch"}


def deny(reason):
    print(json.dumps({
        "continue": True,
        "decision": "deny",
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        },
    }))
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--server-config", type=Path)
    parser.add_argument("--require-server-config", action="store_true")
    args = parser.parse_args()
    try:
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict):
            return deny("devkit: Qwen supplied an invalid hook payload.")
        raw_tool = payload.get("tool_name", payload.get("toolName", ""))
        if not isinstance(raw_tool, str):
            return deny("devkit: Qwen supplied an invalid tool name.")
        inputs = payload.get("tool_input", payload.get("toolInput", {}))
        if not isinstance(inputs, dict):
            return deny("devkit: Qwen supplied invalid tool inputs.")
        inputs = dict(inputs)
        sid = payload.get("session_id", payload.get("sessionId", ""))
        payload["session_id"] = sid

        if raw_tool == "skill":
            return 0

        tool = ALIASES.get(raw_tool, raw_tool)
        target = inputs.get("file_path", inputs.get("target_file", inputs.get("path")))
        if target is not None:
            inputs.update(path=target, file_path=target)
        payload.update(tool_name=tool, tool_input=inputs)

        commands = []
        if tool == "Bash":
            server = ["sh", str(ROOT / "plugins/core/hooks/dev-server-gate.sh")]
            if args.server_config:
                server.extend(["--config", str(args.server_config)])
            if args.require_server_config:
                server.append("--require-config")
            commands.extend([
                ["sh", str(ROOT / "plugins/core/hooks/peer-cli-gate.sh")],
                ["sh", str(ROOT / "plugins/core/hooks/delivery-coord-gate.sh")],
                server,
            ])

        for command in commands:
            result = subprocess.run(command, input=json.dumps(payload), capture_output=True, text=True, timeout=12)
            output = json.loads(result.stdout) if result.stdout.strip() else {}
            if not isinstance(output, dict) or not isinstance(output.get("hookSpecificOutput", {}), dict):
                return deny("devkit: invalid decision from " + Path(command[1]).name)
            details = output.get("hookSpecificOutput", {})
            decision = details.get("permissionDecision", output.get("decision"))
            if result.returncode or decision in {"deny", "block"}:
                reason = details.get("permissionDecisionReason", output.get("reason"))
                return deny(reason or result.stderr.strip() or "devkit: hook failed: " + Path(command[1]).name)
        return 0
    except (OSError, ValueError, TypeError, subprocess.TimeoutExpired) as error:
        return deny("devkit: could not verify this Qwen tool call: " + str(error))


if __name__ == "__main__":
    sys.exit(main())
