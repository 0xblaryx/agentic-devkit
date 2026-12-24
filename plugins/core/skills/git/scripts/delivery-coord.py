#!/usr/bin/env python3
"""Transactional SQLite delivery coordinator, typed guards, and single-owner CI monitor."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import pwd
import re
import sqlite3
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[4]
MAILBOX_SCRIPT = ROOT / "plugins/core/skills/pair/scripts/mailbox-chat.py"
PEER_CHAT_SCRIPT = ROOT / "plugins/core/skills/pair/scripts/peer-chat.py"
DEFAULT_LEASE_TTL = 1200.0
DEFAULT_DECISION_TTL = 300.0
DEFAULT_BATCH_WINDOW = 45.0
DEFAULT_MAX_BATCH_WAIT = 90.0
MIN_WATCH_INTERVAL = 20
ACTIVE_RUN_STATUSES = {"queued", "pending", "in_progress", "waiting", "requested"}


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
            resource_key TEXT NOT NULL,
            repo_remote TEXT NOT NULL DEFAULT '',
            branch TEXT NOT NULL DEFAULT '',
            destination TEXT NOT NULL DEFAULT '',
            operation TEXT NOT NULL,
            run_id TEXT NOT NULL DEFAULT '',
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
    if remote.startswith("github.com/"):
        return remote[len("github.com/"):]
    return ""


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


def make_resource_key(remote: str, branch: str, destination: str, kind: str) -> str:
    if destination:
        return f"dest:{destination}"
    return f"{kind}:{remote}:{branch}"


def row_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def issue_decision(
    conn: sqlite3.Connection,
    *,
    session_id: str,
    resource_key: str,
    repo_remote_val: str,
    branch: str,
    destination: str,
    operation: str,
    run_id: str = "",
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
            decision_id, session_id, resource_key, repo_remote, branch, destination,
            operation, run_id, expected_sha, generation, expires_at, consumed_at, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
        """,
        (
            decision_id, session_id, resource_key, repo_remote_val, branch, destination,
            operation, run_id, expected_sha, generation, ts + ttl, ts,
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


def cmd_submit(args: argparse.Namespace) -> dict[str, Any]:
    now = time.time()
    maybe_register_agy_doorbell()
    remote = args.remote or repo_remote(args.repo)
    kind = "deploy_dest" if args.destination else "git_ref"
    res_key = args.resource or make_resource_key(remote, args.branch, args.destination or "", kind)
    session_id = args.session or os.environ.get("AGTERM_SESSION_ID", "") or f"local-{os.getpid()}"
    pane_id = args.pane_id or os.environ.get("AGTERM_PANE_ID", "")
    window_id = args.window or os.environ.get("AGTERM_WINDOW_ID", "")
    pane = args.pane or os.environ.get("AGTERM_PANE", "") or "left"
    intent_id = args.intent_id or f"int-{uuid.uuid4().hex[:12]}"

    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute("SELECT * FROM resources WHERE resource_key = ?", (res_key,)).fetchone()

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
            target_until = min(now + args.batch_window, oldest + args.max_wait)
            if window_until <= 0:
                window_until = target_until
            else:
                window_until = min(max(window_until, target_until), oldest + args.max_wait)
            if now < window_until:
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
                        args.harness, args.command, now, now,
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
                    args.harness, args.command, now, now,
                ),
            )
            conn.execute("COMMIT")
            return {
                "decision": "passenger",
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

        generation = int(existing["generation"]) if same_owner else int(existing["generation"]) + 1
        active_run = args.active_run_id or existing["active_run_id"]
        active_sha = args.active_head_sha or existing["active_head_sha"] or args.required_sha
        green_run = args.green_run_id or existing["green_run_id"]
        green_sha = args.green_sha or existing["green_head_sha"]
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
                args.harness, args.command, "building" if active_run else "ready", now, now,
            ),
        )
        op = "dispatch" if args.destination else "push"
        decision_id = issue_decision(
            conn,
            session_id=session_id,
            resource_key=res_key,
            repo_remote_val=remote,
            branch=args.branch,
            destination=args.destination or "",
            operation=op,
            run_id=green_run if green_ready else active_run,
            expected_sha=green_sha if green_ready else args.required_sha,
            generation=generation,
            now=now,
        )
        passengers = [
            dict(r)
            for r in conn.execute(
                """
                SELECT intent_id, session_id, pane_id, required_sha, artifact_scope, status
                FROM intents
                WHERE resource_key = ? AND intent_id != ? AND status NOT IN ('delivered', 'failed')
                """,
                (res_key, intent_id),
            ).fetchall()
        ]
        conn.execute("COMMIT")
        return {
            "decision": "owner",
            "intent_id": intent_id,
            "resource_key": res_key,
            "generation": generation,
            "decision_id": decision_id,
            "green_ready": green_ready,
            "green_run_id": green_run,
            "green_head_sha": green_sha,
            "passengers": passengers,
        }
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
            if intent["status"] == "delivered":
                next_action = "verify_live"
            elif intent["status"] == "failed":
                next_action = "triage_failure"
            elif res is not None and res["state"] == "coalescing" and float(res["batch_window_until"]) > now:
                next_action = "coalesce_wait"
            elif intent["role"] == "owner":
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
                "next_action": next_action,
            }

        session_id = args.session or os.environ.get("AGTERM_SESSION_ID", "")
        if not session_id:
            return {"found": False, "error": "provide --intent or --session"}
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
    session_id = args.session or os.environ.get("AGTERM_SESSION_ID", "") or f"local-{os.getpid()}"
    pane_id = args.pane_id or os.environ.get("AGTERM_PANE_ID", "")
    window_id = args.window or os.environ.get("AGTERM_WINDOW_ID", "")
    pane = args.pane or os.environ.get("AGTERM_PANE", "") or "left"

    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        res = conn.execute("SELECT * FROM resources WHERE resource_key = ?", (args.resource,)).fetchone()
        if res is None:
            conn.execute("ROLLBACK")
            return {"claimed": False, "reason": "resource_not_found"}
        current_gen = int(res["generation"])
        same_owner = res["owner_session"] == session_id and (
            not res["owner_pane_id"] or not pane_id or res["owner_pane_id"] == pane_id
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
        conn.execute(
            """
            UPDATE resources
            SET owner_session = ?, owner_pane_id = ?, owner_window = ?, owner_pane = ?,
                owner_harness = ?, owner_command = ?, generation = ?, lease_expires_at = ?, updated_at = ?
            WHERE resource_key = ?
            """,
            (
                session_id, pane_id, window_id, pane, args.harness, args.command,
                new_gen, now + args.lease_ttl, now, args.resource,
            ),
        )
        conn.execute("COMMIT")
        return {
            "claimed": True,
            "resource_key": args.resource,
            "generation": new_gen,
            "lease_expires_at": now + args.lease_ttl,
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


def cmd_guard_rerun(args: argparse.Namespace) -> dict[str, Any]:
    now = time.time()
    remote = args.remote or repo_remote(args.repo)
    session_id = args.session or os.environ.get("AGTERM_SESSION_ID", "") or f"local-{os.getpid()}"
    run_info = load_gh_run(args.repo, remote, args.run_id, args.gh_run_json)
    run_sha = str(run_info.get("headSha") or "")
    workflow_name = args.workflow or str(run_info.get("workflowName") or "")
    branch = args.branch or str(run_info.get("headBranch") or "")
    required_sha = args.required_sha or run_sha
    res_key = args.resource or make_resource_key(remote, branch, "", "ci")

    runs = load_gh_runs(args.repo, remote, branch, workflow_name or None, args.gh_runs_json)
    remote_tip = args.remote_tip if args.remote_tip is not None else git_remote_tip(args.repo, branch)

    def covers(candidate_sha: str) -> bool:
        if not candidate_sha:
            return False
        if candidate_sha == required_sha or candidate_sha == run_sha:
            return True
        if args.assume_descendants:
            return True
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
        anc = True if args.assume_descendants else git_is_ancestor(args.repo, run_sha, remote_tip)
        if anc is not False:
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

    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        decision_id = issue_decision(
            conn,
            session_id=session_id,
            resource_key=res_key,
            repo_remote_val=remote,
            branch=branch,
            destination="",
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


def cmd_guard_dispatch(args: argparse.Namespace) -> dict[str, Any]:
    now = time.time()
    remote = args.remote or repo_remote(args.repo)
    res_key = args.resource or make_resource_key(remote, args.branch, args.destination, "deploy_dest")
    session_id = args.session or os.environ.get("AGTERM_SESSION_ID", "") or f"local-{os.getpid()}"
    pane_id = args.pane_id or os.environ.get("AGTERM_PANE_ID", "")
    op_id = args.operation_id or f"op-{uuid.uuid4().hex[:12]}"

    runs = load_gh_runs(args.repo, remote, args.branch, args.workflow, args.gh_runs_json)
    for item in runs:
        if item.get("status") in ACTIVE_RUN_STATUSES:
            return {
                "decision": "already_in_flight",
                "reason": "matching deployment workflow already queued or running",
                "run_id": str(item.get("databaseId") or ""),
                "head_sha": str(item.get("headSha") or ""),
                "resource_key": res_key,
            }

    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        res = conn.execute("SELECT * FROM resources WHERE resource_key = ?", (res_key,)).fetchone()
        if res is not None:
            current_gen = int(res["generation"])
            owner_active = bool(res["owner_session"]) and float(res["lease_expires_at"]) > now
            same_owner = owner_active and res["owner_session"] == session_id and (
                not res["owner_pane_id"] or not pane_id or res["owner_pane_id"] == pane_id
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
            new_gen = current_gen if same_owner else current_gen + 1
            conn.execute(
                """
                UPDATE resources
                SET owner_session = ?, owner_pane_id = ?, generation = ?, lease_expires_at = ?,
                    active_head_sha = ?, operation_id = ?, state = 'deploying', updated_at = ?
                WHERE resource_key = ?
                """,
                (session_id, pane_id, new_gen, now + args.lease_ttl, args.expected_sha, op_id, now, res_key),
            )
        else:
            new_gen = 1
            conn.execute(
                """
                INSERT INTO resources(
                    resource_key, kind, repo_remote, branch, destination,
                    owner_session, owner_pane_id, generation, lease_expires_at,
                    active_head_sha, operation_id, state, updated_at
                ) VALUES (?, 'deploy_dest', ?, ?, ?, ?, ?, 1, ?, ?, ?, 'deploying', ?)
                """,
                (res_key, remote, args.branch, args.destination, session_id, pane_id, now + args.lease_ttl, args.expected_sha, op_id, now),
            )
        decision_id = issue_decision(
            conn,
            session_id=session_id,
            resource_key=res_key,
            repo_remote_val=remote,
            branch=args.branch,
            destination=args.destination,
            operation="dispatch",
            run_id=args.build_run_id or "",
            expected_sha=args.expected_sha,
            generation=new_gen,
            now=now,
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()

    result: dict[str, Any] = {
        "decision": "allow_dispatch",
        "decision_id": decision_id,
        "operation_id": op_id,
        "resource_key": res_key,
        "generation": new_gen,
        "expected_sha": args.expected_sha,
    }
    if args.execute:
        slug = github_slug(remote)
        cmd = ["gh", "workflow", "run", args.workflow, "-f", f"branch={args.branch}"]
        if args.expected_sha and args.pin_expected_sha:
            cmd.extend(["-f", f"expected_sha={args.expected_sha}"])
        if args.build_run_id and args.pin_expected_sha:
            cmd.extend(["-f", f"build_run_id={args.build_run_id}"])
        for pair in args.field:
            cmd.extend(["-f", pair])
        if slug:
            cmd.extend(["-R", slug])
        exec_res = run_cmd(cmd, cwd=args.repo or None, timeout=30.0)
        result["executed"] = exec_res.returncode == 0
        result["exit_code"] = exec_res.returncode
        if exec_res.returncode != 0:
            result["reconcile_needed"] = True
            result["error"] = (exec_res.stderr or exec_res.stdout).strip()
    return result


def cmd_guard_cancel(args: argparse.Namespace) -> dict[str, Any]:
    now = time.time()
    remote = args.remote or repo_remote(args.repo)
    session_id = args.session or os.environ.get("AGTERM_SESSION_ID", "") or f"local-{os.getpid()}"
    run_info = load_gh_run(args.repo, remote, args.run_id, args.gh_run_json)
    status = str(run_info.get("status") or "")
    jobs = run_info.get("jobs") or []
    has_failed_job = any(isinstance(j, dict) and j.get("conclusion") == "failure" for j in jobs)
    branch = str(run_info.get("headBranch") or "")
    res_key = args.resource or make_resource_key(remote, branch, "", "ci")

    if status not in ACTIVE_RUN_STATUSES:
        return {"decision": "skip", "reason": f"run is not active ({status})"}
    if args.reason == "superseded" and not args.allow_superseded_cancel:
        return {
            "decision": "refuse",
            "reason": "cancelling an active healthy run merely because a newer revision exists requires explicit --allow-superseded-cancel authorization under project policy",
        }
    if args.reason == "failed_gate" and not has_failed_job:
        return {"decision": "refuse", "reason": "no failed job observed on this run yet"}

    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        decision_id = issue_decision(
            conn,
            session_id=session_id,
            resource_key=res_key,
            repo_remote_val=remote,
            branch=branch,
            destination="",
            operation="cancel",
            run_id=str(args.run_id),
            expected_sha=str(run_info.get("headSha") or ""),
            now=now,
        )
        conn.execute("COMMIT")
    finally:
        conn.close()

    result: dict[str, Any] = {
        "decision": "allow_cancel",
        "decision_id": decision_id,
        "run_id": str(args.run_id),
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


def deliver_notification(notif: dict[str, Any], sender: dict[str, str] | None = None) -> tuple[str, str, str]:
    payload = json.loads(notif["payload_json"])
    text = (
        f"[event:{notif['event_id']}] {payload.get('summary', 'Delivery update')} "
        f"(intent={notif['intent_id']}, sha={payload.get('sha', '')}, run={payload.get('run_id', '')}). "
        f"Run delivery-coord.py resume --intent {notif['intent_id']} to inspect. No reply needed."
    )
    sid = notif["session_id"]
    pane_id = notif["pane_id"]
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
                if out.get("receiver") and out.get("receiver") != "none":
                    return "mailbox", "delivered", ""
            except ValueError:
                pass

    if (
        sender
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
        return "peer-chat", "pending", (res.stderr or res.stdout).strip()[:300]

    return "inbox-only", "pending", "no live wakeup receiver; persisted in ledger for resume"


def monitor_step(
    conn: sqlite3.Connection,
    *,
    resource_key: str,
    repo_path: str,
    remote: str,
    branch: str,
    workflow: str | None,
    run_id: str,
    runs_json: str | None,
    assume_descendants: bool,
    dispatch_notifications: bool,
) -> dict[str, Any]:
    now = time.time()
    runs = load_gh_runs(repo_path, remote, branch, workflow, runs_json)
    by_id = {str(r.get("databaseId") or ""): r for r in runs}
    current = by_id.get(str(run_id))
    if current is None and runs:
        current = runs[0]
        run_id = str(current.get("databaseId") or run_id)
    if current is None:
        return {"terminal": False, "status": "not_found", "run_id": run_id}

    status = str(current.get("status") or "")
    conclusion = str(current.get("conclusion") or "")
    head_sha = str(current.get("headSha") or "")

    if status == "completed" and conclusion == "cancelled":
        for candidate in runs:
            cid = str(candidate.get("databaseId") or "")
            csha = str(candidate.get("headSha") or "")
            if cid == str(run_id):
                continue
            if candidate.get("status") in ACTIVE_RUN_STATUSES or (
                candidate.get("status") == "completed" and candidate.get("conclusion") == "success"
            ):
                anc = True if assume_descendants else git_is_ancestor(repo_path, head_sha, csha)
                if anc is True or csha == head_sha:
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute(
                        "UPDATE resources SET active_run_id = ?, active_head_sha = ?, updated_at = ? WHERE resource_key = ?",
                        (cid, csha, now, resource_key),
                    )
                    conn.execute("COMMIT")
                    return {
                        "terminal": False,
                        "status": "superseded_adopted",
                        "previous_run_id": str(run_id),
                        "run_id": cid,
                        "head_sha": csha,
                        "passenger_wakeups": 0,
                    }

    if status in ACTIVE_RUN_STATUSES:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "UPDATE resources SET active_run_id = ?, active_head_sha = ?, state = 'building', updated_at = ? WHERE resource_key = ?",
            (str(run_id), head_sha, now, resource_key),
        )
        conn.execute("COMMIT")
        return {"terminal": False, "status": status, "run_id": str(run_id), "head_sha": head_sha}

    events_created: list[dict[str, Any]] = []
    conn.execute("BEGIN IMMEDIATE")
    if conclusion == "success":
        conn.execute(
            """
            UPDATE resources
            SET active_run_id = ?, active_head_sha = ?, green_run_id = ?, green_head_sha = ?,
                state = 'deployed', updated_at = ?
            WHERE resource_key = ?
            """,
            (str(run_id), head_sha, str(run_id), head_sha, now, resource_key),
        )
        intents = conn.execute(
            "SELECT * FROM intents WHERE resource_key = ? AND status NOT IN ('delivered', 'failed')",
            (resource_key,),
        ).fetchall()
        for intent in intents:
            anc = True if assume_descendants else git_is_ancestor(repo_path, intent["required_sha"], head_sha)
            if anc is True or intent["required_sha"] == head_sha:
                conn.execute(
                    "UPDATE intents SET status = 'delivered', delivered_sha = ?, delivered_run_id = ?, updated_at = ? WHERE intent_id = ?",
                    (head_sha, str(run_id), now, intent["intent_id"]),
                )
                iid = intent["intent_id"]
                event_id = f"evt-{hashlib.sha256(f'{iid}:{run_id}:success'.encode()).hexdigest()[:12]}"
                payload = {
                    "type": "delivery_completed",
                    "summary": f"Run {run_id} succeeded on {branch or resource_key}",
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
                        event_id, intent["intent_id"], intent["session_id"], intent["pane_id"],
                        intent["window_id"], intent["pane"], intent["harness"], intent["command"],
                        json.dumps(payload, sort_keys=True), now, now,
                    ),
                )
                events_created.append({"event_id": event_id, "intent_id": intent["intent_id"]})
    else:
        conn.execute(
            "UPDATE resources SET state = 'failed', updated_at = ? WHERE resource_key = ?",
            (now, resource_key),
        )
        owners = conn.execute(
            "SELECT * FROM intents WHERE resource_key = ? AND role = 'owner' AND status NOT IN ('delivered', 'failed')",
            (resource_key,),
        ).fetchall()
        for intent in owners:
            conn.execute(
                "UPDATE intents SET status = 'failed', updated_at = ? WHERE intent_id = ?",
                (now, intent["intent_id"]),
            )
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
                    event_id, intent["intent_id"], intent["session_id"], intent["pane_id"],
                    intent["window_id"], intent["pane"], intent["harness"], intent["command"],
                    json.dumps(payload, sort_keys=True), now, now,
                ),
            )
            events_created.append({"event_id": event_id, "intent_id": intent["intent_id"]})
    conn.execute("COMMIT")

    delivered = []
    if dispatch_notifications:
        for ev in events_created:
            row = conn.execute("SELECT * FROM notifications WHERE event_id = ?", (ev["event_id"],)).fetchone()
            if row is None or row["status"] == "delivered":
                continue
            transport, st, err = deliver_notification(dict(row))
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "UPDATE notifications SET transport = ?, status = ?, attempts = attempts + 1, last_error = ?, updated_at = ? WHERE event_id = ?",
                (transport, st, err, time.time(), ev["event_id"]),
            )
            conn.execute("COMMIT")
            delivered.append({"event_id": ev["event_id"], "transport": transport, "status": st})

    return {
        "terminal": True,
        "status": conclusion or status,
        "run_id": str(run_id),
        "head_sha": head_sha,
        "notifications": delivered if dispatch_notifications else events_created,
    }


def cmd_monitor(args: argparse.Namespace) -> dict[str, Any]:
    interval = max(MIN_WATCH_INTERVAL, args.interval)
    if args.daemon:
        cmd = [
            sys.executable, os.path.abspath(__file__), "monitor",
            "--resource", args.resource,
            "--repo", args.repo,
            "--branch", args.branch,
            "--run-id", str(args.run_id),
            "--interval", str(interval),
        ]
        if args.workflow:
            cmd.extend(["--workflow", args.workflow])
        if args.remote:
            cmd.extend(["--remote", args.remote])
        log_path = state_dir() / f"monitor-{hashlib.sha256(args.resource.encode()).hexdigest()[:16]}.log"
        with open(log_path, "a", encoding="utf-8") as log:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        return {"started": True, "pid": proc.pid, "log": str(log_path), "resource_key": args.resource}

    lock_file = state_dir() / f"monitor-{hashlib.sha256(args.resource.encode()).hexdigest()[:16]}.lock"
    with open(lock_file, "a", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return {"status": "already_monitored", "resource_key": args.resource}

        remote = args.remote or repo_remote(args.repo)
        run_id = str(args.run_id)
        conn = connect()
        try:
            while True:
                step = monitor_step(
                    conn,
                    resource_key=args.resource,
                    repo_path=args.repo,
                    remote=remote,
                    branch=args.branch,
                    workflow=args.workflow,
                    run_id=run_id,
                    runs_json=args.gh_runs_json,
                    assume_descendants=args.assume_descendants,
                    dispatch_notifications=not args.no_notify,
                )
                run_id = str(step.get("run_id") or run_id)
                if args.once or step.get("terminal"):
                    return step
                time.sleep(interval)
        finally:
            conn.close()


def cmd_ack(args: argparse.Namespace) -> dict[str, Any]:
    now = time.time()
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            "UPDATE notifications SET status = 'acked', updated_at = ? WHERE event_id = ?",
            (now, args.event),
        )
        conn.execute("COMMIT")
        return {"acked": cur.rowcount > 0, "event_id": args.event}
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

    p_rr = sub.add_parser("guard-rerun")
    p_rr.add_argument("--repo", default="")
    p_rr.add_argument("--remote", default="")
    p_rr.add_argument("--branch", default="")
    p_rr.add_argument("--workflow", default="")
    p_rr.add_argument("--resource", default="")
    p_rr.add_argument("--run-id", required=True)
    p_rr.add_argument("--required-sha", default="")
    p_rr.add_argument("--session", default="")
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
    p_dp.add_argument("--session", default="")
    p_dp.add_argument("--pane-id", default="")
    p_dp.add_argument("--generation", type=int)
    p_dp.add_argument("--lease-ttl", type=float, default=DEFAULT_LEASE_TTL)
    p_dp.add_argument("--gh-runs-json", default=None)
    p_dp.add_argument("--pin-expected-sha", action="store_true")
    p_dp.add_argument("--field", action="append", default=[])
    p_dp.add_argument("--execute", action="store_true")

    p_cn = sub.add_parser("guard-cancel")
    p_cn.add_argument("--repo", default="")
    p_cn.add_argument("--remote", default="")
    p_cn.add_argument("--resource", default="")
    p_cn.add_argument("--run-id", required=True)
    p_cn.add_argument("--reason", choices=("failed_gate", "superseded"), required=True)
    p_cn.add_argument("--allow-superseded-cancel", action="store_true")
    p_cn.add_argument("--session", default="")
    p_cn.add_argument("--gh-run-json", default=None)
    p_cn.add_argument("--execute", action="store_true")

    p_mon = sub.add_parser("monitor")
    p_mon.add_argument("--resource", required=True)
    p_mon.add_argument("--repo", default="")
    p_mon.add_argument("--remote", default="")
    p_mon.add_argument("--branch", default="")
    p_mon.add_argument("--workflow", default="")
    p_mon.add_argument("--run-id", required=True)
    p_mon.add_argument("--interval", type=int, default=30)
    p_mon.add_argument("--once", action="store_true")
    p_mon.add_argument("--daemon", action="store_true")
    p_mon.add_argument("--no-notify", action="store_true")
    p_mon.add_argument("--gh-runs-json", default=None)
    p_mon.add_argument("--assume-descendants", action="store_true")

    p_ack = sub.add_parser("ack")
    p_ack.add_argument("--event", required=True)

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
        elif args.cmd == "guard-rerun":
            out = cmd_guard_rerun(args)
        elif args.cmd == "guard-dispatch":
            out = cmd_guard_dispatch(args)
        elif args.cmd == "guard-cancel":
            out = cmd_guard_cancel(args)
        elif args.cmd == "monitor":
            out = cmd_monitor(args)
        else:
            out = cmd_ack(args)
    except Exception as exc:
        print(json.dumps({"error": str(exc)}))
        return 1
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
