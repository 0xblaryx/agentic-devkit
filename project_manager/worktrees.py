import copy
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

from . import builds, config, state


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
        raise config.ProjectError(f"Cannot list worktrees for {root}: {error}") from error
    if result.returncode:
        raise config.ProjectError(f"Cannot list worktrees for {root}: {result.stderr.strip()}")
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
        return json.loads((state.STATE_PATH / "worktree-slots.json").read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise config.ProjectError(f"Cannot read worktree slots: {error}") from error


def _write_worktree_registry(registry):
    descriptor, temp = tempfile.mkstemp(prefix=".worktree-slots-", dir=state.STATE_PATH)
    try:
        with os.fdopen(descriptor, "w") as handle:
            json.dump(registry, handle)
        os.chmod(temp, 0o600)
        os.replace(temp, state.STATE_PATH / "worktree-slots.json")
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def _worktree_settings(project, settings):
    if not isinstance(settings, dict):
        raise config.ProjectError(f"Invalid worktree settings for {project['id']}")
    if "slots" not in settings and isinstance(settings.get("slot_size"), int) and settings["slot_size"] > 0:
        settings["slots"] = max(1, 10 // settings["slot_size"])
    for key in ("port_base", "slot_size", "slots"):
        value = settings.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise config.ProjectError(f"Invalid worktree {key} for {project['id']}")
    if settings["port_base"] + settings["slots"] * settings["slot_size"] > 65536:
        raise config.ProjectError(f"Worktree port range exceeds 65535 for {project['id']}")
    if not isinstance(settings.get("services"), list) or not settings["services"]:
        raise config.ProjectError(f"Worktree services required for {project['id']}")
    for service in settings["services"]:
        if not isinstance(service, dict) or not isinstance(service.get("ports"), list) or not service["ports"]:
            raise config.ProjectError(f"Worktree services need managed ports for {project['id']}")
        for port in service["ports"]:
            match = config.PORT_TOKEN.fullmatch(str(port))
            if not match or int(match.group(1)) >= settings["slot_size"]:
                raise config.ProjectError(f"Worktree managed ports must use a slot offset in {project['id']}")
    modes = settings.get("modes")
    if modes is not None:
        if not isinstance(modes, dict):
            raise config.ProjectError(f"Invalid worktree modes for {project['id']}")
        for mode_name, mode_cfg in modes.items():
            if mode_name != "preview" or not isinstance(mode_cfg, dict) or not isinstance(mode_cfg.get("services"), list) or not mode_cfg["services"]:
                raise config.ProjectError(f"Invalid worktree mode {mode_name} for {project['id']}")
            for service in mode_cfg["services"]:
                if not isinstance(service, dict) or not isinstance(service.get("ports"), list) or not service["ports"]:
                    raise config.ProjectError(f"Worktree mode services need managed ports for {project['id']}")
                for port in service["ports"]:
                    match = config.PORT_TOKEN.fullmatch(str(port))
                    if not match or int(match.group(1)) >= settings["slot_size"]:
                        raise config.ProjectError(f"Worktree managed ports must use a slot offset in {project['id']}")
            build_steps = mode_cfg.get("build", [])
            if not isinstance(build_steps, list) or any(not isinstance(step, dict) for step in build_steps):
                raise config.ProjectError(f"Invalid worktree build steps for {project['id']}/{mode_name}")
            outputs = mode_cfg.get("outputs", [])
            if not isinstance(outputs, list) or any(
                not isinstance(rel, str) or not rel or Path(rel).is_absolute() or ".." in Path(rel).parts
                for rel in outputs
            ):
                raise config.ProjectError(f"Invalid worktree mode outputs for {project['id']}/{mode_name}")
    env_source = settings.get("env_source")
    if env_source is not None and (
        not isinstance(env_source, str)
        or not env_source
        or Path(env_source).is_absolute()
        or ".." in Path(env_source).parts
    ):
        raise config.ProjectError(f"Invalid worktree env source for {project['id']}")
    env_overrides = settings.get("env_overrides")
    if env_overrides is not None and (
        not isinstance(env_overrides, dict)
        or not all(
            isinstance(key, str) and config.ENV_KEY.fullmatch(key)
            and isinstance(value, str) and "\n" not in value and "\r" not in value
            for key, value in env_overrides.items()
        )
    ):
        raise config.ProjectError(f"Invalid worktree env overrides for {project['id']}")
    shared_paths = settings.get("shared_paths", [])
    if not isinstance(shared_paths, list) or any(
        not isinstance(path, str)
        or not path
        or Path(path).is_absolute()
        or ".." in Path(path).parts
        for path in shared_paths
    ):
        raise config.ProjectError(f"Invalid worktree shared paths for {project['id']}")
    setup = settings.get("setup", [])
    if not isinstance(setup, list) or any(
        not isinstance(argv, list) or not argv or not all(isinstance(arg, str) for arg in argv)
        for argv in setup
    ):
        raise config.ProjectError(f"Invalid worktree setup for {project['id']}")
    return settings


def _worktree_sources(parent):
    configured = parent["worktrees"]
    multiple = isinstance(configured, list)
    if not isinstance(configured, dict) and (not multiple or not configured):
        raise config.ProjectError(f"Invalid worktree settings for {parent['id']}")
    entries = configured if multiple else [configured]
    parent_root = Path(parent["root"]).expanduser().resolve()
    seen_ids = set()
    seen_roots = set()
    sources = []
    for settings in entries:
        if not isinstance(settings, dict):
            raise config.ProjectError(f"Invalid worktree settings for {parent['id']}")
        source_id = settings.get("id") if multiple else None
        if multiple and (not isinstance(source_id, str) or not config.IDENTIFIER.fullmatch(source_id) or source_id in seen_ids):
            raise config.ProjectError(f"Invalid or repeated worktree source ID in {parent['id']}: {source_id}")
        name = settings.get("name", source_id)
        if multiple and (not isinstance(name, str) or not name):
            raise config.ProjectError(f"Invalid worktree source name in {parent['id']}")
        root_value = settings.get("root", parent["root"])
        if not isinstance(root_value, str) or not root_value:
            raise config.ProjectError(f"Invalid worktree source root in {parent['id']}")
        root = Path(root_value).expanduser().resolve()
        if not root.is_dir() or root in seen_roots:
            raise config.ProjectError(f"Missing or repeated worktree source directory in {parent['id']}: {root}")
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
                raise config.ProjectError(f"Worktree port offset {offset} exceeds slot size")
            return str(settings["port_base"] + slot * settings["slot_size"] + offset)
        return config.PORT_TOKEN.sub(replace, value).replace("{devkit_root}", config.DEVKIT_ROOT)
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


def _worktree_env_paths(project):
    worktree_root = Path(project["root"]).resolve()
    raw_target = Path(os.path.abspath(worktree_root / project.get("profile_env_file", ".env")))
    try:
        parent_resolved = raw_target.parent.resolve()
    except (OSError, RuntimeError) as error:
        raise config.ProjectError(f"Worktree environment paths must stay inside the checkout for {project['id']}") from error
    if not raw_target.is_relative_to(worktree_root) or not parent_resolved.is_relative_to(worktree_root):
        raise config.ProjectError(f"Worktree environment paths must stay inside the checkout for {project['id']}")

    settings = project.get("_worktree_template") or {}
    env_source = settings.get("env_source")
    source_root_value = project.get("_worktree_source_root")
    if not env_source or not source_root_value:
        return None, raw_target
    source_root = Path(source_root_value).resolve()
    try:
        source = (source_root / env_source).resolve()
    except (OSError, RuntimeError) as error:
        raise config.ProjectError(f"Worktree environment paths must stay inside the checkout for {project['id']}") from error
    if not source.is_relative_to(source_root):
        raise config.ProjectError(f"Worktree environment paths must stay inside the checkout for {project['id']}")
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
            state._atomic_copy_file(source, raw_target)
    return source, raw_target


def _prepare_worktree(project, services=None):
    settings = project["_worktree_template"]
    worktree_root = Path(project["root"])
    if worktree_root.is_symlink() or not worktree_root.is_dir():
        raise config.ProjectError(f"Worktree directory no longer exists for {project['id']}: {worktree_root}")
    worktree_root = worktree_root.resolve()
    admit_services = services if services is not None else project["services"]
    if settings.get("setup") and project.get("_guard"):
        setup_demand = settings.get("setup_startup_mib", max(sum(s.get("startup_mib", 256) for s in admit_services), 1024))
        builds._admit(project, admit_services, demand_mib=setup_demand)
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
            raise config.ProjectError(f"Worktree environment paths must stay inside the checkout for {project['id']}") from error
        if not target.is_relative_to(worktree_root):
            raise config.ProjectError(f"Worktree environment paths must stay inside the checkout for {project['id']}")
        if raw_target.is_symlink() and not raw_target.exists():
            raise config.ProjectError(f"Worktree environment file is a broken symlink for {project['id']}: {raw_target}")
    if source is not None:
        if not source.is_file():
            raise config.ProjectError(f"Worktree environment source is missing for {project['id']}: {source}")
        if not raw_target.exists() and not raw_target.is_symlink():
            raw_target.parent.mkdir(parents=True, exist_ok=True)
            state._atomic_copy_file(source, raw_target)

    env_overrides = project.get("env_overrides")
    if env_overrides:
        if raw_target.is_symlink():
            raise config.ProjectError(f"Worktree environment file must be private for {project['id']}: {raw_target}")
        raw_target.parent.mkdir(parents=True, exist_ok=True)
        if not raw_target.exists():
            fd = os.open(raw_target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(fd)
        values = state._env_values(raw_target)
        if any(values.get(key) != value for key, value in env_overrides.items()):
            state._write_env(raw_target, raw_target.read_bytes(), env_overrides)

    for relative in settings.get("shared_paths", []):
        if composer_project and Path(relative) == Path("vendor"):
            continue
        source = (source_root / relative).resolve()
        target = worktree_root / relative
        if not source.is_relative_to(source_root):
            raise config.ProjectError(f"Worktree shared paths must stay inside the checkout for {project['id']}")
        if not source.exists() or target.exists() or target.is_symlink():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.symlink_to(source, target_is_directory=source.is_dir())

    setup_mem_max = settings.get("setup_memory_max_mib", 2048) if project.get("_guard") else None
    for index, argv in enumerate(project.get("setup", settings.get("setup", []))):
        if project.get("_guard"):
            builds._run_bounded_command(project, f"setup-{index}", argv, str(worktree_root), {}, state._build_log_path(project),
                                        timeout_seconds=300, memory_max_mib=setup_mem_max, mode=None, label="Worktree setup")
        else:
            try:
                result = subprocess.run(argv, cwd=worktree_root, capture_output=True, text=True, timeout=300, check=False)
            except (OSError, subprocess.TimeoutExpired) as error:
                raise config.ProjectError(f"Worktree setup failed for {project['id']}: {error}") from error
            if result.returncode:
                detail = config.redact((result.stderr or result.stdout)[-500:]).strip()
                raise config.ProjectError(f"Worktree setup failed for {project['id']}: {detail}")


def _discover_worktrees(parents):
    registry = _worktree_registry()
    children = []
    for parent in parents:
        if not isinstance(parent, dict) or "worktrees" not in parent:
            continue
        if not isinstance(parent.get("root"), str) or not isinstance(parent.get("id"), str):
            raise config.ProjectError("Worktree parent needs an ID and root directory")
        root = Path(parent["root"]).expanduser().resolve()
        if not root.is_dir():
            raise config.ProjectError(f"Missing project directory for {parent['id']}: {root}")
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
    if state._active_build(stub):
        return True
    return any(state._owned(stub, service) for service in _worktree_template_services(settings))


def _validate_materialized_worktree(project):
    root = Path(project["root"]).resolve()
    guard = project.get("_guard")
    identifier = project["id"]
    service_ids = set()
    project_ports = set()
    for service in project.get("services", []):
        config._validate_service(identifier, service, root, guard, service_ids, project_ports, set())
    if "modes" in project:
        config._validate_modes(identifier, project["modes"], root, guard, set(), project_ports)
    for check in project.get("external", []):
        config._validate_check(check)
    if not config._valid_links(project.get("links", {})):
        raise config.ProjectError(f"Invalid links for {identifier}")


def _assign_worktree_slot(project):
    settings = project["_worktree_template"]
    parent_id = project["parent_id"]
    registry_key = project["_worktree_registry_key"]
    path = project["root"]
    with state._locked({"id": "worktree-slots"}):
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
                if not any(state._port_busy(port) for port in _worktree_slot_ports(settings, candidate)):
                    slot = candidate
                    evict_path = old_path
                    break
            if slot is None:
                raise config.ProjectError(f"No free worktree port slots for {parent_id}")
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
    with state._locked({"id": "worktree-slots"}):
        registry = _worktree_registry()
        entry = registry.get(project["_worktree_registry_key"], {}).get(project["root"])
        if entry and entry.get("slot") == project["slot"]:
            entry.pop("pending_until", None)
            _write_worktree_registry(registry)


def worktree_flags(project):
    if not project.get("parent_id"):
        raise config.ProjectError("Worktree required")
    root = project["root"]
    try:
        changes = subprocess.run(["git", "-C", root, "status", "--porcelain=v1", "--ignored=matching", "--untracked-files=normal"], capture_output=True, text=True, errors="replace", timeout=15, check=False)
        published = subprocess.run(["git", "-C", root, "branch", "-r", "--contains", "HEAD", "--format=%(refname)"], capture_output=True, text=True, timeout=5, check=False)
        unpushed = not bool(published.stdout.strip())
    except (OSError, subprocess.TimeoutExpired) as error:
        raise config.ProjectError(f"Cannot inspect worktree {project['id']}: {error}") from error
    for result in (changes, published):
        if result.returncode:
            raise config.ProjectError(f"Cannot inspect worktree {project['id']}: {config.redact(result.stderr.strip())}")
    lines = changes.stdout.splitlines()
    return {"id": project["id"], "dirty": any(not line.startswith(("??", "!!")) for line in lines),
            "untracked": any(line.startswith("??") for line in lines), "ignored": any(line.startswith("!!") for line in lines),
            "unpushed": unpushed, "detached": project["detached"]}


def remove_worktree(project, parent, confirmation=None):
    if project.get("parent_id") != parent["id"]:
        raise config.ProjectError("Worktree does not belong to this project")
    with state._locked({"id": "worktree-slots"}):
        with state._locked(project):
            registry = _worktree_registry()
            entry = registry.get(project["_worktree_registry_key"], {}).get(project["root"], {})
            if entry.get("pending_until", 0) > time.time() or state._project_is_busy(project):
                raise config.ProjectError("Stop this worktree before deleting it")
            flags = worktree_flags(project)
            if flags["detached"] and flags["unpushed"]:
                raise config.ProjectError("Detached worktree HEAD is not found in locally known remote branches")
            if (flags["dirty"] or flags["untracked"] or flags["ignored"]) and confirmation != project["branch"]:
                raise config.ProjectError("Deleting local files requires the worktree branch name as confirmation")
            try:
                command = ["git", "-C", project["_worktree_source_root"], "worktree", "remove"]
                if flags["dirty"] or flags["untracked"]:
                    command.append("--force")
                result = subprocess.run([*command, "--", project["root"]], capture_output=True, text=True, timeout=30, check=False)
            except (OSError, subprocess.TimeoutExpired) as error:
                raise config.ProjectError(f"Cannot remove worktree: {error}") from error
            if result.returncode:
                raise config.ProjectError(f"Cannot remove worktree: {config.redact(result.stderr.strip())}")
            registry.get(project["_worktree_registry_key"], {}).pop(project["root"], None)
            _write_worktree_registry(registry)
    return {"id": project["id"], "deleted": True}
