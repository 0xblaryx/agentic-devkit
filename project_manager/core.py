import contextlib
import copy
import fcntl
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from . import resources


DEVKIT_ROOT = str(Path(__file__).resolve().parent.parent)
CONFIG_PATH = Path(os.environ.get("DEVKIT_PROJECTS_CONFIG", Path(__file__).resolve().parent.parent / "projects.json")).expanduser()
STATE_PATH = Path(os.environ.get("DEVKIT_PROJECTS_STATE_DIR") or (Path(os.environ.get("XDG_STATE_HOME", "~/.local/state")).expanduser() / "agentic-devkit/projects")).expanduser()
IDENTIFIER = re.compile(r"^[a-z][a-z0-9_-]*$")
PROFILE_IDENTIFIER = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
ENV_KEY = re.compile(r"^[A-Z][A-Z0-9_]*$")
SUPPORTED_MODES = ("dev", "preview")
RESERVED_SERVICE_IDS = {"build"}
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


def _validate_memory_max(value, label):
    if value is not None and (type(value) is not int or value < 64):
        raise ProjectError(f"Invalid memory_max_mib for {label}, minimum 64 MiB")


def _validate_service(identifier, service, root, guard, service_ids, mode_ports, global_ports):
    if not isinstance(service, dict):
        raise ProjectError(f"Invalid service in {identifier}")
    sid = service.get("id")
    if not isinstance(sid, str) or not IDENTIFIER.fullmatch(sid) or sid in RESERVED_SERVICE_IDS or sid in service_ids or (identifier == "worktree" and sid == "slots"):
        raise ProjectError(f"Invalid or repeated service ID in {identifier}: {sid}")
    service_ids.add(sid)
    if guard and (type(service.get("startup_mib", 256)) is not int or service.get("startup_mib", 256) <= 0):
        raise ProjectError(f"Invalid startup budget for {identifier}/{sid}")
    _validate_memory_max(service.get("memory_max_mib"), f"{identifier}/{sid}")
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
        if type(port) is not int or not 0 < port < 65536 or port in mode_ports or port in global_ports:
            raise ProjectError(f"Invalid or repeated managed port: {port}")
        mode_ports.add(port)
    if not isinstance(service.get("env", {}), dict) or not all(isinstance(key, str) and isinstance(value, str) for key, value in service.get("env", {}).items()):
        raise ProjectError(f"Invalid environment overrides for {identifier}/{sid}")
    if not isinstance(service.get("checks", []), list):
        raise ProjectError(f"Invalid checks for {identifier}/{sid}")
    for check in service.get("checks", []):
        _validate_check(check)


def _validate_build_step(identifier, mode_name, step, root, step_ids):
    if not isinstance(step, dict):
        raise ProjectError(f"Invalid build step in {identifier}/{mode_name}")
    step_id = step.get("id")
    if not isinstance(step_id, str) or not IDENTIFIER.fullmatch(step_id) or step_id in step_ids:
        raise ProjectError(f"Invalid or repeated build step ID in {identifier}/{mode_name}: {step_id}")
    step_ids.add(step_id)
    if not isinstance(step.get("argv"), list) or not step["argv"] or not all(isinstance(arg, str) for arg in step["argv"]):
        raise ProjectError(f"Build step {identifier}/{mode_name}/{step_id} needs an argv list")
    step["argv"] = [arg.replace("{devkit_root}", DEVKIT_ROOT) for arg in step["argv"]]
    if not isinstance(step.get("cwd", "."), str):
        raise ProjectError(f"Invalid working directory for build step {identifier}/{mode_name}/{step_id}")
    step["cwd"] = str((root / step.get("cwd", ".")).resolve())
    if not Path(step["cwd"]).is_dir():
        raise ProjectError(f"Missing working directory for build step {identifier}/{mode_name}/{step_id}")
    if not isinstance(step.get("env", {}), dict) or not all(isinstance(key, str) and isinstance(value, str) for key, value in step.get("env", {}).items()):
        raise ProjectError(f"Invalid environment overrides for build step {identifier}/{mode_name}/{step_id}")
    _validate_memory_max(step.get("memory_max_mib"), f"{identifier}/{mode_name}/{step_id}")
    timeout = step.get("timeout_seconds", 300)
    if type(timeout) is not int or timeout <= 0:
        raise ProjectError(f"Invalid timeout_seconds for build step {identifier}/{mode_name}/{step_id}")


def _validate_modes(identifier, modes, root, guard, global_ports, project_ports):
    if not isinstance(modes, dict):
        raise ProjectError(f"Invalid modes for {identifier}")
    for mode_name, mode_cfg in modes.items():
        if mode_name != "preview" or not isinstance(mode_cfg, dict):
            raise ProjectError(f"Invalid mode in {identifier}: {mode_name}")
        if not isinstance(mode_cfg.get("services"), list) or not mode_cfg["services"]:
            raise ProjectError(f"Mode {identifier}/{mode_name} needs services")
        mode_service_ids = set()
        mode_ports = set()
        for service in mode_cfg["services"]:
            _validate_service(identifier, service, root, guard, mode_service_ids, mode_ports, global_ports)
        project_ports.update(mode_ports)
        build_steps = mode_cfg.get("build", [])
        if not isinstance(build_steps, list):
            raise ProjectError(f"Invalid build steps for {identifier}/{mode_name}")
        step_ids = set()
        for step in build_steps:
            _validate_build_step(identifier, mode_name, step, root, step_ids)
        if "build_startup_mib" in mode_cfg:
            val = mode_cfg["build_startup_mib"]
            if type(val) is not int or val <= 0:
                raise ProjectError(f"Invalid build_startup_mib for {identifier}/{mode_name}")
        outputs = mode_cfg.get("outputs", [])
        if not isinstance(outputs, list) or any(
            not isinstance(rel, str) or not rel or Path(rel).is_absolute() or ".." in Path(rel).parts
            for rel in outputs
        ):
            raise ProjectError(f"Invalid outputs for {identifier}/{mode_name}")
        env_files = mode_cfg.get("env_files", [])
        if not isinstance(env_files, list) or any(
            not isinstance(rel, str) or not rel or Path(rel).is_absolute() or ".." in Path(rel).parts
            for rel in env_files
        ):
            raise ProjectError(f"Invalid env_files for {identifier}/{mode_name}")
        env_keys = mode_cfg.get("env_keys", [])
        if not isinstance(env_keys, list) or any(not isinstance(k, str) or not ENV_KEY.fullmatch(k) for k in env_keys):
            raise ProjectError(f"Invalid env_keys for {identifier}/{mode_name}")
        if not _valid_links(mode_cfg.get("links", {})):
            raise ProjectError(f"Invalid links for {identifier}/{mode_name}")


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
    state_keys = {}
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
        unassigned_worktree = bool(project.get("parent_id") and project.get("slot") is None)
        if not isinstance(project.get("services"), list) or (not project["services"] and not unassigned_worktree):
            raise ProjectError(f"Project {identifier} needs services")
        service_ids = set()
        project_ports = set()
        for service in project["services"]:
            _validate_service(identifier, service, root, guard, service_ids, project_ports, ports)
        if not unassigned_worktree and "modes" in project:
            _validate_modes(identifier, project["modes"], root, guard, ports, project_ports)
        for service in _all_services(project):
            key = f"{identifier}-{service['id']}"
            owner = state_keys.get(key)
            if owner is not None and owner != identifier:
                raise ProjectError(f"State filename collision between {owner} and {identifier}/{service['id']}")
            state_keys[key] = identifier
        ports.update(project_ports)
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
            base_ports = (port for parent in projects if not parent.get("parent_id") for service in _all_mode_services(parent) for port in service.get("ports", []))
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
    modes = settings.get("modes")
    if modes is not None:
        if not isinstance(modes, dict):
            raise ProjectError(f"Invalid worktree modes for {project['id']}")
        for mode_name, mode_cfg in modes.items():
            if mode_name != "preview" or not isinstance(mode_cfg, dict) or not isinstance(mode_cfg.get("services"), list) or not mode_cfg["services"]:
                raise ProjectError(f"Invalid worktree mode {mode_name} for {project['id']}")
            for service in mode_cfg["services"]:
                if not isinstance(service, dict) or not isinstance(service.get("ports"), list) or not service["ports"]:
                    raise ProjectError(f"Worktree mode services need managed ports for {project['id']}")
                for port in service["ports"]:
                    match = PORT_TOKEN.fullmatch(str(port))
                    if not match or int(match.group(1)) >= settings["slot_size"]:
                        raise ProjectError(f"Worktree managed ports must use a slot offset in {project['id']}")
            build_steps = mode_cfg.get("build", [])
            if not isinstance(build_steps, list) or any(not isinstance(step, dict) for step in build_steps):
                raise ProjectError(f"Invalid worktree build steps for {project['id']}/{mode_name}")
            outputs = mode_cfg.get("outputs", [])
            if not isinstance(outputs, list) or any(
                not isinstance(rel, str) or not rel or Path(rel).is_absolute() or ".." in Path(rel).parts
                for rel in outputs
            ):
                raise ProjectError(f"Invalid worktree mode outputs for {project['id']}/{mode_name}")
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


