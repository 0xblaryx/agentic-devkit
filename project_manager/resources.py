import subprocess
import time
from pathlib import Path


ROOT = Path("/sys/fs/cgroup")
MIB = 1024 ** 2


def _values(path):
    return {key: int(value) for key, value in (line.split() for line in path.read_text().splitlines())}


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


def decision(sample, guard, pending):
    required = sum(s.get("startup_mib", 256) for s in pending) + guard["reserve_mib"] + sample.get("reserved_mib", 0)
    reasons = []
    if sample["available_mib"] < required:
        reasons.append(f"need {required} MiB including reserve, {sample['available_mib']} MiB available")
    if sample["high_delta"] or sample["psi_some_avg10"] >= 5:
        reasons.append("memory pressure")
    if not sample["active"] or sample["systemctl_ms"] >= 1500:
        reasons.append(f"{guard['unit']} inactive or slow")
    return dict(allowed=not pending or not reasons, required_mib=required if pending else 0,
                reasons=reasons if pending else [])


def wrap(argv):
    return ["systemd-run", "--user", "--scope", "--quiet", "--collect", "--slice=devkit-serve.slice",
            "-p", "CPUWeight=50", "-p", "MemoryAccounting=yes", "--", *argv]
