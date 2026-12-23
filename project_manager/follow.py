import fcntl
import json
import os
import re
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


def notify(thread, message):
    command("codex", "queue", "--thread", thread, "--message", message)


def check(pending, thread, persist=None):
    for job in pending.copy():
        try:
            result = status(job)
            if result:
                notify(thread, f"[background done] GitHub Actions {job} finished with {result}. Inspect the run.")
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


def identity(token):
    if not re.fullmatch("[0-9a-f]{32}", token):
        raise ValueError("Invalid launch identifier")
    checkout = ROOT / "checkout"
    if checkout.is_symlink() or not checkout.is_dir():
        raise ValueError("Missing handoff checkout")
    runs = json.loads((ROOT / "runs.json").read_text())
    if not isinstance(runs, list) or not all(isinstance(job, str) and parse(job) for job in runs):
        raise ValueError("Invalid run list")
    info = checkout.stat()
    return dict(token=token, root=str(ROOT), checkout=[info.st_dev, info.st_ino], runs=runs)


def bind(token):
    if Path.cwd() != ROOT / "checkout":
        raise ValueError("Register from the handoff checkout")
    binding = dict(identity(token), thread=str(uuid.UUID(os.environ["CODEX_THREAD_ID"])))
    with (ROOT / "registration/bind.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (ROOT / "registration/binding.json").exists():
            if registration(token) != binding:
                raise ValueError("Already bound to a different conversation")
        else:
            write("registration/binding.json", binding)
    print("Registered this Codex thread for Firebat handoff.")


def registration(token):
    binding = json.loads((ROOT / "registration/binding.json").read_text())
    thread = str(uuid.UUID(str(binding["thread"])))
    if binding != dict(identity(token), thread=thread):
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
        thread = binding["thread"]
        generation = uuid.uuid4().hex
        with (ROOT / generation).open("x") as lease:
            fcntl.flock(lease, fcntl.LOCK_EX)
            notify(thread, "Firebat is monitoring GitHub Actions " + ", ".join(pending) + ". Do not rerun these jobs.")

            def persist():
                write("monitor.json", dict(binding=binding, generation=generation, pending=pending))

            persist()
            while pending:
                check(pending, thread, persist)
                if pending:
                    time.sleep(POLL_SECONDS)
        (ROOT / generation).unlink()


def verify(token):
    if not ready(registration(token)):
        raise ValueError("Cannot verify active monitor or completed jobs")


def takeover(token):
    for _ in range(75):
        try:
            binding = registration(token)
            break
        except FileNotFoundError:
            time.sleep(1)
    else:
        raise ValueError("Remote Codex has not registered its thread")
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
        {"bind": bind, "supervise": supervise, "takeover": takeover, "verify": verify}[sys.argv[1]](sys.argv[2])
    except (KeyError, TypeError, IndexError, *ERRORS) as error:
        sys.exit(f"Firebat registration failed ({type(error).__name__}). Keep the Mac awake.")
