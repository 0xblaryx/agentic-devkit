import importlib.util
import json
import os
import pwd
import re
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path

from . import checkpoint, handoff
from .core import ProjectError


STOP_SECONDS = 8
AGENTS = ("codex", "claude", "agy", "cursor-agent", "agent", "grok", "qwen")
ACTIVE_ROOT = Path(tempfile.gettempdir()) / "codex-notify-active"
STATE_ROOT = Path(tempfile.gettempdir()) / "agterm-watchers"
MAILBOX_STATE = Path(pwd.getpwuid(os.getuid()).pw_dir) / "Library/Application Support/agterm-mailbox-chat"
WORKER = Path.home() / ".local/bin/codex-notify-on-exit"
DELIVERY_INDICATOR = Path(__file__).resolve().parents[1] / "plugins/core/skills/git/scripts/delivery_indicator.py"
_DELIVERY_MOD = None


def _load_delivery_indicator():
    global _DELIVERY_MOD
    if _DELIVERY_MOD is not None:
        return _DELIVERY_MOD
    if not DELIVERY_INDICATOR.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location("devkit_delivery_indicator", str(DELIVERY_INDICATOR))
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _DELIVERY_MOD = mod
        return mod
    except Exception:
        return None


def _delivery_monitors(session, pane):
    mod = _load_delivery_indicator()
    if mod is None:
        return []
    try:
        entries = mod.live_delivery_entries(session, pane_id=pane)
    except Exception:
        return []
    out = []
    for entry in entries:
        pid = int(entry.get("pid", 0) or 0)
        job = dict(pid=pid, lstart="", kind="delivery_monitor")
        if entry.get("resource"):
            job["resource"] = str(entry["resource"])
        if entry.get("run_id"):
            job["run"] = str(entry["run_id"])
        if entry.get("generation") is not None:
            job["generation"] = entry["generation"]
        out.append(job)
    return out
GITHUB = re.compile(r"(?:/\S+/)?gh run watch ([1-9][0-9]*) -R "
                    r"([A-Za-z0-9][A-Za-z0-9_-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*) --interval [1-9][0-9]* --exit-status")


