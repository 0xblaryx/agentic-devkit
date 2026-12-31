import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

from . import builds, config, idle, services, state, worktrees


def _validate_start_args(project, mode, rebuild):
    if mode is not None and mode not in config.SUPPORTED_MODES:
        raise config.ProjectError(f"Unsupported mode: {mode}")
    if mode == "preview" and "preview" not in config._available_modes(project):
        raise config.ProjectError(f"Mode 'preview' is not configured for {project['id']}")
    if type(rebuild) is not bool:
        raise config.ProjectError("rebuild must be boolean")
    if rebuild and mode == "dev":
        raise config.ProjectError("rebuild is only supported for preview mode")


def _preflight_switch(project, target_mode, target_services, mode_cfg, active_mode, active_gen, expected_generation, needs_build, rebuild):
    if expected_generation is not None and active_gen != expected_generation:
        raise config.ProjectError("Runtime generation changed; refresh status")
    switching = active_mode is not None and active_mode != target_mode
    destructive = switching or (active_mode is not None and (needs_build or rebuild))
    if destructive:
        hold_until = idle._idle_read(project).get("until", 0)
        if hold_until > time.time() and expected_generation is None:
            raise config.ProjectError(f"{project['id']} has an active keep_alive hold in '{active_mode}' mode; pass expected_generation or stop explicitly")
    base_env = os.environ.copy()
    if needs_build:
        for step in mode_cfg.get("build", []):
            step_env = dict(base_env)
            step_env.update(step.get("env", {}))
            state._check_executable(step["argv"], step["cwd"], step_env)
    for service in target_services:
        svc_env = dict(base_env)
        svc_env.update(service.get("env", {}))
        state._check_executable(service["argv"], service["cwd"], svc_env)
    active_services = config._mode_services(project, active_mode) if active_mode else []
    self_ports = {port for s in active_services if state._owned(project, s) for port in s.get("ports", [])}
    for service in target_services:
        if not state._owned(project, service) or destructive:
            foreign = [port for port in service.get("ports", []) if state._port_busy(port) and port not in self_ports]
            if foreign:
                raise config.ProjectError(f"{project['id']}/{service['id']}: ports in use by another process: {foreign}")
    return switching


def _spawn_async_start(project, config_path, mode, rebuild, expected_generation):
    op_id = secrets.token_hex(6)
    cli = Path(config.DEVKIT_ROOT) / "bin/devkit-projects"
    resolved_config = config.resolve_config_path() if config_path is None else config_path
    cmd = [sys.executable, str(cli), "--config", str(resolved_config), "start", project["id"], "--mode", mode, "--op-id", op_id]
    if rebuild:
        cmd.append("--rebuild")
    if expected_generation:
        cmd.extend(["--expected-generation", expected_generation])
    env = os.environ.copy()
    env["DEVKIT_PROJECTS_STATE_DIR"] = str(state.STATE_PATH)
    log_path = state._build_log_path(project)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    # Publish atomic operation record BEFORE spawning so worker never races parent
    placeholder = {"op_id": op_id, "project": project["id"], "pid": os.getpid(), "birth": state._birth(os.getpid()),
                   "scope": None, "mode": mode, "expected_generation": expected_generation,
                   "phase": "queued", "step": "queued", "started_at": time.time()}
    state._atomic_write_new(state._building_path(project), json.dumps(placeholder).encode(), 0o600)
    try:
        with log_path.open("ab", buffering=0) as log:
            log_path.chmod(0o600)
            process = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    except BaseException:
        state._clear_build_record(project, op_id)
        raise
    state.SPAWNED[process.pid] = process
    birth = state._birth(process.pid)
    current = state._read_build_record(project)
    if current and current.get("op_id") == op_id and current.get("phase") == "queued":
        updated = dict(placeholder, pid=process.pid, birth=birth)
        state._atomic_write_new(state._building_path(project), json.dumps(updated).encode(), 0o600)
    return services.status(project)


