import contextlib
import copy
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
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from . import resources


DEVKIT_ROOT = str(Path(__file__).resolve().parent.parent)
CONFIG_PATH = Path(os.environ.get("DEVKIT_PROJECTS_CONFIG", Path(__file__).resolve().parent.parent / "projects.json")).expanduser()
STATE_PATH = Path(os.environ.get("XDG_STATE_HOME", "~/.local/state")).expanduser() / "agentic-devkit/projects"
IDENTIFIER = re.compile(r"^[a-z][a-z0-9_-]*$")
PROFILE_IDENTIFIER = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
ENV_KEY = re.compile(r"^[A-Z][A-Z0-9_]*$")
SECRET = re.compile(r'''(?i)(["']?\b[a-z0-9_-]*(?:password|token|secret|(?:api|app|private|access)[_-]?key|authorization|cookie|database[_-]?url|redis[_-]?url|dsn)\b["']?\s*[:=]\s*)(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s,}]+)''')
AUTHORIZATION = re.compile(r"(?i)(\bAuthorization\s*[:=]\s*)[^\r\n]+")
BEARER = re.compile(r"(?i)\bBearer\s+[^\s,}\]]+")
URL_CREDENTIALS = re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://)[^\s/@]+:[^\s/@]+@")


class ProjectError(Exception):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


HTTP = build_opener(ProxyHandler({}), _NoRedirect)
SPAWNED = {}
PORT_TOKEN = re.compile(r"\{port(\d+)\}")


def redact(value):
    value = AUTHORIZATION.sub(r"\1[redacted]", value)
    value = BEARER.sub("Bearer [redacted]", value)
    value = URL_CREDENTIALS.sub(r"\1[redacted]@", value)
    return SECRET.sub(r"\1[redacted]", value)


def _valid_links(links):
    return isinstance(links, dict) and all(
        isinstance(label, str) and isinstance(url, str) and urlsplit(url).scheme in ("http", "https")
        for label, url in links.items()
    )


def load_config(path=CONFIG_PATH):
    path = Path(path).expanduser()
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as error:
        raise ProjectError(f"Cannot read config {path}: {error}") from error
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("projects"), list):
        raise ProjectError("Config requires version 1 and a projects list")
    guard = data.get("resource_guard")
    if guard is not None:
        if not isinstance(guard, dict) or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.@-]*[.]service", str(guard.get("unit", ""))):
            raise ProjectError("Resource guard requires a systemd service")
        guard.setdefault("budget_mib", 10240)
        guard.setdefault("reserve_mib", 1024)
        if any(type(guard[k]) is not int or guard[k] <= 0 for k in ("budget_mib", "reserve_mib")):
            raise ProjectError("Invalid resource guard budget")
    projects = data["projects"]
    projects.extend(_discover_worktrees(projects))
    ids = set()
    ports = set()
    for project in projects:
        if not isinstance(project, dict) or not isinstance(project.get("root"), str) or not project["root"]:
            raise ProjectError("Every project needs a root directory")
        identifier = project.get("id")
        if not isinstance(identifier, str) or not IDENTIFIER.fullmatch(identifier) or identifier in ids:
            raise ProjectError(f"Invalid or repeated project ID: {identifier}")
        ids.add(identifier)
        if "idle_minutes" in project and (type(project["idle_minutes"]) is not int or project["idle_minutes"] < 30):
            raise ProjectError(f"Invalid idle timeout for {identifier}, minimum 30 minutes")
        if guard:
            project["_guard"] = guard
        root = Path(project.get("root", "")).expanduser()
        if not root.is_dir():
            raise ProjectError(f"Missing project directory for {identifier}: {root}")
        project["root"] = str(root.resolve())
        if not isinstance(project.get("services"), list) or (not project["services"] and not (project.get("parent_id") and project.get("slot") is None)):
            raise ProjectError(f"Project {identifier} needs services")
        service_ids = set()
        for service in project["services"]:
            if not isinstance(service, dict):
                raise ProjectError(f"Invalid service in {identifier}")
            sid = service.get("id")
            if not isinstance(sid, str) or not IDENTIFIER.fullmatch(sid) or sid in service_ids:
                raise ProjectError(f"Invalid or repeated service ID in {identifier}: {sid}")
            service_ids.add(sid)
            if guard and (type(service.get("startup_mib", 256)) is not int or service.get("startup_mib", 256) <= 0):
                raise ProjectError(f"Invalid startup budget for {identifier}/{sid}")
            if not isinstance(service.get("argv"), list) or not service["argv"] or not all(isinstance(arg, str) for arg in service["argv"]):
                raise ProjectError(f"Service {identifier}/{sid} needs an argv list")
            service["argv"] = [arg.replace("{devkit_root}", DEVKIT_ROOT) for arg in service["argv"]]
            if not isinstance(service.get("cwd", "."), str):
                raise ProjectError(f"Invalid working directory for {identifier}/{sid}")
            service["cwd"] = str((root / service.get("cwd", ".")).resolve())
            if not Path(service["cwd"]).is_dir():
                raise ProjectError(f"Missing working directory for {identifier}/{sid}")
            if not isinstance(service.get("ports", []), list):
                raise ProjectError(f"Invalid ports for {identifier}/{sid}")
            for port in service.get("ports", []):
                if not isinstance(port, int) or not 0 < port < 65536 or port in ports:
                    raise ProjectError(f"Invalid or repeated managed port: {port}")
                ports.add(port)
            if not isinstance(service.get("env", {}), dict) or not all(isinstance(key, str) and isinstance(value, str) for key, value in service.get("env", {}).items()):
                raise ProjectError(f"Invalid environment overrides for {identifier}/{sid}")
            if not isinstance(service.get("checks", []), list):
                raise ProjectError(f"Invalid checks for {identifier}/{sid}")
            for check in service.get("checks", []):
                _validate_check(check)
        if not isinstance(project.get("external", []), list):
            raise ProjectError(f"Invalid external checks for {identifier}")
        for check in project.get("external", []):
            _validate_check(check)
        if not _valid_links(project.get("links", {})):
            raise ProjectError(f"Invalid links for {identifier}")
        if not isinstance(project.get("profiles", {}), dict):
            raise ProjectError(f"Invalid profiles for {identifier}")
        for name, profile in project.get("profiles", {}).items():
            if not isinstance(name, str) or not PROFILE_IDENTIFIER.fullmatch(name):
                raise ProjectError(f"Invalid profile name: {name}")
            if not isinstance(profile, dict):
                raise ProjectError(f"Invalid profile: {identifier}/{name}")
            if not isinstance(profile.get("set"), dict) or not profile["set"]:
                raise ProjectError(f"Profile {identifier}/{name} needs settings")
            if not _valid_links(profile.get("links", {})):
                raise ProjectError(f"Invalid links for {identifier}/{name}")
            for key, value in profile["set"].items():
                if not ENV_KEY.fullmatch(key) or not isinstance(value, str) or "\n" in value or "\r" in value:
                    raise ProjectError(f"Invalid setting in {identifier}/{name}: {key}")
        if project.get("profiles") and not project.get("profile_env_file"):
            raise ProjectError(f"Project {identifier} needs profile_env_file")
        if project.get("profile_env_file") is not None and not isinstance(project["profile_env_file"], str):
            raise ProjectError(f"Invalid profile env file for {identifier}")
        if not isinstance(project.get("profile_hooks", []), list):
            raise ProjectError(f"Invalid profile hooks for {identifier}")
        for index, argv in enumerate(project.get("profile_hooks", [])):
            if not isinstance(argv, list) or not argv or not all(isinstance(arg, str) for arg in argv):
                raise ProjectError(f"Invalid profile hook for {identifier}")
            project["profile_hooks"][index] = [arg.replace("{devkit_root}", DEVKIT_ROOT) for arg in argv]
    ranges = []
    for project in projects:
        for source in project.get("_worktree_sources", []):
            settings = source["settings"]
            start = settings["port_base"]
            end = start + settings["slots"] * settings["slot_size"]
            base_ports = (port for parent in projects if not parent.get("parent_id") for service in parent["services"] for port in service.get("ports", []))
            if any(start <= port < end for port in base_ports) or any(start < other_end and other_start < end for other_start, other_end in ranges):
                raise ProjectError(f"Reserved worktree ports overlap in {project['id']}")
            ranges.append((start, end))
    return projects


