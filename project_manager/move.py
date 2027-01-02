import contextlib
import fcntl
import hashlib
import json
import os
import sqlite3
import subprocess
import tempfile
import uuid
from pathlib import Path

from . import core, handoff, session_context, state as pm_state, watchers


PROVIDER_NAMES = {
    "codex": "codex",
    "agy": "agy",
    "claude": "claude",
    "cursor-agent": "cursor-agent",
    "agent": "cursor-agent",
    "grok": "grok",
    "qwen": "qwen",
}
PAIRABLE_PROVIDERS = frozenset({"claude", "agy", "codex"})


def _atomic_write_json(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as tmp:
        try:
            os.chmod(tmp.name, 0o600)
            json.dump(data, tmp)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def _read_journal(path):
    try:
        data = json.loads(path.read_bytes())
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _canonical_root(path):
    return str(Path(handoff._git(path, "rev-parse", "--show-toplevel")).resolve())


def find_existing_journals(folder, *, session, pane, canonical_root):
    """Find any journal matching canonical_root, session, or legacy [session, pane]."""
    root_key = "root-" + hashlib.sha256(canonical_root.encode()).hexdigest() + ".json"
    legacy_key = hashlib.sha256(json.dumps([session, pane]).encode()).hexdigest() + ".json"
    hits = []
    seen = set()
    for name in (root_key, legacy_key):
        candidate = folder / name
        if candidate.is_file() and not candidate.is_symlink():
            state = _read_journal(candidate)
            if state:
                hits.append((candidate, state))
                seen.add(candidate.resolve())
    for candidate in sorted(folder.glob("*.json")):
        if candidate.is_symlink() or candidate.resolve() in seen:
            continue
        state = _read_journal(candidate)
        if not state:
            continue
        state_root = state.get("canonical_root")
        if not state_root and state.get("path"):
            try:
                state_root = _canonical_root(state["path"])
            except (core.ProjectError, OSError):
                state_root = None
        if state_root == canonical_root or state.get("source_session") == session:
            hits.append((candidate, state))
            seen.add(candidate.resolve())
    hits.sort(key=lambda item: (
        0 if (item[1].get("releasing") or item[1].get("phase") in ("accepted", "swapped")) else 1,
        str(item[0]),
    ))
    return hits


@contextlib.contextmanager
def journal(source, pane, path=None):
    """Acquire ordered separate session + canonical-root locks and yield active journal state."""
    folder = pm_state.STATE_PATH / "moves"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    canonical_root = None
    if path is not None:
        try:
            canonical_root = _canonical_root(path)
        except (core.ProjectError, OSError):
            canonical_root = str(Path(path).resolve())
    session_lock_path = folder / ("session-" + hashlib.sha256(source.encode()).hexdigest() + ".lock")
    lock_paths = [session_lock_path]
    if canonical_root is not None:
        root_lock_path = folder / ("root-" + hashlib.sha256(canonical_root.encode()).hexdigest() + ".lock")
        if root_lock_path != session_lock_path:
            lock_paths.append(root_lock_path)
    journal_path = (
        folder / ("root-" + hashlib.sha256(canonical_root.encode()).hexdigest() + ".json")
        if canonical_root is not None
        else folder / (hashlib.sha256(json.dumps([source, pane]).encode()).hexdigest() + ".json")
    )
    with contextlib.ExitStack() as stack:
        for lp in lock_paths:
            handle = stack.enter_context(lp.open("a"))
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise core.ProjectError("A handoff is already in progress for this session or worktree.") from None

        existing = find_existing_journals(folder, session=source, pane=pane,
                                          canonical_root=canonical_root) if canonical_root else []
        if existing:
            active_path, state = existing[0]
        else:
            active_path = journal_path
            state = _read_journal(active_path) if active_path.exists() else None

        def save(new_state):
            if new_state is None:
                active_path.unlink(missing_ok=True)
                if active_path != journal_path:
                    journal_path.unlink(missing_ok=True)
                return
            payload = dict(new_state)
            if canonical_root is not None:
                payload.setdefault("canonical_root", canonical_root)
            payload.setdefault("source_session", source)
            payload.setdefault("source_pane", pane)
            _atomic_write_json(active_path, payload)

        yield state, save


def main_thread(home, files):
    locks = home / "thread-writer-locks"
    ids = {p.stem for p in files if p.parent == locks and p.suffix == ".lock"}
    if not ids:
        return None
    uri = (home / "state_5.sqlite").as_uri() + "?mode=ro"
    with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
        rows = [row for key in ids for row in db.execute(
            "SELECT id, cwd, rollout_path FROM threads WHERE id=? AND source='cli' AND agent_path IS NULL AND archived=0",
            (key,),
        )]
    return rows[0] if len(rows) == 1 else None


def _open_files(pid):
    out = subprocess.check_output(["/usr/sbin/lsof", "-nP", "-a", "-p", str(pid), "-Fn"],
                                  text=True, errors="replace", stderr=subprocess.DEVNULL, timeout=5)
    return [Path(line[1:]) for line in out.splitlines() if line.startswith("n")]


def _process_cwd(pid):
    out = subprocess.check_output(["/usr/sbin/lsof", "-nP", "-a", "-p", str(pid), "-d", "cwd", "-Fn"],
                                  text=True, errors="replace", stderr=subprocess.DEVNULL, timeout=5)
    cwds = [line[1:] for line in out.splitlines() if line.startswith("n")]
    return cwds[0] if len(cwds) == 1 else None


def _agy_transcript(session, pane, pid):
    record = watchers._read(watchers.MAILBOX_STATE / f"agy-{pane}.json")
    if not record or record.get("session") != session or record.get("pid") != pid:
        return None, None
    conv = record.get("conversation")
    transcript = record.get("transcript")
    if not isinstance(conv, str) or not conv:
        return None, None
    if isinstance(transcript, str) and session_context.is_trusted_transcript("agy", transcript):
        return conv, transcript
    return conv, None


def _claude_transcript(pid, root):
    try:
        files = _open_files(pid)
    except (OSError, subprocess.SubprocessError):
        return None, None
    matches = []
    for candidate in files:
        if candidate.suffix != ".jsonl":
            continue
        if not session_context.is_trusted_transcript("claude", candidate):
            continue
        meta = session_context.metadata(candidate)
        if meta.get("cwd") and not session_context.within(Path(root), meta["cwd"]):
            continue
        matches.append(candidate)
    unique = list(dict.fromkeys(matches))
    if len(unique) == 1:
        return unique[0].stem, str(unique[0])
    return None, None


def source_agent(session, pane, path):
    """Identify the live agent in `pane`, strictly pinning PID, start, root, and transcript."""
    leader = watchers._leader(session, pane)
    table = watchers._processes()
    candidates = [
        (pid, PROVIDER_NAMES[Path(exe).name])
        for pid, (parent, _, _, exe) in table.items()
        if (pid == leader or parent == leader) and Path(exe).name in PROVIDER_NAMES
    ]
    if len(candidates) != 1:
        return None
    pid, provider = candidates[0]
    groups = watchers._ps("-p", str(pid), "-o", "pgid=,tpgid=").split()
    if len(groups) != 2 or groups[0] != groups[1]:
        return None
    try:
        root = _canonical_root(path)
    except (core.ProjectError, OSError):
        return None

    if provider == "codex":
        try:
            files = _open_files(pid)
            home = Path(os.environ.get("CODEX_HOME", "~/.codex")).expanduser().resolve()
            row = main_thread(home, files)
            if not row:
                return None
            thread, cwd, rollout = row[0], row[1], row[2] if len(row) > 2 else None
            if handoff._git(cwd, "rev-parse", "--show-toplevel", optional=True) != root:
                return None
            transcript = rollout if rollout and session_context.is_trusted_transcript("codex", rollout) else None
            return dict(
                thread=str(uuid.UUID(thread)), pid=pid, start=table[pid][2],
                pane=pane, session=session, root=root, provider=provider,
                transcript=transcript, watermark=session_context.watermark(transcript) if transcript else None,
            )
        except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError):
            return None

    try:
        cwd = _process_cwd(pid)
        if not cwd or handoff._git(cwd, "rev-parse", "--show-toplevel", optional=True) != root:
            return None
    except (OSError, core.ProjectError, subprocess.SubprocessError):
        return None

    thread = None
    transcript = None
    if provider == "agy":
        thread, transcript = _agy_transcript(session, pane, pid)
    elif provider == "claude":
        thread, transcript = _claude_transcript(pid, root)
    return dict(
        thread=thread, pid=pid, start=table[pid][2],
        pane=pane, session=session, root=root, provider=provider,
        transcript=transcript, watermark=session_context.watermark(transcript) if transcript else None,
    )


