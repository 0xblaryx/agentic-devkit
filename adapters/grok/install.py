import json
from pathlib import Path
import re
import shlex
import sys
import tempfile


def write_file(path, content):
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(content)
    try:
        if path.exists():
            temporary.chmod(path.stat().st_mode & 0o777)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def is_managed(command):
    try:
        return any(value.endswith(("/adapters/grok/hook.py", "/plugins/core/hooks/pair-prompt-gate.py",
                                   "/plugins/core/hooks/jev-feedback.py",
                                   "/plugins/core/hooks/browser-cleanup.py"))
                   for value in shlex.split(command))
    except ValueError:
        return False


def install(root, grok_home, server_command):
    hooks_file = grok_home / "hooks/devkit-toolkit.json"
    data = json.loads(hooks_file.read_text()) if hooks_file.exists() else {}
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError("Grok hooks must be an object")
    for event, groups in hooks.items():
        if not isinstance(groups, list):
            raise ValueError("Grok hook groups must be arrays")
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get("hooks", []), list):
                raise ValueError("Invalid Grok hook group")
            handlers = group.get("hooks", [])
            if not all(isinstance(handler, dict) for handler in handlers):
                raise ValueError("Invalid Grok hook handler")
            group["hooks"] = [handler for handler in handlers if not is_managed(handler.get("command", ""))]
        hooks[event] = [group for group in groups if group.get("hooks")]

    server_args = shlex.split(server_command)
    config = server_args[server_args.index("--config") + 1]
    command = ["python3", str(root / "adapters/grok/hook.py"), "--server-config", config]
    if "--require-config" in server_args:
        command.append("--require-server-config")
    hooks.setdefault("PreToolUse", []).append({"hooks": [{
        "type": "command", "command": " ".join(shlex.quote(value) for value in command), "timeout": 60,
    }]})
    pair_prompt = ["python3", str(root / "plugins/core/hooks/pair-prompt-gate.py")]
    hooks.setdefault("UserPromptSubmit", []).append({"hooks": [{
        "type": "command", "command": " ".join(shlex.quote(value) for value in pair_prompt), "timeout": 5,
    }]})
    feedback = ["python3", str(root / "plugins/core/hooks/jev-feedback.py"), "prompt"]
    hooks.setdefault("UserPromptSubmit", []).append({"hooks": [{
        "type": "command", "command": " ".join(shlex.quote(value) for value in feedback), "timeout": 15,
    }]})
    cleanup = ["python3", str(root / "plugins/core/hooks/browser-cleanup.py")]
    cleanup_command = " ".join(shlex.quote(value) for value in cleanup)
    for event in ("Stop", "SessionEnd"):
        hooks.setdefault(event, []).append({"hooks": [{
            "type": "command", "command": cleanup_command, "timeout": 5,
        }]})

    agents_file = grok_home / "AGENTS.md"
    current = agents_file.read_text() if agents_file.exists() else ""
    start, end = "<!-- devkit-grok:start -->", "<!-- devkit-grok:end -->"
    if (current.count(start) != current.count(end) or current.count(start) > 1
            or (start in current and current.index(start) > current.index(end))):
        raise ValueError("Grok guidance has malformed devkit markers")
    section = f"""{start}
## devkit in Grok

Activate matching devkit skills by reading their `SKILL.md` (read its SKILL.md or use Grok's native skill tool); treat Claude `Skill(...)` references as activating the equivalent skill in Grok, never launching Claude. For routine edits, apply the project's resolved stack conduct and core edit discipline directly (cut over cleanly on renames/refactors without backward-compatibility fallbacks, aliases, or legacy shims unless explicitly requested or required by a concrete consumer that cannot be migrated atomically; see `{root}/plugins/core/conduct/surgical-changes.md#no-unrequested-backward-compatibility`); read `{root}/plugins/core/skills/coder/SKILL.md` only when an explicit workflow or edge case requires it.
Follow devkit routing and authorization gates for devkit workflows; bundled Grok skills may supplement capabilities devkit lacks but must not start a parallel implementation/review pipeline or switch AI providers.
When a new prompt steers ongoing work, keep previous requested work pending unless cancelled or replaced: Record open items and resume them after handling the new instruction, and confirm every open item has a result or blocker before closing.

Core gates run via native Grok hooks; project stack skills, agents, hooks, and MCP servers may also use Grok's Claude-compatible project layout. Preserve normal project folder trust and configured Herd/DBngin runtimes.
Before a worktree, dev server, or local page, call `devkit-projects` MCP (`projects_status` → `project_start` and use its returned link; `project_stop`, `project_logs`, `worktree_flags`, `worktree_remove`). Do not spawn ad-hoc servers (`php artisan serve`, `vite`, `pnpm run dev`). Run `git worktree add` only after `projects_status` confirms no worktree exists for that branch, then start the discovered id. When MCP tools are absent, use `devkit-projects status` / `start` instead of inventing a port.
When asked to open or show a local or staging page for the user, follow `{root}/plugins/core/conduct/runtime-configuration.md#browser-handoff`: sign in to protected targets in the visible browser via the project's test login flow instead of handing back `/login`, and leave the requested route focused.

Keep one writer per checkout and follow devkit-pair's selected-peer rules. An incoming `Chat from <peer>:` or `[peer chat]` prompt requires activating `{root}/plugins/core/skills/pair/SKILL.md` first, keeping this pane read-only, and replying via peer transport in the same turn; `Delivery coordination from ...` follows `{root}/plugins/core/skills/git/references/coordination.md`.
Before any remote `git push`, CI build rerun, or deployment dispatch in agterm (even without `wrapup`), run `{root}/plugins/core/skills/git/scripts/peers.py --repo <checkout>`, inspect recent pane text of every same-repo peer (including `completed`/idle watchers), and follow `{root}/plugins/core/skills/git/references/coordination.md`. Use the `agterm` skill to resolve live session/pane identities before terminal actions.

Plan mode is not a shell sandbox: use an enforced read-only tool boundary for read-only reviews and verify the actual worktree. Run the project's focused verification before finishing implementation.
{end}"""
    if start in current:
        pattern = re.escape(start) + ".*?" + re.escape(end)
        updated = re.sub(pattern, lambda _: section, current, count=1, flags=re.DOTALL)
    else:
        updated = current.rstrip() + ("\n\n" if current.strip() else "") + section + "\n"
    write_file(hooks_file, json.dumps(data, indent=2) + "\n")
    write_file(agents_file, updated)
    print("    Grok: native payload gates, prompt feedback and activation guidance installed in " + str(grok_home))


if __name__ == "__main__":
    try:
        install(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).expanduser(), sys.argv[3])
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError) as error:
        sys.exit("ERROR: Grok integration was not installed: " + str(error))
