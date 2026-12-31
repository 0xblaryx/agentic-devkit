import json
import os
import re
import subprocess
import time

from . import config, services, state


def _idle_path(project):
    return state.STATE_PATH / f".idle-{project['id']}"


def _idle_read(project):
    try:
        record = json.loads(_idle_path(project).read_text())
        return record if isinstance(record, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


def _idle_write(project, record):
    path = _idle_path(project)
    path.touch(mode=0o600, exist_ok=True)
    state._atomic_write(path, json.dumps(record).encode())


def _idle_services(project):
    active_mode, _ = state._active_mode_and_generation(project)
    if active_mode and active_mode in project.get("modes", {}):
        return project["modes"][active_mode]["services"]
    return project["services"]


def _idle_owners(project):
    return [state._owned(project, s) for s in _idle_services(project)]


def _touch_idle(project, hold=False):
    if not project.get("idle_minutes"):
        return
    now = time.time()
    owners = _idle_owners(project)
    previous = _idle_read(project)
    until = previous.get("until", 0) if previous.get("owners") == owners else 0
    record = dict(owners=owners, last=now, sample=now, until=max(until, now + 8 * 3600 if hold else 0))
    _idle_write(project, record)
    return record["until"]


def keep_alive(project):
    with state._locked(project):
        owners = _idle_owners(project)
        if not project.get("idle_minutes") or not owners or not all(owners):
            raise config.ProjectError("Requires a running project with idle shutdown enabled")
        return {"hold_until_epoch": _touch_idle(project, hold=True)}


def _idle_activity(project, previous):
    active_services = _idle_services(project)
    ports = {port for s in active_services for port in s.get("ports", [])}
    if not ports:
        return True
    result = subprocess.run(["ss", "-Htnp", "state", "established"], capture_output=True, text=True, timeout=3, check=True)
    peers = {}
    for line in result.stdout.splitlines():
        fields = line.split()
        peers[fields[2], fields[3]] = re.findall(r"pid=(\d+)", line)
    owners = _idle_owners(project)
    groups = {owner["pid"] for owner in owners if owner}
    for local, remote in peers:
        if int(local.rsplit(":", 1)[1]) in ports:
            clients = peers.get((remote, local))
            if not clients or any(os.getpgid(int(pid)) not in groups for pid in clients):
                return True
    for service, owner in zip(active_services, owners):
        log = state.STATE_PATH / f"{project['id']}-{service['id']}.log"
        if owner and log.stat().st_mtime >= previous:
            return True
    return False


def idle_sweep(projects):
    report = {}
    for project in projects:
        if not project.get("idle_minutes") or not project["services"]:
            continue
        with state._try_locked(project) as acquired:
            if not acquired:
                continue
            if state._active_build(project):
                continue
            owners = _idle_owners(project)
            if not any(owners):
                continue
            record = _idle_read(project)
            now = time.time()
            try:
                if (record.get("owners") != owners or not 0 <= now - record["sample"] <= 180
                        or _idle_activity(project, record["sample"])):
                    _touch_idle(project)
                    continue
                record["sample"] = now
                _idle_write(project, record)
                due = max(record["last"] + project["idle_minutes"] * 60, record["until"])
            except (OSError, ValueError, KeyError, IndexError, TypeError, subprocess.SubprocessError):
                _touch_idle(project)
                report[project["id"]] = "activity unknown"
                continue
            if now >= due + 600 and _idle_owners(project) == owners:
                services._stop_locked(project)
                report[project["id"]] = "stopped"
            elif now >= due:
                report[project["id"]] = "grace"
    return report
