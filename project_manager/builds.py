import hashlib
import json
import os
import secrets
import shutil
import subprocess
import time
from pathlib import Path

from . import config, resources, state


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
            file_hash = state._file_sha256(target, follow_symlinks=True)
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
    digest.update(f"root={root}\nhead={head.stdout.strip()}\nprofile={state.selected_profile(project) or ''}\n".encode())
    env_files = list(dict.fromkeys([project.get("profile_env_file", ".env"), *mode_cfg.get("env_files", [])]))
    for rel_env in env_files:
        env_path = root / rel_env
        env_digest = state._file_sha256(env_path, follow_symlinks=True)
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
        file_digest = state._file_sha256(root / rel)
        if file_digest is None:
            return None
        digest.update(f"git:{status_code}:{rel}:{file_digest}\n".encode(errors="surrogateescape"))
    base_env = os.environ.copy()
    tracked_keys = set(config.BUILD_ENV_KEYS) | set(mode_cfg.get("env_keys", []))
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
            exe_path = state._check_executable(step["argv"], step["cwd"], step_env)
            exe_stat = Path(exe_path).stat()
            exe_sig = f"{exe_path}:{exe_stat.st_mtime_ns}:{exe_stat.st_size}"
        except (config.ProjectError, OSError):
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
        stamp = json.loads(state._stamp_path(project, mode).read_text())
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


def _run_bounded_command(project, step_id, argv, cwd, extra_env, log_path, *, timeout_seconds=300, memory_max_mib=None, mode=None, label="Build", op_id=None):
    env = os.environ.copy()
    env.update(extra_env)
    state._check_executable(argv, cwd, env)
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
        birth = state._birth(process.pid)
        building = {"op_id": step_op_id, "project": project["id"], "pid": process.pid, "birth": birth, "scope": scope,
                    "mode": mode or "setup", "phase": "building", "step": step_id, "started_at": time.time()}
        state._atomic_write_new(state._building_path(project), json.dumps(building).encode(), 0o600)
        while True:
            rc = process.poll()
            if rc is not None:
                break
            if time.monotonic() >= deadline:
                timed_out = True
                break
            time.sleep(0.2)
        if timed_out:
            scope_ok = state._stop_process_and_scope(process.pid, scope, timeout=8)
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
            if not scope_ok:
                cleanup_failed_scope = scope
                raise config.ProjectError(f"{label} step '{step_id}' for {project['id']} timed out after {timeout_seconds}s and scope {scope} is still active")
            raise config.ProjectError(f"{label} step '{step_id}' for {project['id']} timed out after {timeout_seconds}s; inspect build logs")
        if scope and resources.scope_active(scope):
            if not resources.stop_scope(scope, timeout=5):
                cleanup_failed_scope = scope
                raise config.ProjectError(f"{label} step '{step_id}' for {project['id']} left active scope {scope}")
        if rc != 0:
            tail = state._read_log_tail(log_path, lines=20)
            raise config.ProjectError(f"{label} step '{step_id}' failed for {project['id']} (exit {rc}): {tail[-500:].strip()}")
    except BaseException:
        if process.poll() is None:
            if not state._stop_process_and_scope(process.pid, scope, timeout=5):
                cleanup_failed_scope = scope
        raise
    finally:
        if not cleanup_failed_scope and op_id is None:
            state._clear_build_record(project, step_op_id)


def _capacity(guard, replacing=()):
    sample = resources.snapshot(guard)
    reserved = 0
    usage = {}
    for path in state.STATE_PATH.glob("*.json"):
        if path.name.startswith("."):
            continue
        try:
            record = json.loads(path.read_text())
            if not isinstance(record, dict) or "startup_mib" not in record or state._birth(record["pid"]) != record["birth"]:
                continue
        except (KeyError, ValueError, OSError):
            continue
        try:
            anon = resources.scope_anon(record["pid"])
        except (KeyError, ValueError, OSError):
            anon = 0
        if path in replacing:
            sample = dict(sample, available_mib=sample["available_mib"] + anon)
            continue
        usage[path.stem] = anon
        reserved += max(0, record["startup_mib"] - anon)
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
        (service, record) for service in config._all_services(project)
        if (record := state._owned(project, service))
    ]
    if not owned_states:
        return sample
    usage = sample.get("scope_anon_mib", {})
    freed_anon = 0
    freed_reserved = 0
    for service, record in owned_states:
        stem = state._state_file(project, service).stem
        anon = usage.get(stem, 0)
        freed_anon += anon
        if "startup_mib" in record:
            freed_reserved += max(0, record["startup_mib"] - anon)
    return dict(
        sample,
        available_mib=sample["available_mib"] + freed_anon,
        reserved_mib=max(0, sample.get("reserved_mib", 0) - freed_reserved),
    )


def _mode_resource_estimates(sample, guard, project):
    active_mode, _ = state._active_mode_and_generation(project)
    replace_sample = _sample_with_replacement(sample, project)
    estimates = {}
    if active_mode == "dev":
        dev_pending = [s for s in project["services"] if not state._owned(project, s)]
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
            cached_pending = [s for s in preview_services if not state._owned(project, s)]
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
            active_mode, _ = state._active_mode_and_generation(project)
            cur_services = config._mode_services(project, active_mode or "dev")
            pending = [s for s in cur_services if not state._owned(project, s)]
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
            raise config.ProjectError(message)
