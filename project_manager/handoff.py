import contextlib
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

from . import core, state, worktrees


def _git(root, *args, optional=False, timeout=10):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY"):
        env.pop(key, None)
    try:
        result = subprocess.run(["git", "-C", str(root), *args], env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as error:
        raise core.ProjectError(f"Git {args[0]} timed out") from error
    if result.returncode:
        if optional:
            return None
        raise core.ProjectError(f"Git {args[0]} failed in {root} (exit {result.returncode})")
    return os.fsdecode(result.stdout).rstrip("\n")


def _identity(value):
    if not isinstance(value, str) or not value or any(ord(c) < 32 for c in value):
        raise core.ProjectError("Invalid Git origin")
    if value.startswith("/"):
        return str(Path(value).resolve())
    if "://" not in value:
        scp = re.fullmatch(r"(?:[^/@:]+@)?([^/:@]+):(.+)", value)
        if not scp:
            raise core.ProjectError("Expected an SSH or HTTPS Git origin")
        value = f"ssh://{scp[1]}/{scp[2]}"
    try:
        url = urlsplit(value)
        host, port = url.hostname, url.port
    except ValueError:
        raise core.ProjectError("Invalid Git origin") from None
    if url.scheme == "file" and not host and url.path.startswith("/"):
        return str(Path(url.path).resolve())
    defaults = {"ssh": 22, "https": 443, "http": 80, "git": 9418}
    path = url.path.strip("/").removesuffix(".git")
    if not host or url.scheme not in defaults or not path or ".." in path.split("/"):
        raise core.ProjectError("Unsupported Git origin")
    if host == "github.com":
        path = path.lower()
    if ":" in host:
        host = f"[{host}]"
    if port is not None and port != defaults[url.scheme]:
        return f"{url.scheme}://{host}:{port}/{path}"
    return f"https://{host}/{path}"


def _origin(root):
    value = _git(root, "remote", "get-url", "origin", optional=True)
    if value:
        try:
            return _identity(value)
        except core.ProjectError:
            pass
    return None


def _sources(project):
    sources = project.get("_worktree_sources", [])
    yield from sources
    if not any(s["root"] == project["root"] for s in sources):
        yield {"id": None, "root": project["root"]}


def match(projects, *, origin=None, path=None):
    if (origin is None) == (path is None):
        raise core.ProjectError("Supply either origin or path")
    wanted = _identity(origin) if origin is not None else None
    checkout = None
    child = None
    if path is not None:
        if not isinstance(path, str) or not Path(path).is_absolute() or "\0" in path:
            raise core.ProjectError("Expected an absolute checkout path")
        location = Path(path).resolve()
        if not location.is_dir():
            raise core.ProjectError("Checkout directory does not exist")
        checkout = next((str(p) for p in (location, *location.parents) if (p / ".git").exists()), None)
        child = next((p for p in projects if p.get("parent_id") and p["root"] == checkout), None)
        if child:
            checkout = child["_worktree_source_root"]
    matches = []
    for parent in projects:
        if parent.get("parent_id"):
            continue
        for source in _sources(parent):
            if path is not None and source["root"] != checkout:
                continue
            identity = _origin(source["root"])
            if wanted is not None and identity != wanted:
                continue
            matches.append(dict(project=parent["id"], source=source["id"], root=source["root"],
                                origin=identity, can_create=bool(identity and "settings" in source),
                                worktree=child["id"] if child else None))
    if len(matches) != 1:
        raise core.ProjectError("Ambiguous repository match" if matches else "No registered repository matches")
    return matches[0]


def _base(root, branch, *, fetch=True):
    listing = _git(root, "ls-remote", "--symref", "origin", "HEAD", "refs/heads/*", timeout=30)
    default = None
    heads = {}
    for line in listing.splitlines():
        value, _, ref = line.partition("\t")
        if ref == "HEAD" and value.startswith("ref: refs/heads/"):
            default = value.removeprefix("ref: refs/heads/")
        elif ref.startswith("refs/heads/") and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", value):
            heads[ref.removeprefix("refs/heads/")] = value
    base = next((name for name in (branch, default, "main", "master") if name in heads), None)
    if not base:
        raise core.ProjectError("Cannot resolve requested branch or a default branch on origin")
    head = heads[base]
    if fetch and _git(root, "rev-parse", "--verify", f"refs/remotes/origin/{base}", optional=True) != head:
        _git(root, "fetch", "--no-tags", "--no-prune", "--no-recurse-submodules", "--no-write-fetch-head",
             "origin", f"refs/heads/{base}", timeout=120)
        if _git(root, "cat-file", "-t", head, optional=True) != "commit":
            raise core.ProjectError("Remote branch changed during fetch, retry creation")
    return base, head


def _destination_branch(root, branch, key):
    existing = _git(root, "for-each-ref", "--format=%(refname:strip=2)", "refs/heads").splitlines()
    for name in existing:
        if name == branch or name.startswith(branch + "/") or branch.startswith(name + "/"):
            return f"handoff-{key[:16]}"
    return branch


def _select_source(project, source):
    sources = project.get("_worktree_sources", [])
    if not sources:
        raise core.ProjectError("Configure a worktrees template on the parent project first")
    if source is None and len(sources) != 1:
        raise core.ProjectError("Select a worktree source")
    selected = next((s for s in sources if source is None or s["id"] == source), None)
    if not selected:
        raise core.ProjectError("Unknown worktree source")
    return selected


def _safe_slug(branch):
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", str(branch)).strip(".-")
    slug = re.sub(r"-{2,}", "-", slug)[:40].strip(".-")
    if not slug or slug in (".", ".."):
        return "branch"
    return slug


def _assert_no_symlinks(base, target):
    base = Path(base).resolve()
    current = base
    rel = Path(target).relative_to(base)
    for part in rel.parts:
        current = current / part
        if current.is_symlink():
            raise core.ProjectError(f"Unsafe symlink in worktree path: {current}")


def _expected_checkout_path(source_root, project_id, branch, key):
    if not isinstance(project_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", project_id):
        raise core.ProjectError("Invalid project identifier")
    parent_dir = Path(source_root).resolve().parent
    path = parent_dir / ".worktrees" / project_id / f"{_safe_slug(branch)}-{key[:10]}"
    _assert_no_symlinks(parent_dir, path)
    return path


def _resolve_existing_checkout(folder, record, key):
    legacy = folder / "checkout"
    req = record.get("request") if isinstance(record, dict) else None
    recorded = record.get("checkout") if isinstance(record, dict) else None
    if recorded is None:
        if legacy.is_symlink():
            raise core.ProjectError("Unsafe handoff checkout path")
        return legacy
    if not isinstance(recorded, str) or not Path(recorded).is_absolute():
        raise core.ProjectError("Invalid recorded checkout path")
    if isinstance(req, dict) and all(isinstance(req.get(k), str) for k in ("root", "project", "branch")):
        expected = _expected_checkout_path(req["root"], req["project"], req["branch"], key)
        allowed = {str(expected), str(legacy)}
    else:
        allowed = {str(legacy)}
    if recorded not in allowed:
        raise core.ProjectError("Recorded checkout path does not match expected handoff location")
    target = Path(recorded)
    if target.is_symlink():
        raise core.ProjectError("Unsafe handoff checkout path")
    return target


def _write_receipt_atomic(receipt, record):
    with tempfile.NamedTemporaryFile(dir=receipt.parent, mode="w", prefix=".request-", delete=False) as tmp:
        try:
            os.chmod(tmp.name, 0o600)
            json.dump(record, tmp)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, receipt)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def _checkout(project, request, folder, key, path, *, expected_base=None):
    root = request["root"]
    receipt = folder / "request"
    if receipt.exists():
        if receipt.is_symlink():
            raise core.ProjectError("Unsafe handoff receipt")
        try:
            record = json.loads(receipt.read_text())
            if record["request"] != request:
                raise core.ProjectError("Handoff ID belongs to another request")
            branch, head, base = record["branch"], record["head"], record["base_branch"]
            path = _resolve_existing_checkout(folder, record, key)
        except (KeyError, ValueError, TypeError) as error:
            raise core.ProjectError("Invalid handoff record") from error
        if not path.exists():
            raise core.ProjectError("Handoff checkout is missing, inspect the previous attempt and use a new ID")
        created = False
    else:
        if path.exists() or path.is_symlink():
            raise core.ProjectError("Unrecognized destination checkout")
        base, head = _base(root, request["branch"])
        if expected_base and (base, head) != expected_base:
            raise core.ProjectError("Remote base changed, preview again")
        repo_key = hashlib.sha256(root.encode()).hexdigest()
        with state._locked({"id": ".create-" + repo_key}):
            branch = _destination_branch(root, request["branch"], key)
            record = dict(request=request, base_branch=base, head=head, branch=branch, checkout=str(path))
            parent_dir = Path(root).resolve().parent
            _assert_no_symlinks(parent_dir, path)
            wt_root = path.parent.parent
            wt_root.mkdir(exist_ok=True)
            try:
                os.chmod(wt_root, 0o755)
            except OSError:
                pass
            path.parent.mkdir(exist_ok=True)
            try:
                os.chmod(path.parent, 0o755)
            except OSError:
                pass
            _write_receipt_atomic(receipt, record)
            try:
                _git(root, "worktree", "add", "--no-track", "-b", branch, str(path), head, timeout=120)
            except (core.ProjectError, OSError):
                if not path.exists():
                    receipt.unlink(missing_ok=True)
                raise
        created = True
    if project.get("_worktree_sources"):
        child = next((c for c in worktrees._discover_worktrees([dict(project)]) if c["root"] == str(path)
                      and c["_worktree_source_root"] == root), None)
    else:
        child = next((dict(record, services=[], id=worktrees._worktree_id(project["id"], path))
                      for record in worktrees._worktree_records(Path(root)) if record["path"] == path), None)
    if (not child or child["branch"] != branch or child["detached"] or _git(path, "rev-parse", "HEAD") != head):
        raise core.ProjectError("Destination no longer matches handoff")
    if state._project_is_busy(child):
        raise core.ProjectError("Destination worktree is running")
    if _git(path, "status", "--porcelain", "--ignored=matching", "--untracked-files=normal", timeout=30):
        raise core.ProjectError("Destination contains local changes")
    return dict(id=child["id"], project=project["id"], source=request["source"], root=str(path),
                branch=branch, head=head, base_branch=base, created=created, profile=state.selected_profile(child))


def _validate_branch(root, branch):
    if (not isinstance(branch, str) or not branch or branch.startswith(("-", "refs/")) or branch == "HEAD"
            or "\0" in branch or _git(root, "check-ref-format", "refs/heads/" + branch, optional=True) is None):
        raise core.ProjectError("Invalid branch name")


@contextlib.contextmanager
def _locked_destination(project, *, branch, handoff_id, source=None, origin=None, checkout_only=False):
    if not isinstance(handoff_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", handoff_id):
        raise core.ProjectError("Invalid handoff ID")
    if checkout_only and source is None and "worktrees" not in project:
        selected = {"id": None, "root": project["root"]}
    else:
        selected = _select_source(project, source)
    root = selected["root"]
    _validate_branch(root, branch)
    identity = _origin(root)
    if not identity or (origin is not None and identity != _identity(origin)):
        raise core.ProjectError("Missing or mismatched Git origin")
    key = hashlib.sha256(handoff_id.encode()).hexdigest()
    folder = state.STATE_PATH.resolve() / "handoffs" / key
    request = dict(project=project["id"], source=selected["id"], root=root, origin=identity, branch=branch)
    with state._locked({"id": ".handoff-" + key}):
        if folder.parent.is_symlink() or folder.is_symlink():
            raise core.ProjectError("Unsafe handoff path")
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        receipt = folder / "request"
        if receipt.exists():
            if receipt.is_symlink():
                raise core.ProjectError("Unsafe handoff receipt")
            try:
                existing = json.loads(receipt.read_text())
            except (OSError, ValueError) as error:
                raise core.ProjectError("Invalid handoff record") from error
            path = _resolve_existing_checkout(folder, existing, key)
        else:
            path = _expected_checkout_path(root, project["id"], branch, key)
        if path.is_symlink():
            raise core.ProjectError("Unsafe handoff path")
        with state._locked({"id": worktrees._worktree_id(project["id"], path)}):
            yield request, folder, key, path


def create(project, *, branch, handoff_id, source=None, origin=None):
    with _locked_destination(project, branch=branch, handoff_id=handoff_id, source=source, origin=origin) as args:
        return dict(_checkout(project, *args), handoff_id=handoff_id)


def _live_cwds():
    """Return all live process cwds for the current UID, or None if unreadable (fail closed)."""
    uid = os.getuid()
    cwds = set()
    if os.path.isdir("/proc"):
        try:
            for name in os.listdir("/proc"):
                if not name.isdigit():
                    continue
                proc = Path("/proc") / name
                try:
                    if proc.stat().st_uid != uid:
                        continue
                    target = os.readlink(proc / "cwd")
                    if target:
                        cwds.add(Path(target).resolve())
                except OSError:
                    continue
            return cwds
        except OSError:
            return None
    try:
        out = subprocess.check_output(["/usr/sbin/lsof", "-nP", "-u", str(uid), "-a", "-d", "cwd", "-Fn"],
                                      text=True, errors="replace", stderr=subprocess.DEVNULL, timeout=10)
        for line in out.splitlines():
            if line.startswith("n") and len(line) > 1:
                try:
                    cwds.add(Path(line[1:]).resolve())
                except OSError:
                    continue
        return cwds
    except (OSError, subprocess.SubprocessError):
        return None


def _has_active_cwd(cwds, *roots):
    if cwds is None:
        return True
    resolved_roots = []
    for root in roots:
        if root is None:
            continue
        try:
            resolved_roots.append(Path(root).resolve())
        except OSError:
            return True
    for cwd in cwds:
        for root in resolved_roots:
            if cwd == root or root in cwd.parents:
                return True
    return False


def _monitor_active(folder):
    monitor = folder / "monitor.json"
    if not monitor.exists():
        return False
    if monitor.is_symlink():
        return True
    try:
        record = json.loads(monitor.read_text())
        if record.get("pending"):
            return True
        gen = record.get("generation")
        if isinstance(gen, str) and re.fullmatch(r"[0-9a-f]{32}", gen):
            lease_path = folder / gen
            if lease_path.exists():
                with lease_path.open("r") as lease:
                    try:
                        fcntl.flock(lease, fcntl.LOCK_SH | fcntl.LOCK_NB)
                        fcntl.flock(lease, fcntl.LOCK_UN)
                    except BlockingIOError:
                        return True
    except (OSError, ValueError):
        return True
    return False


@contextlib.contextmanager
def _try_handoff_lock(key):
    folder = state.STATE_PATH.resolve() / "locks"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder / (".handoff-" + key + ".lock")
    with path.open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def prune(projects, *, project_id=None, ids=(), force=False):
    """Preview stale handoffs by default; delete only explicitly requested --id entries safely.

    Leaves Git branches intact and serializes with start() via handoff -> worktree-slots -> child lock order.
    """
    base = state.STATE_PATH.resolve() / "handoffs"
    if not base.is_dir():
        return dict(mode="delete" if ids else "preview", candidates=[], removed=[], skipped=[])

    wanted = list(dict.fromkeys(ids))
    deleting = bool(wanted)
    by_id = {p["id"]: p for p in projects if not p.get("parent_id")}
    cwds = _live_cwds()
    candidates = []
    removed = []
    skipped = []

    for folder in sorted(base.iterdir()):
        if folder.is_symlink() or not folder.is_dir() or not re.fullmatch(r"[0-9a-f]{64}", folder.name):
            continue
        key = folder.name
        with _try_handoff_lock(key) as acquired:
            if not acquired:
                skipped.append(dict(key=key[:12], reason="handoff lock active"))
                continue

            req_path = folder / "request"
            transfer_path = folder / "transfer.json"
            if req_path.is_symlink() or not req_path.is_file():
                skipped.append(dict(key=key[:12], reason="missing request receipt"))
                continue
            try:
                req_record = json.loads(req_path.read_text())
                req = req_record["request"]
                proj_name = req["project"]
                source_root = req["root"]
            except (OSError, ValueError, KeyError, TypeError):
                skipped.append(dict(key=key[:12], reason="unreadable request receipt"))
                continue

            if project_id and proj_name != project_id:
                continue

            if transfer_path.is_symlink() or not transfer_path.is_file():
                skipped.append(dict(key=key[:12], project=proj_name, reason="no transfer.json (worktree-create or incomplete)"))
                continue
            try:
                t_record = json.loads(transfer_path.read_text())
                handoff_id = t_record["result"]["handoff_id"]
            except (OSError, ValueError, KeyError, TypeError):
                skipped.append(dict(key=key[:12], project=proj_name, reason="unreadable transfer.json"))
                continue

            if deleting and handoff_id not in wanted and not any(key.startswith(w) for w in wanted):
                continue

            try:
                checkout = _resolve_existing_checkout(folder, req_record, key)
            except core.ProjectError as exc:
                skipped.append(dict(id=handoff_id, key=key[:12], project=proj_name, reason=str(exc)))
                continue

            accepted_path = folder / "registration/accepted.json"
            if accepted_path.is_symlink() or not accepted_path.is_file():
                skipped.append(dict(id=handoff_id, key=key[:12], project=proj_name, root=str(checkout),
                                    reason="takeover not accepted"))
                continue
            if (folder / "checkpoint").exists() or (folder / "checkpoint").is_symlink():
                skipped.append(dict(id=handoff_id, key=key[:12], project=proj_name, root=str(checkout),
                                    reason="protected benchmark checkpoint"))
                continue
            if _monitor_active(folder):
                skipped.append(dict(id=handoff_id, key=key[:12], project=proj_name, root=str(checkout),
                                    reason="active or pending GitHub monitor"))
                continue
            if _has_active_cwd(cwds, checkout, folder):
                skipped.append(dict(id=handoff_id, key=key[:12], project=proj_name, root=str(checkout),
                                    reason="live process cwd inside checkout or private handoff dir"))
                continue

            child_id = worktrees._worktree_id(proj_name, checkout)
            with state._locked({"id": "worktree-slots"}):
                with state._locked({"id": child_id}):
                    parent_proj = by_id.get(proj_name)
                    child_proj = next((p for p in projects if p.get("id") == child_id), None)
                    registry = worktrees._worktree_registry()
                    reg_key = child_proj.get("_worktree_registry_key") if child_proj else None
                    slot_entry = registry.get(reg_key, {}).get(str(checkout), {}) if reg_key else {}
                    if slot_entry.get("pending_until", 0) > time.time():
                        skipped.append(dict(id=handoff_id, key=key[:12], project=proj_name, root=str(checkout),
                                            reason="worktree start pending"))
                        continue
                    if child_proj and state._project_is_busy(child_proj):
                        skipped.append(dict(id=handoff_id, key=key[:12], project=proj_name, root=str(checkout),
                                            reason="worktree services are running"))
                        continue

                    registered = any(r["path"] == checkout for r in worktrees._worktree_records(Path(source_root))) if Path(source_root).is_dir() else False
                    if checkout.exists() and not registered:
                        skipped.append(dict(id=handoff_id, key=key[:12], project=proj_name, root=str(checkout),
                                            reason="checkout not registered as git worktree of source"))
                        continue

                    dirty_reasons = []
                    if checkout.is_dir():
                        status_out = _git(checkout, "status", "--porcelain", "--ignored=matching",
                                          "--untracked-files=all", optional=True, timeout=30)
                        if status_out is None:
                            skipped.append(dict(id=handoff_id, key=key[:12], project=proj_name, root=str(checkout),
                                                reason="cannot inspect git status"))
                            continue
                        if status_out:
                            dirty_reasons.append("dirty/untracked/ignored files")
                        unpushed = _git(checkout, "rev-list", "HEAD", "--not", "--remotes",
                                        optional=True, timeout=15)
                        if unpushed is None:
                            skipped.append(dict(id=handoff_id, key=key[:12], project=proj_name, root=str(checkout),
                                                reason="cannot inspect unpushed commits"))
                            continue
                        if unpushed.strip():
                            dirty_reasons.append("unpushed commits")

                    if dirty_reasons and not force:
                        skipped.append(dict(id=handoff_id, key=key[:12], project=proj_name, root=str(checkout),
                                            reason=", ".join(dirty_reasons) + " (pass --force to remove)"))
                        continue

                    entry = dict(id=handoff_id, key=key[:12], project=proj_name, root=str(checkout),
                                 branch=req_record.get("branch"), flags=dirty_reasons)
                    if not deleting:
                        candidates.append(entry)
                        continue

                    if registered and checkout.exists():
                        args = ["worktree", "remove"]
                        if force:
                            args.append("--force")
                        args.extend(["--", str(checkout)])
                        _git(source_root, *args, timeout=60)
                    elif checkout.exists():
                        shutil.rmtree(checkout)

                    if checkout.parent.name == proj_name and checkout.parent.parent.name == ".worktrees":
                        try:
                            checkout.parent.rmdir()
                        except OSError:
                            pass

                    if reg_key and str(checkout) in registry.get(reg_key, {}):
                        del registry[reg_key][str(checkout)]
                        worktrees._write_worktree_registry(registry)

                    shutil.rmtree(folder)
                    removed.append(entry)

    return dict(mode="delete" if deleting else "preview", candidates=candidates, removed=removed, skipped=skipped)
