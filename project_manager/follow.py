import fcntl
import json
import os
import pwd
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path


ROOT = Path(__file__).resolve().parent
POLL_SECONDS = 30
ERRORS = (ValueError, OSError, subprocess.SubprocessError)
CODEX_VALUE_FLAGS = frozenset({
    "-c", "--config", "--enable", "--disable", "--remote", "--remote-auth-token-env",
    "-i", "--image", "-m", "--model", "--local-provider", "-p", "--profile",
    "-s", "--sandbox", "-C", "--cd", "--add-dir", "-a", "--ask-for-approval",
})


def parse(job):
    match = re.fullmatch(r"([a-zA-Z0-9][\w-]*/[a-zA-Z0-9_][\w.-]*)/([1-9][0-9]*)", job, re.ASCII)
    if not match:
        raise ValueError("Expected owner/repository/run-number")
    return match.groups()


def command(*args, env=None):
    merged = dict(os.environ, GH_PROMPT_DISABLED="1")
    if env:
        merged.update(env)
    return subprocess.run(args, capture_output=True, text=True, check=True, timeout=20, env=merged).stdout


def status(job):
    repo, run = parse(job)
    data = json.loads(command("gh", "run", "view", run, "--repo", repo, "--json", "status,conclusion"))
    if not isinstance(data, dict) or not data.get("status"):
        raise ValueError("Missing GitHub run status")
    if data["status"] == "completed":
        conclusion = data.get("conclusion")
        if not isinstance(conclusion, str) or not re.fullmatch("[a-z_]+", conclusion):
            raise ValueError("Missing GitHub run conclusion")
        return conclusion


def _mailbox_state_dir():
    override = os.environ.get("MAILBOX_STATE_DIR")
    if override:
        return Path(override)
    pw_dir = Path(pwd.getpwuid(os.getuid()).pw_dir)
    if sys.platform == "darwin":
        return pw_dir / "Library/Application Support/agterm-mailbox-chat"
    return pw_dir / ".local/state/agterm-mailbox-chat"


