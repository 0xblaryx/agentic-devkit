import contextlib
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

from . import core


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


def _checkout(project, request, folder, key, *, expected_base=None):
    root = request["root"]
    path = folder / "checkout"
    receipt = folder / "request"
    if receipt.exists():
        try:
            record = json.loads(receipt.read_text())
            if record["request"] != request:
                raise core.ProjectError("Handoff ID belongs to another request")
            branch, head, base = record["branch"], record["head"], record["base_branch"]
        except (KeyError, ValueError, TypeError) as error:
            raise core.ProjectError("Invalid handoff record") from error
        if not path.exists():
            raise core.ProjectError("Handoff checkout is missing, inspect the previous attempt and use a new ID")
        created = False
    else:
        if path.exists():
            raise core.ProjectError("Unrecognized destination checkout")
        base, head = _base(root, request["branch"])
        if expected_base and (base, head) != expected_base:
            raise core.ProjectError("Remote base changed, preview again")
        repo_key = hashlib.sha256(root.encode()).hexdigest()
        with core._locked({"id": ".create-" + repo_key}):
            branch = _destination_branch(root, request["branch"], key)
            record = dict(request=request, base_branch=base, head=head, branch=branch)
            pending = folder / "pending"
            pending.write_text(json.dumps(record))
            pending.replace(receipt)
            try:
                _git(root, "worktree", "add", "--no-track", "-b", branch, str(path), head, timeout=120)
            except (core.ProjectError, OSError):
                if not path.exists():
                    receipt.unlink()
                raise
        created = True
    if project.get("_worktree_sources"):
        child = next((c for c in core._discover_worktrees([dict(project)]) if c["root"] == str(path)
                      and c["_worktree_source_root"] == root), None)
    else:
        child = next((dict(record, services=[], id=core._worktree_id(project["id"], path))
                      for record in core._worktree_records(Path(root)) if record["path"] == path), None)
    if (not child or child["branch"] != branch or child["detached"] or _git(path, "rev-parse", "HEAD") != head):
        raise core.ProjectError("Destination no longer matches handoff")
    if any(core._owned(child, s) for s in child["services"]):
        raise core.ProjectError("Destination worktree is running")
    if _git(path, "status", "--porcelain", "--ignored=matching", "--untracked-files=normal", timeout=30):
        raise core.ProjectError("Destination contains local changes")
    return dict(id=child["id"], project=project["id"], source=request["source"], root=str(path),
                branch=branch, head=head, base_branch=base, created=created, profile=core.selected_profile(child))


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
    folder = core.STATE_PATH.resolve() / "handoffs" / key
    path = folder / "checkout"
    request = dict(project=project["id"], source=selected["id"], root=root, origin=identity, branch=branch)
    with core._locked({"id": ".handoff-" + key}):
        if folder.parent.is_symlink() or folder.is_symlink() or path.is_symlink():
            raise core.ProjectError("Unsafe handoff path")
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        with core._locked({"id": core._worktree_id(project["id"], path)}):
            yield request, folder, key


def create(project, *, branch, handoff_id, source=None, origin=None):
    with _locked_destination(project, branch=branch, handoff_id=handoff_id, source=source, origin=origin) as args:
        return dict(_checkout(project, *args), handoff_id=handoff_id)