def start(project, timeout=60, mode=None, rebuild=False, expected_generation=None, async_config_path=None, op_id=None):
    _validate_start_args(project, mode, rebuild)
    if async_config_path is not None:
        with state._try_locked(project) as acquired:
            if not acquired:
                active = state._active_build(project)
                if active:
                    if mode is not None and active.get("mode") != mode:
                        raise config.ProjectError(f"{project['id']} is currently building '{active.get('mode')}' (op {active.get('op_id')}); wait before requesting '{mode}'")
                    return services.status(project)
                raise config.ProjectError(f"{project['id']} has another operation in progress; retry shortly")
            active = state._active_build(project)
            if active:
                if mode is not None and active.get("mode") != mode:
                    raise config.ProjectError(f"{project['id']} is currently building '{active.get('mode')}' (op {active.get('op_id')}); wait before requesting '{mode}'")
                return services.status(project)
            active_mode, active_gen = state._active_mode_and_generation(project)
            effective_mode = mode if mode is not None else (active_mode or "dev")
            # Omitted mode preserves an already-running runtime identically to synchronous start (B1)
            if mode is None and active_mode is not None and not rebuild:
                cur_services = config._mode_services(project, active_mode)
                if all(state._owned(project, s) for s in cur_services):
                    if expected_generation is not None and active_gen != expected_generation:
                        raise config.ProjectError("Runtime generation changed; refresh status")
                    return services.status(project)
            if effective_mode == "preview":
                unassigned = bool(project.get("parent_id") and project.get("slot") is None)
                mode_cfg = (project.get("_worktree_template") or {}).get("modes", {}).get("preview", {}) if unassigned else project.get("modes", {}).get("preview", {})
                if mode_cfg.get("build"):
                    if unassigned:
                        if expected_generation is not None and active_gen != expected_generation:
                            raise config.ProjectError("Runtime generation changed; refresh status")
                        return _spawn_async_start(project, async_config_path, effective_mode, rebuild, expected_generation)
                    cached, _ = builds._build_is_cached(project, "preview")
                    if rebuild or not cached:
                        target_services = config._mode_services(project, "preview")
                        _preflight_switch(project, "preview", target_services, mode_cfg, active_mode, active_gen, expected_generation, True, rebuild)
                        return _spawn_async_start(project, async_config_path, effective_mode, rebuild, expected_generation)
        if project.get("_guard"):
            with state._try_locked({"id": ".startup"}) as startup_free:
                if not startup_free:
                    raise config.ProjectError("Another guarded project build or start is in progress; retry shortly or inspect projects_status")
                return _start(project, timeout, mode=mode, rebuild=rebuild, expected_generation=expected_generation, op_id=op_id)
    with state._startup_lock(project):
        return _start(project, timeout, mode=mode, rebuild=rebuild, expected_generation=expected_generation, op_id=op_id)


