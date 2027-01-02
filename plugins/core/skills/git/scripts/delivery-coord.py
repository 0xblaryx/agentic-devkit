#!/usr/bin/env python3
"""Transactional SQLite delivery coordinator, typed guards, and single-owner CI monitor."""

from __future__ import annotations

import argparse
import fcntl
import fnmatch
import hashlib
import json
import os
import pwd
import re
import select
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
try:
    from delivery_indicator import DeliveryIndicator
except Exception:
    DeliveryIndicator = None  # type: ignore[assignment]

ROOT = Path(__file__).resolve().parents[5]
MAILBOX_SCRIPT = ROOT / "plugins/core/skills/pair/scripts/mailbox-chat.py"
PEER_CHAT_SCRIPT = ROOT / "plugins/core/skills/pair/scripts/peer-chat.py"
DEFAULT_LEASE_TTL = 1200.0
DEFAULT_DECISION_TTL = 300.0
DEFAULT_BATCH_WINDOW = 45.0
DEFAULT_MAX_BATCH_WAIT = 90.0
MIN_WATCH_INTERVAL = 20
ACTIVE_RUN_STATUSES = {"queued", "pending", "in_progress", "waiting", "requested"}
RESERVED_DISPATCH_FIELDS = {"branch", "expected_sha", "build_run_id"}


