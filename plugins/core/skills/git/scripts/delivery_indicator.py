#!/usr/bin/env python3
"""Cooperative agterm sidebar indicator and live-monitor registry for delivery-coord.py."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import errno
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from typing import Any, Iterator

HEARTBEAT_SECONDS = 10.0
ANIMATION_KICK_EVERY = 3
INFO_HIDE_AFTER_SECONDS = 35
CMD_TIMEOUT_SECONDS = 2.0
MAX_INFO_CHARS = 500


def safe_key(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", value.strip()) or "unknown"


def registry_root() -> Path:
    override = os.environ.get("DEVKIT_DELIVERY_INDICATOR_DIR", "").strip()
    if override:
        return Path(override)
    return Path(tempfile.gettempdir()) / f"agterm-delivery-active-{os.getuid()}"


def codex_registry_root() -> Path:
    override = os.environ.get("DEVKIT_CODEX_ACTIVE_DIR", "").strip()
    if override:
        return Path(override)
    return Path(tempfile.gettempdir()) / "codex-notify-active"


def session_registry_dir(session_id: str) -> Path:
    return registry_root() / safe_key(session_id)


def resolve_agtermctl() -> str | None:
    env_bin = os.environ.get("AGTERMCTL", "").strip()
    if env_bin and os.access(env_bin, os.X_OK):
        return env_bin
    for candidate in (
        "/Applications/agterm.app/Contents/MacOS/agtermctl",
        shutil.which("agtermctl") or "",
        str(Path.home() / ".local/bin/agtermctl"),
        "/opt/homebrew/bin/agtermctl",
    ):
        if candidate and os.access(candidate, os.X_OK):
            return candidate
    return None


def short_text(text: str, limit: int = 44) -> str:
    cleaned = " ".join(str(text).split()).strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


def format_elapsed(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


def build_label(
    *,
    resource: str = "",
    workflow: str = "",
    branch: str = "",
    run_id: str = "",
) -> str:
    parts: list[str] = []
    title = workflow.strip()
    if not title:
        res = resource.strip()
        if res.startswith("dest:"):
            title = res[len("dest:") :]
        elif res.startswith("git_ref:"):
            rem = res[len("git_ref:") :]
            title = rem.rsplit(":", 1)[0].rsplit("/", 1)[-1] or res
        else:
            title = res or "CI"
    parts.append(title)
    br = branch.strip()
    if br and br.lower() not in title.lower():
        parts.append(br)
    rid = str(run_id or "").strip()
    if rid:
        parts.append(f"#{rid}")
    return short_text(" · ".join(parts), 44)


def format_delivery_info(entries: list[dict[str, Any]], now: float | None = None) -> str:
    ts = time.time() if now is None else now
    if len(entries) == 1:
        e = entries[0]
        elapsed = format_elapsed(ts - float(e.get("started_at", ts)))
        hhmm = str(e.get("started_hhmm", ""))
        lbl = str(e.get("label", "CI monitor"))
        return f"[{hhmm}] {lbl} ({elapsed})"[:MAX_INFO_CHARS]
    summary = ", ".join(
        f"[{e.get('started_hhmm', '')}] {e.get('label', 'CI monitor')}" for e in entries[:3]
    )
    if len(entries) > 3:
        summary += f" +{len(entries) - 3}"
    return f"{len(entries)} CI monitors: {summary}"[:MAX_INFO_CHARS]


def _ensure_private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    _ensure_private_dir(path.parent)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-")
    try:
        os.chmod(tmp, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, sort_keys=True)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _is_lease_held(lock_path: Path) -> bool:
    if lock_path.is_symlink() or not lock_path.is_file():
        return False
    fd = -1
    try:
        try:
            fd = os.open(str(lock_path), os.O_RDWR)
        except OSError:
            fd = os.open(str(lock_path), os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES):
                return True
            return False
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        return False
    except OSError:
        return False
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass


@contextmanager
def sidebar_lock(session_id: str) -> Iterator[None]:
    if not session_id.strip():
        yield
        return
    sdir = session_registry_dir(session_id)
    fd = -1
    try:
        _ensure_private_dir(sdir)
        lock_path = sdir / "sidebar.lock"
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
    except OSError:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
            fd = -1
    try:
        yield
    finally:
        if fd >= 0:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(fd)
            except OSError:
                pass


def _pane_matches(entry: dict[str, Any], pane_id: str = "", pane: str = "") -> bool:
    e_pid = str(entry.get("pane_id") or "").strip().lower()
    want_pid = pane_id.strip().lower()
    if want_pid:
        return (not e_pid) or e_pid == want_pid
    want_pane = pane.strip().lower()
    if want_pane:
        e_pane = str(entry.get("pane") or "").strip().lower()
        return (not e_pane) or e_pane == want_pane
    return True


def live_delivery_entries(
    session_id: str,
    *,
    pane_id: str = "",
    pane: str = "",
    exclude_token: str = "",
) -> list[dict[str, Any]]:
    sid = session_id.strip()
    if not sid:
        return []
    sdir = session_registry_dir(sid)
    if not sdir.is_dir():
        return []
    live: list[dict[str, Any]] = []
    for path in list(sdir.glob("*.json")):
        if path.name.startswith(".") or path.is_symlink():
            continue
        lock_path = path.with_suffix(".lock")
        if not _is_lease_held(lock_path):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                lock_path.unlink(missing_ok=True)
            except OSError:
                pass
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                continue
        except (OSError, ValueError, TypeError):
            continue
        token = str(data.get("token") or "")
        if exclude_token and token == exclude_token:
            continue
        if (pane_id or pane) and not _pane_matches(data, pane_id=pane_id, pane=pane):
            continue
        live.append(data)
    live.sort(key=lambda d: (float(d.get("started_at", 0.0) or 0.0), str(d.get("token", ""))))
    return live


def has_delivery_monitors(session_id: str, *, pane_id: str = "", pane: str = "") -> bool:
    return bool(live_delivery_entries(session_id, pane_id=pane_id, pane=pane))


def _pid_alive(pid: int) -> bool:
    if pid <= 1:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _pid_lstart(pid: int) -> str:
    if pid <= 1:
        return ""
    try:
        res = subprocess.run(
            ["ps", "-p", str(pid), "-o", "lstart="],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        return " ".join(res.stdout.strip().split())
    except (OSError, subprocess.SubprocessError):
        return ""


def codex_live_entries(
    session_id: str,
    *,
    exclude_pid: int | None = None,
) -> list[dict[str, Any]]:
    sid = session_id.strip()
    if not sid:
        return []
    cdir = codex_registry_root() / safe_key(sid)
    if not cdir.is_dir():
        return []
    live: list[dict[str, Any]] = []
    for path in list(cdir.glob("*.json")):
        if path.name.startswith(".") or path.is_symlink():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                continue
            pid = int(data.get("pid", 0) or 0)
        except (OSError, ValueError, TypeError):
            continue
        if exclude_pid is not None and pid == exclude_pid:
            continue
        if not _pid_alive(pid):
            continue
        expected_lstart = " ".join(str(data.get("lstart") or "").split())
        if expected_lstart and _pid_lstart(pid) != expected_lstart:
            continue
        live.append(data)
    live.sort(key=lambda d: (float(d.get("started_at", 0.0) or 0.0), int(d.get("pid", 0) or 0)))
    return live


def _codex_owns_pane(
    codex_entries: list[dict[str, Any]],
    pane_id: str = "",
) -> bool:
    want = pane_id.strip().lower()
    for entry in codex_entries:
        e_pid = str(entry.get("pane_id") or "").strip().lower()
        if not e_pid or not want or e_pid == want:
            return True
    return False


def _run_agterm(
    agtermctl: str | None,
    subargs: list[str],
    timeout: float = CMD_TIMEOUT_SECONDS,
) -> int:
    if not agtermctl:
        return 1
    try:
        res = subprocess.run(
            [agtermctl, *subargs],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
        return res.returncode
    except (OSError, subprocess.SubprocessError):
        return 1


def _base_args(
    session_id: str,
    *,
    window_id: str = "",
    socket: str = "",
    pane_id: str = "",
    pane: str = "",
    include_pane: bool = False,
) -> list[str]:
    args = ["--target", session_id]
    if window_id:
        args += ["--window", window_id]
    if socket:
        args += ["--socket", socket]
    if include_pane:
        if pane_id:
            args += ["--pane-id", pane_id]
        elif pane:
            args += ["--pane", pane]
    return args


def reconcile_sidebar(
    session_id: str,
    *,
    pane_id: str = "",
    pane: str = "",
    window_id: str = "",
    socket: str = "",
    agtermctl: str | None = None,
    my_token: str = "",
    exclude_token: str = "",
    exclude_codex_pid: int | None = None,
    kick_progress: bool = False,
    force_takeover: bool = False,
    allow_clear: bool = False,
    lock_held: bool = False,
) -> None:
    sid = session_id.strip()
    ctl = agtermctl or resolve_agtermctl()
    if not sid or not ctl:
        return

    def _apply() -> None:
        entries = live_delivery_entries(sid, exclude_token=exclude_token)
        codex_entries = codex_live_entries(sid, exclude_pid=exclude_codex_pid)

        # Session info arbitration (session-scoped)
        if not codex_entries:
            if entries:
                if force_takeover or (my_token and entries[0].get("token") == my_token):
                    ref = entries[0]
                    eff_win = window_id or str(ref.get("window_id") or "")
                    eff_sock = socket or str(ref.get("socket") or "")
                    text = format_delivery_info(entries)
                    _run_agterm(
                        ctl,
                        [
                            "session",
                            "info",
                            text,
                            "--hide-after",
                            str(INFO_HIDE_AFTER_SECONDS),
                            *_base_args(sid, window_id=eff_win, socket=eff_sock, include_pane=False),
                        ],
                    )
            elif allow_clear:
                _run_agterm(
                    ctl,
                    [
                        "session",
                        "info",
                        "--clear",
                        *_base_args(sid, window_id=window_id, socket=socket, include_pane=False),
                    ],
                )

        # Pane progress arbitration (pane-scoped)
        if pane_id or pane:
            pane_codex = _codex_owns_pane(codex_entries, pane_id=pane_id)
            if not pane_codex:
                pane_entries = [e for e in entries if _pane_matches(e, pane_id=pane_id, pane=pane)]
                if pane_entries:
                    if force_takeover or (my_token and pane_entries[0].get("token") == my_token):
                        ref = pane_entries[0]
                        eff_win = window_id or str(ref.get("window_id") or "")
                        eff_sock = socket or str(ref.get("socket") or "")
                        eff_pid = pane_id or str(ref.get("pane_id") or "")
                        eff_pane = pane or str(ref.get("pane") or "")
                        p_args = _base_args(
                            sid,
                            window_id=eff_win,
                            socket=eff_sock,
                            pane_id=eff_pid,
                            pane=eff_pane,
                            include_pane=True,
                        )
                        if kick_progress:
                            _run_agterm(ctl, ["session", "progress", "set", "0", *p_args])
                            time.sleep(0.05)
                        _run_agterm(ctl, ["session", "progress", "indeterminate", *p_args])
                elif allow_clear:
                    _run_agterm(
                        ctl,
                        [
                            "session",
                            "progress",
                            "clear",
                            *_base_args(
                                sid,
                                window_id=window_id,
                                socket=socket,
                                pane_id=pane_id,
                                pane=pane,
                                include_pane=True,
                            ),
                        ],
                    )

    if lock_held:
        _apply()
    else:
        with sidebar_lock(sid):
            _apply()


class DeliveryIndicator:
    """Context manager that registers a live delivery monitor and heartbeats its agterm sidebar indicator."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        requested_session: str = "",
        resource: str = "",
        generation: int | None = None,
        run_id: str = "",
        branch: str = "",
        workflow: str = "",
        pane_id: str = "",
        pane: str = "",
        heartbeat_interval: float = HEARTBEAT_SECONDS,
    ) -> None:
        self.agterm_enabled = os.environ.get("AGTERM_ENABLED") == "1"
        self.session_id = os.environ.get("AGTERM_SESSION_ID", "").strip()
        self.window_id = os.environ.get("AGTERM_WINDOW_ID", "").strip()
        self.socket = os.environ.get("AGTERM_SOCKET", "").strip()
        self.pane_id = (pane_id or os.environ.get("AGTERM_PANE_ID", "")).strip()
        self.pane = (pane or os.environ.get("AGTERM_PANE", "")).strip()
        self.agtermctl = resolve_agtermctl()
        req = requested_session.strip()
        session_matches = (not req) or (bool(self.session_id) and req.lower() == self.session_id.lower())
        self.active = bool(enabled and self.agterm_enabled and self.session_id and session_matches and self.agtermctl)

        self.resource = resource.strip()
        self.generation = generation
        self.run_id = str(run_id or "").strip()
        self.branch = branch.strip()
        self.workflow = workflow.strip()
        self.heartbeat_interval = max(0.05, float(heartbeat_interval))

        self.token = uuid.uuid4().hex[:12]
        self.started_at = time.time()
        self.started_hhmm = time.strftime("%H:%M", time.localtime(self.started_at))

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lease_fd: int = -1
        self._json_path: Path | None = None
        self._lock_path: Path | None = None
        self._publish_count = 0
        self._entered = False

    def _snapshot(self) -> dict[str, Any]:
        with self._lock:
            now = time.time()
            label = build_label(
                resource=self.resource,
                workflow=self.workflow,
                branch=self.branch,
                run_id=self.run_id,
            )
            return {
                "pid": os.getpid(),
                "token": self.token,
                "session_id": self.session_id,
                "pane_id": self.pane_id,
                "pane": self.pane,
                "window_id": self.window_id,
                "socket": self.socket,
                "resource": self.resource,
                "generation": self.generation,
                "run_id": self.run_id,
                "branch": self.branch,
                "workflow": self.workflow,
                "label": label,
                "started_at": self.started_at,
                "started_hhmm": self.started_hhmm,
                "heartbeat_at": now,
            }

    def _write_record(self) -> None:
        if self._json_path is None:
            return
        try:
            _write_json_atomic(self._json_path, self._snapshot())
        except OSError:
            pass

    def _heartbeat_once(self) -> None:
        self._write_record()
        self._publish_count += 1
        kick = self._publish_count > 1 and (self._publish_count % ANIMATION_KICK_EVERY) == 0
        try:
            reconcile_sidebar(
                self.session_id,
                pane_id=self.pane_id,
                pane=self.pane,
                window_id=self.window_id,
                socket=self.socket,
                agtermctl=self.agtermctl,
                my_token=self.token,
                kick_progress=kick,
            )
        except Exception:
            pass

    def _heartbeat_loop(self) -> None:
        next_tick = time.monotonic() + self.heartbeat_interval
        while not self._stop_event.is_set():
            wait_s = max(0.0, next_tick - time.monotonic())
            self._wake_event.wait(timeout=wait_s)
            self._wake_event.clear()
            if self._stop_event.is_set():
                break
            self._heartbeat_once()
            next_tick = time.monotonic() + self.heartbeat_interval

    def update(
        self,
        *,
        run_id: str | None = None,
        workflow: str | None = None,
        branch: str | None = None,
    ) -> None:
        if not self.active or not self._entered:
            return
        changed = False
        with self._lock:
            if run_id is not None and str(run_id).strip() != self.run_id:
                self.run_id = str(run_id).strip()
                changed = True
            if workflow is not None and workflow.strip() != self.workflow:
                self.workflow = workflow.strip()
                changed = True
            if branch is not None and branch.strip() != self.branch:
                self.branch = branch.strip()
                changed = True
        if changed:
            self._write_record()
            self._wake_event.set()

    def __enter__(self) -> DeliveryIndicator:
        if not self.active:
            return self
        try:
            sdir = session_registry_dir(self.session_id)
            _ensure_private_dir(sdir)
            base = f"{os.getpid()}-{self.token}"
            self._lock_path = sdir / f"{base}.lock"
            self._json_path = sdir / f"{base}.json"
            self._lease_fd = os.open(str(self._lock_path), os.O_CREAT | os.O_RDWR, 0o600)
            fcntl.flock(self._lease_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._write_record()
            self._entered = True
            self._heartbeat_once()
            self._thread = threading.Thread(
                target=self._heartbeat_loop,
                name=f"delivery-indicator-{self.token}",
                daemon=True,
            )
            self._thread.start()
        except Exception:
            self._cleanup_lease_only()
            self.active = False
        return self

    def _cleanup_lease_only(self) -> None:
        if self._json_path is not None:
            try:
                self._json_path.unlink(missing_ok=True)
            except OSError:
                pass
        if self._lease_fd >= 0:
            try:
                fcntl.flock(self._lease_fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(self._lease_fd)
            except OSError:
                pass
            self._lease_fd = -1
        if self._lock_path is not None:
            try:
                self._lock_path.unlink(missing_ok=True)
            except OSError:
                pass

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if not self._entered:
            return
        self._entered = False
        self._stop_event.set()
        self._wake_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=CMD_TIMEOUT_SECONDS + 0.5)
        try:
            with sidebar_lock(self.session_id):
                self._cleanup_lease_only()
                reconcile_sidebar(
                    self.session_id,
                    pane_id=self.pane_id,
                    pane=self.pane,
                    window_id=self.window_id,
                    socket=self.socket,
                    agtermctl=self.agtermctl,
                    exclude_token=self.token,
                    force_takeover=True,
                    allow_clear=True,
                    lock_held=True,
                )
        except Exception:
            self._cleanup_lease_only()


def patch_status_wrapper(
    path: Path,
    *,
    backup_dir: Path | None = None,
    dry_run: bool = False,
) -> str:
    if not path.is_file() or path.is_symlink():
        return f"skip     no regular hook at {path}"
    source = path.read_text(encoding="utf-8")
    if "delivery_indicator.py" in source:
        return f"ok       {path}"
    before = "state=$1\nshift"
    after = before + """
if [ "$state" = completed ] && python3 "$HOME/.local/share/agentic-devkit/plugins/core/skills/git/scripts/delivery_indicator.py" --has-watchers 2>/dev/null; then
  state=idle
  set --
fi"""
    if source.count(before) != 1:
        return f"skip     unfamiliar hook at {path}"
    if dry_run:
        return f"would    patch {path}"
    bdir = backup_dir or (
        Path.home() / ".config/agterm/backups" / f"delivery-indicator-{time.strftime('%Y%m%d-%H%M%S')}"
    )
    bdir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, bdir / path.name)
    staged = bdir / f"{path.name}.new"
    staged.write_text(source.replace(before, after, 1), encoding="utf-8")
    shutil.copymode(path, staged)
    subprocess.run(["/bin/bash", "-n", str(staged)], check=True)
    staged.replace(path)
    return f"patched  {path}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="delivery_indicator.py")
    parser.add_argument("--has-watchers", action="store_true", help="Exit 0 if a live delivery monitor exists for this session")
    parser.add_argument("--list", action="store_true", help="Print live delivery monitors as JSON")
    parser.add_argument("--patch-status-wrapper", nargs="?", const=str(Path.home() / ".config/agterm/agent-status/agterm-agent-status.sh"), default="", help="Idempotently patch agterm-agent-status.sh with delivery watcher check")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--session", default=os.environ.get("AGTERM_SESSION_ID", ""))
    parser.add_argument("--pane-id", default="")
    args = parser.parse_args(argv)

    if args.patch_status_wrapper:
        print(patch_status_wrapper(Path(args.patch_status_wrapper).expanduser(), dry_run=args.dry_run))
        return 0
    if args.has_watchers:
        return 0 if has_delivery_monitors(args.session, pane_id=args.pane_id) else 1
    if args.list:
        print(json.dumps(live_delivery_entries(args.session, pane_id=args.pane_id), sort_keys=True))
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