def _read_json_file(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _pid_alive(pid):
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _proc_env(pid):
    if not sys.platform.startswith("linux"):
        return None
    try:
        raw = Path(f"/proc/{pid}/environ").read_bytes()
    except OSError:
        return None
    env = {}
    for entry in raw.split(b"\0"):
        if b"=" in entry:
            key, val = entry.split(b"=", 1)
            env[key.decode("utf-8", "replace")] = val.decode("utf-8", "replace")
    return env


def _is_codex_daemon(pid):
    if not sys.platform.startswith("linux"):
        return False
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return False
    if not raw:
        return False
    argv = [a.decode("utf-8", "replace") for a in raw.rstrip(b"\0").split(b"\0")]
    i = 1
    while i < len(argv) and argv[i].startswith("-"):
        i += 2 if argv[i] in CODEX_VALUE_FLAGS else 1
    return i < len(argv) and argv[i] == "app-server"


def matching_receiver(binding, pinned=None):
    """Return live matching mailbox receiver metadata for a pane-bound handoff, or None."""
    if not isinstance(binding, dict):
        return None
    session, pane = binding.get("session"), binding.get("pane")
    if not session or not pane:
        return None
    provider = binding.get("provider", "codex")
    state_dir = _mailbox_state_dir()
    rec = None
    if provider == "codex":
        reg = _read_json_file(state_dir / f"codex-{pane}.json")
        if not reg or reg.get("session") != session or not reg.get("thread"):
            return None
        pid = reg.get("pid")
        if not _pid_alive(pid) or _is_codex_daemon(pid):
            return None
        rec = dict(provider="codex", id=str(reg["thread"]), pid=pid)
    elif provider == "agy":
        reg = _read_json_file(state_dir / f"agy-{pane}.json")
        if not reg or reg.get("session") != session or not reg.get("conversation"):
            return None
        pid = reg.get("pid")
        if not _pid_alive(pid):
            return None
        rec = dict(
            provider="agy",
            id=str(reg["conversation"]),
            pid=pid,
            busy=(state_dir / f"agy-{pane}.busy").exists(),
            endpoint=bool(reg.get("endpoint")),
        )
    elif provider == "claude":
        reg = _read_json_file(state_dir / f"claude-{pane}.json")
        if not reg:
            return None
        pid = reg.get("pid")
        if not _pid_alive(pid):
            return None
        rec = dict(provider="claude", id=f"pid:{pid}", pid=pid)
    else:
        return None

    env = _proc_env(rec["pid"])
    if env is None and sys.platform.startswith("linux"):
        return None
    if env is not None:
        if env.get("AGTERM_SESSION_ID") != session or env.get("AGTERM_PANE_ID") != pane:
            return None
        if binding.get("shell_bind"):
            if env.get("AGENT_HANDOFF_ROLE") != "writer" or env.get("AGENT_HANDOFF_TOKEN") != binding.get("token"):
                return None

    if binding.get("expected_thread") and rec["id"] != binding["expected_thread"]:
        return None
    if pinned is not None:
        if rec["provider"] != pinned.get("provider") or rec["id"] != pinned.get("id"):
            return None
    return rec


def _agterm_target(binding):
    ctl = shutil.which("agtermctl") or "/home/dev/.local/bin/agtermctl"
    session, pane = binding.get("session"), binding.get("pane")
    if not session or not pane:
        return None, None, None
    sock = binding.get("socket") or os.environ.get("AGTERM_SOCKET")
    extra = ["--socket", sock] if sock else []
    return ctl, session, (pane, extra)


def _mailbox_chat_bin():
    return shutil.which("mailbox-chat.py") or "/home/dev/.local/bin/mailbox-chat.py"


def _wake_receiver(binding, rec):
    """Trigger the receiver's registered wake path without resending mail."""
    if not rec:
        return
    provider = rec.get("provider")
    if provider == "agy":
        if rec.get("busy") or not rec.get("endpoint"):
            return
    elif provider != "codex":
        return
    session, pane = binding.get("session"), binding.get("pane")
    if not session or not pane:
        return
    env = {"AGTERM_SESSION_ID": session, "AGTERM_PANE_ID": pane}
    if binding.get("socket"):
        env["AGTERM_SOCKET"] = binding["socket"]
    try:
        command(_mailbox_chat_bin(), "deliver", "--pane", pane, env=env)
    except ERRORS:
        pass


def _message_acked(binding, message_id):
    """Return True when message_id is confirmed absent from the pane's unread mailbox."""
    ctl, session, meta = _agterm_target(binding)
    if not ctl or not session:
        return False
    pane, extra = meta
    raw = command(ctl, "msg", "read", "--json", "--as", f"{session}:{pane}", *extra)
    data = json.loads(raw)
    result = data.get("result") if isinstance(data, dict) else None
    if not isinstance(result, dict):
        raise ValueError("Invalid msg read response")
    messages = result.get("messages") or []
    ids = {str(m.get("id")) for m in messages if isinstance(m, dict) and m.get("id") is not None}
    if str(message_id) in ids:
        return False
    # If more than one page remains unread, the message may sit behind the oldest page.
    return not result.get("remaining")


def announce(binding, message):
    """Best-effort passive status/HUD announcement (never types into any pane)."""
    if not isinstance(binding, dict):
        return
    ctl, session, meta = _agterm_target(binding)
    if not ctl or not session:
        return
    _, extra = meta
    try:
        command(ctl, "session", "hud", "open", "--target", session, "--hide-after", "10", message[:240], *extra)
    except ERRORS:
        pass


def notify(binding, message):
    """Deliver post-accept completion notice out-of-band (never types into a PTY)."""
    if isinstance(binding, str):
        binding = {"provider": "codex", "thread": binding}
    ctl, session, meta = _agterm_target(binding)
    if ctl and session:
        pane, extra = meta
        raw = command(ctl, "msg", "send", message, "--to", f"{session}:{pane}", "--json", *extra)
        data = json.loads(raw)
        result = data.get("result") if isinstance(data, dict) else None
        msg_id = (result or {}).get("messageID") or (result or {}).get("id")
        if not msg_id:
            raise ValueError("Missing agterm messageID")
        announce(binding, message)
        return str(msg_id)
    provider = binding.get("provider", "codex")
    if provider == "codex" and binding.get("thread"):
        command("codex", "queue", "--thread", binding["thread"], "--message", message)
        return None
    raise ValueError("Missing agterm session identity")


def is_accepted_file():
    receipt = ROOT / "registration/accepted.json"
    return receipt.is_file() and not receipt.is_symlink()


def check(pending, binding, persist=None, *, completed=None, sent=None, receiver_box=None):
    pane_bound = isinstance(binding, dict) and bool(binding.get("session") and binding.get("pane"))
    if not pane_bound:
        for job in pending.copy():
            try:
                result = status(job)
                if result:
                    notify(binding, f"[background done] GitHub Actions {job} finished with {result}. Inspect the run.")
                else:
                    continue
            except ERRORS:
                continue
            pending.remove(job)
            if persist:
                persist()
        return

    completed = {} if completed is None else completed
    sent = {} if sent is None else sent
    receiver_box = {} if receiver_box is None else receiver_box

    # Pin the initial matching writer receiver as soon as it registers, even before any job finishes,
    # so a subsequent /clear or conversation swap cannot hijack the first completion.
    if receiver_box.get("pinned") is None:
        early_rec = matching_receiver(binding)
        if early_rec is not None:
            receiver_box["pinned"] = {"provider": early_rec["provider"], "id": early_rec["id"], "pid": early_rec["pid"]}
            if persist:
                persist()

    for job in pending.copy():
        try:
            if job not in completed:
                result = status(job)
                if not result:
                    continue
                completed[job] = result
                if persist:
                    persist()
            result = completed[job]
            rec = matching_receiver(binding, pinned=receiver_box.get("pinned"))
            if rec is None:
                continue
            if receiver_box.get("pinned") is None:
                receiver_box["pinned"] = {"provider": rec["provider"], "id": rec["id"], "pid": rec["pid"]}
                if persist:
                    persist()
            entry = sent.get(job)
            if rec.get("provider") == "codex":
                # Deliver directly to the verified, pinned Codex thread so unread pane-mailbox mail
                # can never be drained into a different thread after /clear.
                msg = f"[background done] GitHub Actions {job} finished with {result}. Inspect the run."
                command("codex", "queue", "--thread", rec["id"], "--message", msg)
                announce(binding, msg)
                pending.remove(job)
                completed.pop(job, None)
                if persist:
                    persist()
                continue
            if entry is None:
                # Idle AgY without a registered agentapi endpoint cannot be woken; hold durably.
                if rec.get("provider") == "agy" and not rec.get("busy") and not rec.get("endpoint"):
                    continue
                msg = f"[background done] GitHub Actions {job} finished with {result}. Inspect the run."
                msg_id = notify(binding, msg)
                entry = {"id": msg_id, "receiver": rec["id"]}
                sent[job] = entry
                if persist:
                    persist()
                _wake_receiver(binding, rec)
            else:
                if entry.get("receiver") != rec["id"]:
                    continue
                if not _message_acked(binding, entry["id"]):
                    _wake_receiver(binding, rec)
            if _message_acked(binding, entry["id"]) and matching_receiver(binding, pinned=receiver_box.get("pinned")):
                pending.remove(job)
                sent.pop(job, None)
                completed.pop(job, None)
                if persist:
                    persist()
        except ERRORS:
            continue


def write(name, value):
    with tempfile.NamedTemporaryFile(mode="w", dir=(ROOT / name).parent, delete=False) as tmp:
        json.dump(value, tmp)
    os.replace(tmp.name, ROOT / name)


def _checkout_path():
    req = ROOT / "request"
    if req.is_file() and not req.is_symlink():
        try:
            data = json.loads(req.read_text())
            recorded = data.get("checkout") if isinstance(data, dict) else None
            if isinstance(recorded, str) and recorded:
                target = Path(recorded)
                if not target.is_absolute():
                    raise ValueError("Invalid handoff checkout path")
                return target
        except (OSError, ValueError):
            raise ValueError("Invalid handoff request metadata") from None
    return ROOT / "checkout"


def identity(token):
    if not re.fullmatch("[0-9a-f]{32}", token):
        raise ValueError("Invalid launch identifier")
    checkout = _checkout_path()
    if checkout.is_symlink() or not checkout.is_dir():
        raise ValueError("Missing handoff checkout")
    runs = json.loads((ROOT / "runs.json").read_text())
    if not isinstance(runs, list) or not all(isinstance(job, str) and parse(job) for job in runs):
        raise ValueError("Invalid run list")
    info = checkout.stat()
    return dict(token=token, root=str(ROOT), checkout=[info.st_dev, info.st_ino], runs=runs)


def caller(token):
    if Path.cwd() != _checkout_path():
        raise ValueError("Register from the handoff checkout")
    provider = os.environ.get("AGENT_HANDOFF_PROVIDER", "codex")
    if provider not in {"codex", "agy", "claude", "cursor-agent", "grok", "qwen"}:
        raise ValueError("Unsupported agent provider")
    codex_thread = os.environ.get("CODEX_THREAD_ID")
    shell_bind = os.environ.get("AGENT_HANDOFF_SHELL_BIND") == "1"
    value = (codex_thread or os.environ.get("AGY_CONVERSATION_ID")
             or os.environ.get("AGENT_CONVERSATION_ID") or os.environ.get("AGTERM_SESSION_ID"))
    if not value:
        raise ValueError("Missing agent conversation identity")
    use_agterm = shell_bind or provider != "codex" or not codex_thread
    session = os.environ.get("AGTERM_SESSION_ID") if use_agterm else None
    pane = os.environ.get("AGTERM_PANE_ID") if use_agterm else None
    if use_agterm and (not session or not pane):
        raise ValueError("Missing agterm session identity")
    record = dict(identity(token), thread=str(uuid.UUID(value)), provider=provider,
                  session=session, pane=pane)
    if shell_bind:
        record["shell_bind"] = True
    expected_thread = os.environ.get("AGENT_HANDOFF_EXPECTED_THREAD")
    if expected_thread:
        record["expected_thread"] = str(uuid.UUID(expected_thread))
    if use_agterm and os.environ.get("AGTERM_SOCKET"):
        record["socket"] = os.environ["AGTERM_SOCKET"]
    return record


def bind(token):
    binding = caller(token)
    with (ROOT / "registration/bind.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (ROOT / "registration/binding.json").exists():
            if registration(token) != binding:
                raise ValueError("Already bound to a different conversation")
        else:
            write("registration/binding.json", binding)
    print("Registered this agent session for Firebat handoff.")


def registration(token):
    binding = json.loads((ROOT / "registration/binding.json").read_text())
    thread = str(uuid.UUID(str(binding["thread"])))
    expected = dict(identity(token), thread=thread,
                    provider=binding.get("provider", "codex"),
                    session=binding.get("session"), pane=binding.get("pane"))
    if "shell_bind" in binding:
        if not isinstance(binding["shell_bind"], bool):
            raise ValueError("Invalid shell_bind flag")
        expected["shell_bind"] = binding["shell_bind"]
    if "expected_thread" in binding:
        expected["expected_thread"] = str(uuid.UUID(str(binding["expected_thread"])))
    if "socket" in binding:
        expected["socket"] = binding["socket"]
    if binding != expected:
        raise ValueError("Handoff registration changed")
    return binding


def state(binding):
    try:
        record = json.loads((ROOT / "monitor.json").read_text())
    except FileNotFoundError:
        return None
    if record["binding"] != binding or not re.fullmatch("[0-9a-f]{32}", record["generation"]):
        raise ValueError("Invalid monitor identity")
    if not isinstance(record["pending"], list) or not set(record["pending"]) <= set(binding["runs"]):
        raise ValueError("Invalid pending runs")
    if "completed" in record and not isinstance(record["completed"], dict):
        raise ValueError("Invalid completed state")
    if "sent" in record and not isinstance(record["sent"], dict):
        raise ValueError("Invalid sent state")
    if "receiver" in record and record["receiver"] is not None and not isinstance(record["receiver"], dict):
        raise ValueError("Invalid receiver state")
    return record


def ready(binding):
    if not binding["runs"]:
        return True
    record = state(binding)
    if not record:
        return False
    if not record["pending"]:
        return True
    try:
        with (ROOT / record["generation"]).open("r") as lease:
            try:
                fcntl.flock(lease, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
    except FileNotFoundError:
        pass
    return False


def supervise(token):
    with (ROOT / "monitor.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        binding = registration(token)
        prior = state(binding)
        pending = prior["pending"] if prior else binding["runs"].copy()
        completed = dict(prior.get("completed") or {}) if prior else {}
        sent = dict(prior.get("sent") or {}) if prior else {}
        receiver_box = {"pinned": dict(prior["receiver"]) if prior and prior.get("receiver") else None}
        if not pending:
            return
        for job in pending:
            if job not in completed:
                status(job)
        generation = uuid.uuid4().hex
        with (ROOT / generation).open("x") as lease:
            fcntl.flock(lease, fcntl.LOCK_EX)

            def persist():
                payload = dict(binding=binding, generation=generation, pending=pending)
                if completed:
                    payload["completed"] = completed
                if sent:
                    payload["sent"] = sent
                if receiver_box.get("pinned"):
                    payload["receiver"] = receiver_box["pinned"]
                write("monitor.json", payload)

            persist()
            announce(binding, "Firebat monitoring GitHub Actions: " + ", ".join(pending))
            pane_bound = bool(binding.get("session") and binding.get("pane"))
            next_poll = 0.0
            while pending:
                if is_accepted_file():
                    if pane_bound and receiver_box.get("pinned") is None:
                        rec = matching_receiver(binding)
                        if rec is not None:
                            receiver_box["pinned"] = {"provider": rec["provider"], "id": rec["id"], "pid": rec["pid"]}
                            persist()
                    now = time.monotonic()
                    if now >= next_poll:
                        check(pending, binding, persist, completed=completed, sent=sent, receiver_box=receiver_box)
                        next_poll = time.monotonic() + POLL_SECONDS
                if pending:
                    fast = pane_bound and (not is_accepted_file() or receiver_box.get("pinned") is None)
                    sleep_for = min(POLL_SECONDS, 0.5) if fast else POLL_SECONDS
                    time.sleep(sleep_for)
        (ROOT / generation).unlink()


def verify(token):
    binding = registration(token)
    if not ready(binding):
        raise ValueError("Cannot verify active monitor or completed jobs")
    return binding


def authorization(binding):
    record = json.loads((ROOT / "release.json").read_text())
    if record["binding"] != binding or not re.fullmatch("[0-9a-f]{32}", record["nonce"]):
        raise ValueError("Mismatched release")
    return record


def accepted(token):
    """Verify durable takeover acceptance against release nonce and active binding."""
    binding = verify(token)
    record = authorization(binding)
    receipt = ROOT / "registration/accepted.json"
    if not receipt.is_file() or receipt.is_symlink() or json.loads(receipt.read_text()) != record:
        raise ValueError("Takeover not yet accepted")
    return binding


def pinned(token):
    """Verify takeover acceptance and that watched pane-bound receivers match their pinned target."""
    binding = accepted(token)
    if not binding["runs"] or not (binding.get("session") and binding.get("pane")):
        return binding
    record = state(binding)
    if not record:
        raise ValueError("Monitor state missing")
    if not record["pending"]:
        return binding
    if not record.get("receiver"):
        raise ValueError("Remote watcher receiver not pinned yet")
    if matching_receiver(binding, pinned=record["receiver"]) is None:
        raise ValueError("Remote watcher receiver no longer matches pinned conversation")
    return binding


def release(token):
    with (ROOT / "registration/bind.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        binding = verify(token)
        if not (ROOT / "release.json").exists():
            write("release.json", dict(binding=binding, nonce=uuid.uuid4().hex))
        record = authorization(binding)
    receipt = ROOT / "registration/accepted.json"
    for _ in range(180):
        if receipt.exists():
            if receipt.is_symlink() or json.loads(receipt.read_text()) != record or verify(token) != binding:
                raise ValueError("Invalid takeover receipt")
            return
        time.sleep(0.25)
    raise ValueError("Waiting for acceptance timed out")


def accept(token):
    binding = caller(token)
    if registration(token) != binding:
        raise ValueError("Wrong conversation")
    for _ in range(440):
        if (ROOT / "release.json").exists():
            with (ROOT / "registration/bind.lock").open("a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    time.sleep(0.25)
                    continue
                if verify(token) != binding or (ROOT / "registration/accepted.json").exists():
                    raise ValueError("Changed or previously accepted takeover")
                write("registration/accepted.json", authorization(binding))
            print("Firebat takeover accepted. Continue the task in this checkout.")
            return
        time.sleep(0.25)
    raise ValueError("Mac authorization timed out")


def takeover(token):
    for _ in range(75):
        try:
            binding = registration(token)
            break
        except FileNotFoundError:
            time.sleep(1)
    else:
        raise ValueError("Remote agent has not registered its session")
    if ready(binding):
        return
    proc = subprocess.Popen([sys.executable, "-I", __file__, "supervise", token], cwd=ROOT, start_new_session=True,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(175):
        if ready(binding):
            verify(token)
            return
        if proc.poll() is not None:
            raise ValueError("Remote watcher startup failed")
        time.sleep(0.2)
    raise ValueError("Watcher confirmation timed out")


if __name__ == "__main__":
    os.umask(0o077)
    try:
        commands = {"bind": bind, "supervise": supervise, "takeover": takeover, "verify": verify,
                    "release": release, "accept": accept, "accepted": accepted, "pinned": pinned}
        commands[sys.argv[1]](sys.argv[2])
    except (KeyError, TypeError, IndexError, *ERRORS) as error:
        if sys.argv[1:2] == ["release"]:
            sys.exit("Firebat acceptance unconfirmed. Keep the Mac awake and paused. Inspect Firebat before retrying.")
        if sys.argv[1:2] == ["accept"]:
            sys.exit("Stop here. Takeover is unconfirmed or already accepted. Do not start or repeat the task.")
        sys.exit(f"Firebat registration failed ({type(error).__name__}). Keep the Mac awake.")