def _start(project, timeout, admitted=False, mode=None, rebuild=False, expected_generation=None, op_id=None):
    _validate_start_args(project, mode, rebuild)
    target_mode = "dev"
    target_services = project["services"]
    spawned_now = []
    try:
        if project.get("parent_id"):
            worktrees._assign_worktree_slot(project)
        with state._locked(project):
            active_mode, active_gen = state._active_mode_and_generation(project)
            target_mode = mode if mode is not None else (active_mode or "dev")
            _validate_start_args(project, target_mode, rebuild)
            target_services = config._mode_services(project, target_mode)
            mode_cfg = project.get("modes", {}).get(target_mode, {}) if target_mode != "dev" else {}
            if rebuild and not mode_cfg.get("build"):
                raise config.ProjectError(f"Mode '{target_mode}' has no build steps for {project['id']}")
            already_all_owned = active_mode == target_mode and all(state._owned(project, s) for s in target_services)
            cached, _ = builds._build_is_cached(project, target_mode) if mode_cfg.get("build") else (True, None)
            pure_reuse = already_all_owned and not rebuild and (mode is None or cached)
            if pure_reuse:
                if expected_generation is not None and active_gen != expected_generation:
                    raise config.ProjectError("Runtime generation changed; refresh status")
                state._clear_build_record(project, op_id)
            else:
                if state._failed_build(project):
                    state._clear_build_record(project)
                if project.get("parent_id"):
                    worktrees._prepare_worktree(project, target_services)
                cached, _ = builds._build_is_cached(project, target_mode) if mode_cfg.get("build") else (True, None)
                needs_build = bool(mode_cfg.get("build")) and (rebuild or not cached)
                switching = _preflight_switch(project, target_mode, target_services, mode_cfg, active_mode, active_gen, expected_generation, needs_build, rebuild)
                will_stop_existing = switching or (active_mode is not None and needs_build)
                if not admitted and project.get("_guard"):
                    replacing = {state._state_file(project, s) for s in config._all_services(project) if state._owned(project, s)} if will_stop_existing else ()
                    if needs_build:
                        serve_mib = sum(s.get("startup_mib", 256) for s in target_services)
                        builds._admit(project, target_services, replacing, demand_mib=max(builds._build_demand_mib(mode_cfg), serve_mib), mode=target_mode)
                    else:
                        pending_est = target_services if will_stop_existing else [s for s in target_services if not state._owned(project, s)]
                        builds._admit(project, pending_est, replacing, mode=target_mode)
                if will_stop_existing:
                    services._stop_locked(project)
                if needs_build:
                    pre_fp = builds._build_fingerprint(project, target_mode)
                    state._stamp_path(project, target_mode).unlink(missing_ok=True)
                    log_path = state._build_log_path(project)
                    log_path.parent.mkdir(parents=True, exist_ok=True)
                    log_path.write_bytes(b"")
                    log_path.chmod(0o600)
                    if project.get("_guard"):
                        builds._admit(project, target_services, demand_mib=builds._build_demand_mib(mode_cfg), mode=target_mode)
                    for step in mode_cfg["build"]:
                        builds._run_bounded_command(
                            project, step["id"], step["argv"], step["cwd"], step.get("env", {}), log_path,
                            timeout_seconds=step.get("timeout_seconds", 300),
                            memory_max_mib=step.get("memory_max_mib"), mode=target_mode, label="Build", op_id=op_id,
                        )
                    if not builds._outputs_present(project, mode_cfg):
                        raise config.ProjectError(f"{project['id']} build completed, but expected outputs are missing")
                    post_fp = builds._build_fingerprint(project, target_mode)
                    if pre_fp is not None and post_fp is not None and post_fp != pre_fp:
                        raise config.ProjectError(f"{project['id']} inputs changed during build; refusing to serve mixed artifacts (rerun start to rebuild)")
                    if pre_fp is not None and post_fp == pre_fp and mode_cfg.get("outputs"):
                        stamp = {"fingerprint": post_fp, "outputs": builds._output_digests(project, mode_cfg),
                                 "built_at": time.time(), "mode": target_mode}
                        state._atomic_write_new(state._stamp_path(project, target_mode), json.dumps(stamp).encode(), 0o600)
                for service in target_services:
                    if not state._owned(project, service):
                        conflicts = [port for port in service.get("ports", []) if state._port_busy(port)]
                        if conflicts:
                            raise config.ProjectError(f"{project['id']}/{service['id']}: ports in use by another process: {conflicts}")
                pending = [s for s in target_services if not state._owned(project, s)]
                if pending and project.get("_guard") and (not admitted or needs_build or will_stop_existing):
                    builds._admit(project, pending, mode=target_mode)
                generation = active_gen if (active_mode == target_mode and active_gen and not will_stop_existing) else secrets.token_hex(6)
                try:
                    for service in pending:
                        services._spawn(project, service, mode=target_mode, generation=generation)
                        spawned_now.append((service, generation))
                except BaseException:
                    for service, gen in spawned_now:
                        services._stop_service(project, service, expected_generation=gen)
                    raise
                idle._touch_idle(project)
                state._clear_build_record(project, op_id)
    except config.ProjectError as error:
        state._record_build_failure(project, op_id, target_mode, error)
        raise
    except BaseException as error:
        state._record_build_failure(project, op_id, target_mode, error)
        raise
    finally:
        if project.get("parent_id"):
            worktrees._clear_worktree_pending(project)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        current = services.status(project)
        if current["state"] == "running":
            return current
        if current["state"] == "conflict" or any(not state._owned(project, s) for s in target_services):
            break
        time.sleep(0.5)
    current = services.status(project)
    if current["state"] == "running":
        return current
    if all(service["state"] == "running" for service in current["services"]):
        failed = ", ".join(check["id"] for check in current["external"] if not check["ok"])
        error = config.ProjectError(f"{project['id']} started, but external checks did not become healthy: {failed}")
        state._record_build_failure(project, op_id, target_mode, error)
        raise error
    if spawned_now:
        with state._locked(project):
            for service, gen in spawned_now:
                services._stop_service(project, service, expected_generation=gen)
    error = config.ProjectError(f"{project['id']} did not become healthy ({current['state']}); inspect logs and external checks")
    state._record_build_failure(project, op_id, target_mode, error)
    raise error


def select_profile(project, name, nonblocking=False):
    if nonblocking:
        if project.get("_guard"):
            with state._try_locked({"id": ".startup"}) as startup_free:
                if not startup_free:
                    raise config.ProjectError("Another guarded project build or start is in progress; retry shortly or inspect projects_status")
                with state._try_locked(project) as proj_free:
                    if not proj_free:
                        raise config.ProjectError(f"{project['id']} has an active build or operation in progress; retry shortly or inspect projects_status")
                return _select_profile(project, name)
        with state._try_locked(project) as proj_free:
            if not proj_free:
                raise config.ProjectError(f"{project['id']} has an active build or operation in progress; retry shortly or inspect projects_status")
        return _select_profile(project, name)
    with state._startup_lock(project):
        return _select_profile(project, name)


