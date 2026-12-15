import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
from typing import NamedTuple


class Process(NamedTuple):
    pid: int
    parent: int
    started: str
    command: str


CHROME_EXECUTABLES = {"Google Chrome", "Chromium", "chrome", "chromium", "google-chrome", "chrome-headless-shell"}
SHARED_BROWSER_FLAGS = (
    "--autoConnect",
    "--auto-connect",
    "--browserUrl",
    "--browser-url",
    "--wsEndpoint",
    "--ws-endpoint",
    "--userDataDir",
    "--user-data-dir",
)
SHARED_BROWSER_PREFIXES = tuple(f"{flag}=" for flag in SHARED_BROWSER_FLAGS)


def process_table():
    output = subprocess.check_output(["ps", "-ww", "-axo", "pid=,ppid=,lstart=,command="], text=True, errors="replace")
    processes = {}
    for line in output.splitlines():
        parts = line.split(maxsplit=7)
        if len(parts) == 8:
            pid, parent = map(int, parts[:2])
            processes[pid] = Process(pid, parent, " ".join(parts[2:7]), parts[7].rstrip())
    return processes


def read_payload():
    if sys.stdin.isatty():
        return {}
    raw = sys.stdin.read().strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def should_cleanup(payload):
    if not isinstance(payload, dict):
        return True
    if payload.get("hook_event_name") == "SubagentStop":
        return False
    if payload.get("agent_id") or payload.get("agent_transcript_path"):
        return False
    if "transcript_path" in payload and payload["transcript_path"] is None:
        return False
    return True


def terminal_owner(processes, hook_pid):
    current = processes.get(hook_pid)
    while current and current.parent != current.pid:
        args = current.command.split()
        name = Path(args[0]).name
        if name in {"codex", "claude", "grok"} and {"app-server", "mcp-server", "acp"}.intersection(args[1:]):
            return None
        if name == "codex":
            if len(args) > 1 and (args[1] == "exec" or "--no-daemon" in args[1:]):
                return current
            return None
        if name in {"claude", "grok"}:
            return current
        current = processes.get(current.parent)
    return None


def is_isolated_mcp_launcher(command):
    tokens = command.split()
    has_server = any(
        token == "chrome-devtools-mcp"
        or token.startswith("chrome-devtools-mcp@")
        or token.endswith(("/chrome-devtools-mcp", "/chrome-devtools-mcp.js"))
        for token in tokens
    )
    if not has_server:
        return False
    if ("--isolated" not in tokens and "--isolated=true" not in tokens) or "--isolated=false" in tokens:
        return False
    return not any(token in SHARED_BROWSER_FLAGS or token.startswith(SHARED_BROWSER_PREFIXES) for token in tokens)


def owned_browsers(processes, hook_pid, temp):
    owner = terminal_owner(processes, hook_pid)
    if owner is None:
        return []
    paths = "|".join(re.escape(path) for path in {str(temp), str(temp.resolve())})
    profile = rf" --user-data-dir=(?:{paths})/puppeteer_dev_chrome_profile-[A-Za-z0-9]+(?: |$)"
    launchers = [
        process for process in processes.values()
        if process.parent == owner.pid and is_isolated_mcp_launcher(process.command)
    ]
    found = {}
    for launcher in launchers:
        servers = [
            process for process in processes.values()
            if process.parent == launcher.pid
            and (process.command == "chrome-devtools-mcp" or is_isolated_mcp_launcher(process.command))
        ]
        for server in (*servers, launcher):
            for browser in processes.values():
                if (
                    browser.parent == server.pid
                    and " --type=" not in browser.command
                    and re.search(r" --remote-debugging-pipe(?: |$)", browser.command)
                    and re.search(profile, browser.command)
                ):
                    found[browser.pid] = (owner, launcher, server, browser)
    return [found[pid] for pid in sorted(found)]


def cleanup():
    if not should_cleanup(read_payload()):
        return
    hook_pid = os.getpid()
    temp = Path(tempfile.gettempdir())
    targets = owned_browsers(process_table(), hook_pid, temp)
    if not targets:
        return
    verified = []
    for target in targets:
        browser = target[-1]
        try:
            executable = subprocess.check_output(["ps", "-p", str(browser.pid), "-o", "comm="], text=True).strip()
        except subprocess.CalledProcessError:
            continue
        if Path(executable).name in CHROME_EXECUTABLES:
            verified.append(target)
    if not verified:
        return
    current = set(owned_browsers(process_table(), hook_pid, temp))
    for target in verified:
        if target not in current:
            continue
        try:
            os.kill(target[-1].pid, signal.SIGTERM)
        except OSError:
            pass


if __name__ == "__main__":
    try:
        cleanup()
    except (OSError, subprocess.CalledProcessError):
        pass
