import re
import secrets
import subprocess
import time
from pathlib import Path


ROOT = Path("/sys/fs/cgroup")
MIB = 1024 ** 2
UNIT_CHAR = re.compile(r"[^A-Za-z0-9_-]+")


def _values(path):
    return {key: int(value) for key, value in (line.split() for line in path.read_text().splitlines())}


def scope_unit(project_id, service_id):
    slug = UNIT_CHAR.sub("-", f"{project_id}-{service_id}").strip("-")[:48] or "service"
    unit = f"devkit-{slug}-{secrets.token_hex(3)}"
    return unit, f"{unit}.scope"


def scope_state(scope):
    if not scope:
        return "inactive"
    try:
        probe = subprocess.run(["systemctl", "--user", "show", scope, "-p", "ActiveState", "-p", "LoadState"],
                               capture_output=True, text=True, timeout=3, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    if probe.returncode != 0:
        return "unknown"
    fields = dict(line.split("=", 1) for line in probe.stdout.splitlines() if "=" in line)
    active = fields.get("ActiveState", "")
    load = fields.get("LoadState", "")
    if active in ("active", "activating", "deactivating", "reloading"):
        return "active"
    if load == "not-found" or active in ("inactive", "failed"):
        return "inactive"
    return "unknown"


def scope_active(scope):
    return scope_state(scope) != "inactive"


def stop_scope(scope, timeout=8):
    if not scope:
        return True
    if scope_state(scope) == "inactive":
        return True
    try:
        subprocess.run(["systemctl", "--user", "stop", scope], capture_output=True, text=True, timeout=max(3, int(timeout)), check=False)
    except (OSError, subprocess.TimeoutExpired):
        pass
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if scope_state(scope) == "inactive":
            return True
        time.sleep(0.2)
    try:
        subprocess.run(["systemctl", "--user", "kill", "-s", "SIGKILL", scope], capture_output=True, text=True, timeout=3, check=False)
    except (OSError, subprocess.TimeoutExpired):
        pass
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        if scope_state(scope) == "inactive":
            return True
        time.sleep(0.2)
    return scope_state(scope) == "inactive"


def snapshot(guard):
    before = _values(ROOT / "memory.events")
    started = time.monotonic()
    try:
        probe = subprocess.run(["systemctl", "show", guard["unit"], "-p", "ActiveState", "-p", "NRestarts"],
                               capture_output=True, text=True, timeout=2)
        unit = dict(line.split("=", 1) for line in probe.stdout.splitlines() if "=" in line)
    except subprocess.TimeoutExpired:
        unit = {}
    elapsed = round((time.monotonic() - started) * 1000)
    time.sleep(0.25)
    events = _values(ROOT / "memory.events")
    stats = _values(ROOT / "memory.stat")
    current = int((ROOT / "memory.current").read_text())
    limits = [(ROOT / name).read_text().strip() for name in ("memory.high", "memory.max")]
    ceiling = min([guard["budget_mib"] * MIB] + [int(x) for x in limits if x != "max"])
    clean = max(0, stats["inactive_file"] - stats["file_dirty"] - stats["file_writeback"])
    pressure = (ROOT / "memory.pressure").read_text().splitlines()
    some = next(line for line in pressure if line.startswith("some "))
    return dict(current_mib=current // MIB, ceiling_mib=ceiling // MIB, anon_mib=stats["anon"] // MIB,
                available_mib=(ceiling - current + clean * 3 // 4) // MIB,
                events=events, high_delta=events["high"] - before["high"],
                psi_some_avg10=float(some.split()[1].split("=")[1]), systemctl_ms=elapsed,
                active=unit.get("ActiveState") == "active", restarts=unit.get("NRestarts"))


def scope_anon(pid):
    group = Path(f"/proc/{pid}/cgroup").read_text().strip().removeprefix("0::/")
    if "/devkit-serve.slice/" not in group or not group.endswith(".scope"):
        return 0
    return _values(ROOT / group / "memory.stat")["anon"] // MIB


def decision(sample, guard, pending, *, demand_mib=None):
    has_work = bool(pending) or (demand_mib is not None and demand_mib > 0)
    base = demand_mib if demand_mib is not None else sum(s.get("startup_mib", 256) for s in pending)
    required = base + guard["reserve_mib"] + sample.get("reserved_mib", 0)
    reasons = []
    if has_work:
        if sample["available_mib"] < required:
            reasons.append(f"need {required} MiB including reserve, {sample['available_mib']} MiB available")
        if sample["high_delta"] or sample["psi_some_avg10"] >= 5:
            reasons.append("memory pressure")
        if not sample["active"] or sample["systemctl_ms"] >= 1500:
            reasons.append(f"{guard['unit']} inactive or slow")
    return dict(allowed=not has_work or not reasons, required_mib=required if has_work else 0,
                reasons=reasons if has_work else [])


def wrap(argv, *, memory_max_mib=None, unit=None, runtime_max_sec=None):
    cmd = ["systemd-run", "--user", "--scope", "--quiet", "--collect", "--slice=devkit-serve.slice",
           "-p", "CPUWeight=50", "-p", "MemoryAccounting=yes", "-p", "OOMPolicy=stop"]
    if unit:
        cmd.append(f"--unit={unit}")
    if memory_max_mib is not None:
        cmd.extend(["-p", f"MemoryMax={memory_max_mib}M"])
    if runtime_max_sec is not None:
        cmd.extend(["-p", f"RuntimeMaxSec={runtime_max_sec}"])
    return [*cmd, "--", *argv]
