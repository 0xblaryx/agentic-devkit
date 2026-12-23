import json
import os
import re
import subprocess

from . import core, payload


BASE = "apps/api/.local/benchmarks/blackbox-acceptance"
RUN = re.compile(r"bb-[0-9T.Z-]+-([1-9][0-9]{0,8})")
CASE = re.compile(r"cases/[A-Za-z0-9_-]+\.json")


def _alive(pid):
    if type(pid) is not int or pid <= 1 or pid > 2147483647:
        raise core.ProjectError("Invalid benchmark PID")
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError as exc:
        raise core.ProjectError("Cannot verify benchmark owner") from exc


def _json(path):
    if path.is_symlink() or not path.is_file():
        raise core.ProjectError("Missing or unsafe benchmark metadata")
    try:
        value = json.loads(payload._read(path)[1])
    except (ValueError, OSError) as exc:
        raise core.ProjectError("Cannot read benchmark metadata") from exc
    if not isinstance(value, dict):
        raise core.ProjectError("Invalid benchmark metadata")
    return value


def _validate(folder, nonce):
    if (not isinstance(nonce, str) or not re.fullmatch("[a-f0-9]{32}", nonce)
            or not RUN.fullmatch(folder.name) or not re.fullmatch("[a-f0-9]{40}|[a-f0-9]{64}", folder.parent.name)
            or not folder.parent.parent.as_posix().endswith("/" + BASE)
            or folder.resolve() != folder or not folder.is_dir()):
        raise core.ProjectError("Unsafe benchmark drain path")
    manifest = _json(folder / "run-manifest.json")
    planned = manifest.get("plannedObligations")
    if (manifest.get("gitSha") != folder.parent.name or manifest.get("dirty") is not False
            or manifest.get("schemaVersion") != 2 or not isinstance(planned, list) or not planned
            or not all(isinstance(key, str) for key in planned) or len(set(planned)) != len(planned)):
        raise core.ProjectError("Benchmark requires a valid plan at the original clean commit")
    return planned


def _marker(folder):
    path = folder / "handoff-active.json"
    return _json(path) if path.exists() or path.is_symlink() else None


def active(root, head, pid):
    root = root.resolve()
    if (not _alive(pid) or payload._ref(root, "rev-parse", "HEAD") != head
            or payload._git(root, "status", "--porcelain", "--untracked-files=all")):
        raise core.ProjectError("Drain requires a live benchmark in its original clean checkout")
    matches = []
    for name in choices(root, head):
        folder = root / BASE / head / name
        marker = _marker(folder)
        if marker is not None and marker.get("pid") == pid:
            nonce = marker.get("nonce")
            _validate(folder, nonce)
            gate = folder / ("handoff-open-" + nonce)
            pending = folder / ("handoff-drain-" + nonce)
            if not gate.exists() and not pending.exists():
                raise core.ProjectError("Benchmark cannot pause in this mode or has finished scheduling.")
            _request_file(gate if gate.exists() else pending)
            matches.append((folder, nonce))
    if len(matches) != 1:
        raise core.ProjectError("Cannot identify one cooperative benchmark. Older runners must finish locally.")
    return matches[0]


