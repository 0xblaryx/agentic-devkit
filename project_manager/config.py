import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit


DEVKIT_ROOT = str(Path(__file__).resolve().parent.parent)
IDENTIFIER = re.compile(r"^[a-z][a-z0-9_-]*$")
PROFILE_IDENTIFIER = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
ENV_KEY = re.compile(r"^[A-Z][A-Z0-9_]*$")
SUPPORTED_MODES = ("dev", "preview")
RESERVED_SERVICE_IDS = {"build"}
PORT_TOKEN = re.compile(r"\{port(\d+)\}")
SECRET = re.compile(r'''(?i)(["']?\b[a-z0-9_-]*(?:password|token|secret|(?:api|app|private|access)[_-]?key|authorization|cookie|database[_-]?url|redis[_-]?url|dsn)\b["']?\s*[:=]\s*)(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s,}]+)''')
AUTHORIZATION = re.compile(r"(?i)(\bAuthorization\s*[:=]\s*)[^\r\n]+")
BEARER = re.compile(r"(?i)\bBearer\s+[^\s,}\]]+")
URL_CREDENTIALS = re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://)[^\s/@]+:[^\s/@]+@")
BUILD_ENV_KEYS = (
    "NODE_ENV", "API_ORIGIN", "BASE_URI", "NEXT_DIST_DIR", "LINEIKA_NEXT_DIST_DIR",
    "NEXT_OUTPUT", "NEXT_PUBLIC_API_URL", "GHOSTFLOW_API_ORIGIN",
    "NUXT_PUBLIC_SITE_URL", "NUXT_PUBLIC_API_BASE", "NUXT_PUBLIC_API_BASE_URL",
    "NUXT_API_PROXY_TARGET", "NUXT_ADMIN_ORIGIN",
)


class ProjectError(Exception):
    pass


def _safe_expanduser(path):
    p = Path(path)
    try:
        return p.expanduser()
    except RuntimeError:
        return p


def canonical_config_path():
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = _safe_expanduser(xdg) if xdg else (Path.home() / ".config")
    return base / "agentic-devkit" / "projects.json"


def resolve_config_path(devkit_root=None):
    explicit = os.environ.get("DEVKIT_PROJECTS_CONFIG")
    if explicit:
        return _safe_expanduser(explicit)
    canonical = canonical_config_path()
    if canonical.exists() or canonical.is_symlink():
        return canonical
    root = Path(devkit_root) if devkit_root is not None else Path(DEVKIT_ROOT)
    return root / "projects.json"


CONFIG_PATH = resolve_config_path()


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


def find_project(projects, identifier):
    for project in projects:
        if project["id"] == identifier:
            return project
    raise ProjectError(f"Unknown project: {identifier}")


def load_config(path=None):
    from .worktrees import _discover_worktrees

    path = resolve_config_path() if path is None else _safe_expanduser(path)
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
        root = _safe_expanduser(project.get("root", ""))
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