def _normalize_worktree_services(root, services):
    for service in services:
        service["ports"] = [int(port) for port in service.get("ports", [])]
        service["cwd"] = str((Path(root) / service.get("cwd", ".")).resolve())
        for check in service.get("checks", []):
            if check.get("type") == "tcp":
                check["port"] = int(check["port"])


def _materialize_worktree(project, slot):
    settings = project["_worktree_template"]
    values = _render_worktree({key: value for key, value in settings.items() if key not in ("port_base", "slot_size", "slots", "id", "name", "root", "parent_id", "branch", "slot")}, settings, slot)
    project.update(values)
    project["slot"] = slot
    _normalize_worktree_services(project["root"], project["services"])
    for mode_cfg in project.get("modes", {}).values():
        _normalize_worktree_services(project["root"], mode_cfg.get("services", []))
        for step in mode_cfg.get("build", []):
            step["cwd"] = str((Path(project["root"]) / step.get("cwd", ".")).resolve())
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


def _prepare_worktree(project, services=None):
    settings = project["_worktree_template"]
    worktree_root = Path(project["root"])
    if worktree_root.is_symlink() or not worktree_root.is_dir():
        raise ProjectError(f"Worktree directory no longer exists for {project['id']}: {worktree_root}")
    worktree_root = worktree_root.resolve()
    admit_services = services if services is not None else project["services"]
    if settings.get("setup") and project.get("_guard"):
        setup_demand = settings.get("setup_startup_mib", max(sum(s.get("startup_mib", 256) for s in admit_services), 1024))
        _admit(project, admit_services, demand_mib=setup_demand)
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

    setup_mem_max = settings.get("setup_memory_max_mib", 2048) if project.get("_guard") else None
    for index, argv in enumerate(project.get("setup", settings.get("setup", []))):
        if project.get("_guard"):
            _run_bounded_command(project, f"setup-{index}", argv, str(worktree_root), {}, _build_log_path(project),
                                 timeout_seconds=300, memory_max_mib=setup_mem_max, mode=None, label="Worktree setup")
        else:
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


def _worktree_template_services(settings):
    services = list(settings.get("services", []))
    seen = {s.get("id") for s in services}
    for mode_cfg in settings.get("modes", {}).values():
        for service in mode_cfg.get("services", []):
            if service.get("id") not in seen:
                services.append(service)
                seen.add(service.get("id"))
    return services


def _worktree_slot_ports(settings, slot):
    ports = []
    for service in _render_worktree(settings["services"], settings, slot):
        ports.extend(int(port) for port in service.get("ports", []))
    for mode_cfg in settings.get("modes", {}).values():
        for service in _render_worktree(mode_cfg.get("services", []), settings, slot):
            ports.extend(int(port) for port in service.get("ports", []))
    return sorted(set(ports))


def _worktree_slot_running(parent_id, path, settings):
    identifier = _worktree_id(parent_id, path)
    stub = {"id": identifier}
    if _active_build(stub):
        return True
    return any(_owned(stub, service) for service in _worktree_template_services(settings))


def _validate_materialized_worktree(project):
    root = Path(project["root"]).resolve()
    guard = project.get("_guard")
    identifier = project["id"]
    service_ids = set()
    project_ports = set()
    for service in project.get("services", []):
        _validate_service(identifier, service, root, guard, service_ids, project_ports, set())
    if "modes" in project:
        _validate_modes(identifier, project["modes"], root, guard, set(), project_ports)
    for check in project.get("external", []):
        _validate_check(check)
    if not _valid_links(project.get("links", {})):
        raise ProjectError(f"Invalid links for {identifier}")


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
            evict_path = None
            for candidate, old_path in choices:
                if not any(_port_busy(port) for port in _worktree_slot_ports(settings, candidate)):
                    slot = candidate
                    evict_path = old_path
                    break
            if slot is None:
                raise ProjectError(f"No free worktree port slots for {parent_id}")
            # Validate materialized worktree BEFORE mutating or evicting registry entries (M5)
            probe = copy.deepcopy(project)
            _materialize_worktree(probe, slot)
            _validate_materialized_worktree(probe)
            if evict_path:
                del assignments[evict_path]
        assignments[path] = {"slot": slot, "used": time.time(), "pending_until": time.time() + 120}
        _write_worktree_registry(registry)
    if project.get("slot") != slot:
        _materialize_worktree(project, slot)
        _validate_materialized_worktree(project)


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
            if entry.get("pending_until", 0) > time.time() or _project_is_busy(project):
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


def _build_log_path(project):
    return STATE_PATH / f".build-{project['id']}.log"


def _building_path(project):
    return STATE_PATH / f".building-{project['id']}.json"


def _stamp_path(project, mode):
    return STATE_PATH / f".stamp-{project['id']}-{mode}.json"


def _available_modes(project):
    configured = project.get("modes")
    if configured is None and project.get("_worktree_template"):
        configured = project["_worktree_template"].get("modes")
    configured = configured or {}
    return ["dev"] + [name for name in ("preview",) if name in configured]


def _mode_services(project, mode="dev"):
    if mode == "dev":
        return project["services"]
    mode_cfg = project.get("modes", {}).get(mode)
    if not mode_cfg:
        raise ProjectError(f"Mode '{mode}' is not configured for {project['id']}")
    return mode_cfg["services"]