def _request_file(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size != 0:
        raise core.ProjectError("Missing or unsafe benchmark drain request")


def request(folder, pid, nonce):
    _validate(folder, nonce)
    identity = dict(pid=pid, nonce=nonce)
    if not _alive(pid) or _marker(folder) != identity:
        raise core.ProjectError("Benchmark owner changed before drain")
    path = folder / ("handoff-drain-" + nonce)
    gate = folder / ("handoff-open-" + nonce)
    if path.exists() or path.is_symlink():
        if gate.exists():
            raise core.ProjectError("Conflicting drain markers")
    else:
        _request_file(gate)
        try:
            gate.rename(path)
        except FileNotFoundError as exc:
            if not path.exists():
                raise core.ProjectError("Benchmark finished scheduling before the request") from exc
    _request_file(path)
    marker = _marker(folder)
    if marker != identity and not (marker is None and (folder / f"handoff-drained-{nonce}.json").is_file()):
        raise core.ProjectError("Benchmark owner changed during drain")


def _ack(folder, nonce):
    planned = _validate(folder, nonce)
    _request_file(folder / ("handoff-drain-" + nonce))
    value = _json(folder / f"handoff-drained-{nonce}.json")
    completed, remaining = value.get("completed"), value.get("remaining")
    if (value.get("nonce") != nonce or type(value.get("pid")) is not int or value["pid"] <= 1
            or type(completed) is not int or completed < 0 or type(remaining) is not int or remaining < 0
            or completed + remaining != len(planned)):
        raise core.ProjectError("Invalid benchmark acknowledgement")
    return value


def drained(folder, pid, nonce):
    _validate(folder, nonce)
    _request_file(folder / ("handoff-drain-" + nonce))
    alive = _alive(pid)
    marker = _marker(folder)
    if marker is not None and marker != dict(pid=pid, nonce=nonce):
        raise core.ProjectError("Benchmark owner changed while draining")
    if alive:
        return False
    if marker is not None:
        raise core.ProjectError("Benchmark exited without releasing its claim")
    value = _ack(folder, nonce)
    cases = folder / "cases"
    if (value["pid"] != pid or cases.is_symlink() or not cases.is_dir()
            or value["completed"] != len(list(cases.glob("*.json")))):
        raise core.ProjectError("Benchmark drain acknowledgement does not match saved cases")
    return True


def _stopped(folder):
    if _marker(folder) is not None:
        raise core.ProjectError("Benchmark still holds the active claim")
    requests = {p.name.removeprefix("handoff-drain-") for p in folder.glob("handoff-drain-*")}
    acks = {p.name.removeprefix("handoff-drained-").removesuffix(".json")
            for p in folder.glob("handoff-drained-*.json")}
    if requests != acks:
        raise core.ProjectError("Benchmark drain was not acknowledged")
    if not requests:
        return None
    latest = max((_ack(folder, token) for token in requests), key=lambda value: value["completed"])
    if _alive(latest["pid"]):
        raise core.ProjectError("Benchmark process still running")
    return latest["completed"]


def running(name):
    try:
        os.kill(int(RUN.fullmatch(name)[1]), 0)
        return True
    except ProcessLookupError:
        pass
    except PermissionError:
        return True
    try:
        commands = subprocess.check_output(["/bin/ps", "-ww", "-U", str(os.getuid()), "-o", "command="],
                                           timeout=5)
    except subprocess.SubprocessError as exc:
        raise core.ProjectError("Cannot verify benchmark is stopped") from exc
    return b"run-blackbox-benchmark.js" in commands


def choices(root, head):
    folder = payload._path(root, f"{BASE}/{head}")
    if folder.is_symlink() or not folder.is_dir():
        return []
    return sorted((p.name for p in folder.iterdir() if RUN.fullmatch(p.name) and p.is_dir()
                   and not p.is_symlink() and (p / "run-manifest.json").is_file()), reverse=True)


def capture(root, head, name, directory=None):
    if not RUN.fullmatch(name) or name not in choices(root, head):
        raise core.ProjectError("Choose a Lineika run from this commit")
    if running(name):
        raise core.ProjectError("A benchmark may still be running. Wait for it to stop before copying results.")
    folder = root / BASE / head / name
    completed = _stopped(folder)
    cases = folder / "cases"
    if cases.is_symlink() or not cases.is_dir():
        raise core.ProjectError("Missing benchmark cases directory")
    paths = [folder / "run-manifest.json", *sorted(cases.glob("*.json"))]
    if len(paths) < 2:
        raise core.ProjectError("No completed cases to transfer")
    seen = set()
    files = {}
    size = 0
    for index, path in enumerate(paths):
        relative = str(path.relative_to(folder))
        if path.is_symlink() or not path.is_file() or (index and not CASE.fullmatch(relative)):
            raise core.ProjectError("Unexpected benchmark file")
        _, data = payload._read(path)
        size += len(data)
        if size > payload.MAX_TOTAL:
            raise core.ProjectError("Benchmark checkpoint exceeds 128 MiB")
        value = json.loads(data)
        if not isinstance(value, dict):
            raise core.ProjectError("Invalid benchmark data")
        if not index:
            if value.get("schemaVersion") != 2 or value.get("gitSha") != head or value.get("dirty") is not False:
                raise core.ProjectError("Benchmark requires the original clean commit")
        elif not value.get("scenarioId") or not value.get("status"):
            raise core.ProjectError("Unexpected benchmark case")
        if completed is not None:
            if index == 0:
                planned = set(value["plannedObligations"])
            else:
                obligation = f"{value.get('arm')}::{value['scenarioId']}"
                if obligation not in planned or obligation in seen:
                    raise core.ProjectError("Unexpected or duplicate benchmark case")
                seen.add(obligation)
        files[relative] = payload._hash(data)
        if directory:
            (directory / f"checkpoint-{index}").write_bytes(data)
    if completed != _stopped(folder) or (completed is not None and len(seen) != completed):
        raise core.ProjectError("Benchmark cases changed or drain count mismatch")
    return dict(name=name, files=files)


def restore(directory, target, record):
    target.mkdir(mode=0o700)
    (target / "cases").mkdir(mode=0o700)
    for index, (relative, digest) in enumerate(record["files"].items()):
        if relative != "run-manifest.json" and not CASE.fullmatch(relative):
            raise core.ProjectError("Invalid checkpoint path")
        path = directory / f"checkpoint-{index}"
        if payload._checksum(path) != digest:
            raise core.ProjectError("Checkpoint checksum mismatch")
        with (target / relative).open("xb") as output:
            output.write(path.read_bytes())
        path.unlink()
    verify(target, record)


def verify(target, record):
    for relative, digest in record["files"].items():
        if payload._checksum(payload._path(target, relative)) != digest:
            raise core.ProjectError("Remote checkpoint changed")