def _active_reviews(raw_reviews):
    """Return live/unresolved v0.50 review records (open, hidden, deferred with later, or moved)."""
    active = []
    for item in raw_reviews or []:
        if not isinstance(item, dict):
            continue
        if item.get("open") or item.get("later") or item.get("hidden") or item.get("shownOver"):
            active.append(item)
    return active


def inspect_session(tree, session_id, pane_id):
    """Extract normalized session metadata, surfaces, companions, reviews, and close eligibility flags."""
    found = None
    workspace_id = None
    companions = []
    reviews_over = []
    for ws in tree.get("workspaces") or []:
        for row in ws.get("sessions") or []:
            if row.get("parent") == session_id:
                companions.append(row.get("id"))
            if row.get("id") == session_id:
                found = row
                workspace_id = ws.get("id")
            else:
                for rev in _active_reviews(row.get("reviews")):
                    if rev.get("shownOver") == session_id:
                        reviews_over.append(dict(rev, owner=row.get("id")))
    if found is None:
        raise core.ProjectError(f"Session {session_id} was not found in the active agterm window.")
    surfaces = [s for s in (found.get("surfaces") or []) if isinstance(s, dict)]
    by_pane = {s.get("paneID"): s for s in surfaces if s.get("paneID")}
    active_surface = by_pane.get(pane_id)
    if not active_surface or active_surface.get("kind") not in ("left", "right"):
        raise core.ProjectError("Run Move task to Firebat from a primary or split pane, not scratch or an overlay.")
    split_surfaces = [s for s in surfaces if s.get("kind") in ("left", "right")]
    other_surfaces = [s for s in surfaces if s.get("kind") not in ("left", "right")]
    own_reviews = _active_reviews(found.get("reviews"))
    return dict(
        id=session_id,
        workspace=workspace_id,
        name=found.get("name") or "",
        parent=found.get("parent"),
        companions=[cid for cid in companions if cid],
        flagged=bool(found.get("flagged")),
        tint=found.get("tint"),
        has_split=bool(found.get("split")) or len(split_surfaces) > 1,
        split_axis=found.get("splitAxis") or "vertical",
        surfaces=surfaces,
        split_surfaces=split_surfaces,
        other_surfaces=other_surfaces,
        active_surface=active_surface,
        overlay=bool(found.get("overlay") or found.get("paneOverlays") or found.get("htmlOverlays")),
        scratch=bool(found.get("scratch")) or any(s.get("kind") == "scratch" for s in surfaces),
        status=found.get("status"),
        reported_status=found.get("reportedStatus"),
        reported_status_pane=found.get("reportedStatusPane"),
        active_panes=list(found.get("activePanes") or []),
        ask=found.get("ask"),
        reviews=own_reviews,
        reviews_over=reviews_over,
        cwd=found.get("cwd"),
        split_cwd=found.get("splitCwd"),
    )


