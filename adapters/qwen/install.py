#!/usr/bin/env python3
import json
import os
from pathlib import Path
import shlex
import sys


MANAGED_PRE_MARKER = "/adapters/qwen/hook.py"
MANAGED_PAIR_PROMPT_MARKER = "/plugins/core/hooks/pair-prompt-gate.py"
MANAGED_PROMPT_MARKER = "/plugins/core/hooks/jev-feedback.py"
RULE_SENTINEL = "# devkit skill policy"


def build_pre_command(root, server_command):
    cmd = ["python3", str(root / "adapters/qwen/hook.py")]
    if server_command:
        parts = shlex.split(server_command)
        if "--config" in parts:
            cmd.extend(["--server-config", parts[parts.index("--config") + 1]])
        if "--require-config" in parts:
            cmd.append("--require-server-config")
    return " ".join(shlex.quote(part) for part in cmd)


def strip_managed(groups, marker):
    cleaned = []
    for group in groups or []:
        if not isinstance(group, dict):
            continue
        hooks = [
            h for h in (group.get("hooks") or [])
            if not (isinstance(h, dict) and marker in str(h.get("command", "")))
        ]
        if hooks:
            copy = dict(group)
            copy["hooks"] = hooks
            cleaned.append(copy)
    return cleaned


def install_rule(qwen_dir, policy_text):
    rules_dir = qwen_dir / "rules"
    rules_dir.mkdir(parents=True, exist_ok=True)
    rule_path = rules_dir / "devkit-skill-policy.md"
    if rule_path.is_symlink() or (
        rule_path.is_file() and RULE_SENTINEL not in rule_path.read_text(errors="ignore")
    ):
        print(f"    NOTICE: kept your own {rule_path} — devkit did not overwrite it.")
        return
    content = (
        "---\n"
        'description: "devkit skill selection policy"\n'
        "---\n\n"
        f"{RULE_SENTINEL}\n\n"
        f"{policy_text.rstrip()}\n"
    )
    rule_path.write_text(content)


def install_hooks(root, qwen_dir, server_command):
    qwen_dir.mkdir(parents=True, exist_ok=True)
    settings_path = qwen_dir / "settings.json"
    if settings_path.is_file():
        data = json.loads(settings_path.read_text())
    else:
        data = {}
    if not isinstance(data, dict):
        raise SystemExit(f"ERROR: {settings_path} is not a JSON object")

    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        hooks = {}

    pre_cmd = build_pre_command(root, server_command)
    pre_groups = strip_managed(hooks.get("PreToolUse"), MANAGED_PRE_MARKER)
    pre_groups.append({
        "matcher": "read_file|edit|write_file|notebook_edit|run_shell_command|skill",
        "hooks": [{
            "type": "command",
            "name": "devkit-pre-tool-gate",
            "command": pre_cmd,
            "timeout": 15,
        }],
    })
    hooks["PreToolUse"] = pre_groups

    pair_prompt_cmd = " ".join(shlex.quote(p) for p in [
        "python3", str(root / "plugins/core/hooks/pair-prompt-gate.py")
    ])
    prompt_cmd = " ".join(shlex.quote(p) for p in [
        "python3", str(root / "plugins/core/hooks/jev-feedback.py"), "prompt"
    ])
    prompt_groups = strip_managed(hooks.get("UserPromptSubmit"), MANAGED_PAIR_PROMPT_MARKER)
    prompt_groups = strip_managed(prompt_groups, MANAGED_PROMPT_MARKER)
    prompt_groups.append({
        "hooks": [{
            "type": "command",
            "name": "devkit-pair-prompt-gate",
            "command": pair_prompt_cmd,
            "timeout": 5,
        }],
    })
    prompt_groups.append({
        "hooks": [{
            "type": "command",
            "name": "devkit-jev-feedback",
            "command": prompt_cmd,
            "timeout": 15,
        }],
    })
    hooks["UserPromptSubmit"] = prompt_groups

    data["hooks"] = hooks
    tmp = settings_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    tmp.replace(settings_path)


def main():
    root = Path(sys.argv[1]).resolve()
    qwen_dir = Path(sys.argv[2]).expanduser()
    server_command = sys.argv[3] if len(sys.argv) > 3 else ""
    policy_text = os.environ.get("QWEN_SKILL_POLICY", "")
    if not policy_text:
        raise SystemExit("ERROR: QWEN_SKILL_POLICY is empty")
    install_rule(qwen_dir, policy_text)
    install_hooks(root, qwen_dir, server_command)
    print(f"    Qwen:    policy rule & PreToolUse/UserPromptSubmit hooks installed in {qwen_dir}")


if __name__ == "__main__":
    main()
