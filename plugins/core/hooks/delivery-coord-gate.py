import json
import math
import os
import pwd
import re
import shlex
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit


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
    "-o", "--push-option", "--receive-pack", "--exec",
}
GH_VALUE_OPTS = {"-R", "--repo"}
NOTIFY_VALUE_OPTS = {
    "--thread", "--label", "--log", "--watch-pid",
    "--poll-seconds", "--message", "--codex-bin", "--cancel",
}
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
    text = shell_text(command)
    n = len(text)
    i = 0
    while i < n:
        char = text[i]
        if comment and char != "\n":
            i += 1
            continue
        comment = False
        if escaped:
            if char == "\n":
                word.pop()
            else:
                word.append(char)
            escaped = False
            i += 1
            continue
        if char == "\\" and quote != "'":
            word.append(char)
            escaped = True
            i += 1
            continue
        if quote:
            word.append(char)
            if char == quote:
                quote = None
            i += 1
            continue
        if char in {"'", '"'}:
            word.append(char)
            quote = char
            i += 1
            continue
        if char == "#" and not word:
            comment = True
            i += 1
            continue
        if char == "|" and i + 1 < n and text[i + 1] == "|":
            if word:
                yield shlex.split("".join(word))[0], False
                word = []
            yield "||", True
            i += 2
            continue
        if char == "&" and i + 1 < n and text[i + 1] == "&":
            if word:
                yield shlex.split("".join(word))[0], False
                word = []
            yield "&&", True
            i += 2
            continue
        if char == "&" and i + 1 < n and text[i + 1] == ">":
            if word:
                yield shlex.split("".join(word))[0], False
                word = []
            word.append("&>")
            if i + 2 < n and text[i + 2] == ">":
                word.append(">")
                i += 3
            else:
                i += 2
            continue
        if char in "<>":
            if word and "".join(word).isdigit():
                word.append(char)
            else:
                if word:
                    yield shlex.split("".join(word))[0], False
                    word = []
                word.append(char)
            if i + 1 < n and text[i + 1] in "<>&":
                word.append(text[i + 1])
                i += 2
            else:
                i += 1
            continue
        if char.isspace() or char in ";&|()`":
            if word:
                yield shlex.split("".join(word))[0], False
                word = []
            if char == "\n" or char in ";&|()`":
                yield char, True
            i += 1
            continue
        word.append(char)
        i += 1
    if word:
        yield shlex.split("".join(word))[0], False


REDIR_OP_RE = re.compile(r"^(?:\d+)?(?:>>|<<|<>|>&|<&|>|<|&>>|&>)(.*)$")


def strip_redirections(tokens):
    cleaned = []
    skip_next = False
    for tok in tokens:
        if skip_next:
            skip_next = False
            continue
        m = REDIR_OP_RE.match(tok)
        if m:
            rest = m.group(1)
            if not rest:
                skip_next = True
            continue
        cleaned.append(tok)
    return cleaned


def unwrap_segment(tokens):
    tokens = strip_redirections(tokens)
    env_overrides = {}
    while tokens and (
        re.match(r"^[A-Za-z_][A-Za-z_0-9]*=", tokens[0])
        or tokens[0] in {"then", "do", "!", "{", "elif"}
    ):
        if "=" in tokens[0]:
            k, v = tokens[0].split("=", 1)
            env_overrides[k] = v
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
            if re.match(r"^[A-Za-z_][A-Za-z_0-9]*=", tok):
                k, v = tok.split("=", 1)
                env_overrides[k] = v
                continue
            if tok.startswith("-"):
                continue
            cleaned = rest[idx:]
            break
        tokens = cleaned
    return tokens, env_overrides


def clean_remote(raw):
    raw = raw.strip()
    if not raw or raw.startswith(("/", "./", "../")):
        return ""
    match = re.match(r"^(?:[^/@:]+@)?([^/:]+):(.+)$", raw)
    if match and "://" not in raw:
        host, path = match.groups()
    elif "://" in raw:
        try:
            parsed = urlsplit(raw)
            host, path = parsed.hostname or "", parsed.path
        except ValueError:
            return ""
    else:
        return ""
    host = host.lower().rstrip(".")
    path = path.split("?", 1)[0].split("#", 1)[0].strip("/")
    if path.endswith(".git"):
        path = path[:-4]
    if host == "github.com":
        path = path.casefold()
    return f"{host}/{path}" if host and path else ""