def _select_profile(project, name):
    if name not in project.get("profiles", {}):
        raise config.ProjectError(f"Unknown profile for {project['id']}: {name}")
    if state.selected_profile(project) == name:
        return services.status(project)
    assigned_pending = bool(project.get("parent_id") and project.get("slot") is None)
    if assigned_pending:
        worktrees._assign_worktree_slot(project)
    active_mode = None
    path = None
    original = None
    try:
        with state._locked(project):
            if assigned_pending:
                worktrees._prepare_worktree(project)
            elif project.get("parent_id"):
                worktrees._detach_shared_worktree_env(project)
            if state.selected_profile(project) == name:
                return services.status(project)
            active_mode, _ = state._active_mode_and_generation(project)
            active_services = config._mode_services(project, active_mode) if active_mode else project["services"]
            self_ports = {port for s in active_services if state._owned(project, s) for port in s.get("ports", [])}
            if any(not state._owned(project, service) and any(state._port_busy(port) and port not in self_ports for port in service.get("ports", [])) for service in active_services):
                raise config.ProjectError("Cannot switch profile while an external server uses this project's ports")
            if active_mode:
                replacing = {state._state_file(project, s) for s in config._all_services(project) if state._owned(project, s)}
                if active_mode == "preview" and project.get("modes", {}).get("preview", {}).get("build"):
                    mode_cfg = project["modes"]["preview"]
                    serve_mib = sum(s.get("startup_mib", 256) for s in active_services)
                    builds._admit(project, active_services, replacing, demand_mib=max(builds._build_demand_mib(mode_cfg), serve_mib), mode=active_mode)
                else:
                    builds._admit(project, active_services, replacing, mode=active_mode)
                services._stop_locked(project)
            path = state._profile_file(project)
            original = path.read_bytes()
            state._write_env(path, original, project["profiles"][name]["set"])
            try:
                for argv in project.get("profile_hooks", []):
                    result = subprocess.run(argv, cwd=project["root"], capture_output=True, text=True, timeout=30, check=False)
                    if result.returncode:
                        raise config.ProjectError(f"Profile hook failed: {config.redact(result.stderr[-500:])}")
            except (OSError, subprocess.TimeoutExpired, config.ProjectError) as error:
                state._atomic_write(path, original)
                for argv in project.get("profile_hooks", []):
                    try:
                        subprocess.run(argv, cwd=project["root"], capture_output=True, timeout=30, check=False)
                    except (OSError, subprocess.TimeoutExpired):
                        pass
                restore_note = ""
                if active_mode:
                    try:
                        can_restore = active_mode == "dev" or builds._build_is_cached(project, active_mode)[0]
                        if can_restore:
                            builds._admit(project, active_services, mode=active_mode)
                            gen = secrets.token_hex(6)
                            restored = []
                            try:
                                for service in active_services:
                                    services._spawn(project, service, mode=active_mode, generation=gen)
                                    restored.append(service)
                            except BaseException:
                                for service in restored:
                                    services._stop_service(project, service)
                                raise
                        else:
                            restore_note = " (previous preview build unavailable; project left stopped)"
                    except (config.ProjectError, OSError) as restore_error:
                        restore_note = f" (project left stopped: {restore_error})"
                raise config.ProjectError(f"{error}{restore_note}") from error
    finally:
        if assigned_pending:
            worktrees._clear_worktree_pending(project)
    if active_mode:
        try:
            return _start(project, 60, mode=active_mode, admitted=(active_mode == "dev"))
        except (config.ProjectError, OSError) as start_error:
            restore_note = ""
            if path is not None and original is not None:
                with state._locked(project):
                    services._stop_locked(project)
                    state._atomic_write(path, original)
                    for argv in project.get("profile_hooks", []):
                        try:
                            subprocess.run(argv, cwd=project["root"], capture_output=True, timeout=30, check=False)
                        except (OSError, subprocess.TimeoutExpired):
                            pass
                try:
                    _start(project, 60, mode=active_mode)
                    restore_note = " (restored previous profile)"
                except (config.ProjectError, OSError) as restore_error:
                    restore_note = f" (previous profile restored in env, runtime stopped: {restore_error})"
            raise config.ProjectError(f"{start_error}{restore_note}") from start_error
    return services.status(project)