def state_dir() -> Path:
    override = os.environ.get("DEVKIT_DELIVERY_STATE_DIR", "").strip()
    if override:
        path = Path(override)
    else:
        home = Path(pwd.getpwuid(os.getuid()).pw_dir)
        path = home / "Library" / "Application Support" / "agterm-delivery-coord"
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def db_path() -> Path:
    return state_dir() / "ledger.db"


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path()), timeout=10.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("PRAGMA foreign_keys=ON")
    init_schema(conn)
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS resources (
            resource_key TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            repo_remote TEXT NOT NULL DEFAULT '',
            branch TEXT NOT NULL DEFAULT '',
            destination TEXT NOT NULL DEFAULT '',
            owner_session TEXT NOT NULL DEFAULT '',
            owner_pane_id TEXT NOT NULL DEFAULT '',
            owner_window TEXT NOT NULL DEFAULT '',
            owner_pane TEXT NOT NULL DEFAULT '',
            owner_harness TEXT NOT NULL DEFAULT '',
            owner_command TEXT NOT NULL DEFAULT '',
            generation INTEGER NOT NULL DEFAULT 0,
            lease_expires_at REAL NOT NULL DEFAULT 0,
            active_run_id TEXT NOT NULL DEFAULT '',
            active_run_attempt INTEGER NOT NULL DEFAULT 0,
            active_head_sha TEXT NOT NULL DEFAULT '',
            pinned_sha TEXT NOT NULL DEFAULT '',
            green_run_id TEXT NOT NULL DEFAULT '',
            green_head_sha TEXT NOT NULL DEFAULT '',
            batch_window_until REAL NOT NULL DEFAULT 0,
            oldest_intent_at REAL NOT NULL DEFAULT 0,
            operation_id TEXT NOT NULL DEFAULT '',
            state TEXT NOT NULL DEFAULT 'idle',
            updated_at REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS intents (
            intent_id TEXT PRIMARY KEY,
            resource_key TEXT NOT NULL,
            repo_root TEXT NOT NULL DEFAULT '',
            repo_remote TEXT NOT NULL DEFAULT '',
            branch TEXT NOT NULL DEFAULT '',
            destination TEXT NOT NULL DEFAULT '',
            required_sha TEXT NOT NULL,
            artifact_scope TEXT NOT NULL DEFAULT 'all',
            session_id TEXT NOT NULL,
            pane_id TEXT NOT NULL DEFAULT '',
            window_id TEXT NOT NULL DEFAULT '',
            pane TEXT NOT NULL DEFAULT 'left',
            harness TEXT NOT NULL DEFAULT '',
            command TEXT NOT NULL DEFAULT '',
            role TEXT NOT NULL,
            status TEXT NOT NULL,
            delivered_sha TEXT NOT NULL DEFAULT '',
            delivered_run_id TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS decisions (
            decision_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            agterm_session_id TEXT NOT NULL DEFAULT '',
            agterm_pane_id TEXT NOT NULL DEFAULT '',
            resource_key TEXT NOT NULL,
            repo_remote TEXT NOT NULL DEFAULT '',
            branch TEXT NOT NULL DEFAULT '',
            destination TEXT NOT NULL DEFAULT '',
            workflow TEXT NOT NULL DEFAULT '',
            operation TEXT NOT NULL,
            operation_id TEXT NOT NULL DEFAULT '',
            artifact_scope TEXT NOT NULL DEFAULT '',
            run_id TEXT NOT NULL DEFAULT '',
            build_run_id TEXT NOT NULL DEFAULT '',
            run_attempt INTEGER NOT NULL DEFAULT 0,
            expected_sha TEXT NOT NULL DEFAULT '',
            generation INTEGER NOT NULL DEFAULT 0,
            expires_at REAL NOT NULL,
            consumed_at REAL,
            created_at REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS notifications (
            event_id TEXT PRIMARY KEY,
            intent_id TEXT NOT NULL,
            session_id TEXT NOT NULL,
            pane_id TEXT NOT NULL DEFAULT '',
            window_id TEXT NOT NULL DEFAULT '',
            pane TEXT NOT NULL DEFAULT 'left',
            harness TEXT NOT NULL DEFAULT '',
            command TEXT NOT NULL DEFAULT '',
            payload_json TEXT NOT NULL,
            transport TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_intents_resource ON intents(resource_key, status);
        CREATE INDEX IF NOT EXISTS idx_intents_session ON intents(session_id, status);
        CREATE INDEX IF NOT EXISTS idx_decisions_lookup ON decisions(session_id, operation, expires_at);
        CREATE INDEX IF NOT EXISTS idx_notifications_intent ON notifications(intent_id, status);
        """
    )
    conn.execute("BEGIN IMMEDIATE")
    try:
        dec_cols = {r["name"] for r in conn.execute("PRAGMA table_info(decisions)").fetchall()}
        for col, ddl in (
            ("agterm_session_id", "TEXT NOT NULL DEFAULT ''"),
            ("agterm_pane_id", "TEXT NOT NULL DEFAULT ''"),
            ("workflow", "TEXT NOT NULL DEFAULT ''"),
            ("operation_id", "TEXT NOT NULL DEFAULT ''"),
            ("artifact_scope", "TEXT NOT NULL DEFAULT ''"),
            ("build_run_id", "TEXT NOT NULL DEFAULT ''"),
            ("run_attempt", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if col not in dec_cols:
                try:
                    conn.execute(f"ALTER TABLE decisions ADD COLUMN {col} {ddl}")
                except sqlite3.OperationalError as exc:
                    if "duplicate column name" not in str(exc).lower():
                        raise
        res_cols = {r["name"] for r in conn.execute("PRAGMA table_info(resources)").fetchall()}
        if "pinned_sha" not in res_cols:
            try:
                conn.execute("ALTER TABLE resources ADD COLUMN pinned_sha TEXT NOT NULL DEFAULT ''")
            except sqlite3.OperationalError as exc:
                if "duplicate column name" not in str(exc).lower():
                    raise
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def run_cmd(argv: list[str], cwd: str | None = None, timeout: float = 30.0, stdin_text: str | None = None) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            argv,
            cwd=cwd,
            input=stdin_text,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL if stdin_text is None else None,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(argv, 127, "", str(exc))


def clean_remote(raw: str) -> str:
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


def repo_remote(repo_path: str) -> str:
    if not repo_path:
        return ""
    for args in (["remote", "get-url", "--push", "origin"], ["remote", "get-url", "origin"]):
        res = run_cmd(["git", "-C", repo_path, *args], timeout=8.0)
        if res.returncode == 0 and res.stdout.strip():
            cleaned = clean_remote(res.stdout)
            if cleaned:
                return cleaned
    return ""


def github_slug(remote: str) -> str:
    return remote[len("github.com/"):] if remote.startswith("github.com/") else ""


def git_is_ancestor(repo_path: str, ancestor: str, descendant: str) -> bool | None:
    if not ancestor or not descendant:
        return None
    if ancestor == descendant:
        return True
    if not repo_path:
        return None
    res = run_cmd(["git", "-C", repo_path, "merge-base", "--is-ancestor", ancestor, descendant], timeout=8.0)
    if res.returncode == 0:
        return True
    if res.returncode == 1:
        return False
    return None


def git_remote_tip(repo_path: str, branch: str) -> str:
    if not repo_path or not branch:
        return ""
    res = run_cmd(["git", "-C", repo_path, "ls-remote", "origin", f"refs/heads/{branch}"], timeout=15.0)
    if res.returncode == 0 and res.stdout.strip():
        return res.stdout.strip().split()[0]
    res = run_cmd(["git", "-C", repo_path, "rev-parse", f"origin/{branch}"], timeout=8.0)
    if res.returncode == 0 and res.stdout.strip():
        return res.stdout.strip()
    return ""


def scope_tokens(scope: str) -> set[str]:
    return {item.strip().lower() for item in scope.split(",") if item.strip()}


def scope_covers(deployed_scope: str, required_scope: str) -> bool:
    dep = scope_tokens(deployed_scope or "all")
    req = scope_tokens(required_scope or "all")
    if "all" in dep:
        return True
    if not req or "all" in req:
        return False
    return req.issubset(dep)


def make_resource_key(remote: str, branch: str, destination: str, kind: str) -> str:
    if destination:
        return f"dest:{destination}"
    return f"{kind}:{remote}:{branch}"


def row_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def resolve_session_ids(explicit_session: str) -> tuple[str, str]:
    agterm_sid = os.environ.get("AGTERM_SESSION_ID", "").strip()
    session_id = explicit_session.strip() or agterm_sid or f"local-{os.getpid()}"
    return session_id, agterm_sid


def infer_harness_and_command(explicit_harness: str, explicit_command: str) -> tuple[str, str]:
    harness = (explicit_harness or os.environ.get("AGTERM_HARNESS", "")).strip().lower()
    if not harness:
        if os.environ.get("ANTIGRAVITY_CONVERSATION_ID"):
            harness = "agy"
        elif os.environ.get("CLAUDECODE") or os.environ.get("CLAUDE_CODE_ENTRYPOINT"):
            harness = "claude"
        elif os.environ.get("CODEX_THREAD_ID") or os.environ.get("CODEX_CI"):
            harness = "codex"
    command = (explicit_command or os.environ.get("AGTERM_COMMAND", "") or harness).strip()
    return harness, command


def issue_decision(
    conn: sqlite3.Connection,
    *,
    session_id: str,
    agterm_session_id: str = "",
    agterm_pane_id: str = "",
    resource_key: str,
    repo_remote_val: str,
    branch: str,
    destination: str,
    workflow: str = "",
    operation: str,
    operation_id: str = "",
    artifact_scope: str = "",
    run_id: str = "",
    build_run_id: str = "",
    run_attempt: int = 0,
    expected_sha: str = "",
    generation: int = 0,
    ttl: float = DEFAULT_DECISION_TTL,
    now: float | None = None,
) -> str:
    ts = time.time() if now is None else now
    decision_id = f"dec-{uuid.uuid4().hex[:12]}"
    conn.execute(
        """
        INSERT INTO decisions(
            decision_id, session_id, agterm_session_id, agterm_pane_id, resource_key, repo_remote, branch, destination,
            workflow, operation, operation_id, artifact_scope, run_id, build_run_id, run_attempt, expected_sha, generation, expires_at, consumed_at, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
        """,
        (
            decision_id, session_id, agterm_session_id, agterm_pane_id.strip().lower(), resource_key, repo_remote_val, branch, destination,
            workflow, operation, operation_id, artifact_scope, run_id, build_run_id, int(run_attempt or 0), expected_sha, generation, ts + ttl, ts,
        ),
    )
    return decision_id


def maybe_register_agy_doorbell() -> None:
    if (
        os.environ.get("ANTIGRAVITY_CONVERSATION_ID")
        and os.environ.get("ANTIGRAVITY_LS_ADDRESS")
        and os.environ.get("ANTIGRAVITY_CSRF_TOKEN")
        and os.environ.get("AGTERM_SESSION_ID")
        and os.environ.get("AGTERM_PANE_ID")
        and MAILBOX_SCRIPT.is_file()
    ):
        run_cmd([sys.executable, str(MAILBOX_SCRIPT), "agy-register"], timeout=5.0)


def _strip_yaml_comment(line: str) -> str:
    in_quote: str | None = None
    for idx, ch in enumerate(line):
        if in_quote:
            if ch == in_quote:
                in_quote = None
        elif ch in ("'", '"'):
            in_quote = ch
        elif ch == "#" and (idx == 0 or line[idx - 1].isspace()):
            return line[:idx]
    return line


def _parse_yaml_inline_list(raw: str) -> list[str]:
    text = raw.strip()
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        if not inner:
            return []
        return [item.strip().strip("'\"") for item in inner.split(",") if item.strip()]
    val = text.strip("'\"")
    return [val] if val else []


def _branch_matches_patterns(branch: str, patterns: list[str]) -> bool:
    matched = False
    for raw in patterns:
        pat = raw.strip().strip("'\"")
        if not pat:
            continue
        negated = pat.startswith("!")
        body = pat[1:] if negated else pat
        regex = "^" + re.escape(body).replace(r"\*\*", ".*").replace(r"\*", "[^/]*") + "$"
        if re.match(regex, branch):
            matched = not negated
    return matched


def workflow_triggers_push_branch(text: str, branch: str) -> bool:
    lines = text.splitlines()
    n = len(lines)
    i = 0
    while i < n:
        raw = _strip_yaml_comment(lines[i]).rstrip()
        stripped = raw.strip()
        if not stripped:
            i += 1
            continue
        indent = len(raw) - len(raw.lstrip())
        if indent == 0 and re.match(r"^(?:['\"]?on['\"]?)\s*:(.*)$", stripped):
            m = re.match(r"^(?:['\"]?on['\"]?)\s*:(.*)$", stripped)
            rest = (m.group(1) if m else "").strip()
            if rest:
                return "push" in [item.lower() for item in _parse_yaml_inline_list(rest)]
            i += 1
            on_child_indent: int | None = None
            while i < n:
                raw2 = _strip_yaml_comment(lines[i]).rstrip()
                s2 = raw2.strip()
                if not s2:
                    i += 1
                    continue
                ind2 = len(raw2) - len(raw2.lstrip())
                if ind2 == 0:
                    break
                if on_child_indent is None:
                    on_child_indent = ind2
                if ind2 == on_child_indent and re.match(r"^(?:['\"]?push['\"]?)\s*:(.*)$", s2):
                    m2 = re.match(r"^(?:['\"]?push['\"]?)\s*:(.*)$", s2)
                    rest2 = (m2.group(1) if m2 else "").strip()
                    if rest2 in ("", "{}"):
                        pass
                    else:
                        return True
                    i += 1
                    push_child_indent: int | None = None
                    branches: list[str] = []
                    branches_ignore: list[str] = []
                    has_tags = False
                    active_list: list[str] | None = None
                    active_key_indent = -1
                    while i < n:
                        raw3 = _strip_yaml_comment(lines[i]).rstrip()
                        s3 = raw3.strip()
                        if not s3:
                            i += 1
                            continue
                        ind3 = len(raw3) - len(raw3.lstrip())
                        if ind3 <= on_child_indent:
                            break
                        if active_list is not None and ind3 > active_key_indent and s3.startswith("- "):
                            val = s3[2:].strip().strip("'\"")
                            if val:
                                active_list.append(val)
                            i += 1
                            continue
                        if active_list is not None and ind3 <= active_key_indent:
                            active_list = None
                        if push_child_indent is None:
                            push_child_indent = ind3
                        if ind3 == push_child_indent:
                            m3 = re.match(r"^([A-Za-z0-9_-]+)\s*:(.*)$", s3)
                            if m3:
                                key = m3.group(1).lower()
                                val3 = m3.group(2).strip()
                                if key == "branches":
                                    if val3:
                                        branches.extend(_parse_yaml_inline_list(val3))
                                    else:
                                        active_list = branches
                                        active_key_indent = ind3
                                elif key == "branches-ignore":
                                    if val3:
                                        branches_ignore.extend(_parse_yaml_inline_list(val3))
                                    else:
                                        active_list = branches_ignore
                                        active_key_indent = ind3
                                elif key in ("tags", "tags-ignore"):
                                    has_tags = True
                        i += 1
                    if branches:
                        return _branch_matches_patterns(branch, branches)
                    if branches_ignore:
                        return not _branch_matches_patterns(branch, branches_ignore)
                    if has_tags:
                        return False
                    return True
                i += 1
            return False
        i += 1
    return False


def workflow_concurrency_cancels_in_progress(text: str) -> bool:
    lines = text.splitlines()
    n = len(lines)
    i = 0
    while i < n:
        raw = _strip_yaml_comment(lines[i]).rstrip()
        stripped = raw.strip()
        if not stripped:
            i += 1
            continue
        indent = len(raw) - len(raw.lstrip())
        m = re.match(r"^concurrency\s*:(.*)$", stripped)
        if m:
            rest = m.group(1).strip()
            if rest:
                i += 1
                continue
            i += 1
            while i < n:
                raw2 = _strip_yaml_comment(lines[i]).rstrip()
                s2 = raw2.strip()
                if not s2:
                    i += 1
                    continue
                ind2 = len(raw2) - len(raw2.lstrip())
                if ind2 <= indent:
                    break
                m2 = re.match(r"^cancel-in-progress\s*:(.*)$", s2)
                if m2:
                    val = m2.group(1).strip().strip("'\"").lower()
                    if val != "false":
                        return True
                i += 1
            continue
        i += 1
    return False


def branch_push_cancels_in_progress(repo_path: str, branch: str) -> bool | None:
    if not repo_path or not branch:
        return None
    wf_dir = Path(repo_path) / ".github" / "workflows"
    if not wf_dir.is_dir():
        return False
    for wf_path in sorted(wf_dir.glob("*.y*ml")):
        text = wf_path.read_text(encoding="utf-8", errors="ignore")
        if workflow_triggers_push_branch(text, branch) and workflow_concurrency_cancels_in_progress(text):
            return True
    return False


def intent_endpoint_key(intent: sqlite3.Row) -> tuple[str, str]:
    return (str(intent["session_id"]), str(intent["pane_id"] or "").strip().lower())


def supersede_prior_pane_intents(
    conn: sqlite3.Connection,
    *,
    resource_key: str,
    session_id: str,
    pane_id: str,
    artifact_scope: str,
    keep_intent_id: str,
    now: float,
) -> None:
    conn.execute(
        """
        UPDATE intents
        SET status = 'superseded', updated_at = ?
        WHERE resource_key = ?
          AND session_id = ?
          AND LOWER(pane_id) = LOWER(?)
          AND artifact_scope = ?
          AND intent_id != ?
          AND status NOT IN ('delivered', 'failed', 'superseded')
        """,
        (now, resource_key, session_id, pane_id, artifact_scope, keep_intent_id),
    )


def enqueue_lease_released_notification(
    conn: sqlite3.Connection,
    *,
    intent: sqlite3.Row,
    resource_key: str,
    run_id: str,
    sha: str,
    summary: str,
    reason_key: str,
    now: float,
) -> dict[str, str]:
    iid = intent["intent_id"]
    event_id = f"evt-{hashlib.sha256(f'{iid}:{run_id}:{reason_key}'.encode()).hexdigest()[:12]}"
    payload = {
        "type": "lease_released",
        "summary": summary,
        "run_id": str(run_id or ""),
        "sha": sha or "",
        "resource_key": resource_key,
    }
    conn.execute(
        """
        INSERT OR IGNORE INTO notifications(
            event_id, intent_id, session_id, pane_id, window_id, pane, harness, command,
            payload_json, status, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
        """,
        (
            event_id, iid, intent["session_id"], intent["pane_id"],
            intent["window_id"], intent["pane"], intent["harness"], intent["command"],
            json.dumps(payload, sort_keys=True), now, now,
        ),
    )
    return {"event_id": event_id, "intent_id": iid}


def cmd_submit(args: argparse.Namespace) -> dict[str, Any]:
    now = time.time()
    maybe_register_agy_doorbell()
    remote = args.remote or repo_remote(args.repo)
    kind = "deploy_dest" if args.destination else "git_ref"
    res_key = args.resource or make_resource_key(remote, args.branch, args.destination or "", kind)
    session_id, agterm_sid = resolve_session_ids(args.session)
    pane_id = args.pane_id or os.environ.get("AGTERM_PANE_ID", "")
    window_id = args.window or os.environ.get("AGTERM_WINDOW_ID", "")
    pane = args.pane or os.environ.get("AGTERM_PANE", "") or "left"
    harness, command = infer_harness_and_command(args.harness, args.command)
    args.harness = harness
    args.command = command
    push_cancels = branch_push_cancels_in_progress(args.repo, args.branch) if (not args.destination and args.repo and args.branch) else None

    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute("SELECT * FROM resources WHERE resource_key = ?", (res_key,)).fetchone()
        prior_intent = None
        if args.intent_id:
            prior_intent = conn.execute("SELECT * FROM intents WHERE intent_id = ?", (args.intent_id,)).fetchone()
        else:
            prior_intent = conn.execute(
                """
                SELECT * FROM intents
                WHERE resource_key = ? AND session_id = ? AND pane_id = ? AND required_sha = ? AND artifact_scope = ?
                  AND status NOT IN ('delivered', 'failed', 'superseded')
                ORDER BY created_at DESC LIMIT 1
                """,
                (res_key, session_id, pane_id, args.required_sha, args.artifact_scope),
            ).fetchone()
        intent_id = args.intent_id or (prior_intent["intent_id"] if prior_intent is not None else f"int-{uuid.uuid4().hex[:12]}")
        supersede_prior_pane_intents(
            conn,
            resource_key=res_key,
            session_id=session_id,
            pane_id=pane_id,
            artifact_scope=args.artifact_scope,
            keep_intent_id=intent_id,
            now=now,
        )

        if args.already_deployed_sha:
            included = git_is_ancestor(args.repo, args.required_sha, args.already_deployed_sha)
            if included is True:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO intents(
                        intent_id, resource_key, repo_root, repo_remote, branch, destination,
                        required_sha, artifact_scope, session_id, pane_id, window_id, pane,
                        harness, command, role, status, delivered_sha, delivered_run_id, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'passenger', 'delivered', ?, '', ?, ?)
                    """,
                    (
                        intent_id, res_key, args.repo, remote, args.branch, args.destination or "",
                        args.required_sha, args.artifact_scope, session_id, pane_id, window_id, pane,
                        args.harness, args.command, args.already_deployed_sha, now, now,
                    ),
                )
                conn.execute("COMMIT")
                return {
                    "decision": "already_delivered",
                    "intent_id": intent_id,
                    "resource_key": res_key,
                    "delivered_sha": args.already_deployed_sha,
                }

        green_ready = False
        if args.green_run_id and args.green_sha:
            anc = git_is_ancestor(args.repo, args.required_sha, args.green_sha)
            green_ready = anc is True

        owner_active = (
            existing is not None
            and bool(existing["owner_session"])
            and float(existing["lease_expires_at"]) > now
        )
        same_owner = owner_active and existing["owner_session"] == session_id and (
            not existing["owner_pane_id"] or not pane_id or existing["owner_pane_id"] == pane_id
        )

        if existing is None:
            conn.execute(
                """
                INSERT INTO resources(
                    resource_key, kind, repo_remote, branch, destination, generation,
                    lease_expires_at, active_run_id, active_head_sha, green_run_id, green_head_sha,
                    state, updated_at
                ) VALUES (?, ?, ?, ?, ?, 0, 0, ?, ?, ?, ?, 'idle', ?)
                """,
                (
                    res_key, kind, remote, args.branch, args.destination or "",
                    args.active_run_id or "", args.active_head_sha or "",
                    args.green_run_id or "", args.green_sha or "", now,
                ),
            )
            existing = conn.execute("SELECT * FROM resources WHERE resource_key = ?", (res_key,)).fetchone()

        if args.runner_busy and not green_ready and not owner_active and args.batch_window > 0:
            oldest = float(existing["oldest_intent_at"]) or now
            window_until = float(existing["batch_window_until"])
            is_retry_same_intent = prior_intent is not None
            if window_until <= 0 and not is_retry_same_intent:
                window_until = min(now + args.batch_window, oldest + args.max_wait)
            elif not is_retry_same_intent and now < window_until:
                window_until = min(max(window_until, now + args.batch_window), oldest + args.max_wait)
            if window_until > now:
                conn.execute(
                    """
                    UPDATE resources
                    SET state = 'coalescing', oldest_intent_at = ?, batch_window_until = ?, updated_at = ?
                    WHERE resource_key = ?
                    """,
                    (oldest, window_until, now, res_key),
                )
                conn.execute(
                    """
                    INSERT OR REPLACE INTO intents(
                        intent_id, resource_key, repo_root, repo_remote, branch, destination,
                        required_sha, artifact_scope, session_id, pane_id, window_id, pane,
                        harness, command, role, status, delivered_sha, delivered_run_id, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'passenger', 'ready', '', '', ?, ?)
                    """,
                    (
                        intent_id, res_key, args.repo, remote, args.branch, args.destination or "",
                        args.required_sha, args.artifact_scope, session_id, pane_id, window_id, pane,
                        args.harness, args.command,
                        float(prior_intent["created_at"]) if prior_intent is not None else now,
                        now,
                    ),
                )
                conn.execute("COMMIT")
                return {
                    "decision": "coalesce_wait",
                    "intent_id": intent_id,
                    "resource_key": res_key,
                    "wait_seconds": round(max(0.0, window_until - now), 1),
                    "batch_window_until": window_until,
                }

        if owner_active and not same_owner:
            active_sha = str(existing["active_head_sha"] or "")
            active_run = str(existing["active_run_id"] or "")
            can_queue_push = (
                not args.destination
                and existing["kind"] == "git_ref"
                and existing["state"] == "building"
                and bool(active_run)
                and bool(active_sha)
                and bool(args.repo)
                and bool(args.branch)
                and args.required_sha != active_sha
                and push_cancels is False
                and git_is_ancestor(args.repo, active_sha, args.required_sha) is True
            )
            conn.execute(
                """
                INSERT OR REPLACE INTO intents(
                    intent_id, resource_key, repo_root, repo_remote, branch, destination,
                    required_sha, artifact_scope, session_id, pane_id, window_id, pane,
                    harness, command, role, status, delivered_sha, delivered_run_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'passenger', 'batched', '', '', ?, ?)
                """,
                (
                    intent_id, res_key, args.repo, remote, args.branch, args.destination or "",
                    args.required_sha, args.artifact_scope, session_id, pane_id, window_id, pane,
                    args.harness, args.command,
                    float(prior_intent["created_at"]) if prior_intent is not None else now,
                    now,
                ),
            )
            push_decision_id = ""
            if can_queue_push:
                push_decision_id = issue_decision(
                    conn,
                    session_id=session_id,
                    agterm_session_id=agterm_sid,
                    agterm_pane_id=pane_id,
                    resource_key=res_key,
                    repo_remote_val=remote,
                    branch=args.branch,
                    destination="",
                    operation="push",
                    run_id=active_run,
                    expected_sha=args.required_sha,
                    generation=int(existing["generation"]),
                    ttl=120.0,
                    now=now,
                )
            conn.execute("COMMIT")
            resp: dict[str, Any] = {
                "decision": "queue_push" if can_queue_push else "passenger",
                "intent_id": intent_id,
                "resource_key": res_key,
                "generation": int(existing["generation"]),
                "owner": {
                    "session": existing["owner_session"],
                    "pane_id": existing["owner_pane_id"],
                    "window": existing["owner_window"],
                    "pane": existing["owner_pane"],
                    "harness": existing["owner_harness"],
                    "command": existing["owner_command"],
                    "lease_expires_at": float(existing["lease_expires_at"]),
                },
                "active_run_id": existing["active_run_id"],
                "active_head_sha": existing["active_head_sha"],
                "green_run_id": existing["green_run_id"],
                "green_head_sha": existing["green_head_sha"],
            }
            if push_decision_id:
                resp["decision_id"] = push_decision_id
                resp["next_step"] = (
                    "push fast-forward commit to queue behind active non-cancelling CI run; "
                    "do not start a second monitor — wait for lease_released wakeup if awaiting CI, "
                    "or call ack --intent <intent_id> --delivered-sha <sha> if push-only"
                )
            return resp

        generation = int(existing["generation"]) if same_owner else int(existing["generation"]) + 1
        active_run = args.active_run_id or existing["active_run_id"]
        active_sha = args.active_head_sha or existing["active_head_sha"] or args.required_sha
        green_run = args.green_run_id or existing["green_run_id"]
        green_sha = args.green_sha or existing["green_head_sha"]
        if existing["operation_id"] and existing["state"] in {"deploying", "reconcile_needed"}:
            new_state = existing["state"]
        else:
            new_state = "ready_to_deploy" if green_ready else ("building" if active_run else "claimed")
        conn.execute(
            """
            UPDATE resources
            SET owner_session = ?, owner_pane_id = ?, owner_window = ?, owner_pane = ?,
                owner_harness = ?, owner_command = ?, generation = ?, lease_expires_at = ?,
                active_run_id = ?, active_head_sha = ?, green_run_id = ?, green_head_sha = ?,
                batch_window_until = 0, oldest_intent_at = 0, state = ?, updated_at = ?
            WHERE resource_key = ?
            """,
            (
                session_id, pane_id, window_id, pane, args.harness, args.command,
                generation, now + args.lease_ttl, active_run, active_sha, green_run, green_sha,
                new_state, now, res_key,
            ),
        )
        conn.execute(
            """
            INSERT OR REPLACE INTO intents(
                intent_id, resource_key, repo_root, repo_remote, branch, destination,
                required_sha, artifact_scope, session_id, pane_id, window_id, pane,
                harness, command, role, status, delivered_sha, delivered_run_id, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'owner', ?, '', '', ?, ?)
            """,
            (
                intent_id, res_key, args.repo, remote, args.branch, args.destination or "",
                args.required_sha, args.artifact_scope, session_id, pane_id, window_id, pane,
                args.harness, args.command, "building" if active_run else "ready",
                float(prior_intent["created_at"]) if prior_intent is not None else now,
                now,
            ),
        )
        decision_id = ""
        if not args.destination:
            decision_id = issue_decision(
                conn,
                session_id=session_id,
                agterm_session_id=agterm_sid,
                agterm_pane_id=pane_id,
                resource_key=res_key,
                repo_remote_val=remote,
                branch=args.branch,
                destination="",
                operation="push",
                run_id=active_run,
                expected_sha=args.required_sha,
                generation=generation,
                now=now,
            )
        passengers = [
            dict(r)
            for r in conn.execute(
                """
                SELECT intent_id, session_id, pane_id, required_sha, artifact_scope, status
                FROM intents
                WHERE resource_key = ? AND intent_id != ? AND status NOT IN ('delivered', 'failed', 'superseded')
                """,
                (res_key, intent_id),
            ).fetchall()
        ]
        conn.execute("COMMIT")
        out: dict[str, Any] = {
            "decision": "owner",
            "intent_id": intent_id,
            "resource_key": res_key,
            "generation": generation,
            "green_ready": green_ready,
            "green_run_id": green_run,
            "green_head_sha": green_sha,
            "passengers": passengers,
        }
        if decision_id:
            out["decision_id"] = decision_id
        else:
            out["next_step"] = "run guard-dispatch to reserve and authorize deployment dispatch"
        return out
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def cmd_resume(args: argparse.Namespace) -> dict[str, Any]:
    now = time.time()
    conn = connect()
    try:
        if args.intent:
            intent = conn.execute("SELECT * FROM intents WHERE intent_id = ?", (args.intent,)).fetchone()
            if intent is None:
                return {"found": False, "error": f"intent not found: {args.intent}"}
            res = conn.execute("SELECT * FROM resources WHERE resource_key = ?", (intent["resource_key"],)).fetchone()
            notifs = [
                dict(n)
                for n in conn.execute(
                    "SELECT * FROM notifications WHERE intent_id = ? ORDER BY created_at ASC",
                    (args.intent,),
                ).fetchall()
            ]
            lease_expired = res is None or float(res["lease_expires_at"]) <= now
            is_live_owner = (
                res is not None
                and not lease_expired
                and res["owner_session"] == intent["session_id"]
                and (not res["owner_pane_id"] or not intent["pane_id"] or res["owner_pane_id"] == intent["pane_id"])
            )
            if intent["status"] == "delivered":
                next_action = "verify_live"
            elif intent["status"] == "failed":
                next_action = "triage_failure"
            elif intent["status"] == "superseded":
                next_action = "superseded"
            elif res is not None and res["state"] == "coalescing" and float(res["batch_window_until"]) > now:
                next_action = "coalesce_wait"
            elif is_live_owner:
                next_action = "own_rollout"
            elif lease_expired:
                next_action = "takeover_eligible"
            else:
                next_action = "wait_passenger"
            return {
                "found": True,
                "intent": dict(intent),
                "resource": row_dict(res),
                "notifications": notifs,
                "is_live_owner": is_live_owner,
                "next_action": next_action,
            }

        session_id, _ = resolve_session_ids(args.session)
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM intents WHERE session_id = ? ORDER BY updated_at DESC LIMIT 20",
                (session_id,),
            ).fetchall()
        ]
        return {"found": bool(rows), "session": session_id, "intents": rows}
    finally:
        conn.close()


def cmd_claim(args: argparse.Namespace) -> dict[str, Any]:
    now = time.time()
    session_id, _ = resolve_session_ids(args.session)
    pane_id = args.pane_id or os.environ.get("AGTERM_PANE_ID", "")
    window_id = args.window or os.environ.get("AGTERM_WINDOW_ID", "")
    pane = args.pane or os.environ.get("AGTERM_PANE", "") or "left"
    harness, command = infer_harness_and_command(args.harness, args.command)

    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        res = conn.execute("SELECT * FROM resources WHERE resource_key = ?", (args.resource,)).fetchone()
        if res is None:
            conn.execute("ROLLBACK")
            return {"claimed": False, "reason": "resource_not_found"}
        current_gen = int(res["generation"])
        same_owner = res["owner_session"] == session_id and (
            not res["owner_pane_id"] or not pane_id or res["owner_pane_id"].lower() == pane_id.lower()
        )
        expired = float(res["lease_expires_at"]) <= now
        if args.expected_generation is not None and current_gen != args.expected_generation:
            conn.execute("ROLLBACK")
            return {"claimed": False, "reason": "stale_generation", "current_generation": current_gen}
        if not same_owner and not expired:
            conn.execute("ROLLBACK")
            return {
                "claimed": False,
                "reason": "lease_active",
                "owner_session": res["owner_session"],
                "lease_expires_at": float(res["lease_expires_at"]),
                "current_generation": current_gen,
            }
        new_gen = current_gen if same_owner else current_gen + 1
        if not harness or not command:
            prior = conn.execute(
                "SELECT harness, command, window_id FROM intents WHERE resource_key = ? AND session_id = ? ORDER BY updated_at DESC LIMIT 1",
                (args.resource, session_id),
            ).fetchone()
            if prior is not None:
                harness = harness or prior["harness"]
                command = command or prior["command"]
                window_id = window_id or prior["window_id"]
        conn.execute(
            """
            UPDATE resources
            SET owner_session = ?, owner_pane_id = ?, owner_window = ?, owner_pane = ?,
                owner_harness = ?, owner_command = ?, generation = ?, lease_expires_at = ?,
                updated_at = ?
            WHERE resource_key = ?
            """,
            (
                session_id, pane_id, window_id, pane, harness, command,
                new_gen, now + args.lease_ttl, now, args.resource,
            ),
        )
        conn.execute("COMMIT")
        return {
            "claimed": True,
            "resource_key": args.resource,
            "generation": new_gen,
            "lease_expires_at": now + args.lease_ttl,
            "state": res["state"],
            "pending_operation_id": res["operation_id"],
        }
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def cmd_release(args: argparse.Namespace) -> dict[str, Any]:
    now = time.time()
    session_id, _ = resolve_session_ids(args.session)
    pane_id = (args.pane_id or os.environ.get("AGTERM_PANE_ID", "")).strip()
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        res = conn.execute("SELECT * FROM resources WHERE resource_key = ?", (args.resource,)).fetchone()
        if res is None:
            conn.execute("ROLLBACK")
            return {"released": False, "reason": "resource_not_found"}
        if args.generation is not None and int(res["generation"]) != args.generation:
            conn.execute("ROLLBACK")
            return {"released": False, "reason": "stale_generation", "current_generation": int(res["generation"])}
        owner_pane = str(res["owner_pane_id"] or "").strip()
        pane_matches = not owner_pane or (bool(pane_id) and owner_pane.lower() == pane_id.lower())
        if (
            not args.force
            and res["owner_session"]
            and float(res["lease_expires_at"]) > now
            and (res["owner_session"] != session_id or not pane_matches)
        ):
            conn.execute("ROLLBACK")
            return {"released": False, "reason": "not_owner", "owner_session": res["owner_session"], "owner_pane_id": owner_pane}
        if not args.force and res["operation_id"] and args.reconcile_op != res["operation_id"]:
            conn.execute("ROLLBACK")
            return {
                "released": False,
                "reason": "pending_operation_requires_reconciliation",
                "operation_id": res["operation_id"],
            }
        sender = sender_from_resource(res)
        delivered_count = 0
        requeued_count = 0
        notified_count = 0
        notified_endpoints: set[tuple[str, str]] = set()
        intents = conn.execute(
            "SELECT * FROM intents WHERE resource_key = ? AND status NOT IN ('delivered', 'failed', 'superseded') ORDER BY updated_at DESC",
            (args.resource,),
        ).fetchall()
        for intent in intents:
            ep = intent_endpoint_key(intent)
            is_caller = intent["session_id"] == session_id and (not pane_id or not ep[1] or ep[1] == pane_id.lower())
            if args.delivered_sha:
                anc = True if args.assume_descendants else git_is_ancestor(args.repo or intent["repo_root"], intent["required_sha"], args.delivered_sha)
                if (anc is True or intent["required_sha"] == args.delivered_sha) and scope_covers(args.deployed_scope, intent["artifact_scope"]):
                    conn.execute(
                        "UPDATE intents SET status = 'delivered', delivered_sha = ?, delivered_run_id = ?, updated_at = ? WHERE intent_id = ?",
                        (args.delivered_sha, args.run_id or "", now, intent["intent_id"]),
                    )
                    delivered_count += 1
                    if not is_caller and ep not in notified_endpoints:
                        notified_endpoints.add(ep)
                        iid = intent["intent_id"]
                        event_id = f"evt-{hashlib.sha256(f'{iid}:{args.delivered_sha}:release'.encode()).hexdigest()[:12]}"
                        payload = {
                            "type": "delivery_completed",
                            "summary": f"Delivered {args.delivered_sha[:12]} on {args.resource}",
                            "run_id": args.run_id or "",
                            "sha": args.delivered_sha,
                            "scope": args.deployed_scope,
                            "resource_key": args.resource,
                        }
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO notifications(
                                event_id, intent_id, session_id, pane_id, window_id, pane, harness, command,
                                payload_json, status, created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
                            """,
                            (
                                event_id, iid, intent["session_id"], intent["pane_id"],
                                intent["window_id"], intent["pane"], intent["harness"], intent["command"],
                                json.dumps(payload, sort_keys=True), now, now,
                            ),
                        )
                        notified_count += 1
                    continue
            was_waiting = intent["status"] in ("batched", "building")
            conn.execute(
                "UPDATE intents SET status = 'ready', updated_at = ? WHERE intent_id = ?",
                (now, intent["intent_id"]),
            )
            requeued_count += 1
            if was_waiting and not is_caller and ep not in notified_endpoints:
                notified_endpoints.add(ep)
                enqueue_lease_released_notification(
                    conn,
                    intent=intent,
                    resource_key=args.resource,
                    run_id=args.run_id or "",
                    sha=args.delivered_sha or str(res["active_head_sha"] or ""),
                    summary=f"Lease released on {args.resource} without covering your intent — submit or claim now",
                    reason_key=f"release:{res['generation']}:{args.delivered_sha or 'none'}",
                    now=now,
                )
                notified_count += 1
        conn.execute(
            """
            UPDATE resources
            SET lease_expires_at = 0, operation_id = '', state = ?, updated_at = ?
            WHERE resource_key = ?
            """,
            ("deployed" if args.delivered_sha else "idle", now, args.resource),
        )
        conn.execute("COMMIT")
        notifications = drain_pending_notifications(conn, args.resource, sender) if (notified_count and not args.no_notify) else []
        return {
            "released": True,
            "resource_key": args.resource,
            "delivered_intents": delivered_count,
            "requeued_intents": requeued_count,
            "notifications": notifications,
        }
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def load_gh_runs(repo_path: str, remote: str, branch: str, workflow: str | None, runs_json: str | None) -> list[dict[str, Any]]:
    if runs_json:
        data = json.loads(Path(runs_json).read_text(encoding="utf-8")) if Path(runs_json).is_file() else json.loads(runs_json)
        return data if isinstance(data, list) else []
    slug = github_slug(remote)
    cmd = ["gh", "run", "list", "--limit", "25", "--json", "databaseId,workflowName,headBranch,headSha,status,conclusion,createdAt,updatedAt"]
    if slug:
        cmd.extend(["-R", slug])
    if branch:
        cmd.extend(["--branch", branch])
    if workflow:
        cmd.extend(["--workflow", workflow])
    res = run_cmd(cmd, cwd=repo_path or None, timeout=25.0)
    if res.returncode != 0:
        raise RuntimeError(f"gh run list failed: {(res.stderr or res.stdout).strip()}")
    parsed = json.loads(res.stdout or "[]")
    return parsed if isinstance(parsed, list) else []


def load_gh_run(repo_path: str, remote: str, run_id: str, run_json: str | None) -> dict[str, Any]:
    if run_json:
        data = json.loads(Path(run_json).read_text(encoding="utf-8")) if Path(run_json).is_file() else json.loads(run_json)
        return data if isinstance(data, dict) else {}
    slug = github_slug(remote)
    cmd = ["gh", "run", "view", str(run_id), "--json", "databaseId,workflowName,headBranch,headSha,status,conclusion,attempt,jobs"]
    if slug:
        cmd.extend(["-R", slug])
    res = run_cmd(cmd, cwd=repo_path or None, timeout=25.0)
    if res.returncode != 0:
        raise RuntimeError(f"gh run view {run_id} failed: {(res.stderr or res.stdout).strip()}")
    parsed = json.loads(res.stdout or "{}")
    return parsed if isinstance(parsed, dict) else {}


def resolve_workflow_path(repo_path: str, workflow_file: str) -> Path | None:
    if not workflow_file:
        return None
    wf = Path(workflow_file)
    if wf.is_absolute():
        return wf if wf.is_file() else None
    if not repo_path:
        return None
    direct = Path(repo_path) / wf
    if direct.is_file():
        return direct
    under_wf = Path(repo_path) / ".github" / "workflows" / wf
    return under_wf if under_wf.is_file() else None


def workflow_has_push_trigger(repo_path: str, workflow_file: str) -> bool | None:
    wf = resolve_workflow_path(repo_path, workflow_file)
    if wf is None:
        return None
    text = wf.read_text(encoding="utf-8", errors="ignore")
    return bool(re.search(r"^\s*push\s*:", text, re.MULTILINE))


def workflow_push_paths(repo_path: str, workflow_file: str) -> list[str] | None:
    wf = resolve_workflow_path(repo_path, workflow_file)
    if wf is None:
        return None
    text = wf.read_text(encoding="utf-8", errors="ignore")
    paths: list[str] = []
    in_paths = False
    base_indent = 0
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        if not in_paths:
            if stripped == "paths:":
                in_paths = True
                base_indent = indent
            continue
        if indent <= base_indent:
            break
        if stripped.startswith("- "):
            val = stripped[2:].strip().strip("'\"")
            if val:
                paths.append(val)
    return paths or None


def diff_triggers_workflow(repo_path: str, base_sha: str, tip_sha: str, workflow_file: str) -> bool | None:
    patterns = workflow_push_paths(repo_path, workflow_file)
    if not patterns or not repo_path or not base_sha or not tip_sha:
        return None
    res = run_cmd(["git", "-C", repo_path, "diff", "--name-only", f"{base_sha}..{tip_sha}"], timeout=8.0)
    if res.returncode != 0:
        return None
    changed = [line.strip() for line in res.stdout.splitlines() if line.strip()]
    if not changed:
        return False
    for file_path in changed:
        for pat in patterns:
            if pat.endswith("/**") and file_path.startswith(pat[:-3]):
                return True
            if fnmatch.fnmatch(file_path, pat):
                return True
    return False


def find_workflow_file(repo_path: str, workflow_name: str, explicit_file: str) -> str:
    if explicit_file:
        return explicit_file
    if not repo_path or not workflow_name:
        return ""
    wf_dir = Path(repo_path) / ".github" / "workflows"
    if not wf_dir.is_dir():
        return ""
    direct = wf_dir / workflow_name
    if direct.is_file():
        return str(direct)
    target = workflow_name.strip().casefold()
    for path in sorted(wf_dir.glob("*.y*ml")):
        text = path.read_text(encoding="utf-8", errors="ignore")
        for line in text.splitlines()[:20]:
            m = re.match(r"^\s*name\s*:\s*(.+?)\s*$", line)
            if m and m.group(1).strip().strip("'\"").casefold() == target:
                return str(path)
    return ""


def cmd_guard_rerun(args: argparse.Namespace) -> dict[str, Any]:
    now = time.time()
    remote = args.remote or repo_remote(args.repo)
    session_id, agterm_sid = resolve_session_ids(args.session)
    pane_id = (args.pane_id or os.environ.get("AGTERM_PANE_ID", "")).strip()
    run_info = load_gh_run(args.repo, remote, args.run_id, args.gh_run_json)
    run_sha = str(run_info.get("headSha") or "")
    workflow_name = args.workflow or str(run_info.get("workflowName") or "")
    branch = args.branch or str(run_info.get("headBranch") or "")
    required_sha = args.required_sha or run_sha
    res_key = args.resource or make_resource_key(remote, branch, "", "ci")

    runs = load_gh_runs(args.repo, remote, branch, workflow_name or None, args.gh_runs_json)
    remote_tip = args.remote_tip if args.remote_tip is not None else git_remote_tip(args.repo, branch)

    def covers(candidate_sha: str) -> bool:
        if not candidate_sha or not required_sha:
            return False
        if candidate_sha == required_sha:
            return True
        if args.assume_descendants:
            return candidate_sha != run_sha or required_sha == run_sha
        anc = git_is_ancestor(args.repo, required_sha, candidate_sha)
        return anc is True

    for item in runs:
        cid = str(item.get("databaseId") or "")
        csha = str(item.get("headSha") or "")
        if cid == str(args.run_id):
            continue
        if item.get("status") == "completed" and item.get("conclusion") == "success" and covers(csha):
            return {
                "decision": "use_green",
                "reason": "an already-green build covers the required commit",
                "green_run_id": cid,
                "green_head_sha": csha,
                "stale_run_id": str(args.run_id),
            }

    for item in runs:
        cid = str(item.get("databaseId") or "")
        csha = str(item.get("headSha") or "")
        if cid == str(args.run_id):
            continue
        if item.get("status") in ACTIVE_RUN_STATUSES and covers(csha):
            return {
                "decision": "adopt_successor",
                "reason": "a newer active or queued superset build covers the required commit",
                "successor_run_id": cid,
                "successor_head_sha": csha,
                "stale_run_id": str(args.run_id),
            }

    if remote_tip and run_sha and remote_tip != run_sha:
        tip_already_ran = any(str(item.get("headSha") or "") == remote_tip for item in runs)
        anc = True if args.assume_descendants else git_is_ancestor(args.repo, required_sha, remote_tip)
        wf_file = find_workflow_file(args.repo, workflow_name, args.workflow_file)
        has_push = workflow_has_push_trigger(args.repo, wf_file) if wf_file else None
        has_path_filter = bool(workflow_push_paths(args.repo, wf_file)) if wf_file else False
        triggers = diff_triggers_workflow(args.repo, run_sha, remote_tip, wf_file) if has_path_filter else None
        should_wait = (
            not tip_already_ran
            and anc is True
            and has_push is not False
            and (
                (has_path_filter and triggers is True)
                or (not has_path_filter and (has_push is True or args.assume_descendants))
            )
        )
        if should_wait:
            conn = connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    """
                    INSERT INTO resources(resource_key, kind, repo_remote, branch, active_head_sha, state, updated_at)
                    VALUES (?, 'ci_pipeline', ?, ?, ?, 'awaiting_successor', ?)
                    ON CONFLICT(resource_key) DO UPDATE SET
                        active_head_sha = excluded.active_head_sha,
                        state = 'awaiting_successor',
                        updated_at = excluded.updated_at
                    """,
                    (res_key, remote, branch, remote_tip, now),
                )
                conn.execute("COMMIT")
            finally:
                conn.close()
            return {
                "decision": "awaiting_successor",
                "reason": "branch tip advanced past failed run SHA; wait for successor workflow instead of rerunning stale SHA",
                "remote_tip": remote_tip,
                "stale_run_id": str(args.run_id),
                "stale_head_sha": run_sha,
            }

    if args.required_sha and not covers(run_sha):
        return {
            "decision": "blocked",
            "reason": "run_does_not_cover_required_sha",
            "run_id": str(args.run_id),
            "run_sha": run_sha,
            "required_sha": args.required_sha,
        }

    decision_id = ""
    if not args.execute:
        conn = connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            decision_id = issue_decision(
                conn,
                session_id=session_id,
                agterm_session_id=agterm_sid,
                agterm_pane_id=pane_id,
                resource_key=res_key,
                repo_remote_val=remote,
                branch=branch,
                destination="",
                workflow=workflow_name,
                operation="rerun",
                run_id=str(args.run_id),
                expected_sha=run_sha,
                now=now,
            )
            conn.execute("COMMIT")
        finally:
            conn.close()

    result: dict[str, Any] = {
        "decision": "allow_rerun",
        "decision_id": decision_id,
        "run_id": str(args.run_id),
        "head_sha": run_sha,
        "resource_key": res_key,
    }
    if args.execute:
        slug = github_slug(remote)
        cmd = ["gh", "run", "rerun", str(args.run_id), "--failed"]
        if slug:
            cmd.extend(["-R", slug])
        exec_res = run_cmd(cmd, cwd=args.repo or None, timeout=30.0)
        result["executed"] = exec_res.returncode == 0
        result["exit_code"] = exec_res.returncode
        if exec_res.returncode != 0:
            result["error"] = (exec_res.stderr or exec_res.stdout).strip()
    return result


def validate_dispatch_fields(fields: list[str]) -> list[tuple[str, str]]:
    parsed: list[tuple[str, str]] = []
    seen: set[str] = set()
    for raw in fields:
        if "=" not in raw:
            raise ValueError(f"invalid --field {raw!r}; expected KEY=VALUE")
        key, val = raw.split("=", 1)
        key = key.strip()
        if not key:
            raise ValueError(f"empty key in --field {raw!r}")
        if key in RESERVED_DISPATCH_FIELDS:
            raise ValueError(f"--field cannot override coordinator-owned key {key!r}")
        if key in seen:
            raise ValueError(f"duplicate --field key {key!r}")
        seen.add(key)
        parsed.append((key, val))
    return parsed


def cmd_guard_dispatch(args: argparse.Namespace) -> dict[str, Any]:
    now = time.time()
    validated_fields = validate_dispatch_fields(args.field)
    remote = args.remote or repo_remote(args.repo)
    res_key = args.resource or make_resource_key(remote, args.branch, args.destination, "deploy_dest")
    session_id, agterm_sid = resolve_session_ids(args.session)
    pane_id = args.pane_id or os.environ.get("AGTERM_PANE_ID", "")
    op_id = args.operation_id or f"op-{uuid.uuid4().hex[:12]}"

    prior_pinned_sha = ""
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        res = conn.execute("SELECT * FROM resources WHERE resource_key = ?", (res_key,)).fetchone()
        if res is not None:
            prior_pinned_sha = str(res["pinned_sha"] or "")
            current_gen = int(res["generation"])
            owner_active = bool(res["owner_session"]) and float(res["lease_expires_at"]) > now
            same_owner = owner_active and res["owner_session"] == session_id and (
                not res["owner_pane_id"] or not pane_id or res["owner_pane_id"].lower() == pane_id.lower()
            )
            if args.generation is not None and args.generation < current_gen:
                conn.execute("ROLLBACK")
                return {"decision": "blocked", "reason": "stale_generation", "current_generation": current_gen}
            if owner_active and not same_owner:
                conn.execute("ROLLBACK")
                return {
                    "decision": "blocked",
                    "reason": "active_owner_holds_destination",
                    "owner_session": res["owner_session"],
                    "owner_pane_id": res["owner_pane_id"],
                    "operation_id": res["operation_id"],
                }
            if res["operation_id"] and args.reconcile_op != res["operation_id"]:
                conn.execute("ROLLBACK")
                return {
                    "decision": "blocked",
                    "reason": "pending_operation_requires_reconciliation",
                    "operation_id": res["operation_id"],
                    "state": res["state"],
                }
            new_gen = current_gen if same_owner else current_gen + 1
            conn.execute(
                "UPDATE decisions SET consumed_at = ? WHERE resource_key = ? AND operation = 'dispatch' AND consumed_at IS NULL",
                (now, res_key),
            )
            conn.execute(
                """
                UPDATE resources
                SET owner_session = ?, owner_pane_id = ?, generation = ?, lease_expires_at = ?,
                    active_head_sha = ?, pinned_sha = ?, operation_id = ?, state = 'reconcile_needed', updated_at = ?
                WHERE resource_key = ?
                """,
                (session_id, pane_id, new_gen, now + args.lease_ttl, args.expected_sha, args.expected_sha, op_id, now, res_key),
            )
        else:
            new_gen = 1
            conn.execute(
                """
                INSERT INTO resources(
                    resource_key, kind, repo_remote, branch, destination,
                    owner_session, owner_pane_id, generation, lease_expires_at,
                    active_head_sha, pinned_sha, operation_id, state, updated_at
                ) VALUES (?, 'deploy_dest', ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, 'reconcile_needed', ?)
                """,
                (res_key, remote, args.branch, args.destination, session_id, pane_id, now + args.lease_ttl, args.expected_sha, args.expected_sha, op_id, now),
            )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        conn.close()
        raise

    field_map = dict(validated_fields)
    effective_scope = args.artifact_scope.strip().lower()
    if not effective_scope:
        if field_map.get("brand_all", "").strip().lower() == "true":
            effective_scope = "all"
        elif field_map.get("brands", "").strip():
            effective_scope = field_map["brands"].strip().lower()
        else:
            checked = [k[len("brand_"):].lower() for k, v in field_map.items() if k.startswith("brand_") and k != "brand_all" and v.strip().lower() == "true"]
            if checked:
                effective_scope = ",".join(sorted(checked))
            elif field_map.get("target", "").strip():
                effective_scope = field_map["target"].strip().lower()

    try:
        runs = load_gh_runs(args.repo, remote, args.branch, args.workflow, args.gh_runs_json)
        for item in runs:
            if item.get("status") in ACTIVE_RUN_STATUSES:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    """
                    UPDATE resources
                    SET active_run_id = ?, pinned_sha = ?, state = 'deploying', updated_at = ?
                    WHERE resource_key = ? AND generation = ? AND operation_id = ?
                    """,
                    (str(item.get("databaseId") or ""), prior_pinned_sha, time.time(), res_key, new_gen, op_id),
                )
                conn.execute("COMMIT")
                return {
                    "decision": "already_in_flight",
                    "reason": "matching deployment workflow already queued or running",
                    "run_id": str(item.get("databaseId") or ""),
                    "head_sha": str(item.get("headSha") or ""),
                    "resource_key": res_key,
                }

        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            "UPDATE resources SET state = 'deploying', updated_at = ? WHERE resource_key = ? AND generation = ? AND operation_id = ?",
            (time.time(), res_key, new_gen, op_id),
        )
        if cur.rowcount != 1:
            conn.execute("ROLLBACK")
            return {
                "decision": "blocked",
                "reason": "reservation_superseded",
                "operation_id": op_id,
                "resource_key": res_key,
            }
        decision_id = ""
        if not args.execute:
            decision_id = issue_decision(
                conn,
                session_id=session_id,
                agterm_session_id=agterm_sid,
                agterm_pane_id=pane_id,
                resource_key=res_key,
                repo_remote_val=remote,
                branch=args.branch,
                destination=args.destination,
                workflow=args.workflow,
                operation="dispatch",
                operation_id=op_id,
                artifact_scope=effective_scope,
                run_id=args.build_run_id or "",
                build_run_id=args.build_run_id or "",
                expected_sha=args.expected_sha,
                generation=new_gen,
                now=time.time(),
            )
        conn.execute("COMMIT")
    finally:
        conn.close()

    result: dict[str, Any] = {
        "decision": "allow_dispatch",
        "decision_id": decision_id,
        "operation_id": op_id,
        "resource_key": res_key,
        "generation": new_gen,
        "workflow": args.workflow,
        "expected_sha": args.expected_sha,
    }
    if args.execute:
        slug = github_slug(remote)
        cmd = ["gh", "workflow", "run", args.workflow, "--ref", args.branch, "-f", f"branch={args.branch}"]
        if not args.no_pin_expected_sha:
            if args.expected_sha:
                cmd.extend(["-f", f"expected_sha={args.expected_sha}"])
            if args.build_run_id:
                cmd.extend(["-f", f"build_run_id={args.build_run_id}"])
        for key, val in validated_fields:
            cmd.extend(["-f", f"{key}={val}"])
        if slug:
            cmd.extend(["-R", slug])
        exec_res = run_cmd(cmd, cwd=args.repo or None, timeout=30.0)
        result["executed"] = exec_res.returncode == 0
        result["exit_code"] = exec_res.returncode
        if exec_res.returncode != 0:
            c2 = connect()
            try:
                c2.execute("BEGIN IMMEDIATE")
                c2.execute(
                    "UPDATE resources SET state = 'reconcile_needed', updated_at = ? WHERE resource_key = ? AND generation = ? AND operation_id = ?",
                    (time.time(), res_key, new_gen, op_id),
                )
                c2.execute("COMMIT")
            finally:
                c2.close()
            result["reconcile_needed"] = True
            result["error"] = (exec_res.stderr or exec_res.stdout).strip()
    return result


def cmd_guard_cancel(args: argparse.Namespace) -> dict[str, Any]:
    now = time.time()
    remote = args.remote or repo_remote(args.repo)
    session_id, agterm_sid = resolve_session_ids(args.session)
    pane_id = (args.pane_id or os.environ.get("AGTERM_PANE_ID", "")).strip()
    run_info = load_gh_run(args.repo, remote, args.run_id, args.gh_run_json)
    status = str(run_info.get("status") or "")
    run_attempt = int(run_info.get("attempt") or 0)
    jobs = run_info.get("jobs") or []
    branch = str(run_info.get("headBranch") or "")
    workflow_name = str(run_info.get("workflowName") or "")
    res_key = args.resource or make_resource_key(remote, branch, "", "ci")

    if status not in ACTIVE_RUN_STATUSES:
        return {"decision": "skip", "reason": f"run is not active ({status})"}
    if args.reason == "superseded" and not args.allow_superseded_cancel:
        return {
            "decision": "refuse",
            "reason": "cancelling an active healthy run merely because a newer revision exists requires explicit --allow-superseded-cancel authorization under project policy",
        }
    if args.reason == "failed_gate":
        if not args.required_job:
            return {"decision": "refuse", "reason": "failed_gate cancellation requires at least one explicit --required-job name"}
        matching_failures = []
        for job in jobs:
            if not isinstance(job, dict) or job.get("conclusion") != "failure":
                continue
            if run_attempt and job.get("attempt") is not None and int(job["attempt"]) != run_attempt:
                continue
            name = str(job.get("name") or "").strip()
            segments = [seg.strip().casefold() for seg in name.split("/")]
            if any(req.strip().casefold() == name.casefold() or req.strip().casefold() in segments for req in args.required_job):
                matching_failures.append(name)
        if not matching_failures:
            return {"decision": "refuse", "reason": "no matching required gate job failure observed on current run attempt"}

    decision_id = ""
    if not args.execute:
        conn = connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            decision_id = issue_decision(
                conn,
                session_id=session_id,
                agterm_session_id=agterm_sid,
                agterm_pane_id=pane_id,
                resource_key=res_key,
                repo_remote_val=remote,
                branch=branch,
                destination="",
                workflow=workflow_name,
                operation="cancel",
                run_id=str(args.run_id),
                run_attempt=run_attempt,
                expected_sha=str(run_info.get("headSha") or ""),
                ttl=60.0,
                now=now,
            )
            conn.execute("COMMIT")
        finally:
            conn.close()

    result: dict[str, Any] = {
        "decision": "allow_cancel",
        "decision_id": decision_id,
        "run_id": str(args.run_id),
        "run_attempt": run_attempt,
        "reason": args.reason,
    }
    if args.execute:
        slug = github_slug(remote)
        cmd = ["gh", "run", "cancel", str(args.run_id)]
        if slug:
            cmd.extend(["-R", slug])
        exec_res = run_cmd(cmd, cwd=args.repo or None, timeout=25.0)
        result["executed"] = exec_res.returncode == 0
        result["exit_code"] = exec_res.returncode
        if exec_res.returncode != 0:
            result["error"] = (exec_res.stderr or exec_res.stdout).strip()
    return result


def cmd_fallback_approve(args: argparse.Namespace) -> dict[str, Any]:
    now = time.time()
    remote = args.remote or repo_remote(args.repo)
    if not remote:
        raise ValueError("fallback-approve requires --remote or a valid --repo")
    if args.operation == "push" and not args.branch:
        raise ValueError("fallback-approve push requires --branch")
    if args.operation == "dispatch" and not (args.branch and args.workflow and args.expected_sha and args.destination):
        raise ValueError("fallback-approve dispatch requires --branch, --workflow, --expected-sha, and --destination")
    if args.operation in {"rerun", "cancel"} and not args.run_id:
        raise ValueError(f"fallback-approve {args.operation} requires --run-id")
    session_id, agterm_sid = resolve_session_ids(args.session)
    pane_id = (args.pane_id or os.environ.get("AGTERM_PANE_ID", "")).strip()
    kind = "deploy_dest" if args.destination else "git_ref"
    res_key = args.resource or make_resource_key(remote, args.branch, args.destination or "", kind)
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        res = conn.execute("SELECT * FROM resources WHERE resource_key = ?", (res_key,)).fetchone()
        bind_gen = 0
        bind_op = ""
        if res is not None:
            owner_active = bool(res["owner_session"]) and float(res["lease_expires_at"]) > now
            same_owner = owner_active and res["owner_session"] == session_id and (
                not res["owner_pane_id"] or not pane_id or res["owner_pane_id"].lower() == pane_id.lower()
            )
            if owner_active and not same_owner and not args.force:
                conn.execute("ROLLBACK")
                raise ValueError(f"resource {res_key} is actively leased by {res['owner_session']}")
            if res["operation_id"] and not args.force:
                conn.execute("ROLLBACK")
                raise ValueError(f"resource {res_key} has unresolved operation {res['operation_id']}; reconcile first")
            bind_gen = int(res["generation"]) if owner_active else 0
            bind_op = str(res["operation_id"] or "")
        decision_id = issue_decision(
            conn,
            session_id=session_id,
            agterm_session_id=agterm_sid,
            agterm_pane_id=pane_id,
            resource_key=res_key,
            repo_remote_val=remote,
            branch=args.branch,
            destination=args.destination or "",
            workflow=args.workflow or "",
            operation=args.operation,
            operation_id=bind_op,
            artifact_scope=args.artifact_scope.strip().lower(),
            run_id=args.run_id or "",
            build_run_id=args.build_run_id or "",
            expected_sha=args.expected_sha or "",
            generation=bind_gen,
            ttl=60.0,
            now=now,
        )
        conn.execute("COMMIT")
    finally:
        conn.close()
    return {
        "decision": "approved_fallback",
        "decision_id": decision_id,
        "operation": args.operation,
        "resource_key": res_key,
    }


def deliver_notification(notif: dict[str, Any], sender: dict[str, str] | None = None) -> tuple[str, str, str]:
    payload = json.loads(notif["payload_json"])
    text = (
        f"[event:{notif['event_id']}] {payload.get('summary', 'Delivery update')} "
        f"(intent={notif['intent_id']}, sha={payload.get('sha', '')}, run={payload.get('run_id', '')}). "
        f"Run delivery-coord.py resume --intent {notif['intent_id']} to inspect. No reply needed."
    )
    sid = notif["session_id"]
    pane_id = notif["pane_id"]
    mailbox_queued = False
    mailbox_err = ""
    if sid and pane_id and MAILBOX_SCRIPT.is_file():
        res = run_cmd(
            [
                sys.executable, str(MAILBOX_SCRIPT), "send-to",
                "--session", sid, "--pane-id", pane_id,
                "--label", "delivery", "--stdin",
            ],
            stdin_text=text,
            timeout=15.0,
        )
        if res.returncode == 0:
            try:
                out = json.loads(res.stdout)
                recv = out.get("receiver")
                if recv == "agy":
                    agy_info = out.get("agy") if isinstance(out.get("agy"), dict) else {}
                    if agy_info.get("doorbell") in ("rang", "busy"):
                        return "mailbox", "delivered", ""
                    mailbox_queued = True
                    mailbox_err = str(agy_info.get("error") or agy_info.get("doorbell") or "agy doorbell unregistered")
                elif recv in ("codex", "claude"):
                    return "mailbox", "delivered", ""
            except ValueError:
                pass

    if (
        sender
        and all(sender.get(k) for k in ("session", "window", "pane", "pane_id", "command"))
        and sid
        and pane_id
        and notif.get("window_id")
        and notif.get("harness")
        and notif.get("command")
        and PEER_CHAT_SCRIPT.is_file()
    ):
        res = run_cmd(
            [
                sys.executable, str(PEER_CHAT_SCRIPT), "--coordination",
                "--to", notif["harness"],
                "--session", sid,
                "--window", notif["window_id"],
                "--pane", notif.get("pane") or "left",
                "--pane-id", pane_id,
                "--target-command", notif["command"],
                "--sender-session", sender["session"],
                "--sender-window", sender["window"],
                "--sender-pane", sender["pane"],
                "--sender-pane-id", sender["pane_id"],
                "--sender-command", sender["command"],
                "--max-wait", "15",
                "--stdin",
            ],
            stdin_text=text,
            timeout=25.0,
        )
        if res.returncode == 0:
            return "peer-chat", "delivered", ""
        err_text = (res.stderr or res.stdout).strip()[:300]
        if "nothing was typed" in err_text.lower():
            return "peer-chat", "pending", err_text
        return "peer-chat", "ambiguous", err_text

    if mailbox_queued:
        return "mailbox_queued", "delivered_unwoken", mailbox_err
    return "inbox-only", "pending", "no live wakeup receiver; persisted in ledger for resume"


def drain_pending_notifications(conn: sqlite3.Connection, resource_key: str | None, sender: dict[str, str] | None) -> list[dict[str, Any]]:
    results = []
    sender_cache: dict[str, dict[str, str] | None] = {}
    while True:
        now = time.time()
        conn.execute("BEGIN IMMEDIATE")
        if resource_key:
            row = conn.execute(
                """
                SELECT n.*, i.resource_key AS res_key FROM notifications n
                JOIN intents i ON i.intent_id = n.intent_id
                WHERE i.resource_key = ? AND n.status = 'pending'
                ORDER BY n.created_at ASC LIMIT 1
                """,
                (resource_key,),
            ).fetchone()
        else:
            row = conn.execute(
                """
                SELECT n.*, i.resource_key AS res_key FROM notifications n
                LEFT JOIN intents i ON i.intent_id = n.intent_id
                WHERE n.status = 'pending'
                ORDER BY n.created_at ASC LIMIT 1
                """
            ).fetchone()
        if row is None:
            conn.execute("COMMIT")
            break
        cur = conn.execute(
            "UPDATE notifications SET status = 'sending', updated_at = ? WHERE event_id = ? AND status = 'pending'",
            (now, row["event_id"]),
        )
        conn.execute("COMMIT")
        if cur.rowcount != 1:
            continue
        item = dict(row)
        row_sender = sender
        if row_sender is None and item.get("res_key"):
            rk = item["res_key"]
            if rk not in sender_cache:
                rrow = conn.execute("SELECT * FROM resources WHERE resource_key = ?", (rk,)).fetchone()
                sender_cache[rk] = sender_from_resource(rrow)
            row_sender = sender_cache[rk]
        transport, st, err = deliver_notification(item, sender=row_sender)
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """
            UPDATE notifications
            SET transport = ?, status = ?, attempts = attempts + 1, last_error = ?, updated_at = ?
            WHERE event_id = ? AND status = 'sending'
            """,
            (transport, st, err, time.time(), item["event_id"]),
        )
        conn.execute("COMMIT")
        results.append({"event_id": item["event_id"], "intent_id": item["intent_id"], "transport": transport, "status": st})
    return results


def sender_from_resource(res: sqlite3.Row | None) -> dict[str, str] | None:
    if res is None:
        return None
    candidate = {
        "session": res["owner_session"],
        "window": res["owner_window"],
        "pane": res["owner_pane"] or "left",
        "pane_id": res["owner_pane_id"],
        "command": res["owner_command"],
    }
    return candidate if all(candidate.values()) else None


def monitor_step(
    conn: sqlite3.Connection,
    *,
    resource_key: str,
    repo_path: str,
    remote: str,
    branch: str,
    workflow: str | None,
    run_id: str,
    expected_generation: int | None,
    lease_ttl: float,
    deployed_sha_override: str,
    deployed_scope: str,
    runs_json: str | None,
    run_json: str | None,
    assume_descendants: bool,
    dispatch_notifications: bool,
    sender_override: dict[str, str] | None = None,
) -> dict[str, Any]:
    now = time.time()
    res_row = conn.execute("SELECT * FROM resources WHERE resource_key = ?", (resource_key,)).fetchone()
    if expected_generation is not None and res_row is not None and int(res_row["generation"]) != expected_generation:
        return {"terminal": True, "status": "superseded_generation", "current_generation": int(res_row["generation"])}

    sender = sender_override or sender_from_resource(res_row)
    runs = load_gh_runs(repo_path, remote, branch, workflow, runs_json)
    by_id = {str(r.get("databaseId") or ""): r for r in runs}
    current = by_id.get(str(run_id))
    if current is None:
        try:
            direct = load_gh_run(repo_path, remote, str(run_id), run_json)
            if direct and str(direct.get("databaseId") or "") == str(run_id):
                wf_ok = not workflow or not direct.get("workflowName") or str(direct.get("workflowName")) == workflow
                br_ok = not branch or not direct.get("headBranch") or str(direct.get("headBranch")) == branch
                if wf_ok and br_ok:
                    current = direct
        except RuntimeError:
            current = None
    if current is None:
        if dispatch_notifications:
            drain_pending_notifications(conn, resource_key, sender)
        return {"terminal": False, "status": "not_found", "run_id": str(run_id)}

    status = str(current.get("status") or "")
    conclusion = str(current.get("conclusion") or "")
    head_sha = str(current.get("headSha") or "")
    current_workflow = workflow or str(current.get("workflowName") or "")
    current_created = str(current.get("createdAt") or "")
    current_num = int(run_id) if str(run_id).isdigit() else 0

    if status == "completed" and conclusion == "cancelled":
        for candidate in runs:
            cid = str(candidate.get("databaseId") or "")
            csha = str(candidate.get("headSha") or "")
            cwf = str(candidate.get("workflowName") or "")
            ccreated = str(candidate.get("createdAt") or "")
            if cid == str(run_id):
                continue
            if current_workflow and cwf and cwf != current_workflow:
                continue
            cid_num = int(cid) if cid.isdigit() else 0
            is_newer_run = (cid_num > current_num) if (cid_num and current_num) else (ccreated > current_created if (ccreated and current_created) else False)
            if not is_newer_run:
                continue
            if candidate.get("status") in ACTIVE_RUN_STATUSES or (
                candidate.get("status") == "completed" and candidate.get("conclusion") == "success"
            ):
                anc = True if assume_descendants else git_is_ancestor(repo_path, head_sha, csha)
                if anc is True or csha == head_sha:
                    conn.execute("BEGIN IMMEDIATE")
                    cur = conn.execute(
                        """
                        UPDATE resources
                        SET active_run_id = ?, active_head_sha = ?, lease_expires_at = MAX(lease_expires_at, ?), updated_at = ?
                        WHERE resource_key = ? AND (? IS NULL OR generation = ?)
                        """,
                        (cid, csha, now + lease_ttl, now, resource_key, expected_generation, expected_generation),
                    )
                    conn.execute("COMMIT")
                    if cur.rowcount == 0 and expected_generation is not None:
                        return {"terminal": True, "status": "superseded_generation"}
                    return {
                        "terminal": False,
                        "status": "superseded_adopted",
                        "previous_run_id": str(run_id),
                        "run_id": cid,
                        "head_sha": csha,
                        "clear_deployed_sha": bool(deployed_sha_override and csha != deployed_sha_override),
                        "clear_deployed_scope": True,
                        "passenger_wakeups": 0,
                    }

    if status in ACTIVE_RUN_STATUSES:
        conn.execute("BEGIN IMMEDIATE")
        next_active_state = "deploying" if (res_row is not None and res_row["state"] in {"deploying", "reconcile_needed"}) else "building"
        cur = conn.execute(
            """
            UPDATE resources
            SET active_run_id = ?, active_head_sha = ?, state = CASE WHEN state = 'reconcile_needed' THEN state ELSE ? END,
                lease_expires_at = MAX(lease_expires_at, ?), updated_at = ?
            WHERE resource_key = ? AND (? IS NULL OR generation = ?)
            """,
            (str(run_id), head_sha, next_active_state, now + lease_ttl, now, resource_key, expected_generation, expected_generation),
        )
        conn.execute("COMMIT")
        if cur.rowcount == 0 and expected_generation is not None:
            return {"terminal": True, "status": "superseded_generation"}
        if dispatch_notifications:
            drain_pending_notifications(conn, resource_key, sender)
        return {"terminal": False, "status": status, "run_id": str(run_id), "head_sha": head_sha}

    events_created: list[dict[str, Any]] = []
    conn.execute("BEGIN IMMEDIATE")
    res_now = conn.execute("SELECT * FROM resources WHERE resource_key = ?", (resource_key,)).fetchone()
    if expected_generation is not None and res_now is not None and int(res_now["generation"]) != expected_generation:
        conn.execute("ROLLBACK")
        return {"terminal": True, "status": "superseded_generation", "current_generation": int(res_now["generation"])}

    if conclusion == "success":
        is_deploy_dest = res_now is not None and res_now["kind"] == "deploy_dest"
        pinned_sha = (res_now["pinned_sha"] or "") if res_now is not None else ""
        if deployed_sha_override:
            effective_sha = deployed_sha_override
        elif is_deploy_dest and pinned_sha and pinned_sha != head_sha:
            effective_sha = ""
        else:
            effective_sha = head_sha
        effective_scope = deployed_scope.strip()
        wf_verified = (bool(workflow) and (not current.get("workflowName") or str(current.get("workflowName")) == workflow)) if is_deploy_dest else True
        scope_verified = (bool(effective_scope) and wf_verified) if is_deploy_dest else True

        conn.execute(
            """
            UPDATE resources
            SET active_run_id = ?, active_head_sha = ?, green_run_id = ?, green_head_sha = ?,
                lease_expires_at = 0, operation_id = '', state = ?, updated_at = ?
            WHERE resource_key = ?
            """,
            (
                str(run_id), effective_sha or head_sha, str(run_id), effective_sha or head_sha,
                "deployed" if (effective_sha and scope_verified) else "reconcile_needed", now, resource_key,
            ),
        )
        intents = conn.execute(
            "SELECT * FROM intents WHERE resource_key = ? AND status NOT IN ('delivered', 'failed', 'superseded') ORDER BY updated_at DESC",
            (resource_key,),
        ).fetchall()
        notified_endpoints: set[tuple[str, str]] = set()
        covered_intents: list[sqlite3.Row] = []
        uncovered_intents: list[sqlite3.Row] = []
        for intent in intents:
            covered_sha = bool(effective_sha) and (
                intent["required_sha"] == effective_sha
                or (True if assume_descendants else git_is_ancestor(repo_path or intent["repo_root"], intent["required_sha"], effective_sha) is True)
            )
            covered_scope = scope_verified and scope_covers(effective_scope or "all", intent["artifact_scope"])
            if covered_sha and covered_scope:
                covered_intents.append(intent)
            else:
                uncovered_intents.append(intent)
        for intent in covered_intents:
            conn.execute(
                "UPDATE intents SET status = 'delivered', delivered_sha = ?, delivered_run_id = ?, updated_at = ? WHERE intent_id = ?",
                (effective_sha, str(run_id), now, intent["intent_id"]),
            )
            ep = intent_endpoint_key(intent)
            if ep in notified_endpoints:
                continue
            notified_endpoints.add(ep)
            iid = intent["intent_id"]
            event_id = f"evt-{hashlib.sha256(f'{iid}:{run_id}:success'.encode()).hexdigest()[:12]}"
            payload = {
                "type": "delivery_completed",
                "summary": f"Run {run_id} succeeded on {branch or resource_key} (scope={effective_scope or 'all'})",
                "run_id": str(run_id),
                "sha": effective_sha,
                "scope": effective_scope or "all",
                "resource_key": resource_key,
            }
            conn.execute(
                """
                INSERT OR IGNORE INTO notifications(
                    event_id, intent_id, session_id, pane_id, window_id, pane, harness, command,
                    payload_json, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
                """,
                (
                    event_id, iid, intent["session_id"], intent["pane_id"],
                    intent["window_id"], intent["pane"], intent["harness"], intent["command"],
                    json.dumps(payload, sort_keys=True), now, now,
                ),
            )
            events_created.append({"event_id": event_id, "intent_id": iid})
        owner_sid = res_now["owner_session"] if res_now is not None else ""
        owner_pid = str(res_now["owner_pane_id"] or "").strip().lower() if res_now is not None else ""
        for intent in uncovered_intents:
            intent_pid = str(intent["pane_id"] or "").strip().lower()
            is_current_owner = bool(owner_sid) and intent["session_id"] == owner_sid and (not owner_pid or not intent_pid or intent_pid == owner_pid)
            was_waiting = intent["status"] in ("batched", "building") or (is_current_owner and not (effective_sha and scope_verified))
            conn.execute(
                "UPDATE intents SET status = 'ready', updated_at = ? WHERE intent_id = ?",
                (now, intent["intent_id"]),
            )
            ep = intent_endpoint_key(intent)
            if was_waiting and ep not in notified_endpoints:
                notified_endpoints.add(ep)
                events_created.append(
                    enqueue_lease_released_notification(
                        conn,
                        intent=intent,
                        resource_key=resource_key,
                        run_id=str(run_id),
                        sha=effective_sha or head_sha,
                        summary=f"Run {run_id} succeeded on {branch or resource_key} without covering your intent; lease released — submit or claim now",
                        reason_key="requeued",
                        now=now,
                    )
                )
    else:
        owner_sid = res_now["owner_session"] if res_now is not None else ""
        owner_pid = str(res_now["owner_pane_id"] or "").strip().lower() if res_now is not None else ""
        conn.execute(
            "UPDATE resources SET lease_expires_at = 0, operation_id = '', state = 'failed', updated_at = ? WHERE resource_key = ?",
            (now, resource_key),
        )
        active_intents = conn.execute(
            "SELECT * FROM intents WHERE resource_key = ? AND status NOT IN ('delivered', 'failed', 'superseded') ORDER BY updated_at DESC",
            (resource_key,),
        ).fetchall()
        notified_endpoints = set()
        owner_intents: list[sqlite3.Row] = []
        other_intents: list[sqlite3.Row] = []
        for intent in active_intents:
            intent_pid = str(intent["pane_id"] or "").strip().lower()
            is_current_owner = bool(owner_sid) and intent["session_id"] == owner_sid and (not owner_pid or not intent_pid or intent_pid == owner_pid)
            if is_current_owner:
                owner_intents.append(intent)
            else:
                other_intents.append(intent)
        for intent in owner_intents:
            conn.execute(
                "UPDATE intents SET status = 'failed', updated_at = ? WHERE intent_id = ?",
                (now, intent["intent_id"]),
            )
            ep = intent_endpoint_key(intent)
            if ep in notified_endpoints:
                continue
            notified_endpoints.add(ep)
            iid = intent["intent_id"]
            event_id = f"evt-{hashlib.sha256(f'{iid}:{run_id}:{conclusion}'.encode()).hexdigest()[:12]}"
            payload = {
                "type": "delivery_failed",
                "summary": f"Run {run_id} ended with {conclusion or status}",
                "run_id": str(run_id),
                "sha": head_sha,
                "resource_key": resource_key,
            }
            conn.execute(
                """
                INSERT OR IGNORE INTO notifications(
                    event_id, intent_id, session_id, pane_id, window_id, pane, harness, command,
                    payload_json, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
                """,
                (
                    event_id, iid, intent["session_id"], intent["pane_id"],
                    intent["window_id"], intent["pane"], intent["harness"], intent["command"],
                    json.dumps(payload, sort_keys=True), now, now,
                ),
            )
            events_created.append({"event_id": event_id, "intent_id": iid})
        for intent in other_intents:
            was_waiting = intent["status"] in ("batched", "building")
            conn.execute("UPDATE intents SET status = 'ready', updated_at = ? WHERE intent_id = ?", (now, intent["intent_id"]))
            ep = intent_endpoint_key(intent)
            if was_waiting and ep not in notified_endpoints:
                notified_endpoints.add(ep)
                events_created.append(
                    enqueue_lease_released_notification(
                        conn,
                        intent=intent,
                        resource_key=resource_key,
                        run_id=str(run_id),
                        sha=head_sha,
                        summary=f"Run {run_id} ended with {conclusion or status} on {branch or resource_key}; lease released — submit or claim now",
                        reason_key=f"released:{conclusion or status}",
                        now=now,
                    )
                )
    conn.execute("COMMIT")

    delivered = drain_pending_notifications(conn, resource_key, sender) if dispatch_notifications else events_created
    return {
        "terminal": True,
        "status": conclusion or status,
        "run_id": str(run_id),
        "head_sha": head_sha,
        "notifications": delivered,
    }


def _signal_ready_fd(ready_fd: int | None) -> int | None:
    if ready_fd is None or ready_fd < 0:
        return None
    try:
        os.write(ready_fd, b"ready\n")
    except OSError:
        pass
    try:
        os.close(ready_fd)
    except OSError:
        pass
    return None


def cmd_monitor(args: argparse.Namespace) -> dict[str, Any]:
    interval = max(MIN_WATCH_INTERVAL, args.interval)
    session_id, _ = resolve_session_ids(args.session)
    pane_id = (args.pane_id or os.environ.get("AGTERM_PANE_ID", "")).strip()
    if args.daemon:
        cmd = [
            sys.executable, os.path.abspath(__file__), "monitor",
            "--resource", args.resource,
            "--repo", args.repo,
            "--branch", args.branch,
            "--run-id", str(args.run_id),
            "--interval", str(interval),
            "--deployed-scope", args.deployed_scope,
            "--session", session_id,
        ]
        if pane_id:
            cmd.extend(["--pane-id", pane_id])
        if args.workflow:
            cmd.extend(["--workflow", args.workflow])
        if args.remote:
            cmd.extend(["--remote", args.remote])
        if args.generation is not None:
            cmd.extend(["--generation", str(args.generation)])
        if args.deployed_sha:
            cmd.extend(["--deployed-sha", args.deployed_sha])
        if args.no_notify:
            cmd.append("--no-notify")
        if args.assume_descendants:
            cmd.append("--assume-descendants")
        if args.gh_runs_json is not None:
            cmd.extend(["--gh-runs-json", args.gh_runs_json])
        if args.gh_run_json is not None:
            cmd.extend(["--gh-run-json", args.gh_run_json])
        if args.lease_ttl != DEFAULT_LEASE_TTL:
            cmd.extend(["--lease-ttl", str(args.lease_ttl)])
        log_path = state_dir() / f"monitor-{hashlib.sha256(args.resource.encode()).hexdigest()[:16]}.log"
        r_fd, w_fd = os.pipe()
        cmd.extend(["--ready-fd", str(w_fd)])
        try:
            with open(log_path, "a", encoding="utf-8") as log:
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                    pass_fds=(w_fd,),
                )
        finally:
            try:
                os.close(w_fd)
            except OSError:
                pass
        try:
            ready, _, _ = select.select([r_fd], [], [], 3.0)
            if ready:
                try:
                    os.read(r_fd, 64)
                except OSError:
                    pass
        except OSError:
            pass
        finally:
            try:
                os.close(r_fd)
            except OSError:
                pass
        return {"started": True, "pid": proc.pid, "log": str(log_path), "resource_key": args.resource}

    ready_fd: int | None = getattr(args, "ready_fd", None)
    conn = connect()
    try:
        res_row = conn.execute("SELECT * FROM resources WHERE resource_key = ?", (args.resource,)).fetchone()
        expected_gen = args.generation
        if res_row is not None:
            live_gen = int(res_row["generation"])
            if expected_gen is not None and expected_gen != live_gen:
                ready_fd = _signal_ready_fd(ready_fd)
                return {"terminal": True, "status": "superseded_generation", "current_generation": live_gen}
            owner_pane = str(res_row["owner_pane_id"] or "").strip()
            pane_ok = not owner_pane or (bool(pane_id) and owner_pane.lower() == pane_id.lower())
            if res_row["owner_session"] and (res_row["owner_session"] != session_id or not pane_ok):
                ready_fd = _signal_ready_fd(ready_fd)
                return {
                    "terminal": True,
                    "status": "not_owner",
                    "owner_session": res_row["owner_session"],
                    "current_generation": live_gen,
                }
            if expected_gen is None:
                expected_gen = live_gen

        lock_suffix = f"gen{expected_gen}" if expected_gen is not None else "any"
        lock_file = state_dir() / f"monitor-{hashlib.sha256(args.resource.encode()).hexdigest()[:16]}-{lock_suffix}.lock"
        with open(lock_file, "a", encoding="utf-8") as lock:
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                ready_fd = _signal_ready_fd(ready_fd)
                return {"status": "already_monitored", "resource_key": args.resource, "generation": expected_gen}

            shutdown_event = threading.Event()
            prev_handlers: dict[int, Any] = {}
            if not args.once and threading.current_thread() is threading.main_thread():
                def _on_signal(_signum: int, _frame: Any) -> None:
                    shutdown_event.set()

                for sig in (signal.SIGTERM, signal.SIGINT):
                    try:
                        prev_handlers[sig] = signal.getsignal(sig)
                        signal.signal(sig, _on_signal)
                    except (OSError, ValueError):
                        pass

            indicator_cm: Any = (
                DeliveryIndicator(
                    enabled=not args.once,
                    requested_session=args.session,
                    resource=args.resource,
                    generation=expected_gen,
                    run_id=str(args.run_id),
                    branch=args.branch,
                    workflow=args.workflow,
                    pane_id=pane_id,
                )
                if DeliveryIndicator is not None
                else None
            )

            def _run_loop(indicator: Any) -> dict[str, Any]:
                nonlocal ready_fd
                ready_fd = _signal_ready_fd(ready_fd)
                remote = args.remote or repo_remote(args.repo)
                run_id = str(args.run_id)
                deployed_sha = args.deployed_sha
                deployed_scope = args.deployed_scope
                while not shutdown_event.is_set():
                    step = monitor_step(
                        conn,
                        resource_key=args.resource,
                        repo_path=args.repo,
                        remote=remote,
                        branch=args.branch,
                        workflow=args.workflow,
                        run_id=run_id,
                        expected_generation=expected_gen,
                        lease_ttl=args.lease_ttl,
                        deployed_sha_override=deployed_sha,
                        deployed_scope=deployed_scope,
                        runs_json=args.gh_runs_json,
                        run_json=args.gh_run_json,
                        assume_descendants=args.assume_descendants,
                        dispatch_notifications=not args.no_notify,
                    )
                    new_run_id = str(step.get("run_id") or run_id)
                    if new_run_id != run_id:
                        run_id = new_run_id
                        if indicator is not None:
                            indicator.update(run_id=run_id)
                    if step.get("clear_deployed_sha"):
                        deployed_sha = ""
                    if step.get("clear_deployed_scope"):
                        deployed_scope = ""
                    if args.once or step.get("terminal"):
                        return step
                    if shutdown_event.wait(interval):
                        break
                return {"terminal": True, "status": "interrupted", "run_id": str(run_id)}

            try:
                if indicator_cm is not None:
                    with indicator_cm as indicator:
                        return _run_loop(indicator)
                return _run_loop(None)
            finally:
                for sig, prev in prev_handlers.items():
                    try:
                        signal.signal(sig, prev)
                    except (OSError, ValueError):
                        pass
    finally:
        ready_fd = _signal_ready_fd(ready_fd)
        conn.close()


def cmd_drain_notifications(args: argparse.Namespace) -> dict[str, Any]:
    conn = connect()
    try:
        sender = None
        if args.resource:
            res = conn.execute("SELECT * FROM resources WHERE resource_key = ?", (args.resource,)).fetchone()
            sender = sender_from_resource(res)
        drained = drain_pending_notifications(conn, args.resource or None, sender)
        return {"drained": len(drained), "notifications": drained}
    finally:
        conn.close()


def cmd_ack(args: argparse.Namespace) -> dict[str, Any]:
    now = time.time()
    if not args.event and not args.intent:
        raise ValueError("ack requires --event or --intent")
    session_id, _ = resolve_session_ids(args.session)
    pane_id = (args.pane_id or os.environ.get("AGTERM_PANE_ID", "")).strip()
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        out: dict[str, Any] = {}
        if args.event:
            cur = conn.execute(
                "UPDATE notifications SET status = 'acked', updated_at = ? WHERE event_id = ?",
                (now, args.event),
            )
            out["acked"] = cur.rowcount > 0
            out["event_id"] = args.event
        if args.intent:
            intent = conn.execute("SELECT * FROM intents WHERE intent_id = ?", (args.intent,)).fetchone()
            if intent is None:
                conn.execute("ROLLBACK")
                return {"acked": False, "intent_id": args.intent, "reason": "intent_not_found"}
            intent_pane = str(intent["pane_id"] or "").strip()
            pane_matches = not intent_pane or (bool(pane_id) and intent_pane.lower() == pane_id.lower())
            if not args.force and (intent["session_id"] != session_id or not pane_matches):
                conn.execute("ROLLBACK")
                return {"acked": False, "intent_id": args.intent, "reason": "not_intent_owner"}
            delivered_sha = args.delivered_sha or intent["delivered_sha"] or intent["required_sha"]
            conn.execute(
                "UPDATE intents SET status = 'delivered', delivered_sha = ?, updated_at = ? WHERE intent_id = ?",
                (delivered_sha, now, args.intent),
            )
            conn.execute(
                "UPDATE notifications SET status = 'acked', updated_at = ? WHERE intent_id = ? AND status != 'acked'",
                (now, args.intent),
            )
            out["acked"] = True
            out["intent_id"] = args.intent
            out["delivered_sha"] = delivered_sha
        conn.execute("COMMIT")
        return out
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="delivery-coord.py")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_sub = sub.add_parser("submit")
    p_sub.add_argument("--repo", default="")
    p_sub.add_argument("--remote", default="")
    p_sub.add_argument("--branch", default="")
    p_sub.add_argument("--destination", default="")
    p_sub.add_argument("--resource", default="")
    p_sub.add_argument("--required-sha", required=True)
    p_sub.add_argument("--artifact-scope", default="all")
    p_sub.add_argument("--intent-id", default="")
    p_sub.add_argument("--session", default="")
    p_sub.add_argument("--pane-id", default="")
    p_sub.add_argument("--window", default="")
    p_sub.add_argument("--pane", default="")
    p_sub.add_argument("--harness", default="")
    p_sub.add_argument("--command", default="")
    p_sub.add_argument("--active-run-id", default="")
    p_sub.add_argument("--active-head-sha", default="")
    p_sub.add_argument("--green-run-id", default="")
    p_sub.add_argument("--green-sha", default="")
    p_sub.add_argument("--already-deployed-sha", default="")
    p_sub.add_argument("--runner-busy", action="store_true")
    p_sub.add_argument("--batch-window", type=float, default=DEFAULT_BATCH_WINDOW)
    p_sub.add_argument("--max-wait", type=float, default=DEFAULT_MAX_BATCH_WAIT)
    p_sub.add_argument("--lease-ttl", type=float, default=DEFAULT_LEASE_TTL)

    p_res = sub.add_parser("resume")
    p_res.add_argument("--intent", default="")
    p_res.add_argument("--session", default="")

    p_clm = sub.add_parser("claim")
    p_clm.add_argument("--resource", required=True)
    p_clm.add_argument("--session", default="")
    p_clm.add_argument("--pane-id", default="")
    p_clm.add_argument("--window", default="")
    p_clm.add_argument("--pane", default="")
    p_clm.add_argument("--harness", default="")
    p_clm.add_argument("--command", default="")
    p_clm.add_argument("--expected-generation", type=int)
    p_clm.add_argument("--lease-ttl", type=float, default=DEFAULT_LEASE_TTL)

    p_rel = sub.add_parser("release")
    p_rel.add_argument("--resource", required=True)
    p_rel.add_argument("--repo", default="")
    p_rel.add_argument("--session", default="")
    p_rel.add_argument("--pane-id", default="")
    p_rel.add_argument("--generation", type=int)
    p_rel.add_argument("--reconcile-op", default="")
    p_rel.add_argument("--delivered-sha", default="")
    p_rel.add_argument("--deployed-scope", default="all")
    p_rel.add_argument("--run-id", default="")
    p_rel.add_argument("--assume-descendants", action="store_true")
    p_rel.add_argument("--no-notify", action="store_true")
    p_rel.add_argument("--force", action="store_true")

    p_rr = sub.add_parser("guard-rerun")
    p_rr.add_argument("--repo", default="")
    p_rr.add_argument("--remote", default="")
    p_rr.add_argument("--branch", default="")
    p_rr.add_argument("--workflow", default="")
    p_rr.add_argument("--workflow-file", default="")
    p_rr.add_argument("--resource", default="")
    p_rr.add_argument("--run-id", required=True)
    p_rr.add_argument("--required-sha", default="")
    p_rr.add_argument("--session", default="")
    p_rr.add_argument("--pane-id", default="")
    p_rr.add_argument("--remote-tip", default=None)
    p_rr.add_argument("--gh-run-json", default=None)
    p_rr.add_argument("--gh-runs-json", default=None)
    p_rr.add_argument("--assume-descendants", action="store_true")
    p_rr.add_argument("--execute", action="store_true")

    p_dp = sub.add_parser("guard-dispatch")
    p_dp.add_argument("--repo", default="")
    p_dp.add_argument("--remote", default="")
    p_dp.add_argument("--workflow", required=True)
    p_dp.add_argument("--branch", required=True)
    p_dp.add_argument("--destination", required=True)
    p_dp.add_argument("--resource", default="")
    p_dp.add_argument("--expected-sha", required=True)
    p_dp.add_argument("--build-run-id", default="")
    p_dp.add_argument("--operation-id", default="")
    p_dp.add_argument("--reconcile-op", default="")
    p_dp.add_argument("--session", default="")
    p_dp.add_argument("--pane-id", default="")
    p_dp.add_argument("--generation", type=int)
    p_dp.add_argument("--lease-ttl", type=float, default=DEFAULT_LEASE_TTL)
    p_dp.add_argument("--gh-runs-json", default=None)
    p_dp.add_argument("--artifact-scope", default="")
    p_dp.add_argument("--pin-expected-sha", action="store_true")
    p_dp.add_argument("--no-pin-expected-sha", action="store_true")
    p_dp.add_argument("--field", action="append", default=[])
    p_dp.add_argument("--execute", action="store_true")

    p_cn = sub.add_parser("guard-cancel")
    p_cn.add_argument("--repo", default="")
    p_cn.add_argument("--remote", default="")
    p_cn.add_argument("--resource", default="")
    p_cn.add_argument("--run-id", required=True)
    p_cn.add_argument("--reason", choices=("failed_gate", "superseded"), required=True)
    p_cn.add_argument("--required-job", action="append", default=[])
    p_cn.add_argument("--allow-superseded-cancel", action="store_true")
    p_cn.add_argument("--session", default="")
    p_cn.add_argument("--pane-id", default="")
    p_cn.add_argument("--gh-run-json", default=None)
    p_cn.add_argument("--execute", action="store_true")

    p_fb = sub.add_parser("fallback-approve")
    p_fb.add_argument("--repo", default="")
    p_fb.add_argument("--remote", default="")
    p_fb.add_argument("--branch", default="")
    p_fb.add_argument("--destination", default="")
    p_fb.add_argument("--workflow", default="")
    p_fb.add_argument("--resource", default="")
    p_fb.add_argument("--artifact-scope", default="")
    p_fb.add_argument("--operation", choices=("push", "dispatch", "rerun", "cancel"), required=True)
    p_fb.add_argument("--run-id", default="")
    p_fb.add_argument("--build-run-id", default="")
    p_fb.add_argument("--expected-sha", default="")
    p_fb.add_argument("--session", default="")
    p_fb.add_argument("--pane-id", default="")
    p_fb.add_argument("--force", action="store_true")

    p_mon = sub.add_parser("monitor")
    p_mon.add_argument("--resource", required=True)
    p_mon.add_argument("--repo", default="")
    p_mon.add_argument("--remote", default="")
    p_mon.add_argument("--branch", default="")
    p_mon.add_argument("--workflow", default="")
    p_mon.add_argument("--run-id", required=True)
    p_mon.add_argument("--generation", type=int)
    p_mon.add_argument("--session", default="")
    p_mon.add_argument("--pane-id", default="")
    p_mon.add_argument("--lease-ttl", type=float, default=DEFAULT_LEASE_TTL)
    p_mon.add_argument("--deployed-sha", default="")
    p_mon.add_argument("--deployed-scope", default="")
    p_mon.add_argument("--interval", type=int, default=30)
    p_mon.add_argument("--once", action="store_true")
    p_mon.add_argument("--daemon", action="store_true")
    p_mon.add_argument("--no-notify", action="store_true")
    p_mon.add_argument("--gh-runs-json", default=None)
    p_mon.add_argument("--gh-run-json", default=None)
    p_mon.add_argument("--assume-descendants", action="store_true")
    p_mon.add_argument("--ready-fd", type=int, default=None, help=argparse.SUPPRESS)

    p_drn = sub.add_parser("drain-notifications")
    p_drn.add_argument("--resource", default="")

    p_ack = sub.add_parser("ack")
    p_ack.add_argument("--event", default="")
    p_ack.add_argument("--intent", default="")
    p_ack.add_argument("--delivered-sha", default="")
    p_ack.add_argument("--session", default="")
    p_ack.add_argument("--pane-id", default="")
    p_ack.add_argument("--force", action="store_true")

    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.cmd == "submit":
            out = cmd_submit(args)
        elif args.cmd == "resume":
            out = cmd_resume(args)
        elif args.cmd == "claim":
            out = cmd_claim(args)
        elif args.cmd == "release":
            out = cmd_release(args)
        elif args.cmd == "guard-rerun":
            out = cmd_guard_rerun(args)
        elif args.cmd == "guard-dispatch":
            out = cmd_guard_dispatch(args)
        elif args.cmd == "guard-cancel":
            out = cmd_guard_cancel(args)
        elif args.cmd == "fallback-approve":
            out = cmd_fallback_approve(args)
        elif args.cmd == "monitor":
            out = cmd_monitor(args)
        elif args.cmd == "drain-notifications":
            out = cmd_drain_notifications(args)
        else:
            out = cmd_ack(args)
    except Exception as exc:
        print(json.dumps({"error": str(exc)}))
        return 1
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