def can_checked_close(session_info, transferred_panes):
    """Return (eligible, reason) for immediate checked close (--expect-companions '')."""
    if session_info.get("parent"):
        return False, "source session is a companion"
    if session_info.get("companions"):
        return False, "source session has companions"
    if session_info.get("overlay"):
        return False, "source session has an active overlay"
    if session_info.get("scratch"):
        return False, "source session has a scratch terminal"
    if session_info.get("ask"):
        return False, "source session has a pending prompt"
    if session_info.get("reviews"):
        return False, "source session has an open or deferred review"
    if session_info.get("reviews_over"):
        return False, "another session's review is shown over this session"
    transferred = set(transferred_panes)
    for surface in session_info.get("surfaces") or []:
        if surface.get("pendingMessages"):
            return False, "surface has unread mailbox messages"
        if surface.get("kind") not in ("left", "right") or surface.get("paneID") not in transferred:
            return False, "source session has untransferred surfaces"
    return True, ""


def check_idle_gate(session_info, target_panes, *, path, pinned=None, allow_unverified_idle=False):
    """Run the full idle, identity, and mutation gate across target panes and same-root siblings.

    Reusable before upload, before release, and immediately before checked close.
    """
    session_id = session_info["id"]
    canonical_root = _canonical_root(path)
    pinned = pinned or {}
    blockers = []
    snapshot_agents = {}
    jobs_by_pane = {}

    if session_info.get("ask"):
        blockers.append(dict(pane=None, kind="ask", reason="pending agterm prompt", stoppable=False,
                             label="Session has a pending agterm prompt"))
    if session_info.get("reviews"):
        blockers.append(dict(pane=None, kind="review", reason="open or deferred agterm review", stoppable=False,
                             label="Session has an open or deferred agterm review"))
    if session_info.get("reviews_over"):
        blockers.append(dict(pane=None, kind="review_over", reason="review shown over session", stoppable=False,
                             label="Another session's review is shown over this session"))

    all_surfaces = {s.get("paneID"): s for s in session_info.get("split_surfaces") or [] if s.get("paneID")}
    panes_to_check = list(dict.fromkeys([*target_panes, *all_surfaces.keys()]))

    for pid_token in panes_to_check:
        is_target = pid_token in target_panes
        surface = all_surfaces.get(pid_token, {})
        kind = surface.get("kind") or ("left" if is_target else "right")

        try:
            agent = source_agent(session_id, pid_token, path)
        except (core.ProjectError, OSError):
            agent = None

        # Untransferred sibling in a different repository is out of scope for mutation gating.
        if not is_target:
            other_cwd = session_info.get("split_cwd") if kind == "right" else session_info.get("cwd")
            same_root = (agent is not None and agent.get("root") == canonical_root)
            if not same_root and other_cwd:
                same_root = handoff._git(other_cwd, "rev-parse", "--show-toplevel", optional=True) == canonical_root
            if not same_root:
                continue

        snapshot_agents[pid_token] = agent
        if pid_token in pinned:
            prev = pinned[pid_token]
            if not _same_identity(prev, agent):
                blockers.append(dict(pane=pid_token, kind="identity", reason="agent identity changed",
                                     stoppable=False, label=f"{kind}: agent changed or restarted"))
                continue

        if surface.get("pendingMessages"):
            blockers.append(dict(pane=pid_token, kind="mail", reason="unread mailbox messages",
                                 stoppable=False, label=f"{kind}: unread mailbox messages"))

        if kind in (session_info.get("active_panes") or []):
            blockers.append(dict(pane=pid_token, kind="active", reason="pane marked active",
                                 stoppable=is_target, label=f"{kind}: agent marked active"))

        if watchers.mailbox_busy(pid_token):
            blockers.append(dict(pane=pid_token, kind="busy_marker", reason="mailbox busy marker active",
                                 stoppable=is_target, label=f"{kind}: agent turn in progress"))

        jobs = watchers.inventory(session_id, pid_token)
        jobs_by_pane[pid_token] = jobs
        for job in jobs:
            if job.get("log") and Path(job["log"]).resolve().is_relative_to(Path(canonical_root)):
                raise core.ProjectError("Watcher log inside checkout. Keep logs outside the repository.")
            if job.get("kind") == "delivery_monitor":
                target_pid = job.get("target", job.get("pid"))
                detail = job.get("resource") or job.get("run") or str(target_pid)
                blockers.append(dict(
                    pane=pid_token, kind="delivery_monitor",
                    reason=f"delivery monitor ({detail})", stoppable=False,
                    pid=target_pid, job=job,
                    label=f"{kind}: delivery monitor ({detail})",
                ))
            elif job.get("kind") != "github":
                target_pid = job.get("target", job.get("pid"))
                blockers.append(dict(
                    pane=pid_token, kind=job.get("kind", "runner"),
                    reason=f"local job {target_pid}", stoppable=is_target,
                    pid=target_pid, job=job,
                    label=f"{kind}: local process {target_pid}",
                ))

        if agent is not None:
            turn_state, detail = session_context.turn_idle(agent["provider"], agent.get("transcript"))
            if turn_state == "busy":
                blockers.append(dict(pane=pid_token, kind="turn_active", reason=detail,
                                     stoppable=is_target, label=f"{kind}: {agent['provider']} ({detail})"))
            elif turn_state == "unknown" and not allow_unverified_idle:
                blockers.append(dict(pane=pid_token, kind="turn_unverified", reason=detail,
                                     stoppable=False, label=f"{kind}: {agent['provider']} idle unverified ({detail})"))
            elif turn_state == "idle" and pid_token in pinned:
                prev_mark = (pinned[pid_token] or {}).get("watermark")
                if prev_mark is not None and detail != prev_mark:
                    blockers.append(dict(pane=pid_token, kind="transcript_changed",
                                         reason="transcript changed after gate",
                                         stoppable=False, label=f"{kind}: new turn recorded after gate"))

    return not blockers, blockers, dict(agents=snapshot_agents, jobs=jobs_by_pane)


