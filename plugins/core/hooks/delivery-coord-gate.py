import json
import math
import os
import pwd
import re
import shlex
import sqlite3
import sys
import tempfile
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
SHELL_TOOLS = {
    "Bash", "Shell", "exec_command", "shell_command",
    "run_command", "run_terminal_command", "run_terminal_cmd",
    "RunCommand", "Terminal",
}
GIT_GLOBAL_VALUE_OPTS = {
    "-C", "-c", "--git-dir", "--work-tree", "--namespace",
    "--super-prefix", "--config-env", "--exec-path",
}
GIT_PUSH_VALUE_OPTS = {
    "-o", "--push-option", "--repo", "--receive-pack", "--exec",
}
GH_VALUE_OPTS = {"-R", "--repo"}
NOTIFY_VALUE_OPTS = {
    "--thread", "--label", "--log", "--watch-pid",
    "--poll-seconds", "--message", "--codex-bin", "--cancel",
}
DEFAULT_TTL = 300
MIN_GH_WATCH_INTERVAL = 20


def shell_text(command):
    output = []
    delimiters = []
    for line in command.splitlines():
        if delimiters:
            if line.strip() == delimiters[0]:
                delimiters.pop(0)
            continue
        output.append(line)
        delimiters.extend(re.findall(r"<<-?\s*['\"]?([A-Za-z_][A-Za-z_0-9]*)['\"]?", line))
    return "\n".join(output)


def shell_tokens(command):
    word = []
    quote = None
    escaped = False
    comment = False
    for char in shell_text(command):
        if comment and char != "\n":
            continue
        comment = False
        if escaped:
            if char == "\n":
                word.pop()
            else:
                word.append(char)
            escaped = False
        elif char == "\\" and quote != "'":
            word.append(char)
            escaped = True
        elif quote:
            word.append(char)
            if char == quote:
                quote = None
        elif char in {"'", '"'}:
            word.append(char)
            quote = char
        elif char == "#" and not word:
            comment = True
        elif char.isspace() or char in ";&|()`":
            if word:
                yield shlex.split("".join(word))[0], False
                word = []
            if char == "\n" or char in ";&|()`":
                yield char, True
        else:
            word.append(char)
    if word:
        yield shlex.split("".join(word))[0], False


def unwrap_segment(tokens):
    while tokens and (
        re.match(r"^[A-Za-z_][A-Za-z_0-9]*=", tokens[0])
        or tokens[0] in {"then", "do", "!", "{", "elif"}
    ):
        tokens = tokens[1:]
    while tokens:
        name = Path(tokens[0]).name
        if name == "codex-notify-on-exit":
            rest = tokens[1:]
            idx = 0
            unwrapped = []
            while idx < len(rest):
                tok = rest[idx]
                if tok == "--":
                    unwrapped = rest[idx + 1:]
                    break
                if tok in NOTIFY_VALUE_OPTS:
                    idx += 2
                    continue
                if tok.startswith("-"):
                    idx += 1
                    continue
                unwrapped = rest[idx:]
                break
            if unwrapped:
                tokens = unwrapped
                continue
            break
        if name not in {"env", "nohup", "time", "command", "exec", "sudo"}:
            break
        rest = tokens[1:]
        skip = False
        cleaned = []
        for idx, tok in enumerate(rest):
            if skip:
                skip = False
                continue
            if tok in {"-u", "--unset", "-C", "--chdir", "-g"}:
                skip = True
                continue
            if tok == "--":
                cleaned = rest[idx + 1:]
                break
            if tok.startswith("-") or re.match(r"^[A-Za-z_][A-Za-z_0-9]*=", tok):
                continue
            cleaned = rest[idx:]
            break
        tokens = cleaned
    return tokens


def is_git_push(args):
    idx = 0
    while idx < len(args):
        tok = args[idx]
        if tok in GIT_GLOBAL_VALUE_OPTS:
            idx += 2
            continue
        if tok.startswith("-"):
            idx += 1
            continue
        break
    if idx >= len(args) or args[idx] != "push":
        return False
    push_args = args[idx + 1:]
    if any(tok in {"-h", "--help", "--version", "-n", "--dry-run"} for tok in push_args):
        return False
    pos = []
    skip = False
    for tok in push_args:
        if skip:
            skip = False
            continue
        if tok in GIT_PUSH_VALUE_OPTS:
            skip = True
            continue
        if tok == "--":
            continue
        if tok.startswith("-"):
            continue
        pos.append(tok)
    if pos and (pos[0].startswith(("/", "./", "../", "file://"))):
        return False
    return True


