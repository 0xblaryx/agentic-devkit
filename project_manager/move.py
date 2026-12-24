import contextlib
import fcntl
import hashlib
import json
import os
import shlex
import shutil
import sqlite3
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from . import core, handoff, watchers


@contextlib.contextmanager
def journal(source, pane):
    key = hashlib.sha256(json.dumps([source, pane]).encode()).hexdigest()
    folder = core.STATE_PATH / "moves"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / (key + ".json")
    with path.with_suffix(".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise core.ProjectError("A handoff is already in progress for this pane.") from None

        def save(state):
            if state is None:
                path.unlink()
                return
            with tempfile.NamedTemporaryFile(dir=folder, mode="w", delete=False) as tmp:
                try:
                    json.dump(state, tmp)
                    tmp.flush()
                    os.fsync(tmp.fileno())
                    os.replace(tmp.name, path)
                finally:
                    Path(tmp.name).unlink(missing_ok=True)

        yield json.loads(path.read_bytes()) if path.exists() else None, save


def main_thread(home, files):
    locks = home / "thread-writer-locks"
    ids = {p.stem for p in files if p.parent == locks and p.suffix == ".lock"}
    if not ids:
        return None
    uri = (home / "state_5.sqlite").as_uri() + "?mode=ro"
    with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
        rows = [row for key in ids for row in db.execute(
            "SELECT id,cwd FROM threads WHERE id=? AND source='cli' AND agent_path IS NULL AND archived=0", (key,))]
    return rows[0] if len(rows) == 1 else None


def source_agent(session, pane, path):
    leader = watchers._leader(session, pane)
    table = watchers._processes()
    provider_names = {"codex": "codex", "agy": "agy", "claude": "claude",
                      "cursor-agent": "cursor-agent", "agent": "cursor-agent",
                      "grok": "grok", "qwen": "qwen"}
    candidates = [(pid, provider_names[Path(exe).name]) for pid, (parent, _, _, exe) in table.items()
                  if (pid == leader or parent == leader) and Path(exe).name in provider_names]
    if len(candidates) != 1:
        return None
    pid, provider = candidates[0]
    groups = watchers._ps("-p", str(pid), "-o", "pgid=,tpgid=").split()
    if len(groups) != 2 or groups[0] != groups[1]:
        return None
    if provider != "codex":
        try:
            cwd_out = subprocess.check_output(["/usr/sbin/lsof", "-nP", "-a", "-p", str(pid), "-d", "cwd", "-Fn"],
                                              text=True, errors="replace", stderr=subprocess.DEVNULL, timeout=5)
            cwds = [line[1:] for line in cwd_out.splitlines() if line.startswith("n")]
            root = handoff._git(path, "rev-parse", "--show-toplevel")
            if len(cwds) != 1 or handoff._git(cwds[0], "rev-parse", "--show-toplevel", optional=True) != root:
                return None
            return dict(thread=str(uuid.UUID(session)), pid=pid,
                        start=table[pid][2], pane=pane, session=session, root=root,
                        provider=provider)
        except (OSError, ValueError, core.ProjectError, subprocess.SubprocessError):
            return None
    try:
        files = subprocess.check_output(["/usr/sbin/lsof", "-nP", "-p", str(pid), "-Fn"],
                                        text=True, errors="replace", stderr=subprocess.DEVNULL, timeout=5)
        home = Path(os.environ.get("CODEX_HOME", "~/.codex")).expanduser().resolve()
        row = main_thread(home, (Path(line[1:]) for line in files.splitlines() if line.startswith("n")))
        root = handoff._git(path, "rev-parse", "--show-toplevel")
        if not row:
            return None
        thread, cwd = row
        if handoff._git(cwd, "rev-parse", "--show-toplevel", optional=True) != root:
            return None
        return dict(thread=str(uuid.UUID(thread)), pid=pid, start=table[pid][2],
                    pane=pane, session=session, root=root, provider=provider)
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError):
        return None


def submit(folder, text):
    folder = Path(folder)
    agent = json.loads((folder / "request.json").read_text())
    provider = agent.get("provider", "codex")
    pane_env = os.environ.get("AGTERM_PANE_ID") or ""
    session_env = os.environ.get("AGTERM_SESSION_ID") or ""
    if ((provider == "codex" and os.environ.get("CODEX_THREAD_ID") != agent["thread"])
            or not pane_env or pane_env.lower() != str(agent["pane"]).lower()
            or not session_env or session_env.lower() != str(agent["session"]).lower()
            or handoff._git(Path.cwd(), "rev-parse", "--show-toplevel") != agent["root"]):
        raise core.ProjectError("Wrong conversation, pane or repository. Stop here.")
    if not text.strip() or len(text.encode()) > 16384 or "\0" in text:
        raise core.ProjectError("Supply a nonempty summary under 16 KiB.")
    with tempfile.NamedTemporaryFile(dir=folder, mode="w", delete=False) as tmp:
        tmp.write(text.strip())
    os.link(tmp.name, folder / "summary")


def request_summary(agent, launcher):
    codex = shutil.which("codex") or "/opt/homebrew/bin/codex"
    with tempfile.TemporaryDirectory(prefix="firebat-") as directory:
        folder = Path(directory)
        (folder / "request.json").write_text(json.dumps(agent))
        command = shlex.join([str(launcher), "--submit", directory])
        prompt = (
            f"Move task to Firebat requested. First check that {directory}/request.json still exists. "
            "If absent, the request expired. Ignore it. Otherwise reach a safe stopping point, finish edits, "
            "and pause local work. Do not interrupt, restart or dispatch jobs. Send a concise private handoff "
            "with goal, constraints, progress, test results, remaining work, background tasks and exact next step. "
            "Use repo-relative paths. Exclude secrets and transcript text. Pipe it on stdin with a quoted heredoc "
            f"to this command in the original checkout: {command} . "
            "After submitting, end this turn immediately. Stay paused until the user explicitly resumes you."
        )
        try:
            if agent.get("provider") == "codex":
                subprocess.run([codex, "queue", "--thread", agent["thread"], "--message", prompt],
                               check=True, timeout=10, capture_output=True)
            else:
                ctl = shutil.which("agtermctl") or "/Applications/agterm.app/Contents/MacOS/agtermctl"
                target = ["--target", agent["session"], "--pane-id", agent["pane"],
                          "--socket", os.environ["AGT_SOCKET"]]
                if os.environ.get("AGT_WINDOW_ID"):
                    target += ["--window", os.environ["AGT_WINDOW_ID"]]
                subprocess.run([ctl, "session", "type", prompt, *target],
                               check=True, timeout=10, capture_output=True)
                for attempt in range(3):
                    time.sleep(0.2)
                    try:
                        subprocess.run([ctl, "session", "type", "\r", *target],
                                       check=True, timeout=10, capture_output=True)
                        break
                    except (OSError, subprocess.SubprocessError):
                        if attempt == 2:
                            raise
        except (OSError, subprocess.SubprocessError):
            return None
        for _ in range(180):
            note = folder / "summary"
            if note.is_file() and not note.is_symlink():
                return note.read_text().strip()
            time.sleep(0.5)
    return None