def _same_identity(expected, current):
    if expected is None and current is None:
        return True
    if not expected or not current:
        return False
    return all(expected.get(k) == current.get(k) for k in ("provider", "pid", "start", "thread", "transcript"))


def detect_pair(session_info, path):
    """Detect two pairable agents working side-by-side in the same canonical worktree."""
    by_kind = {s.get("kind"): s.get("paneID") for s in session_info.get("split_surfaces") or []
               if s.get("kind") in ("left", "right") and s.get("paneID")}
    if "left" not in by_kind or "right" not in by_kind:
        return None
    try:
        canonical = _canonical_root(path)
    except (core.ProjectError, OSError):
        return None
    sid = session_info["id"]
    left_agent = source_agent(sid, by_kind["left"], path)
    right_agent = source_agent(sid, by_kind["right"], path)
    if not left_agent or not right_agent:
        return None
    if left_agent.get("root") != canonical or right_agent.get("root") != canonical:
        return None
    if left_agent.get("provider") not in PAIRABLE_PROVIDERS or right_agent.get("provider") not in PAIRABLE_PROVIDERS:
        return None
    return dict(
        left=left_agent, right=right_agent,
        left_pane=by_kind["left"], right_pane=by_kind["right"],
        axis=session_info.get("split_axis") or "vertical",
    )