def gh_delivery_op(args):
    if any(tok in {"-h", "--help", "--version"} for tok in args):
        return None, ""
    pos = []
    skip = False
    for tok in args:
        if skip:
            skip = False
            continue
        if tok in GH_VALUE_OPTS:
            skip = True
            continue
        if tok.startswith("-"):
            continue
        pos.append(tok)
    if pos[:2] == ["workflow", "run"]:
        return "dispatch", pos[2] if len(pos) > 2 else ""
    if pos[:2] == ["run", "rerun"]:
        return "rerun", pos[2] if len(pos) > 2 else ""
    if pos[:2] == ["run", "cancel"]:
        return "cancel", pos[2] if len(pos) > 2 else ""
    return None, ""


def is_gh_delivery(args):
    op, _ = gh_delivery_op(args)
    return op is not None


def is_fast_gh_run_watch(args):
    if any(tok in {"-h", "--help", "--version"} for tok in args):
        return False
    pos = []
    interval = None
    idx = 0
    while idx < len(args):
        tok = args[idx]
        if tok in GH_VALUE_OPTS:
            idx += 2
            continue
        if tok in {"-i", "--interval"}:
            if idx + 1 < len(args):
                interval = args[idx + 1]
                idx += 2
                continue
            idx += 1
            continue
        if tok.startswith("--interval="):
            interval = tok.split("=", 1)[1]
            idx += 1
            continue
        if tok.startswith("-i") and len(tok) > 2:
            interval = tok[2:].lstrip("=")
            idx += 1
            continue
        if tok.startswith("-"):
            idx += 1
            continue
        pos.append(tok)
        idx += 1
    if pos[:2] != ["run", "watch"]:
        return False
    if interval is None:
        return True
    try:
        val = float(interval)
        return not math.isfinite(val) or val < MIN_GH_WATCH_INTERVAL
    except ValueError:
        return True


def is_peers_discovery(tokens):
    if any(tok in {"-h", "--help"} for tok in tokens):
        return False
    for idx, tok in enumerate(tokens):
        if Path(tok).name == "peers.py":
            rest = tokens[idx + 1:]
            return any(item == "--repo" or item.startswith("--repo=") for item in rest)
    return False


def is_coord_followup(tokens):
    if any(tok in {"-h", "--help"} for tok in tokens):
        return False
    if Path(tokens[0]).name == "agtermctl":
        pos = []
        skip = False
        for tok in tokens[1:]:
            if skip:
                skip = False
                continue
            if tok in {"--socket", "--window", "--target", "--pane-id", "--lines"}:
                skip = True
                continue
            if tok.startswith("-"):
                continue
            pos.append(tok)
        if pos[:2] == ["session", "text"]:
            return True
    for idx, tok in enumerate(tokens):
        if Path(tok).name == "peer-chat.py":
            return "--coordination" in tokens[idx + 1:]
    return False


def inspect_command(command, depth=0):
    flags = {"delivery": False, "delivery_ops": [], "discovery": False, "followup": False, "fast_watch": False}
    if depth > 8:
        return flags
    try:
        tokens = list(shell_tokens(command))
    except ValueError:
        return flags
    segment = []
    for token, separator in tokens + [(";", True)]:
        if not separator:
            segment.append(token)
            continue
        cleaned = unwrap_segment(segment)
        segment = []
        if not cleaned:
            continue
        name = Path(cleaned[0]).name
        args = cleaned[1:]
        if name == "eval" and args:
            eval_args = args[1:] if args[0] == "--" else args
            if eval_args:
                sub = inspect_command(" ".join(eval_args), depth + 1)
                for key in ("delivery", "discovery", "followup", "fast_watch"):
                    flags[key] = flags[key] or sub[key]
                flags["delivery_ops"].extend(sub["delivery_ops"])
            continue
        if name in {"sh", "bash", "zsh", "fish"}:
            for idx, tok in enumerate(args):
                if tok.startswith("-") and "c" in tok and idx + 1 < len(args):
                    sub = inspect_command(args[idx + 1], depth + 1)
                    for key in ("delivery", "discovery", "followup", "fast_watch"):
                        flags[key] = flags[key] or sub[key]
                    flags["delivery_ops"].extend(sub["delivery_ops"])
                    break
            continue
        if name == "git" and is_git_push(args):
            flags["delivery"] = True
            flags["delivery_ops"].append(("push", ""))
        elif name == "gh" and is_gh_delivery(args):
            op, target = gh_delivery_op(args)
            flags["delivery"] = True
            flags["delivery_ops"].append((op, target))
        elif name == "gh" and is_fast_gh_run_watch(args):
            flags["fast_watch"] = True
        elif is_peers_discovery(cleaned):
            flags["discovery"] = True
        elif is_coord_followup(cleaned):
            flags["followup"] = True
    return flags