def _all_mode_services(project):
    services = list(project.get("services", []))
    for mode_cfg in project.get("modes", {}).values():
        services.extend(mode_cfg.get("services", []))
    return services


def _all_services(project):
    services = list(project.get("services", []))
    seen = {service["id"] for service in services}
    for mode_cfg in project.get("modes", {}).values():
        for service in mode_cfg.get("services", []):
            if service["id"] not in seen:
                services.append(service)
                seen.add(service["id"])
    return services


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


def _birth(pid):
    result = subprocess.run(["ps", "-p", str(pid), "-o", "lstart="], capture_output=True, text=True, check=False)
    return result.stdout.strip() if result.returncode == 0 else ""


def _owned(project, service):
    _reap_spawned()
    try:
        state = json.loads(_state_file(project, service).read_text())
        if not isinstance(state, dict):
            return None
        if state.get("project") not in (None, project["id"]) or state.get("service") not in (None, service["id"]):
            return None
        pid = state["pid"]
        if _birth(pid) == state["birth"] and os.getpgid(pid) == pid:
            return state
        if state.get("scope") and resources.scope_active(state["scope"]):
            return dict(state, orphaned_scope=True)
    except (OSError, ValueError, KeyError, ProcessLookupError):
        pass
    return None


def _read_build_record(project):
    path = _building_path(project)
    try:
        state = json.loads(path.read_text())
        if isinstance(state, dict) and state.get("project") == project["id"]:
            return state
    except (OSError, ValueError):
        pass
    return None


def _active_build(project):
    state = _read_build_record(project)
    if not state:
        return None
    if state.get("phase") == "failed":
        if state.get("scope") and resources.scope_active(state["scope"]):
            return state
        return None
    pid = state.get("pid")
    if isinstance(pid, int) and state.get("birth") and _birth(pid) == state["birth"]:
        return state
    if state.get("scope") and resources.scope_active(state["scope"]):
        return state
    current = _read_build_record(project)
    if current and current.get("op_id") == state.get("op_id") and current.get("phase") != "failed":
        _building_path(project).unlink(missing_ok=True)
    return None


def _failed_build(project):
    state = _read_build_record(project)
    return state if state and state.get("phase") == "failed" else None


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
              "error": redact(str(error))[:600], "finished_at": time.time()}
    if current and current.get("scope") and resources.scope_active(current["scope"]):
        record["scope"] = current["scope"]
        record["pid"] = current.get("pid")
        record["birth"] = current.get("birth")
    _atomic_write_new(_building_path(project), json.dumps(record).encode(), 0o600)


def _active_mode_and_generation(project):
    owned = [state for service in _all_services(project) if (state := _owned(project, service))]
    if not owned:
        return None, None
    chosen = next((s for s in owned if s.get("mode") not in (None, "dev")), owned[0])
    return chosen.get("mode", "dev"), chosen.get("generation")


def _project_is_busy(project):
    if _active_build(project):
        return True
    return any(_owned(project, service) for service in _all_services(project))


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


BUILD_ENV_KEYS = (
    "NODE_ENV", "API_ORIGIN", "BASE_URI", "NEXT_DIST_DIR", "LINEIKA_NEXT_DIST_DIR",
    "NEXT_OUTPUT", "NEXT_PUBLIC_API_URL", "GHOSTFLOW_API_ORIGIN",
    "NUXT_PUBLIC_SITE_URL", "NUXT_PUBLIC_API_BASE", "NUXT_PUBLIC_API_BASE_URL",
    "NUXT_API_PROXY_TARGET", "NUXT_ADMIN_ORIGIN",
)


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
            raise ProjectError(f"Executable not found: {exe}")
        return str(candidate.resolve())
    resolved = shutil.which(exe, path=env.get("PATH"))
    if not resolved:
        raise ProjectError(f"Executable not found on PATH: {exe}")
    return resolved


def _output_digests(project, mode_cfg):
    outputs = mode_cfg.get("outputs", [])
    if not outputs:
        return {}
    root = Path(project["root"]).resolve()
    digests = {}
    for rel in outputs:
        target = (root / rel).resolve()
        if not target.is_relative_to(root) or not target.exists():
            return None
        if target.is_file():
            if target.stat().st_size == 0:
                return None
            file_hash = _file_sha256(target, follow_symlinks=True)
            if not file_hash:
                return None
            digests[rel] = file_hash
        elif target.is_dir():
            if not any(target.iterdir()):
                return None
            digests[rel] = f"dir:{target.stat().st_mtime_ns}"
        else:
            return None
    return digests


def _outputs_present(project, mode_cfg):
    if not mode_cfg.get("outputs"):
        return True
    return _output_digests(project, mode_cfg) is not None


