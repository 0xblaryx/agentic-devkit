import json
import os
import signal
import subprocess
import time

from . import config, resources, state


def status(project):
    modes = config._available_modes(project)
    building = state._active_build(project)
    failed = None if building else state._failed_build(project)
    if project.get("parent_id") and project.get("slot") is None:
        state_val = "building" if building else "failed" if failed else "stopped"
        result = {"id": project["id"], "name": project["name"], "root": project["root"],
                  "state": state_val, "services": [], "external": [], "links": {},
                  "profiles": list(project.get("profiles", {})), "profile": state.selected_profile(project),
                  "modes": modes, "mode": None, "generation": None,
                  "parent_id": project["parent_id"], "branch": project["branch"], "slot": None, "created_at": project.get("created_at")}
        if building:
            result["building"] = {"op_id": building.get("op_id"), "mode": building.get("mode"), "phase": building.get("phase", "building"), "step": building.get("step")}
        elif failed:
            result["building"] = {"op_id": failed.get("op_id"), "mode": failed.get("mode"), "phase": "failed", "error": failed.get("error")}
        if project.get("source"):
            result["source"] = project["source"]
        return result
    active_mode, generation = state._active_mode_and_generation(project)
    display_mode = active_mode or (building.get("mode") if building and building.get("mode") in project.get("modes", {}) else "dev")
    active_services = config._mode_services(project, display_mode) if (display_mode == "dev" or display_mode in project.get("modes", {})) else project["services"]
    services_out = []
    for service in active_services:
        owned = state._owned(project, service)
        checks = [{"id": c.get("id", c.get("url", str(c.get("port")))), "ok": state._check(c)} for c in service.get("checks", [])]
        busy = [port for port in service.get("ports", []) if state._port_busy(port)]
        svc_state = "running" if owned and not owned.get("orphaned_scope") and all(c["ok"] for c in checks) else "starting" if owned else "conflict" if busy else "stopped"
        services_out.append({"id": service["id"], "state": svc_state, "checks": checks, "busy_ports": busy, "listeners": [listener for port in busy for listener in state._port_listeners(port)] if not owned else [], "pid": owned["pid"] if owned else None})
    external = [{"id": c.get("id", c.get("url", str(c.get("port")))), "ok": state._check(c)} for c in project.get("external", [])]
    states = {s["state"] for s in services_out}
    if building:
        overall = "building"
    elif failed and states == {"stopped"}:
        overall = "failed"
    else:
        overall = "conflict" if "conflict" in states else "stopped" if states == {"stopped"} else "running" if states == {"running"} and all(c["ok"] for c in external) else "degraded"
    profiles = project.get("profiles", {})
    profile = state.selected_profile(project)
    mode_links = project.get("modes", {}).get(display_mode, {}).get("links") if display_mode != "dev" else None
    links = mode_links or profiles.get(profile, {}).get("links", project.get("links", {}))
    result = {"id": project["id"], "name": project.get("name", project["id"]), "root": project["root"],
              "state": overall, "services": services_out, "external": external, "links": links,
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


def project_status(projects, identifier):
    project = config.find_project(projects, identifier)
    result = status(project)
    if not project.get("parent_id") and "worktrees" in project:
        result["worktrees"] = [status(child) for child in projects if child.get("parent_id") == identifier]
    return result


def _spawn(project, service, *, mode="dev", generation=None):
    conflicts = [port for port in service.get("ports", []) if state._port_busy(port)]
    if conflicts:
        raise config.ProjectError(f"{project['id']}/{service['id']}: ports in use by another process: {conflicts}")
    log_path = state.STATE_PATH / f"{project['id']}-{service['id']}.log"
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
    state.SPAWNED[process.pid] = process
    birth = state._birth(process.pid)
    if not birth:
        if scope:
            resources.stop_scope(scope, timeout=3)
        raise config.ProjectError(f"{project['id']}/{service['id']} exited immediately; see logs")
    record = {"project": project["id"], "service": service["id"], "mode": mode, "generation": generation,
              "pid": process.pid, "birth": birth}
    if project.get("_guard"):
        record["startup_mib"] = service.get("startup_mib", 256)
        record["scope"] = scope
        if service.get("memory_max_mib") is not None:
            record["memory_max_mib"] = service["memory_max_mib"]
    try:
        state._atomic_write_new(state._state_file(project, service), json.dumps(record).encode(), 0o600)
    except BaseException:
        state._stop_process_and_scope(process.pid, scope, timeout=5)
        raise


def _stop_service(project, service, expected_generation=None):
    record = state._owned(project, service)
    if not record:
        return
    if expected_generation is not None and record.get("generation") != expected_generation:
        return
    scope = record.get("scope")
    scope_ok = state._stop_process_and_scope(record["pid"], scope, orphaned_scope=bool(record.get("orphaned_scope")), timeout=8)
    if not record.get("orphaned_scope") and record["pid"] in state.SPAWNED:
        try:
            state.SPAWNED.pop(record["pid"]).wait(timeout=1)
        except subprocess.TimeoutExpired:
            pass
    if scope and not scope_ok:
        raise config.ProjectError(f"{project['id']}/{service['id']} scope {scope} is still active after stop")
    state._state_file(project, service).unlink(missing_ok=True)


def _stop_locked(project):
    all_services = config._all_services(project)
    owned = [(service, state._owned(project, service)) for service in all_services]
    for _, record in owned:
        if record and not record.get("orphaned_scope"):
            try:
                os.killpg(record["pid"], signal.SIGTERM)
            except ProcessLookupError:
                pass
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        still_running = False
        for service, record in owned:
            if not record or record.get("orphaned_scope"):
                continue
            live = state._owned(project, service)
            if live and not live.get("orphaned_scope"):
                still_running = True
                break
        if not still_running:
            break
        time.sleep(0.2)
    failed_scopes = []
    for service, record in owned:
        if not record:
            sf = state._state_file(project, service)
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
        live = state._owned(project, service)
        if live and not live.get("orphaned_scope"):
            try:
                os.killpg(live["pid"], signal.SIGKILL)
            except ProcessLookupError:
                pass
        if not record.get("orphaned_scope") and record["pid"] in state.SPAWNED:
            try:
                state.SPAWNED.pop(record["pid"]).wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
        scope = record.get("scope")
        if scope and not resources.stop_scope(scope, timeout=8):
            failed_scopes.append(f"{service['id']} ({scope})")
            continue
        state._state_file(project, service).unlink(missing_ok=True)
    if failed_scopes:
        raise config.ProjectError(f"{project['id']} failed to stop scopes: {', '.join(failed_scopes)}")


def stop(project, generation=None, nonblocking=False):
    if project.get("parent_id") and project.get("slot") is None:
        return status(project)
    lock_cm = state._try_locked(project) if nonblocking else state._locked(project)
    with lock_cm as acquired:
        if nonblocking and not acquired:
            raise config.ProjectError(f"{project['id']} has an active build or operation in progress; retry shortly or inspect projects_status")
        if generation is not None:
            _, active_gen = state._active_mode_and_generation(project)
            if active_gen is not None and active_gen != generation:
                raise config.ProjectError("Runtime generation changed; refusing to stop replacement runtime")
        _stop_locked(project)
        if state._failed_build(project):
            state._clear_build_record(project)
    return status(project)


def release_port(project, port, pid, birth):
    if type(port) is not int or type(pid) is not int or not isinstance(birth, str) or not birth:
        raise config.ProjectError("Port, PID, and process identity required")
    if not any(port in service.get("ports", []) for service in config._all_mode_services(project)):
        raise config.ProjectError("Port is not managed by this project")
    with state._locked(project):
        listener = next((item for item in state._port_listeners(port) if item["pid"] == pid and item["birth"] == birth), None)
        if not listener or not listener["stoppable"] or not state._port_busy(port):
            raise config.ProjectError("Port owner changed or cannot be stopped here; refresh status")
        os.kill(pid, signal.SIGTERM)
        deadline = time.monotonic() + 4
        while state._port_busy(port) and time.monotonic() < deadline:
            time.sleep(0.1)
    if state._port_busy(port):
        raise config.ProjectError(f"Port {port} is still occupied; inspect the process in a terminal")
    return status(project)


def logs(project, service_id, lines=80):
    if service_id == "build":
        return state._read_log_tail(state._build_log_path(project), lines=lines)
    service = next((item for item in config._all_services(project) if item["id"] == service_id), None)
    if service is None:
        raise config.ProjectError(f"Unknown service: {service_id}")
    return state._read_log_tail(state.STATE_PATH / f"{project['id']}-{service_id}.log", lines=lines)