def _worktree_id(parent_id, path):
    digest = hashlib.sha256(str(path).encode()).hexdigest()[:10]
    return f"{parent_id}-wt-{digest}"


def _worktree_created_at(path):
    git_file = path / ".git"
    times = []
    try:
        birth = getattr(git_file.stat(), "st_birthtime", None)
        if birth and birth > 0:
            times.append(int(birth))
        pointer = git_file.read_text().splitlines()[0]
        if pointer.startswith("gitdir: "):
            admin = Path(pointer[8:])
            if not admin.is_absolute():
                admin = path / admin
            with (admin / "logs/HEAD").open() as log:
                first = log.readline().partition("\t")[0]
            match = re.search(r" (\d+) [+-]\d{4}$", first)
            if match:
                times.append(int(match.group(1)))
    except (OSError, UnicodeError, IndexError):
        pass
    return min(times) if times else None


def _worktree_records(root):
    try:
        result = subprocess.run(["git", "-C", str(root), "worktree", "list", "--porcelain"], capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ProjectError(f"Cannot list worktrees for {root}: {error}") from error
    if result.returncode:
        raise ProjectError(f"Cannot list worktrees for {root}: {result.stderr.strip()}")
    records = []
    for block in result.stdout.strip().split("\n\n"):
        lines = block.splitlines()
        if not lines or not lines[0].startswith("worktree ") or any(line.startswith("prunable ") for line in lines):
            continue
        path = Path(lines[0][9:]).resolve()
        if path == root or not path.is_dir():
            continue
        branch = next((line[18:] for line in lines if line.startswith("branch refs/heads/")), None)
        head = next((line[5:] for line in lines if line.startswith("HEAD ")), "")
        records.append({"path": path, "branch": branch or f"detached {head[:7]}", "detached": branch is None,
                        "created_at": _worktree_created_at(path)})
    return sorted(records, key=lambda record: (record["branch"], str(record["path"])))


def _worktree_registry():
    try:
        return json.loads((STATE_PATH / "worktree-slots.json").read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise ProjectError(f"Cannot read worktree slots: {error}") from error


def _write_worktree_registry(registry):
    descriptor, temp = tempfile.mkstemp(prefix=".worktree-slots-", dir=STATE_PATH)
    try:
        with os.fdopen(descriptor, "w") as handle:
            json.dump(registry, handle)
        os.chmod(temp, 0o600)
        os.replace(temp, STATE_PATH / "worktree-slots.json")
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def _worktree_settings(project, settings):
    if not isinstance(settings, dict):
        raise ProjectError(f"Invalid worktree settings for {project['id']}")
    if "slots" not in settings and isinstance(settings.get("slot_size"), int) and settings["slot_size"] > 0:
        settings["slots"] = max(1, 10 // settings["slot_size"])
    for key in ("port_base", "slot_size", "slots"):
        value = settings.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise ProjectError(f"Invalid worktree {key} for {project['id']}")
    if settings["port_base"] + settings["slots"] * settings["slot_size"] > 65536:
        raise ProjectError(f"Worktree port range exceeds 65535 for {project['id']}")
    if not isinstance(settings.get("services"), list) or not settings["services"]:
        raise ProjectError(f"Worktree services required for {project['id']}")
    for service in settings["services"]:
        if not isinstance(service, dict) or not isinstance(service.get("ports"), list) or not service["ports"]:
            raise ProjectError(f"Worktree services need managed ports for {project['id']}")
        for port in service["ports"]:
            match = PORT_TOKEN.fullmatch(str(port))
            if not match or int(match.group(1)) >= settings["slot_size"]:
                raise ProjectError(f"Worktree managed ports must use a slot offset in {project['id']}")
    env_source = settings.get("env_source")
    if env_source is not None and (
        not isinstance(env_source, str)
        or not env_source
        or Path(env_source).is_absolute()
        or ".." in Path(env_source).parts
    ):
        raise ProjectError(f"Invalid worktree env source for {project['id']}")
    env_overrides = settings.get("env_overrides")
    if env_overrides is not None and (
        not isinstance(env_overrides, dict)
        or not all(
            isinstance(key, str) and ENV_KEY.fullmatch(key)
            and isinstance(value, str) and "\n" not in value and "\r" not in value
            for key, value in env_overrides.items()
        )
    ):
        raise ProjectError(f"Invalid worktree env overrides for {project['id']}")
    shared_paths = settings.get("shared_paths", [])
    if not isinstance(shared_paths, list) or any(
        not isinstance(path, str)
        or not path
        or Path(path).is_absolute()
        or ".." in Path(path).parts
        for path in shared_paths
    ):
        raise ProjectError(f"Invalid worktree shared paths for {project['id']}")
    setup = settings.get("setup", [])
    if not isinstance(setup, list) or any(
        not isinstance(argv, list) or not argv or not all(isinstance(arg, str) for arg in argv)
        for argv in setup
    ):
        raise ProjectError(f"Invalid worktree setup for {project['id']}")
    return settings


def _worktree_sources(parent):
    configured = parent["worktrees"]
    multiple = isinstance(configured, list)
    if not isinstance(configured, dict) and (not multiple or not configured):
        raise ProjectError(f"Invalid worktree settings for {parent['id']}")
    entries = configured if multiple else [configured]
    parent_root = Path(parent["root"]).expanduser().resolve()
    seen_ids = set()
    seen_roots = set()
    sources = []
    for settings in entries:
        if not isinstance(settings, dict):
            raise ProjectError(f"Invalid worktree settings for {parent['id']}")
        source_id = settings.get("id") if multiple else None
        if multiple and (not isinstance(source_id, str) or not IDENTIFIER.fullmatch(source_id) or source_id in seen_ids):
            raise ProjectError(f"Invalid or repeated worktree source ID in {parent['id']}: {source_id}")
        name = settings.get("name", source_id)
        if multiple and (not isinstance(name, str) or not name):
            raise ProjectError(f"Invalid worktree source name in {parent['id']}")
        root_value = settings.get("root", parent["root"])
        if not isinstance(root_value, str) or not root_value:
            raise ProjectError(f"Invalid worktree source root in {parent['id']}")
        root = Path(root_value).expanduser().resolve()
        if not root.is_dir() or root in seen_roots:
            raise ProjectError(f"Missing or repeated worktree source directory in {parent['id']}: {root}")
        seen_ids.add(source_id)
        seen_roots.add(root)
        sources.append({"id": source_id, "name": name, "root": str(root), "settings": _worktree_settings(parent, settings),
                        "registry_key": parent["id"] if root == parent_root else f"{parent['id']}:{source_id or 'extra'}"})
    return sources


def _render_worktree(value, settings, slot):
    if isinstance(value, str):
        def replace(match):
            offset = int(match.group(1))
            if offset >= settings["slot_size"]:
                raise ProjectError(f"Worktree port offset {offset} exceeds slot size")
            return str(settings["port_base"] + slot * settings["slot_size"] + offset)
        return PORT_TOKEN.sub(replace, value).replace("{devkit_root}", DEVKIT_ROOT)
    if isinstance(value, list):
        return [_render_worktree(item, settings, slot) for item in value]
    if isinstance(value, dict):
        return {key: _render_worktree(item, settings, slot) for key, item in value.items()}
    return value


def _materialize_worktree(project, slot):
    settings = project["_worktree_template"]
    values = _render_worktree({key: value for key, value in settings.items() if key not in ("port_base", "slot_size", "slots", "id", "name", "root", "parent_id", "branch", "slot")}, settings, slot)
    project.update(values)
    project["slot"] = slot
    for service in project["services"]:
        service["ports"] = [int(port) for port in service.get("ports", [])]
        service["cwd"] = str((Path(project["root"]) / service.get("cwd", ".")).resolve())
        for check in service.get("checks", []):
            if check.get("type") == "tcp":
                check["port"] = int(check["port"])
    for check in project.get("external", []):
        if check.get("type") == "tcp":
            check["port"] = int(check["port"])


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


def _worktree_env_paths(project):
    worktree_root = Path(project["root"]).resolve()
    raw_target = Path(os.path.abspath(worktree_root / project.get("profile_env_file", ".env")))
    try:
        parent_resolved = raw_target.parent.resolve()
    except (OSError, RuntimeError) as error:
        raise ProjectError(f"Worktree environment paths must stay inside the checkout for {project['id']}") from error
    if not raw_target.is_relative_to(worktree_root) or not parent_resolved.is_relative_to(worktree_root):
        raise ProjectError(f"Worktree environment paths must stay inside the checkout for {project['id']}")

    settings = project.get("_worktree_template") or {}
    env_source = settings.get("env_source")
    source_root_value = project.get("_worktree_source_root")
    if not env_source or not source_root_value:
        return None, raw_target
    source_root = Path(source_root_value).resolve()
    try:
        source = (source_root / env_source).resolve()
    except (OSError, RuntimeError) as error:
        raise ProjectError(f"Worktree environment paths must stay inside the checkout for {project['id']}") from error
    if not source.is_relative_to(source_root):
        raise ProjectError(f"Worktree environment paths must stay inside the checkout for {project['id']}")
    return source, raw_target


def _detach_shared_worktree_env(project):
    source, raw_target = _worktree_env_paths(project)
    if source is not None and raw_target.is_symlink() and source.is_file():
        try:
            resolved_target = raw_target.resolve()
        except (OSError, RuntimeError):
            resolved_target = None
        if resolved_target == source:
            raw_target.parent.mkdir(parents=True, exist_ok=True)
            _atomic_copy_file(source, raw_target)
    return source, raw_target


def _prepare_worktree(project):
    settings = project["_worktree_template"]
    worktree_root = Path(project["root"])
    if worktree_root.is_symlink() or not worktree_root.is_dir():
        raise ProjectError(f"Worktree directory no longer exists for {project['id']}: {worktree_root}")
    worktree_root = worktree_root.resolve()
    if settings.get("setup") and project.get("_guard"):
        _admit(project, project["services"])
    source_root = Path(project["_worktree_source_root"]).resolve()
    composer_project = (source_root / "composer.json").is_file() or (worktree_root / "composer.json").is_file()

    if composer_project:
        vendor = worktree_root / "vendor"
        source_vendor = (source_root / "vendor").resolve()
        if vendor.is_symlink() and source_vendor.exists() and vendor.resolve() == source_vendor:
            vendor.unlink()

    source, raw_target = _detach_shared_worktree_env(project)
    if raw_target.is_symlink() or raw_target.exists():
        try:
            target = raw_target.resolve()
        except (OSError, RuntimeError) as error:
            raise ProjectError(f"Worktree environment paths must stay inside the checkout for {project['id']}") from error
        if not target.is_relative_to(worktree_root):
            raise ProjectError(f"Worktree environment paths must stay inside the checkout for {project['id']}")
        if raw_target.is_symlink() and not raw_target.exists():
            raise ProjectError(f"Worktree environment file is a broken symlink for {project['id']}: {raw_target}")
    if source is not None:
        if not source.is_file():
            raise ProjectError(f"Worktree environment source is missing for {project['id']}: {source}")
        if not raw_target.exists() and not raw_target.is_symlink():
            raw_target.parent.mkdir(parents=True, exist_ok=True)
            _atomic_copy_file(source, raw_target)

    env_overrides = project.get("env_overrides")
    if env_overrides:
        if raw_target.is_symlink():
            raise ProjectError(f"Worktree environment file must be private for {project['id']}: {raw_target}")
        raw_target.parent.mkdir(parents=True, exist_ok=True)
        if not raw_target.exists():
            fd = os.open(raw_target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(fd)
        values = _env_values(raw_target)
        if any(values.get(key) != value for key, value in env_overrides.items()):
            _write_env(raw_target, raw_target.read_bytes(), env_overrides)

    for relative in settings.get("shared_paths", []):
        if composer_project and Path(relative) == Path("vendor"):
            continue
        source = (source_root / relative).resolve()
        target = worktree_root / relative
        if not source.is_relative_to(source_root):
            raise ProjectError(f"Worktree shared paths must stay inside the checkout for {project['id']}")
        if not source.exists() or target.exists() or target.is_symlink():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.symlink_to(source, target_is_directory=source.is_dir())

    for argv in project.get("setup", settings.get("setup", [])):
        try:
            result = subprocess.run(argv, cwd=worktree_root, capture_output=True, text=True, timeout=300, check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ProjectError(f"Worktree setup failed for {project['id']}: {error}") from error
        if result.returncode:
            detail = redact((result.stderr or result.stdout)[-500:]).strip()
            raise ProjectError(f"Worktree setup failed for {project['id']}: {detail}")


def _discover_worktrees(parents):
    registry = _worktree_registry()
    children = []
    for parent in parents:
        if not isinstance(parent, dict) or "worktrees" not in parent:
            continue
        if not isinstance(parent.get("root"), str) or not isinstance(parent.get("id"), str):
            raise ProjectError("Worktree parent needs an ID and root directory")
        root = Path(parent["root"]).expanduser().resolve()
        if not root.is_dir():
            raise ProjectError(f"Missing project directory for {parent['id']}: {root}")
        sources = _worktree_sources(parent)
        parent["_worktree_sources"] = sources
        parent["_worktree_count"] = 0
        for source in sources:
            records = _worktree_records(Path(source["root"]))
            parent["_worktree_count"] += len(records)
            assignments = registry.get(source["registry_key"], {})
            settings = source["settings"]
            for record in records:
                path = record["path"]
                slot = assignments.get(str(path), {}).get("slot")
                child = {"id": _worktree_id(parent["id"], path), "name": record["branch"], "root": str(path),
                         "parent_id": parent["id"], "branch": record["branch"], "detached": record["detached"], "slot": None,
                         "created_at": record["created_at"], "source": source["name"] if source["id"] else None,
                         "_worktree_source_root": source["root"], "_worktree_registry_key": source["registry_key"],
                         "_worktree_template": settings, "services": [], "links": {}}
                for key in ("profile_env_file", "profile_hooks", "profiles"):
                    if key in settings or key in parent:
                        child[key] = copy.deepcopy(settings.get(key, parent.get(key)))
                if isinstance(slot, int) and not isinstance(slot, bool) and 0 <= slot < settings["slots"]:
                    _materialize_worktree(child, slot)
                children.append(child)
    return children


def _worktree_slot_ports(settings, slot):
    services = _render_worktree(settings["services"], settings, slot)
    return [int(port) for service in services for port in service.get("ports", [])]


def _worktree_slot_running(parent_id, path, settings):
    identifier = _worktree_id(parent_id, path)
    return any(_owned({"id": identifier}, service) for service in settings["services"])


def _assign_worktree_slot(project):
    settings = project["_worktree_template"]
    parent_id = project["parent_id"]
    registry_key = project["_worktree_registry_key"]
    path = project["root"]
    with _locked({"id": "worktree-slots"}):
        registry = _worktree_registry()
        assignments = registry.setdefault(registry_key, {})
        existing = assignments.get(path)
        if existing:
            slot = existing["slot"]
        else:
            used = {entry["slot"] for entry in assignments.values()}
            choices = [(slot, None) for slot in range(settings["slots"]) if slot not in used]
            choices += [(entry["slot"], old_path) for old_path, entry in sorted(assignments.items(), key=lambda item: item[1].get("used", 0))
                        if entry.get("pending_until", 0) < time.time() and not _worktree_slot_running(parent_id, old_path, settings)]
            slot = None
            for candidate, old_path in choices:
                if not any(_port_busy(port) for port in _worktree_slot_ports(settings, candidate)):
                    slot = candidate
                    if old_path:
                        del assignments[old_path]
                    break
            if slot is None:
                raise ProjectError(f"No free worktree port slots for {parent_id}")
        assignments[path] = {"slot": slot, "used": time.time(), "pending_until": time.time() + 120}
        _write_worktree_registry(registry)
    if project.get("slot") != slot:
        _materialize_worktree(project, slot)


def _clear_worktree_pending(project):
    with _locked({"id": "worktree-slots"}):
        registry = _worktree_registry()
        entry = registry.get(project["_worktree_registry_key"], {}).get(project["root"])
        if entry and entry.get("slot") == project["slot"]:
            entry.pop("pending_until", None)
            _write_worktree_registry(registry)


def _validate_check(check):
    if not isinstance(check, dict):
        raise ProjectError(f"Invalid health check: {check}")
    if check.get("type") == "http" and isinstance(check.get("url"), str) and check["url"].startswith(("http://", "https://")):
        allowed = check.get("allow_statuses", [])
        if isinstance(allowed, list) and all(isinstance(code, int) and not isinstance(code, bool) and 400 <= code < 600 for code in allowed):
            return
    if check.get("type") == "tcp" and isinstance(check.get("host"), str) and isinstance(check.get("port"), int) and 0 < check["port"] < 65536:
        return
    raise ProjectError(f"Invalid health check: {check}")


def find_project(projects, identifier):
    for project in projects:
        if project["id"] == identifier:
            return project
    raise ProjectError(f"Unknown project: {identifier}")


def project_status(projects, identifier):
    project = find_project(projects, identifier)
    result = status(project)
    if not project.get("parent_id") and "worktrees" in project:
        result["worktrees"] = [status(child) for child in projects if child.get("parent_id") == identifier]
    return result


def worktree_flags(project):
    if not project.get("parent_id"):
        raise ProjectError("Worktree required")
    root = project["root"]
    try:
        changes = subprocess.run(["git", "-C", root, "status", "--porcelain=v1", "--ignored=matching", "--untracked-files=normal"], capture_output=True, text=True, errors="replace", timeout=15, check=False)
        published = subprocess.run(["git", "-C", root, "branch", "-r", "--contains", "HEAD", "--format=%(refname)"], capture_output=True, text=True, timeout=5, check=False)
        unpushed = not bool(published.stdout.strip())
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ProjectError(f"Cannot inspect worktree {project['id']}: {error}") from error
    for result in (changes, published):
        if result.returncode:
            raise ProjectError(f"Cannot inspect worktree {project['id']}: {redact(result.stderr.strip())}")
    lines = changes.stdout.splitlines()
    return {"id": project["id"], "dirty": any(not line.startswith(("??", "!!")) for line in lines),
            "untracked": any(line.startswith("??") for line in lines), "ignored": any(line.startswith("!!") for line in lines),
            "unpushed": unpushed, "detached": project["detached"]}


def remove_worktree(project, parent, confirmation=None):
    if project.get("parent_id") != parent["id"]:
        raise ProjectError("Worktree does not belong to this project")
    with _locked({"id": "worktree-slots"}):
        with _locked(project):
            registry = _worktree_registry()
            entry = registry.get(project["_worktree_registry_key"], {}).get(project["root"], {})
            if entry.get("pending_until", 0) > time.time() or any(_owned(project, service) for service in project["services"]):
                raise ProjectError("Stop this worktree before deleting it")
            flags = worktree_flags(project)
            if flags["detached"] and flags["unpushed"]:
                raise ProjectError("Detached worktree HEAD is not found in locally known remote branches")
            if (flags["dirty"] or flags["untracked"] or flags["ignored"]) and confirmation != project["branch"]:
                raise ProjectError("Deleting local files requires the worktree branch name as confirmation")
            try:
                command = ["git", "-C", project["_worktree_source_root"], "worktree", "remove"]
                if flags["dirty"] or flags["untracked"]:
                    command.append("--force")
                result = subprocess.run([*command, "--", project["root"]], capture_output=True, text=True, timeout=30, check=False)
            except (OSError, subprocess.TimeoutExpired) as error:
                raise ProjectError(f"Cannot remove worktree: {error}") from error
            if result.returncode:
                raise ProjectError(f"Cannot remove worktree: {redact(result.stderr.strip())}")
            registry.get(project["_worktree_registry_key"], {}).pop(project["root"], None)
            _write_worktree_registry(registry)
    return {"id": project["id"], "deleted": True}


def _state_file(project, service):
    return STATE_PATH / f"{project['id']}-{service['id']}.json"


@contextlib.contextmanager
def _locked(project):
    STATE_PATH.mkdir(parents=True, exist_ok=True)
    STATE_PATH.chmod(0o700)
    with (STATE_PATH / f"{project['id']}.lock").open("a+") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def _birth(pid):
    result = subprocess.run(["ps", "-p", str(pid), "-o", "lstart="], capture_output=True, text=True, check=False)
    return result.stdout.strip() if result.returncode == 0 else ""


def _owned(project, service):
    try:
        state = json.loads(_state_file(project, service).read_text())
        pid = state["pid"]
        if _birth(pid) == state["birth"] and os.getpgid(pid) == pid:
            return state
    except (OSError, ValueError, KeyError, ProcessLookupError):
        pass
    return None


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
            state = json.loads(path.read_text())
            if isinstance(state, dict) and state.get("pid") == group:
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
        raise ProjectError("Profile env file must be inside the project") from error
    if not path.is_relative_to(root):
        raise ProjectError("Profile env file must be inside the project")
    if raw.is_symlink() and not path.exists():
        raise ProjectError("Profile env file is a broken symlink")
    return path


def _env_values(path):
    values = {}
    if path.exists():
        for line in path.read_text().splitlines():
            match = re.match(r"^([A-Z][A-Z0-9_]*)=(.*)$", line)
            if match:
                values[match.group(1)] = match.group(2).strip().strip('"\'')
    return values


def selected_profile(project):
    if not project.get("profiles"):
        return None
    try:
        path = _profile_file(project)
        values = _env_values(path)
    except (ProjectError, OSError, RuntimeError):
        return None
    for name, profile in project["profiles"].items():
        if all(values.get(key) == value for key, value in profile["set"].items()):
            return name
    return None


def status(project):
    if project.get("parent_id") and project.get("slot") is None:
        result = {"id": project["id"], "name": project["name"], "root": project["root"], "state": "stopped", "services": [], "external": [], "links": {}, "profiles": list(project.get("profiles", {})), "profile": selected_profile(project),
                  "parent_id": project["parent_id"], "branch": project["branch"], "slot": None, "created_at": project.get("created_at")}
        if project.get("source"):
            result["source"] = project["source"]
        return result
    services = []
    for service in project["services"]:
        owned = _owned(project, service)
        checks = [{"id": c.get("id", c.get("url", str(c.get("port")))), "ok": _check(c)} for c in service.get("checks", [])]
        busy = [port for port in service.get("ports", []) if _port_busy(port)]
        state = "running" if owned and all(c["ok"] for c in checks) else "starting" if owned else "conflict" if busy else "stopped"
        services.append({"id": service["id"], "state": state, "checks": checks, "busy_ports": busy, "listeners": [listener for port in busy for listener in _port_listeners(port)] if not owned else [], "pid": owned["pid"] if owned else None})
    external = [{"id": c.get("id", c.get("url", str(c.get("port")))), "ok": _check(c)} for c in project.get("external", [])]
    states = {s["state"] for s in services}
    overall = "conflict" if "conflict" in states else "stopped" if states == {"stopped"} else "running" if states == {"running"} and all(c["ok"] for c in external) else "degraded"
    profiles = project.get("profiles", {})
    profile = selected_profile(project)
    links = profiles.get(profile, {}).get("links", project.get("links", {}))
    result = {"id": project["id"], "name": project.get("name", project["id"]), "root": project["root"], "state": overall, "services": services, "external": external, "links": links, "profiles": list(profiles), "profile": profile}
    if project.get("parent_id"):
        result.update(parent_id=project["parent_id"], branch=project["branch"], slot=project["slot"], created_at=project.get("created_at"))
        if project.get("source"):
            result["source"] = project["source"]
    elif "_worktree_count" in project:
        result["worktree_count"] = project["_worktree_count"]
        if isinstance(project["worktrees"], list):
            result["worktree_sources"] = [{"name": source["name"], "root": source["root"]} for source in project["_worktree_sources"]]
    return result


def _spawn(project, service):
    conflicts = [port for port in service.get("ports", []) if _port_busy(port)]
    if conflicts:
        raise ProjectError(f"{project['id']}/{service['id']}: ports in use by another process: {conflicts}")
    log_path = STATE_PATH / f"{project['id']}-{service['id']}.log"
    env = os.environ.copy()
    env.update(service.get("env", {}))
    with log_path.open("ab", buffering=0) as log:
        log_path.chmod(0o600)
        argv = resources.wrap(service["argv"]) if project.get("_guard") else service["argv"]
        process = subprocess.Popen(argv, cwd=service["cwd"], env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    SPAWNED[process.pid] = process
    birth = _birth(process.pid)
    if not birth:
        raise ProjectError(f"{project['id']}/{service['id']} exited immediately; see logs")
    state = {"pid": process.pid, "birth": birth}
    if project.get("_guard"):
        state["startup_mib"] = service.get("startup_mib", 256)
    _state_file(project, service).write_text(json.dumps(state))


def _capacity(guard, replacing=()):
    sample = resources.snapshot(guard)
    reserved = 0
    usage = {}
    for path in STATE_PATH.glob("*.json"):
        try:
            state = json.loads(path.read_text())
            if not isinstance(state, dict) or "startup_mib" not in state or _birth(state["pid"]) != state["birth"]:
                continue
            anon = resources.scope_anon(state["pid"])
            if path in replacing:
                sample = dict(sample, available_mib=sample["available_mib"] + anon)
                continue
            usage[path.stem] = anon
            reserved += max(0, state["startup_mib"] - anon)
        except (KeyError, ValueError, OSError):
            continue
    return dict(sample, reserved_mib=reserved, scope_anon_mib=usage)


def resource_report(projects):
    if not projects or not projects[0].get("_guard"):
        return {"enabled": False}
    guard = projects[0]["_guard"]
    sample = _capacity(guard)
    decisions = {}
    for project in projects:
        if project["services"]:
            pending = [s for s in project["services"] if not _owned(project, s)]
            decisions[project["id"]] = resources.decision(sample, guard, pending)
    return {"enabled": True, "sample": sample, "projects": decisions}


def _admit(project, pending, replacing=()):
    guard = project.get("_guard")
    if guard and pending:
        decision = resources.decision(_capacity(guard, replacing), guard, pending)
        if not decision["allowed"]:
            raise ProjectError(f"{project['id']} start deferred: " + ", ".join(decision["reasons"]))


def _idle_path(project):
    return STATE_PATH / f".idle-{project['id']}"


def _idle_read(project):
    try:
        state = json.loads(_idle_path(project).read_text())
        return state if isinstance(state, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


def _idle_write(project, state):
    path = _idle_path(project)
    path.touch(mode=0o600, exist_ok=True)
    _atomic_write(path, json.dumps(state).encode())


def _idle_owners(project):
    return [_owned(project, s) for s in project["services"]]


def _touch_idle(project, hold=False):
    if not project.get("idle_minutes"):
        return
    now = time.time()
    owners = _idle_owners(project)
    previous = _idle_read(project)
    until = previous.get("until", 0) if previous.get("owners") == owners else 0
    state = dict(owners=owners, last=now, sample=now, until=max(until, now + 8 * 3600 if hold else 0))
    _idle_write(project, state)
    return state["until"]


def keep_alive(project):
    with _locked(project):
        if not project.get("idle_minutes") or not all(_idle_owners(project)):
            raise ProjectError("Requires a running project with idle shutdown enabled")
        return {"hold_until_epoch": _touch_idle(project, hold=True)}


def _idle_activity(project, previous):
    ports = {port for s in project["services"] for port in s.get("ports", [])}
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
    for service, owner in zip(project["services"], owners):
        log = STATE_PATH / f"{project['id']}-{service['id']}.log"
        if owner and log.stat().st_mtime >= previous:
            return True
    return False


def idle_sweep(projects):
    report = {}
    for project in projects:
        if not project.get("idle_minutes") or not project["services"]:
            continue
        with _locked(project):
            owners = _idle_owners(project)
            if not any(owners):
                continue
            state = _idle_read(project)
            now = time.time()
            try:
                if (state.get("owners") != owners or not 0 <= now - state["sample"] <= 180
                        or _idle_activity(project, state["sample"])):
                    _touch_idle(project)
                    continue
                state["sample"] = now
                _idle_write(project, state)
                due = max(state["last"] + project["idle_minutes"] * 60, state["until"])
            except (OSError, ValueError, KeyError, IndexError, TypeError, subprocess.SubprocessError):
                _touch_idle(project)
                report[project["id"]] = "activity unknown"
                continue
            if now >= due + 600 and _idle_owners(project) == owners:
                _stop_locked(project)
                report[project["id"]] = "stopped"
            elif now >= due:
                report[project["id"]] = "grace"
    return report


def _startup_lock(project):
    return _locked({"id": ".startup"}) if project.get("_guard") else contextlib.nullcontext()


def start(project, timeout=60):
    with _startup_lock(project):
        return _start(project, timeout)


def _start(project, timeout, admitted=False):
    try:
        if project.get("parent_id"):
            _assign_worktree_slot(project)
        with _locked(project):
            if project.get("parent_id"):
                _prepare_worktree(project)
            for service in project["services"]:
                if not _owned(project, service):
                    conflicts = [port for port in service.get("ports", []) if _port_busy(port)]
                    if conflicts:
                        raise ProjectError(f"{project['id']}/{service['id']}: ports in use by another process: {conflicts}")
            pending = [s for s in project["services"] if not _owned(project, s)]
            if not admitted:
                _admit(project, pending)
            for service in pending:
                _spawn(project, service)
            _touch_idle(project)
    finally:
        if project.get("parent_id"):
            _clear_worktree_pending(project)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        current = status(project)
        if current["state"] == "running":
            return current
        if current["state"] == "conflict" or any(not _owned(project, s) for s in project["services"]):
            break
        time.sleep(0.5)
    current = status(project)
    if current["state"] == "running":
        return current
    if all(service["state"] == "running" for service in current["services"]):
        failed = ", ".join(check["id"] for check in current["external"] if not check["ok"])
        raise ProjectError(f"{project['id']} started, but external checks did not become healthy: {failed}")
    raise ProjectError(f"{project['id']} did not become healthy ({current['state']}); inspect logs and external checks")


def _stop_locked(project):
    owned = [(service, _owned(project, service)) for service in project["services"]]
    for _, state in owned:
        if state:
            os.killpg(state["pid"], signal.SIGTERM)
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline and any(state and _owned(project, service) for service, state in owned):
        time.sleep(0.2)
    for service, state in owned:
        if state and _owned(project, service):
            os.killpg(state["pid"], signal.SIGKILL)
        if state and state["pid"] in SPAWNED:
            SPAWNED.pop(state["pid"]).wait(timeout=1)
        _state_file(project, service).unlink(missing_ok=True)


def stop(project):
    if project.get("parent_id") and project.get("slot") is None:
        return status(project)
    with _locked(project):
        _stop_locked(project)
    return status(project)


def release_port(project, port, pid, birth):
    if type(port) is not int or type(pid) is not int or not isinstance(birth, str) or not birth:
        raise ProjectError("Port, PID, and process identity required")
    if not any(port in service.get("ports", []) for service in project["services"]):
        raise ProjectError("Port is not managed by this project")
    with _locked(project):
        listener = next((item for item in _port_listeners(port) if item["pid"] == pid and item["birth"] == birth), None)
        if not listener or not listener["stoppable"] or not _port_busy(port):
            raise ProjectError("Port owner changed or cannot be stopped here; refresh status")
        os.kill(pid, signal.SIGTERM)
        deadline = time.monotonic() + 4
        while _port_busy(port) and time.monotonic() < deadline:
            time.sleep(0.1)
    if _port_busy(port):
        raise ProjectError(f"Port {port} is still occupied; inspect the process in a terminal")
    return status(project)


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


def select_profile(project, name):
    with _startup_lock(project):
        return _select_profile(project, name)


def _select_profile(project, name):
    if name not in project.get("profiles", {}):
        raise ProjectError(f"Unknown profile for {project['id']}: {name}")
    if selected_profile(project) == name:
        return status(project)
    assigned_pending = bool(project.get("parent_id") and project.get("slot") is None)
    if assigned_pending:
        _assign_worktree_slot(project)
    try:
        with _locked(project):
            if assigned_pending:
                _prepare_worktree(project)
            elif project.get("parent_id"):
                _detach_shared_worktree_env(project)
            if selected_profile(project) == name:
                return status(project)
            running = any(_owned(project, service) for service in project["services"])
            if any(not _owned(project, service) and any(_port_busy(port) for port in service.get("ports", [])) for service in project["services"]):
                raise ProjectError("Cannot switch profile while an external server uses this project's ports")
            if running:
                _admit(project, project["services"], {_state_file(project, s) for s in project["services"] if _owned(project, s)})
                _stop_locked(project)
            path = _profile_file(project)
            original = path.read_bytes()
            _write_env(path, original, project["profiles"][name]["set"])
            try:
                for argv in project.get("profile_hooks", []):
                    result = subprocess.run(argv, cwd=project["root"], capture_output=True, text=True, timeout=30, check=False)
                    if result.returncode:
                        raise ProjectError(f"Profile hook failed: {redact(result.stderr[-500:])}")
            except (OSError, subprocess.TimeoutExpired, ProjectError) as error:
                _atomic_write(path, original)
                for argv in project.get("profile_hooks", []):
                    subprocess.run(argv, cwd=project["root"], capture_output=True, timeout=30, check=False)
                if running:
                    for service in project["services"]:
                        _spawn(project, service)
                raise ProjectError(str(error)) from error
    finally:
        if assigned_pending:
            _clear_worktree_pending(project)
    if running:
        return _start(project, 60, admitted=True)
    return status(project)


def logs(project, service_id, lines=80):
    service = next((item for item in project["services"] if item["id"] == service_id), None)
    if service is None:
        raise ProjectError(f"Unknown service: {service_id}")
    path = STATE_PATH / f"{project['id']}-{service_id}.log"
    if not path.exists():
        return ""
    with path.open("rb") as handle:
        handle.seek(max(0, path.stat().st_size - 65536))
        return redact("\n".join(handle.read().decode(errors="replace").splitlines()[-min(lines, 200):]))