def _build_fingerprint(project, mode):
    mode_cfg = project.get("modes", {}).get(mode)
    if not mode_cfg or not mode_cfg.get("build"):
        return None
    root = Path(project["root"]).resolve()
    try:
        head = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10, check=False)
        dirty = subprocess.run(["git", "-C", str(root), "status", "--porcelain=v1", "-z", "--untracked-files=all"], capture_output=True, timeout=15, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if head.returncode != 0 or dirty.returncode != 0:
        return None
    digest = hashlib.sha256()
    digest.update(f"root={root}\nhead={head.stdout.strip()}\nprofile={selected_profile(project) or ''}\n".encode())
    env_files = list(dict.fromkeys([project.get("profile_env_file", ".env"), *mode_cfg.get("env_files", [])]))
    for rel_env in env_files:
        env_path = (root / rel_env)
        env_digest = _file_sha256(env_path, follow_symlinks=True)
        if env_digest is None:
            return None
        digest.update(f"env_file:{rel_env}={env_digest}\n".encode())
    output_paths = {Path(rel) for rel in mode_cfg.get("outputs", [])}
    entries = dirty.stdout.split(b"\0")
    index = 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if not entry:
            continue
        status_code = entry[:2].decode(errors="replace")
        rel = entry[3:].decode(errors="surrogateescape")
        if status_code[0] in ("R", "C") and index < len(entries):
            index += 1
        rel_path = Path(rel)
        if any(rel_path == out or out in rel_path.parents for out in output_paths):
            continue
        file_digest = _file_sha256(root / rel)
        if file_digest is None:
            return None
        digest.update(f"git:{status_code}:{rel}:{file_digest}\n".encode(errors="surrogateescape"))
    base_env = os.environ.copy()
    tracked_keys = set(BUILD_ENV_KEYS) | set(mode_cfg.get("env_keys", []))
    for runtime_bin in ("node", "bun"):
        rt_path = shutil.which(runtime_bin, path=base_env.get("PATH"))
        if rt_path:
            try:
                rt_stat = Path(rt_path).resolve().stat()
                digest.update(f"rt:{runtime_bin}={rt_path}:{rt_stat.st_mtime_ns}:{rt_stat.st_size}\n".encode())
            except OSError:
                pass
    for step in mode_cfg["build"]:
        step_env = dict(base_env)
        step_env.update(step.get("env", {}))
        try:
            exe_path = _check_executable(step["argv"], step["cwd"], step_env)
            exe_stat = Path(exe_path).stat()
            exe_sig = f"{exe_path}:{exe_stat.st_mtime_ns}:{exe_stat.st_size}"
        except (ProjectError, OSError):
            return None
        effective_keys = sorted(tracked_keys | set(step.get("env", {}).keys()))
        effective_env = [[k, step_env.get(k)] for k in effective_keys if k in step_env]
        step_payload = json.dumps(
            {"id": step["id"], "cwd": step["cwd"], "argv": step["argv"],
             "env": effective_env, "exe": exe_sig},
            sort_keys=True,
        )
        digest.update(step_payload.encode())
        digest.update(b"\n")
    return digest.hexdigest()


def _build_is_cached(project, mode):
    mode_cfg = project.get("modes", {}).get(mode)
    if not mode_cfg or not mode_cfg.get("build"):
        return True, None
    if not mode_cfg.get("outputs"):
        return False, None
    fingerprint = _build_fingerprint(project, mode)
    if not fingerprint:
        return False, None
    try:
        stamp = json.loads(_stamp_path(project, mode).read_text())
    except (OSError, ValueError):
        return False, fingerprint
    if not isinstance(stamp, dict) or stamp.get("fingerprint") != fingerprint:
        return False, fingerprint
    digests = _output_digests(project, mode_cfg)
    if digests is None:
        return False, fingerprint
    expected = stamp.get("outputs")
    if isinstance(expected, dict) and expected != digests:
        return False, fingerprint
    return True, fingerprint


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


def _run_bounded_command(project, step_id, argv, cwd, extra_env, log_path, *, timeout_seconds=300, memory_max_mib=None, mode=None, label="Build", op_id=None):
    env = os.environ.copy()
    env.update(extra_env)
    _check_executable(argv, cwd, env)
    unit, scope = resources.scope_unit(project["id"], step_id) if project.get("_guard") else (None, None)
    cmd = (
        resources.wrap(argv, memory_max_mib=memory_max_mib, unit=unit, runtime_max_sec=timeout_seconds)
        if project.get("_guard") else argv
    )
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("ab", buffering=0) as log:
        log_path.chmod(0o600)
        log.write(f"==> [{time.strftime('%Y-%m-%d %H:%M:%S')}] {label} step: {step_id}\n".encode())
        process = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    deadline = time.monotonic() + timeout_seconds
    timed_out = False
    cleanup_failed_scope = None
    step_op_id = op_id or secrets.token_hex(6)
    try:
        birth = _birth(process.pid)
        building = {"op_id": step_op_id, "project": project["id"], "pid": process.pid, "birth": birth, "scope": scope,
                    "mode": mode or "setup", "phase": "building", "step": step_id, "started_at": time.time()}
        _atomic_write_new(_building_path(project), json.dumps(building).encode(), 0o600)
        while True:
            rc = process.poll()
            if rc is not None:
                break
            if time.monotonic() >= deadline:
                timed_out = True
                break
            time.sleep(0.2)
        if timed_out:
            scope_ok = _stop_process_and_scope(process.pid, scope, timeout=8)
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
            if not scope_ok:
                cleanup_failed_scope = scope
                raise ProjectError(f"{label} step '{step_id}' for {project['id']} timed out after {timeout_seconds}s and scope {scope} is still active")
            raise ProjectError(f"{label} step '{step_id}' for {project['id']} timed out after {timeout_seconds}s; inspect build logs")
        if scope and resources.scope_active(scope):
            if not resources.stop_scope(scope, timeout=5):
                cleanup_failed_scope = scope
                raise ProjectError(f"{label} step '{step_id}' for {project['id']} left active scope {scope}")
        if rc != 0:
            tail = _read_log_tail(log_path, lines=20)
            raise ProjectError(f"{label} step '{step_id}' failed for {project['id']} (exit {rc}): {tail[-500:].strip()}")
    except BaseException:
        if process.poll() is None:
            if not _stop_process_and_scope(process.pid, scope, timeout=5):
                cleanup_failed_scope = scope
        raise
    finally:
        if not cleanup_failed_scope and op_id is None:
            _clear_build_record(project, step_op_id)


def _read_log_tail(path, lines=80):
    if not path.exists():
        return ""
    with path.open("rb") as handle:
        handle.seek(max(0, path.stat().st_size - 65536))
        return redact("\n".join(handle.read().decode(errors="replace").splitlines()[-min(lines, 200):]))


def status(project):
    modes = _available_modes(project)
    building = _active_build(project)
    failed = None if building else _failed_build(project)
    if project.get("parent_id") and project.get("slot") is None:
        state_val = "building" if building else "failed" if failed else "stopped"
        result = {"id": project["id"], "name": project["name"], "root": project["root"],
                  "state": state_val, "services": [], "external": [], "links": {},
                  "profiles": list(project.get("profiles", {})), "profile": selected_profile(project),
                  "modes": modes, "mode": None, "generation": None,
                  "parent_id": project["parent_id"], "branch": project["branch"], "slot": None, "created_at": project.get("created_at")}
        if building:
            result["building"] = {"op_id": building.get("op_id"), "mode": building.get("mode"), "phase": building.get("phase", "building"), "step": building.get("step")}
        elif failed:
            result["building"] = {"op_id": failed.get("op_id"), "mode": failed.get("mode"), "phase": "failed", "error": failed.get("error")}
        if project.get("source"):
            result["source"] = project["source"]
        return result
    active_mode, generation = _active_mode_and_generation(project)
    display_mode = active_mode or (building.get("mode") if building and building.get("mode") in project.get("modes", {}) else "dev")
    active_services = _mode_services(project, display_mode) if (display_mode == "dev" or display_mode in project.get("modes", {})) else project["services"]
    services = []
    for service in active_services:
        owned = _owned(project, service)
        checks = [{"id": c.get("id", c.get("url", str(c.get("port")))), "ok": _check(c)} for c in service.get("checks", [])]
        busy = [port for port in service.get("ports", []) if _port_busy(port)]
        state = "running" if owned and not owned.get("orphaned_scope") and all(c["ok"] for c in checks) else "starting" if owned else "conflict" if busy else "stopped"
        services.append({"id": service["id"], "state": state, "checks": checks, "busy_ports": busy, "listeners": [listener for port in busy for listener in _port_listeners(port)] if not owned else [], "pid": owned["pid"] if owned else None})
    external = [{"id": c.get("id", c.get("url", str(c.get("port")))), "ok": _check(c)} for c in project.get("external", [])]
    states = {s["state"] for s in services}
    if building:
        overall = "building"
    elif failed and states == {"stopped"}:
        overall = "failed"
    else:
        overall = "conflict" if "conflict" in states else "stopped" if states == {"stopped"} else "running" if states == {"running"} and all(c["ok"] for c in external) else "degraded"
    profiles = project.get("profiles", {})
    profile = selected_profile(project)
    mode_links = project.get("modes", {}).get(display_mode, {}).get("links") if display_mode != "dev" else None
    links = mode_links or profiles.get(profile, {}).get("links", project.get("links", {}))
    result = {"id": project["id"], "name": project.get("name", project["id"]), "root": project["root"],
              "state": overall, "services": services, "external": external, "links": links,
              "profiles": list(profiles), "profile": profile,
              "modes": modes, "mode": active_mode, "generation": generation}
    if building:
        result["building"] = {"op_id": building.get("op_id"), "mode": building.get("mode"), "phase": building.get("phase", "building"), "step": building.get("step")}
    elif failed and overall == "failed":
        result["building"] = {"op_id": failed.get("op_id"), "mode": failed.get("mode"), "phase": "failed", "error": failed.get("error")}
    if project.get("parent_id"):
        result.update(parent_id=project["parent_id"], branch=project["branch"], slot=project["slot"], created_at=project.get("created_at"))
        if project.get("source"):
            result["source"] = project["source"]
    elif "_worktree_count" in project:
        result["worktree_count"] = project["_worktree_count"]
        if isinstance(project["worktrees"], list):
            result["worktree_sources"] = [{"name": source["name"], "root": source["root"]} for source in project["_worktree_sources"]]
    return result


def _spawn(project, service, *, mode="dev", generation=None):
    conflicts = [port for port in service.get("ports", []) if _port_busy(port)]
    if conflicts:
        raise ProjectError(f"{project['id']}/{service['id']}: ports in use by another process: {conflicts}")
    log_path = STATE_PATH / f"{project['id']}-{service['id']}.log"
    env = os.environ.copy()
    env.update(service.get("env", {}))
    unit, scope = resources.scope_unit(project["id"], service["id"]) if project.get("_guard") else (None, None)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("ab", buffering=0) as log:
        log_path.chmod(0o600)
        if project.get("_guard"):
            argv = resources.wrap(service["argv"], memory_max_mib=service.get("memory_max_mib"), unit=unit)
        else:
            argv = service["argv"]
        process = subprocess.Popen(argv, cwd=service["cwd"], env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    SPAWNED[process.pid] = process
    birth = _birth(process.pid)
    if not birth:
        if scope:
            resources.stop_scope(scope, timeout=3)
        raise ProjectError(f"{project['id']}/{service['id']} exited immediately; see logs")
    state = {"project": project["id"], "service": service["id"], "mode": mode, "generation": generation,
             "pid": process.pid, "birth": birth}
    if project.get("_guard"):
        state["startup_mib"] = service.get("startup_mib", 256)
        state["scope"] = scope
        if service.get("memory_max_mib") is not None:
            state["memory_max_mib"] = service["memory_max_mib"]
    try:
        _atomic_write_new(_state_file(project, service), json.dumps(state).encode(), 0o600)
    except BaseException:
        _stop_process_and_scope(process.pid, scope, timeout=5)
        raise


def _capacity(guard, replacing=()):
    sample = resources.snapshot(guard)
    reserved = 0
    usage = {}
    for path in STATE_PATH.glob("*.json"):
        if path.name.startswith("."):
            continue
        try:
            state = json.loads(path.read_text())
            if not isinstance(state, dict) or "startup_mib" not in state or _birth(state["pid"]) != state["birth"]:
                continue
        except (KeyError, ValueError, OSError):
            continue
        try:
            anon = resources.scope_anon(state["pid"])
        except (KeyError, ValueError, OSError):
            anon = 0
        if path in replacing:
            sample = dict(sample, available_mib=sample["available_mib"] + anon)
            continue
        usage[path.stem] = anon
        reserved += max(0, state["startup_mib"] - anon)
    return dict(sample, reserved_mib=reserved, scope_anon_mib=usage)


def _build_demand_mib(mode_cfg):
    if not mode_cfg.get("build"):
        return 0
    if "build_startup_mib" in mode_cfg:
        return mode_cfg["build_startup_mib"]
    serve_sum = sum(s.get("startup_mib", 256) for s in mode_cfg.get("services", []))
    return max(serve_sum, 2048)


def _sample_with_replacement(sample, project):
    owned_states = [
        (service, state) for service in _all_services(project)
        if (state := _owned(project, service))
    ]
    if not owned_states:
        return sample
    usage = sample.get("scope_anon_mib", {})
    freed_anon = 0
    freed_reserved = 0
    for service, state in owned_states:
        stem = _state_file(project, service).stem
        anon = usage.get(stem, 0)
        freed_anon += anon
        if "startup_mib" in state:
            freed_reserved += max(0, state["startup_mib"] - anon)
    return dict(
        sample,
        available_mib=sample["available_mib"] + freed_anon,
        reserved_mib=max(0, sample.get("reserved_mib", 0) - freed_reserved),
    )


def _mode_resource_estimates(sample, guard, project):
    active_mode, _ = _active_mode_and_generation(project)
    replace_sample = _sample_with_replacement(sample, project)
    estimates = {}
    if active_mode == "dev":
        dev_pending = [s for s in project["services"] if not _owned(project, s)]
        estimates["dev"] = resources.decision(sample, guard, dev_pending)
        estimates["dev_replace"] = resources.decision(replace_sample, guard, project["services"])
    else:
        dev_sample = replace_sample if active_mode else sample
        estimates["dev"] = resources.decision(dev_sample, guard, project["services"])
    preview_cfg = project.get("modes", {}).get("preview")
    if preview_cfg:
        preview_services = preview_cfg["services"]
        cached, _ = _build_is_cached(project, "preview")
        serve_mib = sum(s.get("startup_mib", 256) for s in preview_services)
        cold_mib = max(_build_demand_mib(preview_cfg), serve_mib)
        if active_mode == "preview":
            cached_pending = [s for s in preview_services if not _owned(project, s)]
            estimates["preview_cached"] = resources.decision(sample, guard, cached_pending)
        else:
            prev_sample = replace_sample if active_mode else sample
            estimates["preview_cached"] = resources.decision(prev_sample, guard, preview_services)
        estimates["preview_cold"] = resources.decision(replace_sample if active_mode else sample, guard, preview_services, demand_mib=cold_mib)
        estimates["preview_effective"] = estimates["preview_cached"] if cached else estimates["preview_cold"]
        estimates["preview_build_cached"] = cached
    return estimates


def resource_report(projects):
    if not projects or not projects[0].get("_guard"):
        return {"enabled": False}
    guard = projects[0]["_guard"]
    sample = _capacity(guard)
    decisions = {}
    for project in projects:
        if project["services"]:
            active_mode, _ = _active_mode_and_generation(project)
            cur_services = _mode_services(project, active_mode or "dev")
            pending = [s for s in cur_services if not _owned(project, s)]
            entry = resources.decision(sample, guard, pending)
            if "preview" in project.get("modes", {}):
                entry["modes"] = _mode_resource_estimates(sample, guard, project)
            decisions[project["id"]] = entry
    return {"enabled": True, "sample": sample, "projects": decisions}


def _admit(project, pending, replacing=(), *, demand_mib=None, mode="dev"):
    guard = project.get("_guard")
    if guard and (pending or (demand_mib is not None and demand_mib > 0)):
        sample = _capacity(guard, replacing)
        decision = resources.decision(sample, guard, pending, demand_mib=demand_mib)
        if not decision["allowed"]:
            message = f"{project['id']} start deferred: " + ", ".join(decision["reasons"])
            capacity_only = bool(decision["reasons"]) and all(reason.startswith("need ") for reason in decision["reasons"])
            if mode == "dev" and capacity_only and "preview" in project.get("modes", {}):
                preview_cfg = project["modes"]["preview"]
                cached, _ = _build_is_cached(project, "preview")
                preview_services = preview_cfg["services"]
                serve_mib = sum(s.get("startup_mib", 256) for s in preview_services)
                req_mib = serve_mib if cached else max(_build_demand_mib(preview_cfg), serve_mib)
                preview_decision = resources.decision(sample, guard, preview_services, demand_mib=req_mib)
                if preview_decision["allowed"]:
                    message += f" (hint: 'preview' mode fits at ~{preview_decision['required_mib']} MiB; pass mode='preview' if HMR is not needed)"
            raise ProjectError(message)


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


def _idle_services(project):
    active_mode, _ = _active_mode_and_generation(project)
    if active_mode and active_mode in project.get("modes", {}):
        return project["modes"][active_mode]["services"]
    return project["services"]


def _idle_owners(project):
    return [_owned(project, s) for s in _idle_services(project)]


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
        owners = _idle_owners(project)
        if not project.get("idle_minutes") or not owners or not all(owners):
            raise ProjectError("Requires a running project with idle shutdown enabled")
        return {"hold_until_epoch": _touch_idle(project, hold=True)}


def _idle_activity(project, previous):
    services = _idle_services(project)
    ports = {port for s in services for port in s.get("ports", [])}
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
    for service, owner in zip(services, owners):
        log = STATE_PATH / f"{project['id']}-{service['id']}.log"
        if owner and log.stat().st_mtime >= previous:
            return True
    return False


def idle_sweep(projects):
    report = {}
    for project in projects:
        if not project.get("idle_minutes") or not project["services"]:
            continue
        with _try_locked(project) as acquired:
            if not acquired:
                continue
            if _active_build(project):
                continue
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


def _validate_start_args(project, mode, rebuild):
    if mode is not None and mode not in SUPPORTED_MODES:
        raise ProjectError(f"Unsupported mode: {mode}")
    if mode == "preview" and "preview" not in _available_modes(project):
        raise ProjectError(f"Mode 'preview' is not configured for {project['id']}")
    if type(rebuild) is not bool:
        raise ProjectError("rebuild must be boolean")
    if rebuild and mode == "dev":
        raise ProjectError("rebuild is only supported for preview mode")


def _preflight_switch(project, target_mode, target_services, mode_cfg, active_mode, active_gen, expected_generation, needs_build, rebuild):
    if expected_generation is not None and active_gen != expected_generation:
        raise ProjectError("Runtime generation changed; refresh status")
    switching = active_mode is not None and active_mode != target_mode
    destructive = switching or (active_mode is not None and (needs_build or rebuild))
    if destructive:
        hold_until = _idle_read(project).get("until", 0)
        if hold_until > time.time() and expected_generation is None:
            raise ProjectError(f"{project['id']} has an active keep_alive hold in '{active_mode}' mode; pass expected_generation or stop explicitly")
    base_env = os.environ.copy()
    if needs_build:
        for step in mode_cfg.get("build", []):
            step_env = dict(base_env)
            step_env.update(step.get("env", {}))
            _check_executable(step["argv"], step["cwd"], step_env)
    for service in target_services:
        svc_env = dict(base_env)
        svc_env.update(service.get("env", {}))
        _check_executable(service["argv"], service["cwd"], svc_env)
    active_services = _mode_services(project, active_mode) if active_mode else []
    self_ports = {port for s in active_services if _owned(project, s) for port in s.get("ports", [])}
    for service in target_services:
        if not _owned(project, service) or destructive:
            foreign = [port for port in service.get("ports", []) if _port_busy(port) and port not in self_ports]
            if foreign:
                raise ProjectError(f"{project['id']}/{service['id']}: ports in use by another process: {foreign}")
    return switching


def _spawn_async_start(project, config_path, mode, rebuild, expected_generation):
    op_id = secrets.token_hex(6)
    cli = Path(DEVKIT_ROOT) / "bin/devkit-projects"
    cmd = [sys.executable, str(cli), "--config", str(config_path), "start", project["id"], "--mode", mode, "--op-id", op_id]
    if rebuild:
        cmd.append("--rebuild")
    if expected_generation:
        cmd.extend(["--expected-generation", expected_generation])
    env = os.environ.copy()
    env["DEVKIT_PROJECTS_STATE_DIR"] = str(STATE_PATH)
    log_path = _build_log_path(project)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    # Publish atomic operation record BEFORE spawning so worker never races parent
    placeholder = {"op_id": op_id, "project": project["id"], "pid": os.getpid(), "birth": _birth(os.getpid()),
                   "scope": None, "mode": mode, "expected_generation": expected_generation,
                   "phase": "queued", "step": "queued", "started_at": time.time()}
    _atomic_write_new(_building_path(project), json.dumps(placeholder).encode(), 0o600)
    try:
        with log_path.open("ab", buffering=0) as log:
            log_path.chmod(0o600)
            process = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    except BaseException:
        _clear_build_record(project, op_id)
        raise
    SPAWNED[process.pid] = process
    birth = _birth(process.pid)
    current = _read_build_record(project)
    if current and current.get("op_id") == op_id and current.get("phase") == "queued":
        updated = dict(placeholder, pid=process.pid, birth=birth)
        _atomic_write_new(_building_path(project), json.dumps(updated).encode(), 0o600)
    return status(project)


def start(project, timeout=60, mode=None, rebuild=False, expected_generation=None, async_config_path=None, op_id=None):
    _validate_start_args(project, mode, rebuild)
    if async_config_path is not None:
        with _try_locked(project) as acquired:
            if not acquired:
                active = _active_build(project)
                if active:
                    if mode is not None and active.get("mode") != mode:
                        raise ProjectError(f"{project['id']} is currently building '{active.get('mode')}' (op {active.get('op_id')}); wait before requesting '{mode}'")
                    return status(project)
                raise ProjectError(f"{project['id']} has another operation in progress; retry shortly")
            active = _active_build(project)
            if active:
                if mode is not None and active.get("mode") != mode:
                    raise ProjectError(f"{project['id']} is currently building '{active.get('mode')}' (op {active.get('op_id')}); wait before requesting '{mode}'")
                return status(project)
            active_mode, active_gen = _active_mode_and_generation(project)
            effective_mode = mode if mode is not None else (active_mode or "dev")
            # Omitted mode preserves an already-running runtime identically to synchronous start (B1)
            if mode is None and active_mode is not None and not rebuild:
                cur_services = _mode_services(project, active_mode)
                if all(_owned(project, s) for s in cur_services):
                    if expected_generation is not None and active_gen != expected_generation:
                        raise ProjectError("Runtime generation changed; refresh status")
                    return status(project)
            if effective_mode == "preview":
                unassigned = bool(project.get("parent_id") and project.get("slot") is None)
                mode_cfg = (project.get("_worktree_template") or {}).get("modes", {}).get("preview", {}) if unassigned else project.get("modes", {}).get("preview", {})
                if mode_cfg.get("build"):
                    if unassigned:
                        if expected_generation is not None and active_gen != expected_generation:
                            raise ProjectError("Runtime generation changed; refresh status")
                        return _spawn_async_start(project, async_config_path, effective_mode, rebuild, expected_generation)
                    cached, _ = _build_is_cached(project, "preview")
                    if rebuild or not cached:
                        target_services = _mode_services(project, "preview")
                        _preflight_switch(project, "preview", target_services, mode_cfg, active_mode, active_gen, expected_generation, True, rebuild)
                        return _spawn_async_start(project, async_config_path, effective_mode, rebuild, expected_generation)
        if project.get("_guard"):
            with _try_locked({"id": ".startup"}) as startup_free:
                if not startup_free:
                    raise ProjectError("Another guarded project build or start is in progress; retry shortly or inspect projects_status")
                return _start(project, timeout, mode=mode, rebuild=rebuild, expected_generation=expected_generation, op_id=op_id)
    with _startup_lock(project):
        return _start(project, timeout, mode=mode, rebuild=rebuild, expected_generation=expected_generation, op_id=op_id)


def _start(project, timeout, admitted=False, mode=None, rebuild=False, expected_generation=None, op_id=None):
    _validate_start_args(project, mode, rebuild)
    target_mode = "dev"
    target_services = project["services"]
    spawned_now = []
    try:
        if project.get("parent_id"):
            _assign_worktree_slot(project)
        with _locked(project):
            active_mode, active_gen = _active_mode_and_generation(project)
            target_mode = mode if mode is not None else (active_mode or "dev")
            _validate_start_args(project, target_mode, rebuild)
            target_services = _mode_services(project, target_mode)
            mode_cfg = project.get("modes", {}).get(target_mode, {}) if target_mode != "dev" else {}
            if rebuild and not mode_cfg.get("build"):
                raise ProjectError(f"Mode '{target_mode}' has no build steps for {project['id']}")
            already_all_owned = active_mode == target_mode and all(_owned(project, s) for s in target_services)
            cached, _ = _build_is_cached(project, target_mode) if mode_cfg.get("build") else (True, None)
            pure_reuse = already_all_owned and not rebuild and (mode is None or cached)
            if pure_reuse:
                if expected_generation is not None and active_gen != expected_generation:
                    raise ProjectError("Runtime generation changed; refresh status")
                _clear_build_record(project, op_id)
            else:
                if _failed_build(project):
                    _clear_build_record(project)
                if project.get("parent_id"):
                    _prepare_worktree(project, target_services)
                cached, _ = _build_is_cached(project, target_mode) if mode_cfg.get("build") else (True, None)
                needs_build = bool(mode_cfg.get("build")) and (rebuild or not cached)
                switching = _preflight_switch(project, target_mode, target_services, mode_cfg, active_mode, active_gen, expected_generation, needs_build, rebuild)
                will_stop_existing = switching or (active_mode is not None and needs_build)
                if not admitted and project.get("_guard"):
                    replacing = {_state_file(project, s) for s in _all_services(project) if _owned(project, s)} if will_stop_existing else ()
                    if needs_build:
                        serve_mib = sum(s.get("startup_mib", 256) for s in target_services)
                        _admit(project, target_services, replacing, demand_mib=max(_build_demand_mib(mode_cfg), serve_mib), mode=target_mode)
                    else:
                        pending_est = target_services if will_stop_existing else [s for s in target_services if not _owned(project, s)]
                        _admit(project, pending_est, replacing, mode=target_mode)
                if will_stop_existing:
                    _stop_locked(project)
                if needs_build:
                    pre_fp = _build_fingerprint(project, target_mode)
                    _stamp_path(project, target_mode).unlink(missing_ok=True)
                    log_path = _build_log_path(project)
                    log_path.parent.mkdir(parents=True, exist_ok=True)
                    log_path.write_bytes(b"")
                    log_path.chmod(0o600)
                    if project.get("_guard"):
                        _admit(project, target_services, demand_mib=_build_demand_mib(mode_cfg), mode=target_mode)
                    for step in mode_cfg["build"]:
                        _run_bounded_command(
                            project, step["id"], step["argv"], step["cwd"], step.get("env", {}), log_path,
                            timeout_seconds=step.get("timeout_seconds", 300),
                            memory_max_mib=step.get("memory_max_mib"), mode=target_mode, label="Build", op_id=op_id,
                        )
                    if not _outputs_present(project, mode_cfg):
                        raise ProjectError(f"{project['id']} build completed, but expected outputs are missing")
                    post_fp = _build_fingerprint(project, target_mode)
                    if pre_fp is not None and post_fp is not None and post_fp != pre_fp:
                        raise ProjectError(f"{project['id']} inputs changed during build; refusing to serve mixed artifacts (rerun start to rebuild)")
                    if pre_fp is not None and post_fp == pre_fp and mode_cfg.get("outputs"):
                        stamp = {"fingerprint": post_fp, "outputs": _output_digests(project, mode_cfg),
                                 "built_at": time.time(), "mode": target_mode}
                        _atomic_write_new(_stamp_path(project, target_mode), json.dumps(stamp).encode(), 0o600)
                for service in target_services:
                    if not _owned(project, service):
                        conflicts = [port for port in service.get("ports", []) if _port_busy(port)]
                        if conflicts:
                            raise ProjectError(f"{project['id']}/{service['id']}: ports in use by another process: {conflicts}")
                pending = [s for s in target_services if not _owned(project, s)]
                if pending and project.get("_guard") and (not admitted or needs_build or will_stop_existing):
                    _admit(project, pending, mode=target_mode)
                generation = active_gen if (active_mode == target_mode and active_gen and not will_stop_existing) else secrets.token_hex(6)
                try:
                    for service in pending:
                        _spawn(project, service, mode=target_mode, generation=generation)
                        spawned_now.append((service, generation))
                except BaseException:
                    for service, gen in spawned_now:
                        _stop_service(project, service, expected_generation=gen)
                    raise
                _touch_idle(project)
                _clear_build_record(project, op_id)
    except ProjectError as error:
        _record_build_failure(project, op_id, target_mode, error)
        raise
    except BaseException as error:
        _record_build_failure(project, op_id, target_mode, error)
        raise
    finally:
        if project.get("parent_id"):
            _clear_worktree_pending(project)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        current = status(project)
        if current["state"] == "running":
            return current
        if current["state"] == "conflict" or any(not _owned(project, s) for s in target_services):
            break
        time.sleep(0.5)
    current = status(project)
    if current["state"] == "running":
        return current
    if all(service["state"] == "running" for service in current["services"]):
        failed = ", ".join(check["id"] for check in current["external"] if not check["ok"])
        error = ProjectError(f"{project['id']} started, but external checks did not become healthy: {failed}")
        _record_build_failure(project, op_id, target_mode, error)
        raise error
    if spawned_now:
        with _locked(project):
            for service, gen in spawned_now:
                _stop_service(project, service, expected_generation=gen)
    error = ProjectError(f"{project['id']} did not become healthy ({current['state']}); inspect logs and external checks")
    _record_build_failure(project, op_id, target_mode, error)
    raise error


def _stop_service(project, service, expected_generation=None):
    state = _owned(project, service)
    if not state:
        return
    if expected_generation is not None and state.get("generation") != expected_generation:
        return
    scope = state.get("scope")
    scope_ok = _stop_process_and_scope(state["pid"], scope, orphaned_scope=bool(state.get("orphaned_scope")), timeout=8)
    if not state.get("orphaned_scope") and state["pid"] in SPAWNED:
        try:
            SPAWNED.pop(state["pid"]).wait(timeout=1)
        except subprocess.TimeoutExpired:
            pass
    if scope and not scope_ok:
        raise ProjectError(f"{project['id']}/{service['id']} scope {scope} is still active after stop")
    _state_file(project, service).unlink(missing_ok=True)


def _stop_locked(project):
    services = _all_services(project)
    owned = [(service, _owned(project, service)) for service in services]
    for _, state in owned:
        if state and not state.get("orphaned_scope"):
            try:
                os.killpg(state["pid"], signal.SIGTERM)
            except ProcessLookupError:
                pass
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        still_running = False
        for service, state in owned:
            if not state or state.get("orphaned_scope"):
                continue
            live = _owned(project, service)
            if live and not live.get("orphaned_scope"):
                still_running = True
                break
        if not still_running:
            break
        time.sleep(0.2)
    failed_scopes = []
    for service, state in owned:
        if not state:
            sf = _state_file(project, service)
            try:
                raw = json.loads(sf.read_text())
                if (isinstance(raw, dict)
                        and raw.get("project") in (None, project["id"])
                        and raw.get("service") in (None, service["id"])
                        and not (raw.get("scope") and resources.scope_active(raw["scope"]))):
                    sf.unlink(missing_ok=True)
            except (OSError, ValueError):
                pass
            continue
        live = _owned(project, service)
        if live and not live.get("orphaned_scope"):
            try:
                os.killpg(live["pid"], signal.SIGKILL)
            except ProcessLookupError:
                pass
        if not state.get("orphaned_scope") and state["pid"] in SPAWNED:
            try:
                SPAWNED.pop(state["pid"]).wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
        scope = state.get("scope")
        if scope and not resources.stop_scope(scope, timeout=8):
            failed_scopes.append(f"{service['id']} ({scope})")
            continue
        _state_file(project, service).unlink(missing_ok=True)
    if failed_scopes:
        raise ProjectError(f"{project['id']} failed to stop scopes: {', '.join(failed_scopes)}")


def stop(project, generation=None, nonblocking=False):
    if project.get("parent_id") and project.get("slot") is None:
        return status(project)
    lock_cm = _try_locked(project) if nonblocking else _locked(project)
    with lock_cm as acquired:
        if nonblocking and not acquired:
            raise ProjectError(f"{project['id']} has an active build or operation in progress; retry shortly or inspect projects_status")
        if generation is not None:
            _, active_gen = _active_mode_and_generation(project)
            if active_gen is not None and active_gen != generation:
                raise ProjectError("Runtime generation changed; refusing to stop replacement runtime")
        _stop_locked(project)
        if _failed_build(project):
            _clear_build_record(project)
    return status(project)


def release_port(project, port, pid, birth):
    if type(port) is not int or type(pid) is not int or not isinstance(birth, str) or not birth:
        raise ProjectError("Port, PID, and process identity required")
    if not any(port in service.get("ports", []) for service in _all_mode_services(project)):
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


def select_profile(project, name, nonblocking=False):
    if nonblocking:
        if project.get("_guard"):
            with _try_locked({"id": ".startup"}) as startup_free:
                if not startup_free:
                    raise ProjectError("Another guarded project build or start is in progress; retry shortly or inspect projects_status")
                with _try_locked(project) as proj_free:
                    if not proj_free:
                        raise ProjectError(f"{project['id']} has an active build or operation in progress; retry shortly or inspect projects_status")
                return _select_profile(project, name)
        with _try_locked(project) as proj_free:
            if not proj_free:
                raise ProjectError(f"{project['id']} has an active build or operation in progress; retry shortly or inspect projects_status")
        return _select_profile(project, name)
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
    active_mode = None
    path = None
    original = None
    try:
        with _locked(project):
            if assigned_pending:
                _prepare_worktree(project)
            elif project.get("parent_id"):
                _detach_shared_worktree_env(project)
            if selected_profile(project) == name:
                return status(project)
            active_mode, _ = _active_mode_and_generation(project)
            active_services = _mode_services(project, active_mode) if active_mode else project["services"]
            self_ports = {port for s in active_services if _owned(project, s) for port in s.get("ports", [])}
            if any(not _owned(project, service) and any(_port_busy(port) and port not in self_ports for port in service.get("ports", [])) for service in active_services):
                raise ProjectError("Cannot switch profile while an external server uses this project's ports")
            if active_mode:
                replacing = {_state_file(project, s) for s in _all_services(project) if _owned(project, s)}
                if active_mode == "preview" and project.get("modes", {}).get("preview", {}).get("build"):
                    mode_cfg = project["modes"]["preview"]
                    serve_mib = sum(s.get("startup_mib", 256) for s in active_services)
                    _admit(project, active_services, replacing, demand_mib=max(_build_demand_mib(mode_cfg), serve_mib), mode=active_mode)
                else:
                    _admit(project, active_services, replacing, mode=active_mode)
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
                    try:
                        subprocess.run(argv, cwd=project["root"], capture_output=True, timeout=30, check=False)
                    except (OSError, subprocess.TimeoutExpired):
                        pass
                restore_note = ""
                if active_mode:
                    try:
                        can_restore = active_mode == "dev" or _build_is_cached(project, active_mode)[0]
                        if can_restore:
                            _admit(project, active_services, mode=active_mode)
                            gen = secrets.token_hex(6)
                            restored = []
                            try:
                                for service in active_services:
                                    _spawn(project, service, mode=active_mode, generation=gen)
                                    restored.append(service)
                            except BaseException:
                                for service in restored:
                                    _stop_service(project, service)
                                raise
                        else:
                            restore_note = " (previous preview build unavailable; project left stopped)"
                    except (ProjectError, OSError) as restore_error:
                        restore_note = f" (project left stopped: {restore_error})"
                raise ProjectError(f"{error}{restore_note}") from error
    finally:
        if assigned_pending:
            _clear_worktree_pending(project)
    if active_mode:
        try:
            return _start(project, 60, mode=active_mode, admitted=(active_mode == "dev"))
        except (ProjectError, OSError) as start_error:
            restore_note = ""
            if path is not None and original is not None:
                with _locked(project):
                    _stop_locked(project)
                    _atomic_write(path, original)
                    for argv in project.get("profile_hooks", []):
                        try:
                            subprocess.run(argv, cwd=project["root"], capture_output=True, timeout=30, check=False)
                        except (OSError, subprocess.TimeoutExpired):
                            pass
                try:
                    _start(project, 60, mode=active_mode)
                    restore_note = " (restored previous profile)"
                except (ProjectError, OSError) as restore_error:
                    restore_note = f" (previous profile restored in env, runtime stopped: {restore_error})"
            raise ProjectError(f"{start_error}{restore_note}") from start_error
    return status(project)


def logs(project, service_id, lines=80):
    if service_id == "build":
        return _read_log_tail(_build_log_path(project), lines=lines)
    service = next((item for item in _all_services(project) if item["id"] == service_id), None)
    if service is None:
        raise ProjectError(f"Unknown service: {service_id}")
    return _read_log_tail(STATE_PATH / f"{project['id']}-{service_id}.log", lines=lines)
