import contextlib
import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from . import config, resources


STATE_PATH = config._safe_expanduser(os.environ.get("DEVKIT_PROJECTS_STATE_DIR") or (config._safe_expanduser(os.environ.get("XDG_STATE_HOME", "~/.local/state")) / "agentic-devkit/projects"))


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


HTTP = build_opener(ProxyHandler({}), _NoRedirect)
SPAWNED = {}


def _state_file(project, service):
    return STATE_PATH / f"{project['id']}-{service['id']}.json"


def _build_log_path(project):
    return STATE_PATH / f".build-{project['id']}.log"


def _building_path(project):
    return STATE_PATH / f".building-{project['id']}.json"


def _stamp_path(project, mode):
    return STATE_PATH / f".stamp-{project['id']}-{mode}.json"


def _reap_spawned():
    for pid, proc in list(SPAWNED.items()):
        if proc.poll() is not None:
            SPAWNED.pop(pid, None)


def _atomic_write_new(path, data, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp = tempfile.mkstemp(prefix=".devkit-projects-", dir=path.parent)
    try:
        os.fchmod(descriptor, mode)
        with os.fdopen(descriptor, "wb") as handle:
            descriptor = None
            handle.write(data)
        os.replace(temp, path)
    finally:
        if descriptor is not None:
            os.close(descriptor)
        if os.path.exists(temp):
            os.unlink(temp)


def _atomic_write(path, data):
    descriptor, temp = tempfile.mkstemp(prefix=".devkit-projects-", dir=path.parent)
    try:
        os.fchmod(descriptor, path.stat().st_mode & 0o777)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def _atomic_copy_file(source, destination):
    src_fd = os.open(source, os.O_RDONLY)
    try:
        mode = os.fstat(src_fd).st_mode & 0o777
        with os.fdopen(src_fd, "rb") as handle:
            src_fd = None
            data = handle.read()
    finally:
        if src_fd is not None:
            os.close(src_fd)
    descriptor, temp = tempfile.mkstemp(prefix=".devkit-projects-", dir=destination.parent)
    try:
        os.fchmod(descriptor, mode)
        with os.fdopen(descriptor, "wb") as handle:
            descriptor = None
            handle.write(data)
        os.replace(temp, destination)
    finally:
        if descriptor is not None:
            os.close(descriptor)
        if os.path.exists(temp):
            os.unlink(temp)


@contextlib.contextmanager
def _locked(project):
    STATE_PATH.mkdir(parents=True, exist_ok=True)
    STATE_PATH.chmod(0o700)
    with (STATE_PATH / f"{project['id']}.lock").open("a+") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


@contextlib.contextmanager
def _try_locked(project):
    STATE_PATH.mkdir(parents=True, exist_ok=True)
    STATE_PATH.chmod(0o700)
    with (STATE_PATH / f"{project['id']}.lock").open("a+") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def _startup_lock(project):
    return _locked({"id": ".startup"}) if project.get("_guard") else contextlib.nullcontext()


def _birth(pid):
    result = subprocess.run(["ps", "-p", str(pid), "-o", "lstart="], capture_output=True, text=True, check=False)
    return result.stdout.strip() if result.returncode == 0 else ""


def _owned(project, service):
    _reap_spawned()
    try:
        record = json.loads(_state_file(project, service).read_text())
        if not isinstance(record, dict):
            return None
        if record.get("project") not in (None, project["id"]) or record.get("service") not in (None, service["id"]):
            return None
        pid = record["pid"]
        if _birth(pid) == record["birth"] and os.getpgid(pid) == pid:
            return record
        if record.get("scope") and resources.scope_active(record["scope"]):
            return dict(record, orphaned_scope=True)
    except (OSError, ValueError, KeyError, ProcessLookupError):
        pass
    return None


def _read_build_record(project):
    path = _building_path(project)
    try:
        record = json.loads(path.read_text())
        if isinstance(record, dict) and record.get("project") == project["id"]:
            return record
    except (OSError, ValueError):
        pass
    return None


def _active_build(project):
    record = _read_build_record(project)
    if not record:
        return None
    if record.get("phase") == "failed":
        if record.get("scope") and resources.scope_active(record["scope"]):
            return record
        return None
    pid = record.get("pid")
    if isinstance(pid, int) and record.get("birth") and _birth(pid) == record["birth"]:
        return record
    if record.get("scope") and resources.scope_active(record["scope"]):
        return record
    current = _read_build_record(project)
    if current and current.get("op_id") == record.get("op_id") and current.get("phase") != "failed":
        _building_path(project).unlink(missing_ok=True)
    return None


def _failed_build(project):
    record = _read_build_record(project)
    return record if record and record.get("phase") == "failed" else None


def _clear_build_record(project, op_id=None):
    if op_id is not None:
        current = _read_build_record(project)
        if current and current.get("op_id") != op_id:
            return
    _building_path(project).unlink(missing_ok=True)


def _record_build_failure(project, op_id, mode, error):
    if not op_id:
        return
    current = _read_build_record(project)
    if current and current.get("op_id") not in (None, op_id):
        return
    record = {"op_id": op_id, "project": project["id"], "mode": mode, "phase": "failed",
              "error": config.redact(str(error))[:600], "finished_at": time.time()}
    if current and current.get("scope") and resources.scope_active(current["scope"]):
        record["scope"] = current["scope"]
        record["pid"] = current.get("pid")
        record["birth"] = current.get("birth")
    _atomic_write_new(_building_path(project), json.dumps(record).encode(), 0o600)


def _active_mode_and_generation(project):
    owned = [record for service in config._all_services(project) if (record := _owned(project, service))]
    if not owned:
        return None, None
    chosen = next((s for s in owned if s.get("mode") not in (None, "dev")), owned[0])
    return chosen.get("mode", "dev"), chosen.get("generation")


def _project_is_busy(project):
    if _active_build(project):
        return True
    return any(_owned(project, service) for service in config._all_services(project))


def _port_busy(port):
    for host in ("127.0.0.1", "::1"):
        try:
            with socket.create_connection((host, port), timeout=0.15):
                return True
        except OSError:
            continue
    return False


def _managed_process(pid):
    try:
        group = os.getpgid(pid)
    except ProcessLookupError:
        return False
    for path in STATE_PATH.glob("*.json"):
        try:
            record = json.loads(path.read_text())
            if isinstance(record, dict) and record.get("pid") == group:
                return True
        except (OSError, ValueError):
            continue
    return False


def _port_listeners(port):
    lsof = shutil.which("lsof") or next((path for path in ("/usr/sbin/lsof", "/usr/bin/lsof") if Path(path).is_file()), None)
    if not lsof:
        return []
    try:
        result = subprocess.run([lsof, "-nP", "-a", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fpcun"], capture_output=True, text=True, timeout=3, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return []
    listeners = []
    current = None
    for line in result.stdout.splitlines():
        kind, value = line[:1], line[1:]
        if kind == "p":
            current = {"pid": int(value), "command": "process", "uid": None, "addresses": []} if value.isdigit() and int(value) > 0 else None
            if current:
                listeners.append(current)
        elif current and kind == "c":
            current["command"] = value
        elif current and kind == "u" and value.isdigit():
            current["uid"] = int(value)
        elif current and kind == "n":
            current["addresses"].append(value)
    found = []
    for item in listeners:
        if not any(address.rpartition(":")[0] in ("*", "0.0.0.0", "127.0.0.1", "[::]", "[::1]") and address.rpartition(":")[2] == str(port) for address in item["addresses"]):
            continue
        pid = item["pid"]
        birth = _birth(pid)
        reason = "other_user" if item["uid"] != os.geteuid() else "dashboard" if pid == os.getpid() else "managed" if _managed_process(pid) else "unknown" if not birth else None
        found.append({"port": port, "pid": pid, "command": item["command"], "birth": birth, "stoppable": reason is None, "reason": reason})
    return found


def _check(check):
    if check["type"] == "tcp":
        try:
            with socket.create_connection((check["host"], check["port"]), timeout=0.4):
                return True
        except OSError:
            return False
    try:
        with HTTP.open(Request(check["url"], headers={"User-Agent": "devkit-projects/1"}), timeout=1.5):
            return True
    except HTTPError as error:
        error.close()
        return 300 <= error.code < 400 or error.code in check.get("allow_statuses", [])
    except (OSError, URLError):
        return False


def _profile_file(project):
    root = Path(project["root"]).resolve()
    raw = root / project["profile_env_file"]
    try:
        path = raw.resolve()
    except (OSError, RuntimeError) as error:
        raise config.ProjectError("Profile env file must be inside the project") from error
    if not path.is_relative_to(root):
        raise config.ProjectError("Profile env file must be inside the project")
    if raw.is_symlink() and not path.exists():
        raise config.ProjectError("Profile env file is a broken symlink")
    return path


def _env_values(path):
    values = {}
    if path.exists():
        for line in path.read_text().splitlines():
            match = re.match(r"^([A-Z][A-Z0-9_]*)=(.*)$", line)
            if match:
                values[match.group(1)] = match.group(2).strip().strip('"\'')
    return values


def _write_env(path, original, settings):
    text = original.decode()
    lines = text.splitlines(keepends=True)
    found = set()
    for index, line in enumerate(lines):
        match = re.match(r"^([A-Z][A-Z0-9_]*)=", line)
        if match and match.group(1) in settings:
            key = match.group(1)
            lines[index] = f"{key}={settings[key]}\n"
            found.add(key)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    lines.extend(f"{key}={value}\n" for key, value in settings.items() if key not in found)
    _atomic_write(path, "".join(lines).encode())


def selected_profile(project):
    if not project.get("profiles"):
        return None
    try:
        path = _profile_file(project)
        values = _env_values(path)
    except (config.ProjectError, OSError, RuntimeError):
        return None
    for name, profile in project["profiles"].items():
        if all(values.get(key) == value for key, value in profile["set"].items()):
            return name
    return None


def _file_sha256(path, *, follow_symlinks=False):
    try:
        if path.is_symlink() and not follow_symlinks:
            return "symlink:" + os.readlink(path)
        target = path.resolve() if follow_symlinks else path
        if not target.is_file():
            return "missing"
        digest = hashlib.sha256()
        with target.open("rb") as handle:
            while chunk := handle.read(65536):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def _check_executable(argv, cwd, env):
    exe = argv[0]
    if "/" in exe:
        candidate = Path(exe) if Path(exe).is_absolute() else (Path(cwd) / exe)
        if not candidate.is_file():
            raise config.ProjectError(f"Executable not found: {exe}")
        return str(candidate.resolve())
    resolved = shutil.which(exe, path=env.get("PATH"))
    if not resolved:
        raise config.ProjectError(f"Executable not found on PATH: {exe}")
    return resolved


def _read_log_tail(path, lines=80):
    if not path.exists():
        return ""
    with path.open("rb") as handle:
        handle.seek(max(0, path.stat().st_size - 65536))
        return config.redact("\n".join(handle.read().decode(errors="replace").splitlines()[-min(lines, 200):]))


def _stop_process_and_scope(pid, scope, *, orphaned_scope=False, timeout=8):
    if not orphaned_scope and isinstance(pid, int):
        try:
            os.killpg(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    scope_ok = True
    if scope:
        scope_ok = resources.stop_scope(scope, timeout=timeout)
    if not orphaned_scope and isinstance(pid, int):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                os.killpg(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.2)
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if scope and not scope_ok:
        scope_ok = resources.stop_scope(scope, timeout=2)
    return scope_ok
