import fcntl
import json
import os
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


def parse(job):
    match = re.fullmatch(r"([a-zA-Z0-9][\w-]*/[a-zA-Z0-9_][\w.-]*)/([1-9][0-9]*)", job, re.ASCII)
    if not match:
        raise ValueError("Expected owner/repository/run-number")
    return match.groups()


def command(*args):
    return subprocess.run(args, capture_output=True, text=True, check=True, timeout=20,
                          env=dict(os.environ, GH_PROMPT_DISABLED="1")).stdout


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


def _agterm_target(binding):
    ctl = shutil.which("agtermctl") or "/home/dev/.local/bin/agtermctl"
    session, pane = binding.get("session"), binding.get("pane")
    if not session or not pane:
        return None, None, None
    sock = binding.get("socket") or os.environ.get("AGTERM_SOCKET")
    extra = ["--socket", sock] if sock else []
    return ctl, session, (pane, extra)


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
    provider = binding.get("provider", "codex")
    if provider == "codex":
        command("codex", "queue", "--thread", binding["thread"], "--message", message)
        return
    ctl, session, meta = _agterm_target(binding)
    if not ctl or not session:
        raise ValueError("Missing agterm session identity")
    pane, extra = meta
    command(ctl, "msg", "send", message, "--to", f"{session}:{pane}", *extra)
    announce(binding, message)


def is_accepted_file():
    receipt = ROOT / "registration/accepted.json"
    return receipt.is_file() and not receipt.is_symlink()


def check(pending, binding, persist=None):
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
    value = (os.environ.get("CODEX_THREAD_ID") or os.environ.get("AGY_CONVERSATION_ID")
             or os.environ.get("AGENT_CONVERSATION_ID") or os.environ.get("AGTERM_SESSION_ID"))
    if not value:
        raise ValueError("Missing agent conversation identity")
    provider = os.environ.get("AGENT_HANDOFF_PROVIDER", "codex")
    if provider not in {"codex", "agy", "claude", "cursor-agent", "grok", "qwen"}:
        raise ValueError("Unsupported agent provider")
    session = os.environ.get("AGTERM_SESSION_ID") if provider != "codex" else None
    pane = os.environ.get("AGTERM_PANE_ID") if provider != "codex" else None
    if provider != "codex" and (not session or not pane):
        raise ValueError("Missing agterm session identity")
    record = dict(identity(token), thread=str(uuid.UUID(value)), provider=provider,
                  session=session, pane=pane)
    if provider != "codex" and os.environ.get("AGTERM_SOCKET"):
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
        if not pending:
            return
        for job in pending:
            status(job)
        generation = uuid.uuid4().hex
        with (ROOT / generation).open("x") as lease:
            fcntl.flock(lease, fcntl.LOCK_EX)

            def persist():
                write("monitor.json", dict(binding=binding, generation=generation, pending=pending))

            persist()
            announce(binding, "Firebat monitoring GitHub Actions: " + ", ".join(pending))
            while pending:
                if is_accepted_file():
                    check(pending, binding, persist)
                if pending:
                    time.sleep(POLL_SECONDS)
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
                    "release": release, "accept": accept, "accepted": accepted}
        commands[sys.argv[1]](sys.argv[2])
    except (KeyError, TypeError, IndexError, *ERRORS) as error:
        if sys.argv[1:2] == ["release"]:
            sys.exit("Firebat acceptance unconfirmed. Keep the Mac awake and paused. Inspect Firebat before retrying.")
        if sys.argv[1:2] == ["accept"]:
            sys.exit("Stop here. Takeover is unconfirmed or already accepted. Do not start or repeat the task.")
        sys.exit(f"Firebat registration failed ({type(error).__name__}). Keep the Mac awake.")