def resolve_git_remote(repo_dir, remote_name="origin"):
    if not repo_dir:
        return ""
    try:
        res = subprocess.run(
            ["git", "-C", repo_dir, "remote", "get-url", "--push", remote_name],
            capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=3, check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            return clean_remote(res.stdout)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return ""


def resolve_git_branch(repo_dir):
    if not repo_dir:
        return ""
    try:
        res = subprocess.run(
            ["git", "-C", repo_dir, "symbolic-ref", "--quiet", "--short", "HEAD"],
            capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=3, check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return ""


def normalize_workflow(name):
    cleaned = (name or "").strip()
    if "/" in cleaned:
        return Path(cleaned).name
    return cleaned


def git_config_get(repo_dir, key):
    if not repo_dir:
        return ""
    try:
        res = subprocess.run(
            ["git", "-C", repo_dir, "config", "--get", key],
            capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=3, check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return ""


def resolve_default_push_remote(repo_dir, branch):
    if branch:
        val = git_config_get(repo_dir, f"branch.{branch}.pushRemote")
        if val:
            return val
    val = git_config_get(repo_dir, "remote.pushDefault")
    if val:
        return val
    if branch:
        val = git_config_get(repo_dir, f"branch.{branch}.remote")
        if val:
            return val
    return "origin"


def git_config_get_all(repo_dir, key):
    if not repo_dir:
        return []
    try:
        res = subprocess.run(
            ["git", "-C", repo_dir, "config", "--get-all", key],
            capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=3, check=False,
        )
        if res.returncode == 0:
            return [line.strip() for line in res.stdout.splitlines() if line.strip()]
    except (OSError, subprocess.TimeoutExpired):
        pass
    return []


def resolve_default_push_branch(repo_dir, branch):
    if not branch:
        return ""
    push_default = git_config_get(repo_dir, "push.default")
    if push_default == "matching":
        return "*"
    if push_default in {"", "simple", "upstream", "tracking"}:
        merge_ref = git_config_get(repo_dir, f"branch.{branch}.merge")
        if merge_ref.startswith("refs/heads/"):
            return merge_ref[len("refs/heads/"):]
    return branch


def resolve_gh_default_remote(repo_dir):
    if not repo_dir:
        return ""
    try:
        res = subprocess.run(
            ["git", "-C", repo_dir, "config", "--get-regexp", r"^remote\..*\.gh-resolved$"],
            capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=3, check=False,
        )
        if res.returncode == 0:
            for line in res.stdout.splitlines():
                parts = line.strip().split(None, 1)
                if len(parts) == 2 and parts[1].strip() == "base":
                    key = parts[0]
                    if key.startswith("remote.") and key.endswith(".gh-resolved"):
                        rname = key[len("remote."):-len(".gh-resolved")]
                        resolved = resolve_git_remote(repo_dir, rname)
                        if resolved:
                            return resolved
    except (OSError, subprocess.TimeoutExpired):
        pass
    return resolve_git_remote(repo_dir, "origin")


def parse_push_targets(args, cwd=""):
    git_dir = cwd
    idx = 0
    while idx < len(args):
        tok = args[idx]
        if tok == "-C" and idx + 1 < len(args):
            target = args[idx + 1]
            git_dir = str(Path(git_dir) / target) if git_dir and not Path(target).is_absolute() else target
            idx += 2
            continue
        if tok.startswith("-C") and len(tok) > 2:
            target = tok[2:]
            git_dir = str(Path(git_dir) / target) if git_dir and not Path(target).is_absolute() else target
            idx += 1
            continue
        if tok in GIT_GLOBAL_VALUE_OPTS:
            idx += 2
            continue
        if tok.startswith("-"):
            idx += 1
            continue
        break
    if idx >= len(args) or args[idx] != "push":
        return []
    push_args = args[idx + 1:]
    if any(tok in {"-h", "--help", "--version"} for tok in push_args):
        return []
    dry_run = False
    delete_mode = False
    repo_opt = ""
    pos = []
    wildcard = False
    end_of_opts = False
    pidx = 0
    while pidx < len(push_args):
        tok = push_args[pidx]
        if end_of_opts:
            pos.append(tok)
            pidx += 1
            continue
        if tok == "--":
            end_of_opts = True
            pidx += 1
            continue
        if tok in {"-n", "--dry-run"}:
            dry_run = True
            pidx += 1
            continue
        if tok == "--no-dry-run":
            dry_run = False
            pidx += 1
            continue
        if tok in {"-d", "--delete"}:
            delete_mode = True
            pidx += 1
            continue
        if tok == "--repo" and pidx + 1 < len(push_args):
            repo_opt = push_args[pidx + 1]
            pidx += 2
            continue
        if tok.startswith("--repo="):
            repo_opt = tok.split("=", 1)[1]
            pidx += 1
            continue
        if tok in GIT_PUSH_VALUE_OPTS:
            pidx += 2
            continue
        if tok in {"--all", "--branches", "--mirror", "--tags"}:
            wildcard = True
            pidx += 1
            continue
        if tok.startswith("-"):
            pidx += 1
            continue
        pos.append(tok)
        pidx += 1
    if dry_run:
        return []
    current_branch = resolve_git_branch(git_dir)
    if pos:
        remote_arg = pos[0]
        refspecs = pos[1:]
    elif repo_opt:
        remote_arg = repo_opt
        refspecs = []
    else:
        remote_arg = resolve_default_push_remote(git_dir, current_branch)
        refspecs = []
    if remote_arg.startswith(("/", "./", "../", "file://")):
        return []
    remote_identity = clean_remote(remote_arg) or resolve_git_remote(git_dir, remote_arg)
    if wildcard:
        return [{"op": "push", "run_id": "", "workflow": "", "branch": "*", "remote": remote_identity, "expected_sha": "", "build_run_id": "", "scope": ""}]
    if not refspecs and not delete_mode:
        configured = git_config_get_all(git_dir, f"remote.{remote_arg}.push")
        if configured:
            refspecs = configured
    if not refspecs:
        branch = resolve_default_push_branch(git_dir, current_branch)
        if delete_mode:
            branch = f"\0delete:{branch}"
        return [{"op": "push", "run_id": "", "workflow": "", "branch": branch, "remote": remote_identity, "expected_sha": "", "build_run_id": "", "scope": ""}]
    ops = []
    for raw_refspec in refspecs:
        refspec = raw_refspec.lstrip("+")
        if delete_mode or refspec.startswith(":"):
            target_del = refspec[1:] if refspec.startswith(":") else refspec
            if target_del.startswith("refs/heads/"):
                target_del = target_del[len("refs/heads/"):]
            ops.append({"op": "push", "run_id": "", "workflow": "", "branch": f"\0delete:{target_del}", "remote": remote_identity, "expected_sha": "", "build_run_id": "", "scope": ""})
            continue
        if "*" in refspec:
            ops.append({"op": "push", "run_id": "", "workflow": "", "branch": "*", "remote": remote_identity, "expected_sha": "", "build_run_id": "", "scope": ""})
            continue
        dest = refspec.split(":", 1)[1] if ":" in refspec else refspec
        if dest.startswith("refs/heads/"):
            dest = dest[len("refs/heads/"):]
        if not dest or dest == "HEAD":
            dest = current_branch
        ops.append({"op": "push", "run_id": "", "workflow": "", "branch": dest, "remote": remote_identity, "expected_sha": "", "build_run_id": "", "scope": ""})
    return ops


def extract_dispatch_scope(fields):
    if str(fields.get("brand_all", "")).strip().lower() == "true":
        return "all"
    brands_raw = str(fields.get("brands", "")).strip()
    if brands_raw:
        return brands_raw.lower()
    checked = [
        key[len("brand_"):].lower()
        for key, val in fields.items()
        if key.startswith("brand_") and key != "brand_all" and str(val).strip().lower() == "true"
    ]
    if checked:
        return ",".join(sorted(checked))
    target = str(fields.get("target", "")).strip()
    if target:
        return target.lower()
    return ""


def scope_within(requested, allowed):
    if not allowed or allowed == "all":
        return True
    if not requested or requested == "all":
        return False
    req_tokens = {t.strip().lower() for t in requested.split(",") if t.strip()}
    allow_tokens = {t.strip().lower() for t in allowed.split(",") if t.strip()}
    return bool(req_tokens) and req_tokens.issubset(allow_tokens)


def parse_gh_delivery(args, cwd="", env_overrides=None):
    if any(tok in {"-h", "--help", "--version"} for tok in args):
        return None
    pos = []
    repo_flag = ""
    ref_branch = ""
    fields = {}
    idx = 0
    while idx < len(args):
        tok = args[idx]
        if tok in GH_VALUE_OPTS and idx + 1 < len(args):
            repo_flag = args[idx + 1]
            idx += 2
            continue
        if tok.startswith("--repo="):
            repo_flag = tok.split("=", 1)[1]
            idx += 1
            continue
        if tok.startswith("-R") and len(tok) > 2:
            repo_flag = tok[2:].lstrip("=")
            idx += 1
            continue
        if tok in {"-f", "--raw-field", "-F", "--field"} and idx + 1 < len(args):
            kv = args[idx + 1]
            if "=" in kv:
                k, v = kv.split("=", 1)
                fields[k.strip()] = v
            idx += 2
            continue
        if tok.startswith(("--raw-field=", "--field=")):
            kv = tok.split("=", 1)[1]
            if "=" in kv:
                k, v = kv.split("=", 1)
                fields[k.strip()] = v
            idx += 1
            continue
        if tok.startswith(("-f", "-F")) and len(tok) > 2 and "=" in tok[2:]:
            k, v = tok[2:].split("=", 1)
            fields[k.strip()] = v
            idx += 1
            continue
        if tok in {"--ref", "-r"} and idx + 1 < len(args):
            ref_branch = args[idx + 1]
            idx += 2
            continue
        if tok.startswith("--ref="):
            ref_branch = tok.split("=", 1)[1]
            idx += 1
            continue
        if tok.startswith("-r") and len(tok) > 2:
            ref_branch = tok[2:].lstrip("=")
            idx += 1
            continue
        if tok.startswith("-"):
            idx += 1
            continue
        pos.append(tok)
        idx += 1
    field_branch = fields.get("branch", "")
    branches = {b for b in (ref_branch, field_branch) if b}
    branch = "\0mismatch" if len(branches) > 1 else next(iter(branches), "")
    inline_gh_repo = (env_overrides or {}).get("GH_REPO", "").strip()
    repo_spec = repo_flag or inline_gh_repo or os.environ.get("GH_REPO", "").strip()
    if repo_spec and "/" in repo_spec:
        remote = clean_remote(repo_spec) or f"github.com/{repo_spec.strip('/').casefold()}"
    else:
        remote = resolve_gh_default_remote(cwd)
    if pos[:2] == ["workflow", "run"]:
        return {
            "op": "dispatch",
            "run_id": "",
            "workflow": normalize_workflow(pos[2] if len(pos) > 2 else ""),
            "branch": branch,
            "remote": remote,
            "expected_sha": fields.get("expected_sha", ""),
            "build_run_id": fields.get("build_run_id", ""),
            "scope": extract_dispatch_scope(fields),
        }
    if pos[:2] == ["run", "rerun"]:
        return {"op": "rerun", "run_id": pos[2] if len(pos) > 2 else "", "workflow": "", "branch": "", "remote": remote, "expected_sha": "", "build_run_id": "", "scope": ""}
    if pos[:2] == ["run", "cancel"]:
        return {"op": "cancel", "run_id": pos[2] if len(pos) > 2 else "", "workflow": "", "branch": "", "remote": remote, "expected_sha": "", "build_run_id": "", "scope": ""}
    return None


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


def inspect_command(command, depth=0, cwd=""):
    flags = {"delivery": False, "delivery_ops": [], "fast_watch": False}
    if depth > 8:
        return flags
    try:
        tokens = list(shell_tokens(command))
    except ValueError:
        return flags
    current_cwd = cwd
    cwd_stack = []
    conditional_cd = False
    prev_sep = ""
    segment = []
    for token, separator in tokens + [(";", True)]:
        if not separator:
            segment.append(token)
            continue
        cleaned, env_overrides = unwrap_segment(segment)
        segment = []
        if cleaned:
            name = Path(cleaned[0]).name
            args = cleaned[1:]
            if name == "cd":
                if prev_sep == "||":
                    current_cwd = ""
                else:
                    target = next((tok for tok in args if not tok.startswith("-")), "")
                    if target:
                        current_cwd = str(Path(current_cwd) / target) if current_cwd and not Path(target).is_absolute() else target
                    if prev_sep == "&&":
                        conditional_cd = True
            elif name == "eval" and args:
                eval_args = args[1:] if args[0] == "--" else args
                if eval_args:
                    sub = inspect_command(" ".join(eval_args), depth + 1, cwd=current_cwd)
                    flags["delivery"] = flags["delivery"] or sub["delivery"]
                    flags["fast_watch"] = flags["fast_watch"] or sub["fast_watch"]
                    flags["delivery_ops"].extend(sub["delivery_ops"])
            elif name in {"sh", "bash", "zsh", "fish"}:
                for idx, tok in enumerate(args):
                    if tok.startswith("-") and "c" in tok and idx + 1 < len(args):
                        sub = inspect_command(args[idx + 1], depth + 1, cwd=current_cwd)
                        flags["delivery"] = flags["delivery"] or sub["delivery"]
                        flags["fast_watch"] = flags["fast_watch"] or sub["fast_watch"]
                        flags["delivery_ops"].extend(sub["delivery_ops"])
                        break
            elif name == "git":
                push_targets = parse_push_targets(args, cwd=current_cwd)
                if push_targets:
                    flags["delivery"] = True
                    flags["delivery_ops"].extend(push_targets)
            elif name == "gh":
                gh_target = parse_gh_delivery(args, cwd=current_cwd, env_overrides=env_overrides)
                if gh_target is not None:
                    flags["delivery"] = True
                    flags["delivery_ops"].append(gh_target)
                elif is_fast_gh_run_watch(args):
                    flags["fast_watch"] = True
        if conditional_cd and token in {";", "\n", "||"}:
            current_cwd = ""
            conditional_cd = False
        if token == "(":
            cwd_stack.append((current_cwd, conditional_cd))
        elif token == ")" and cwd_stack:
            current_cwd, conditional_cd = cwd_stack.pop()
        prev_sep = token
    return flags


def ledger_db_path():
    override = os.environ.get("DEVKIT_DELIVERY_STATE_DIR", "").strip()
    if override:
        return Path(override) / "ledger.db"
    return Path(pwd.getpwuid(os.getuid()).pw_dir) / "Library" / "Application Support" / "agterm-delivery-coord" / "ledger.db"


def consume_scoped_decisions(sid, agterm_sid, agterm_pane_id, delivery_ops, now):
    db = ledger_db_path()
    if not db.is_file() or not delivery_ops:
        return False
    pane_norm = (agterm_pane_id or "").strip().lower()
    try:
        conn = sqlite3.connect(str(db), timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("BEGIN IMMEDIATE")
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(decisions)").fetchall()}
            has_pane = "agterm_pane_id" in cols
            has_build_run = "build_run_id" in cols
            has_op_id = "operation_id" in cols
            has_scope = "artifact_scope" in cols
            has_attempt = "run_attempt" in cols
            matched_ids = []
            for item in delivery_ops:
                op = item["op"]
                rows = conn.execute(
                    """
                    SELECT d.*, r.generation AS live_generation, r.lease_expires_at AS live_lease_expires_at,
                           r.state AS live_state, r.operation_id AS live_operation_id, r.active_run_attempt AS live_run_attempt
                    FROM decisions d
                    LEFT JOIN resources r ON r.resource_key = d.resource_key
                    WHERE d.operation = ?
                      AND d.consumed_at IS NULL
                      AND d.expires_at >= ?
                      AND (
                        d.session_id = ?
                        OR (d.agterm_session_id != '' AND ? != '' AND d.agterm_session_id = ?)
                        OR (? != '' AND d.session_id = ?)
                      )
                    ORDER BY d.created_at DESC
                    """,
                    (op, now, sid, agterm_sid, agterm_sid, agterm_sid, agterm_sid),
                ).fetchall()
                chosen = None
                for row in rows:
                    if row["decision_id"] in matched_ids:
                        continue
                    row_pane = str(row["agterm_pane_id"]).strip().lower() if has_pane and row["agterm_pane_id"] else ""
                    if row_pane and pane_norm and row_pane != pane_norm:
                        continue
                    if row_pane and not pane_norm:
                        continue
                    if row["generation"]:
                        if (
                            row["live_generation"] is None
                            or int(row["generation"]) != int(row["live_generation"])
                            or float(row["live_lease_expires_at"] or 0) <= now
                            or str(row["live_state"] or "") == "idle"
                        ):
                            continue
                    if has_op_id and row["operation_id"]:
                        if str(row["live_operation_id"] or "") != str(row["operation_id"]):
                            continue
                    if not row["repo_remote"] or item["remote"] != row["repo_remote"]:
                        continue
                    if op in {"rerun", "cancel"}:
                        if not row["run_id"] or item["run_id"] != row["run_id"]:
                            continue
                        if op == "cancel" and has_attempt and int(row["run_attempt"] or 0) > 0:
                            live_att = int(row["live_run_attempt"] or 0)
                            if live_att > 0 and live_att != int(row["run_attempt"]):
                                continue
                    if op == "dispatch":
                        if not row["workflow"] or item["workflow"] != normalize_workflow(row["workflow"]):
                            continue
                        if not row["branch"] or item["branch"] != row["branch"]:
                            continue
                        if row["expected_sha"] and item["expected_sha"] != row["expected_sha"]:
                            continue
                        req_build_run = str(row["build_run_id"] or "") if has_build_run else str(row["run_id"] or "")
                        if req_build_run and item["build_run_id"] != req_build_run:
                            continue
                        if has_scope and row["artifact_scope"]:
                            if not scope_within(item.get("scope", ""), str(row["artifact_scope"])):
                                continue
                    if op == "push":
                        if not row["branch"] or item["branch"] != row["branch"]:
                            continue
                    chosen = row["decision_id"]
                    break
                if chosen is None:
                    conn.execute("ROLLBACK")
                    return False
                matched_ids.append(chosen)
            for dec_id in matched_ids:
                conn.execute("UPDATE decisions SET consumed_at = ? WHERE decision_id = ?", (now, dec_id))
            conn.execute("COMMIT")
            return True
        except sqlite3.Error:
            conn.execute("ROLLBACK")
            return False
        finally:
            conn.close()
    except sqlite3.Error:
        return False


def denial_message():
    coord_script = ROOT / "plugins/core/skills/git/scripts/delivery-coord.py"
    coord_doc = ROOT / "plugins/core/skills/git/references/coordination.md"
    return (
        "devkit: obtain a scoped delivery coordination decision before git push, gh workflow run, gh run rerun, or gh run cancel.\n\n"
        "Run the transactional coordinator for this exact target first:\n\n"
        f"  python3 {coord_script} submit --repo <checkout> --branch <branch> --required-sha <sha>\n"
        f"  python3 {coord_script} guard-dispatch|guard-rerun|guard-cancel ...\n\n"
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
    cwd = inputs.get("workdir") or inputs.get("cwd") or inputs.get("Cwd") or payload.get("cwd") or os.getcwd()
    if not isinstance(cwd, str):
        cwd = os.getcwd()
    flags = inspect_command(command, cwd=cwd)
    if flags["fast_watch"]:
        return watch_denial_message()
    if os.environ.get("AGTERM_ENABLED") != "1" and not os.environ.get("AGTERM_SOCKET"):
        return None
    sid = payload.get("session_id", payload.get("sessionId", payload.get("conversation_id", "")))
    agterm_sid = os.environ.get("AGTERM_SESSION_ID", "").strip()
    agterm_pane_id = os.environ.get("AGTERM_PANE_ID", "").strip()
    if not isinstance(sid, str):
        sid = ""
    if not sid and not agterm_sid:
        return None
    current = time.time() if now is None else now
    if flags["delivery"]:
        if consume_scoped_decisions(sid, agterm_sid, agterm_pane_id, flags["delivery_ops"], current):
            return None
        return denial_message()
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