def marker_path(sid):
    safe_sid = re.sub(r"[^A-Za-z0-9._-]", "_", str(sid))
    base = Path(os.environ.get("TMPDIR", tempfile.gettempdir()))
    return base / f"devkit-delivery-peers-{safe_sid}"


def read_timestamp(path):
    try:
        return float(path.read_text().strip())
    except (OSError, ValueError):
        return None


def write_timestamp(path, now):
    try:
        path.write_text(f"{now}\n")
    except OSError:
        pass


def ledger_db_path():
    override = os.environ.get("DEVKIT_DELIVERY_STATE_DIR", "").strip()
    if override:
        return Path(override) / "ledger.db"
    return Path(pwd.getpwuid(os.getuid()).pw_dir) / "Library" / "Application Support" / "agterm-delivery-coord" / "ledger.db"


def has_scoped_decision(sid, delivery_ops, now):
    db = ledger_db_path()
    if not db.is_file() or not delivery_ops:
        return False
    try:
        conn = sqlite3.connect(str(db), timeout=2.0)
        try:
            for op, target in delivery_ops:
                if op in {"rerun", "cancel"} and target:
                    row = conn.execute(
                        "SELECT 1 FROM decisions WHERE session_id = ? AND operation = ? AND run_id = ? AND expires_at >= ? LIMIT 1",
                        (sid, op, target, now),
                    ).fetchone()
                else:
                    row = conn.execute(
                        "SELECT 1 FROM decisions WHERE session_id = ? AND operation = ? AND expires_at >= ? LIMIT 1",
                        (sid, op, now),
                    ).fetchone()
                if row is None:
                    return False
            return True
        finally:
            conn.close()
    except sqlite3.Error:
        return False


def denial_message():
    coord_script = ROOT / "plugins/core/skills/git/scripts/delivery-coord.py"
    peers_script = ROOT / "plugins/core/skills/git/scripts/peers.py"
    coord_doc = ROOT / "plugins/core/skills/git/references/coordination.md"
    return (
        "devkit: obtain a delivery coordination decision before git push, gh workflow run, gh run rerun, or gh run cancel.\n\n"
        "Use the transactional coordinator (preferred) or run fresh peer discovery first:\n\n"
        f"  python3 {coord_script} submit|guard-rerun|guard-dispatch|guard-cancel ...\n"
        f"  python3 {peers_script} --repo <checkout>\n\n"
        f"Procedure: {coord_doc}"
    )


def watch_denial_message():
    return (
        "devkit: `gh run watch` defaults to polling every 3s, which exhausts the shared GitHub API rate limit across parallel sessions.\n"
        f"Pass `--interval 30` (minimum {MIN_GH_WATCH_INTERVAL}s), e.g.: `gh run watch <run-id> --interval 30 --exit-status`"
    )


def check_payload(payload, now=None):
    if not isinstance(payload, dict):
        return None
    tool = payload.get("tool_name", payload.get("toolName", ""))
    if not isinstance(tool, str):
        return None
    if tool and tool.rsplit(".", 1)[-1] not in SHELL_TOOLS:
        return None
    inputs = payload.get("tool_input", payload.get("toolInput", payload.get("input", payload)))
    if not isinstance(inputs, dict):
        return None
    command = inputs.get("command", inputs.get("cmd", inputs.get("CommandLine", "")))
    if not isinstance(command, str) or not command.strip():
        return None
    flags = inspect_command(command)
    if flags["fast_watch"]:
        return watch_denial_message()
    if os.environ.get("AGTERM_ENABLED") != "1" and not os.environ.get("AGTERM_SOCKET"):
        return None
    sid = payload.get("session_id", payload.get("sessionId", payload.get("conversation_id", "")))
    if not isinstance(sid, str) or not sid:
        return None
    current = time.time() if now is None else now
    try:
        ttl = int(os.environ.get("DEVKIT_DELIVERY_GATE_TTL", str(DEFAULT_TTL)))
    except ValueError:
        ttl = DEFAULT_TTL
    marker = marker_path(sid)
    if flags["delivery"]:
        if has_scoped_decision(sid, flags["delivery_ops"], current):
            return None
        recorded = read_timestamp(marker)
        if recorded is None or (current - recorded) > ttl:
            return denial_message()
        return None
    if flags["discovery"]:
        write_timestamp(marker, current)
        return None
    if flags["followup"]:
        recorded = read_timestamp(marker)
        if recorded is not None and (current - recorded) <= ttl:
            write_timestamp(marker, current)
    return None


def main():
    if sys.stdin.isatty():
        print("devkit: delivery-coord-gate.py got a terminal on stdin, not a hook payload — not gating this call", file=sys.stderr)
        return 0
    try:
        payload = json.load(sys.stdin)
    except (ValueError, OSError):
        return 0
    denial = check_payload(payload)
    if denial:
        print(denial, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