def firebat_pair_ready(ssh_fn, providers):
    """Static post-idle preflight verifying Firebat paired mailbox readiness."""
    checks = ['test -x "$HOME/.local/bin/mailbox-chat.py" || { echo "mailbox-chat.py missing on PATH"; exit 1; }']
    if "codex" in providers:
        checks.append(
            'systemctl --user is-active --quiet agterm-mailbox-bridge.service || { echo "agterm-mailbox-bridge inactive"; exit 1; }'
        )
        checks.append(
            'grep -q "mailbox-chat.py codex-hook" "$HOME/.codex/config.toml" 2>/dev/null || { echo "codex-hook missing"; exit 1; }'
        )
    if "claude" in providers:
        checks.append(
            'grep -q "mailbox-chat.py claude-hook" "$HOME/.claude/settings.json" 2>/dev/null || { echo "claude-hook missing"; exit 1; }'
        )
    if "agy" in providers:
        checks.append(
            'grep -q "mailbox-chat.py agy-hook" "$HOME/.gemini/config/hooks.json" 2>/dev/null || { echo "agy-hook missing"; exit 1; }'
        )
    try:
        ssh_fn(" && ".join(checks))
        return True, ""
    except RuntimeError as exc:
        return False, str(exc) or "Firebat paired mailbox not configured"