def _ps(*args):
    try:
        proc = subprocess.run(["/bin/ps", "-ww", *args], timeout=5, capture_output=True,
                              text=True, errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        raise ProjectError("Cannot inspect local watcher processes") from None
    return proc.stdout.strip() if not proc.returncode else ""


def _processes():
    table = {}
    for line in _ps("-ax", "-o", "pid=,ppid=,pgid=,uid=,stat=,lstart=,comm=").splitlines():
        match = re.fullmatch(r"\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\S+)\s+(.{24})\s+(.+)", line)
        if match and int(match[4]) == os.getuid() and not match[5].startswith("Z"):
            table[int(match[1])] = (int(match[2]), int(match[3]), match[6], match[7])
    if not table:
        raise ProjectError("Cannot read watcher process table")
    return table


def _command(pid):
    return _ps("-p", str(pid), "-o", "command=")


def _read(path):
    try:
        if not path.is_symlink() and path.is_file() and path.stat().st_size <= 65536:
            record = json.loads(path.read_bytes())
            if isinstance(record, dict):
                return record
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def _worker(pid, record, table):
    _, pgid, _, exe = table[pid]
    if pgid != pid or record.get("pgid") != pid or not re.fullmatch(r"python[.0-9]*", Path(exe).name, re.I):
        return {}
    argv = (_command(pid) or "").split()
    if (len(argv) < 9 or Path(argv[1]).resolve() != WORKER.resolve() or
            argv[2:6] != ["--_worker", "--thread", record.get("thread"), "--poll-seconds"]):
        return {}
    if "--" not in argv:
        if argv[-2] == "--watch-pid" and re.fullmatch("[1-9][0-9]{0,9}", argv[-1]):
            return dict(kind="pid", target=int(argv[-1]))
        return {}
    command = " ".join(argv[argv.index("--") + 1:])
    match = GITHUB.fullmatch(command)
    if not match:
        return dict(kind="runner")
    children = [child for child, info in table.items() if info[0] == pid]
    if len(children) != 1:
        return {}
    child = children[0]
    binary = shutil.which("gh")
    if not binary:
        return {}
    executable = table[child][3]
    if executable == "gh":
        try:
            paths = subprocess.check_output(["/usr/sbin/lsof", "-a", "-p", str(child), "-d", "txt", "-Fn"],
                                            text=True, timeout=5).splitlines()
        except (OSError, subprocess.SubprocessError):
            return {}
        if "n" + str(Path(binary).resolve()) not in paths:
            return {}
    elif Path(executable).resolve() != Path(binary).resolve():
        return {}
    if table[child][1] != pid or _command(child) != command:
        return {}
    return dict(kind="github", repo=match[2], run=match[1], thread=record["thread"],
                child=child, child_start=table[child][2])


def _leader(session, pane):
    cmd = [shutil.which("agtermctl") or "/Applications/agterm.app/Contents/MacOS/agtermctl",
           "zmx", "list", "--json"]
    if os.environ.get("AGT_SOCKET"):
        cmd += ["--socket", os.environ["AGT_SOCKET"]]
    try:
        rows = json.loads(subprocess.check_output(cmd, timeout=5))["result"]["zmx"]["entries"]
        daemon = "agterm-" + pane.lower().replace("-", "")
        leaders = [row["leaderPID"] for row in rows if row.get("sessionID") == session
                   and row.get("daemon") == daemon and row.get("state") == "claimed"]
        if len(leaders) == 1:
            return leaders[0]
    except (OSError, KeyError, ValueError, TypeError, subprocess.SubprocessError):
        pass
    raise ProjectError("Cannot verify active pane ownership. Keep the Mac awake.")


def _hooks(folder, table):
    for path in (folder / "items").glob("*.json"):
        item = _read(path)
        expires = item.get("expires_at")
        if isinstance(expires, (int, float)) and expires < time.time():
            continue
        owner = item.get("owner")
        if isinstance(owner, dict):
            pid = owner.get("pid")
            if type(pid) is int and pid > 1 and isinstance(owner.get("lstart"), str) and owner["lstart"].strip():
                if pid not in table or table[pid][2].split() != owner["lstart"].split():
                    continue
                yield dict(pid=pid, lstart=owner["lstart"], kind="unknown")
                continue
        yield dict(pid=0, lstart="", kind="unknown")


def _descendants(leader, table):
    children = {}
    for pid, (parent, *_) in table.items():
        children.setdefault(parent, []).append(pid)
    queue = [leader]
    descendants = set()
    while queue:
        for child in children.get(queue.pop(), []):
            if child not in descendants:
                queue.append(child)
                descendants.add(child)
    return descendants


def _infrastructure(pid, exe):
    if exe in ("codex-code-mode-host", "codex-exec-server", "agtermctl", "chrome-devtools-mcp"):
        return True
    if re.fullmatch(r"npm exec (?:chrome-devtools-mcp(?:@\S+)?(?: --[\w-]+)*|"
                    r"shadcn(?:-vue)?(?:@\S+)? mcp|@mobilenext/mobile-mcp(?:@\S+)?)", exe):
        return True
    if re.fullmatch(r"php[.0-9]*", exe, re.I):
        return bool(re.fullmatch(r"\S+ (?:\S+/)?artisan boost:mcp", _command(pid)))
    if not re.fullmatch("python[.0-9]*|node|npm|npx|uvx", exe, re.I):
        return False
    cmd = _command(pid)
    if exe == "node":
        return bool(re.fullmatch(
            r"\S+ \S*/(?:(?:shadcn(?:-vue)?/dist/index\.js|node_modules/\.bin/shadcn(?:-vue)?) mcp|"
            r"(?:chrome-devtools-mcp/(?:build/src/(?:index|bin/chrome-devtools-mcp)|"
            r"out/Default/gen/src/(?:bin/chrome-devtools-mcp|telemetry/watchdog/main))\.js|"
            r"node_modules/\.bin/chrome-devtools-mcp)(?: .*)?|"
            r"agentic-devkit/adapters/_lib/mcp-sse\.mjs https?://127\.0\.0\.1:\d+/\S*|"
            r"(?:@mobilenext/mobile-mcp/lib/index\.js|node_modules/\.bin/mcp-server-mobile))", cmd))
    if re.match(r"\S+ -(?:c|m)(?: |$)", cmd):
        return False
    return bool(re.search(r"/(?:lazy_browser[-\w]*\.py|quotio-statusline\.py|devkit-projects mcp|"
                          r"agterm-harness-hook\.py|mailbox-chat\.py (?:claude|agy|codex|copilot)-hook|"
                          r"chrome-devtools-mcp(?:/build/src/index\.js)?)(?: |$)", cmd))


def _target(pid, table):
    return dict(target=pid, target_lstart=table[pid][2])


def benchmark_pid(job):
    pid = job.get("target")
    if job.get("kind") not in ("pid", "runner") or not pid:
        return None
    info = _processes().get(pid)
    if not info or info[2] != job.get("target_lstart") or Path(info[3]).name != "node":
        return None
    if re.search(r"(?:^| )(?:[^ ]*/)?run-blackbox-benchmark\.js(?: |$)", _command(pid)):
        return pid
    return None


def inventory(session, pane):
    if any(not value or value in (".", "..") or not re.fullmatch(r"[\w.-]+", value, re.ASCII)
           for value in (session, pane)):
        raise ProjectError("Invalid watcher pane")
    leader = _leader(session, pane)
    table = _processes()
    if leader not in table:
        raise ProjectError("The local pane changed. Keep the Mac awake.")
    local = _descendants(leader, table)
    if Path(table[leader][3]).name.lstrip("-") not in (*AGENTS, "zsh", "bash", "sh", "fish", "login"):
        local.add(leader)
    state = STATE_ROOT / session
    jobs = [*_hooks(state, table), *_hooks(state / "panes" / pane, table), *_delivery_monitors(session, pane)]
    covered = set()
    for path in (ACTIVE_ROOT / session).glob("*.json"):
        record = _read(path)
        if record.get("pane_id") and record["pane_id"] != pane:
            continue
        pid, start = record.get("pid"), record.get("lstart")
        if (type(pid) is not int or pid <= 1 or not isinstance(start, str) or not start
                or path.name != f"{pid}.json"):
            jobs.append(dict(pid=0, lstart="", kind="unknown"))
            continue
        if pid not in table or table[pid][2] != start:
            continue
        job = dict(pid=pid, lstart=start, kind="unknown")
        worker = _worker(pid, record, table)
        if record.get("pane_id") == pane or worker.get("target") in local:
            job.update(worker)
            if record.get("log"):
                job["log"] = record["log"]
            if worker.get("target") in table:
                job.update(_target(worker["target"], table))
                covered.add(worker["target"])
            elif worker.get("kind") == "runner":
                children = [child for child in table if table[child][0] == pid]
                if len(children) == 1:
                    job.update(_target(children[0], table))
            if (job.get("target") and record.get("drain_target") == job["target"]
                    and record.get("drain_lstart") == job.get("target_lstart") and record.get("pane_id") == pane):
                job.update(drain_session=session, drain_pane=pane)
        jobs.append(job)
    for pid in local - covered:
        parent, _, start, command = table[pid]
        exe = command if command.startswith("npm exec ") else Path(command).name.lstrip("-")
        if parent == leader and exe in AGENTS:
            continue
        if _infrastructure(pid, exe):
            continue
        jobs.append(dict(kind="runner", pid=pid, lstart=start, **_target(pid, table)))
    return sorted(jobs, key=lambda item: (item["pid"], item["kind"]))


def mailbox_busy(pane):
    """Return True when a live mailbox-chat receiver marks `pane` busy."""
    if not pane or not re.fullmatch(r"[\w.-]+", pane, re.ASCII):
        return False
    table = None
    for prefix in ("claude", "agy"):
        busy_file = MAILBOX_STATE / f"{prefix}-{pane}.busy"
        if not busy_file.exists() or busy_file.is_symlink():
            continue
        record = _read(MAILBOX_STATE / f"{prefix}-{pane}.json")
        pid = record.get("pid")
        if type(pid) is not int or pid <= 1:
            continue
        if table is None:
            table = _processes()
        if pid in table:
            return True
    return False


def local_drain_eligible(path, pid):
    """Verify Lineika benchmark drain eligibility strictly locally (no SSH)."""
    root = Path(handoff._git(path, "rev-parse", "--show-toplevel")).resolve()
    head = handoff._git(root, "rev-parse", "HEAD")
    dirty = handoff._git(root, "status", "--porcelain=v1", "--untracked-files=normal")
    if dirty:
        raise ProjectError("Drain requires a clean local Lineika checkout.")
    folder, nonce = checkpoint.active(root, head, pid)
    return root, head, folder, nonce


def stoppable_jobs(session, pane, *, protected_pids=()):
    """Build a positive ownership list of uniquely pane-owned non-agent jobs safe to stop.

    Never includes pid<=1, pid=0 sentinels, external --watch-pid targets, detached watchers,
    GitHub gh-run-watch workers/children, pane leaders, direct agents, or MCP infrastructure.
    """
    if any(not value or value in (".", "..") or not re.fullmatch(r"[\w.-]+", value, re.ASCII)
           for value in (session, pane)):
        raise ProjectError("Invalid watcher pane")
    leader = _leader(session, pane)
    table = _processes()
    if leader not in table:
        raise ProjectError("The local pane changed. Keep the Mac awake.")
    local = _descendants(leader, table)
    protected = {leader, os.getpid(), *protected_pids}
    for job in inventory(session, pane):
        if job.get("kind") == "github":
            protected.add(job["pid"])
            if job.get("child"):
                protected.add(job["child"])
            protected.update(_descendants(job["pid"], table))
        elif job.get("kind") == "delivery_monitor" and job.get("pid"):
            protected.add(job["pid"])
            protected.update(_descendants(job["pid"], table))
    results = []
    for pid in sorted(local):
        if pid <= 1 or pid in protected:
            continue
        parent, pgid, start, command = table[pid]
        exe = command if command.startswith("npm exec ") else Path(command).name.lstrip("-")
        if parent == leader and exe in AGENTS:
            continue
        if _infrastructure(pid, exe):
            continue
        results.append(dict(
            pid=pid, ppid=parent, pgid=pgid, lstart=start, exe=exe,
            label=f"PID {pid}: {Path(exe).name}",
        ))
    return results


def stop_local(session, pane, *, agent=None, interrupt_agent=False, protected_pids=(),
               term_seconds=5.0, interrupt_seconds=8.0):
    """Stop verified pane-owned non-agent jobs (SIGTERM->SIGKILL) and optionally SIGINT a pinned agent."""
    leader = _leader(session, pane)
    targets = stoppable_jobs(session, pane, protected_pids=protected_pids)
    if targets:
        table = _processes()
        local = _descendants(leader, table)
        validated = {}
        for item in targets:
            pid = item["pid"]
            info = table.get(pid)
            if not info or pid <= 1 or pid not in local or info[2] != item["lstart"]:
                continue
            validated[pid] = (info[1], info[2], info[3])
        pgid_members = {}
        for pid, (_, pgid, *_) in table.items():
            pgid_members.setdefault(pgid, set()).add(pid)
        signaled_pgids = set()
        for pid, (pgid, _, _) in validated.items():
            if pgid > 1 and pgid not in signaled_pgids and pgid_members.get(pgid) and pgid_members[pgid] <= set(validated):
                try:
                    os.killpg(pgid, signal.SIGTERM)
                except (ProcessLookupError, PermissionError):
                    pass
                signaled_pgids.add(pgid)
            elif pgid not in signaled_pgids:
                try:
                    os.kill(pid, signal.SIGTERM)
                except (ProcessLookupError, PermissionError):
                    pass
        deadline = time.monotonic() + term_seconds
        survivors = dict(validated)
        while survivors and time.monotonic() < deadline:
            table = _processes()
            survivors = {
                pid: meta for pid, meta in survivors.items()
                if pid in table and table[pid][2] == meta[1]
            }
            if survivors:
                time.sleep(0.2)
        if survivors:
            table = _processes()
            for pid, (_, start, exe) in survivors.items():
                info = table.get(pid)
                if info and info[2] == start and info[3] == exe:
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except (ProcessLookupError, PermissionError):
                        pass
            time.sleep(0.2)
    interrupted = False
    if interrupt_agent and agent and type(agent.get("pid")) is int and agent["pid"] > 1:
        table = _processes()
        info = table.get(agent["pid"])
        if info and info[2] == agent.get("start"):
            try:
                os.kill(agent["pid"], signal.SIGINT)
                interrupted = True
            except (ProcessLookupError, PermissionError):
                pass
            if interrupted and interrupt_seconds > 0:
                time.sleep(min(1.0, interrupt_seconds))
    return dict(stopped=[item["pid"] for item in targets], interrupted=interrupted)


def expect_drain(job, run_folder, nonce):
    target = benchmark_pid(job)
    if not target or not re.fullmatch("[a-f0-9]{32}", nonce):
        raise ProjectError("Benchmark identity changed before drain")
    if job["pid"] == target:
        return
    session, pane = job.get("drain_session"), job.get("drain_pane")
    if not session or not pane or job not in inventory(session, pane):
        raise ProjectError("This Mac watcher cannot acknowledge a drain. Wait for normal completion.")
    folder = Path(run_folder).resolve(strict=True)
    count = len(checkpoint._validate(folder, nonce))
    if (folder / f"handoff-drained-{nonce}.json").exists():
        raise ProjectError("Benchmark drain requires a fresh acknowledgement")
    marker = ACTIVE_ROOT / session / f"{job['pid']}.drain"
    with tempfile.NamedTemporaryFile(mode="w", dir=marker.parent, delete=False) as file:
        tmp = Path(file.name)
        json.dump(dict(pid=target, target_lstart=job["target_lstart"], worker_start=job["lstart"],
                       folder=str(folder), nonce=nonce, planned=count), file)
    try:
        tmp.replace(marker)
    finally:
        tmp.unlink(missing_ok=True)


def github_retired(session, pane, job):
    """Return True only when a signalled GitHub watcher worker, child, and marker are all gone."""
    if not isinstance(job, dict) or job.get("kind") != "github":
        return False
    pid = job.get("pid")
    child = job.get("child")
    if job in inventory(session, pane):
        return False
    table = _processes()
    return (pid not in table and child not in table
            and not (ACTIVE_ROOT / session / f"{pid}.json").exists())


def cancel_github(session, pane, job):
    if job.get("kind") != "github" or job not in inventory(session, pane):
        return False
    pid = job["pid"]
    if _ps("-p", str(pid), "-o", "lstart=") != job["lstart"]:
        return False
    try:
        os.kill(pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return False
    deadline = time.monotonic() + STOP_SECONDS
    while time.monotonic() < deadline:
        table = _processes()
        if (pid not in table and job["child"] not in table
                and not (ACTIVE_ROOT / session / f"{pid}.json").exists()):
            return True
        time.sleep(0.2)
    return False
