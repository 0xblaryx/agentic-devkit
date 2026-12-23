import hashlib
import os
import re
import stat
import subprocess
from pathlib import Path

from .core import ProjectError

LIMIT = 16 * 1024 * 1024
MAX_TOTAL = 128 * 1024 * 1024
PRIVATE = re.compile(
    r"(^|/)(\.env[^/]*|\.ssh|\.aws|\.gnupg|\.kube|\.codex|\.gemini|\.npmrc|\.netrc|\.pypirc|"
    r"\.git-credentials|\.mcp\.json|\.docker/config\.json|auth\.json|tokens?\.json|"
    r"id_(rsa|dsa|ecdsa|ed25519).*|credentials?([._-].*)?|secrets?([._-].*)?|"
    r"[^/]*\.(pem|key|p8|ppk|p12|pfx|jks|kdbx|log([.-][^/]*)?))(/|$)", re.I)


def _git(root, *args, data=b""):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    cmd = ["git", "--no-replace-objects", "--literal-pathspecs", "-c", "core.hooksPath=/dev/null", "-c", "pack.threads=1", "-C", root, *args]
    try:
        proc = subprocess.run(cmd, input=data, capture_output=True, env=env, timeout=120)
    except subprocess.TimeoutExpired as exc:
        raise ProjectError(f"Transfer timed out during git {args[0]}") from exc
    if proc.returncode:
        raise ProjectError(f"Transfer failed during git {args[0]} (exit {proc.returncode})")
    return proc.stdout


def _ref(root, *args):
    return _git(root, *args).decode().rstrip("\n")


def _path(root, name):
    if not name or any(p.lower() in ("", ".", "..", ".git") for p in name.split("/")):
        raise ProjectError(f"Invalid transfer path {name!r}")
    path = root / name
    for parent in path.relative_to(root).parents:
        if (root / parent).is_symlink():
            raise ProjectError(f"Symlink parent in transfer path {name!r}")
    return path


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _read(path):
    if path.is_symlink():
        return "link", os.readlink(bytes(path))
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        mode = os.fstat(stream.fileno()).st_mode
        if not stat.S_ISREG(mode):
            raise ProjectError(f"Unsupported file type {path.name!r}")
        data = stream.read(LIMIT + 1)
        if len(data) > LIMIT:
            raise ProjectError(f"File grew during transfer {path.name!r}")
        return "exec" if mode & stat.S_IXUSR else "file", data


def _sizes(root, ids):
    if not ids:
        return []
    output = _git(root, "cat-file", "--batch-check=%(objectsize)", data=b"\n".join(ids) + b"\n")
    return [int(line) for line in output.splitlines()]


def _snapshot(root, directory=None):
    head = _ref(root, "rev-parse", "HEAD")
    raw = _git(root, "status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all",
               "--ignored=matching", "--ignore-submodules=none")
    files, excluded, untracked = {}, [], []
    total = 0
    rows = raw.rstrip(b"\0").split(b"\0") if raw else []
    for row in sorted(rows, key=lambda row: os.fsdecode(row[3:])):
        status, name = row[:2].decode(), os.fsdecode(row[3:])
        if status == "!!" or PRIVATE.search(name):
            excluded.append(name)
            continue
        if "U" in status or status in ("AA", "DD"):
            raise ProjectError("Resolve Git conflicts before transferring")
        if name in files:
            raise ProjectError(f"Resolve staged deletion with recreated path {name!r}")
        path = _path(root, name)
        try:
            info = path.lstat()
        except FileNotFoundError:
            files[name] = [status, "deleted", None]
            continue
        if not (stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode)):
            raise ProjectError(f"Unsupported transfer entry {name!r}")
        if info.st_size > LIMIT:
            excluded.append(name)
            continue
        total += info.st_size
        if total > MAX_TOTAL:
            raise ProjectError("Changed files exceed 128 MiB")
        kind, data = _read(path)
        files[name] = [status, kind, _hash(data)]
        if status == "??":
            if directory is not None:
                (directory / f"extra-{len(untracked)}").write_bytes(data)
            untracked.append(name)
    tracked = sorted(set(files) - set(untracked))
    index = _git(root, "ls-files", "--stage", "-z", "--", *tracked) if tracked else b""
    entries = [entry.split(b"\t", 1) for entry in index.split(b"\0") if entry]
    if {os.fsdecode(name) for _, name in entries} - set(tracked):
        raise ProjectError("Unexpected index path outside transfer selection")
    if any(meta.startswith(b"160000") for meta, _ in entries):
        raise ProjectError("Submodule changes cannot be transferred")
    sizes = _sizes(root, [meta.split()[1] for meta, _ in entries])
    if any(size > LIMIT for size in sizes):
        raise ProjectError("Oversized staged file, unstage before transferring")
    return dict(head=head, files=files, index=_hash(index), included=sorted(files),
                excluded=sorted(excluded), untracked=sorted(untracked))


def _bundle(root, directory, base, head):
    if not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", base):
        raise ProjectError("Expected a full base commit ID")
    revision = f"{base}..{head}"
    commits = _git(root, "rev-list", revision)
    if not commits:
        return 0, False
    _git(root, "merge-base", base, head)
    names = _git(root, "diff-tree", "--stdin", "--root", "-r", "-m", "--no-commit-id",
                 "--no-renames", "--name-only", "-z", data=commits)
    private = {name for name in names.split(b"\0") if PRIVATE.search(os.fsdecode(name))}
    if private - {b".env.example"}:
        raise ProjectError("Unpublished history contains a private path")
    objects = _git(root, "rev-list", "--objects", "--no-object-names", revision).splitlines()
    if any(size > LIMIT for size in _sizes(root, objects)):
        raise ProjectError("Unpublished history contains an oversized object")
    bundle = directory / "commits"
    _git(root, "bundle", "create", bundle, "HEAD", "^" + base)
    if _ref(root, "bundle", "list-heads", bundle) != f"{head} HEAD":
        raise ProjectError("Commit changed during capture")
    return len(commits.splitlines()), bool(private)


def _checksum(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def capture(root, directory, base):
    root, directory = Path(root), Path(directory).resolve()
    if any(directory.iterdir()):
        raise ProjectError("Expected empty transfer directory")
    branch = _ref(root, "symbolic-ref", "--short", "HEAD")
    manifest = dict(_snapshot(root, directory), branch=branch, base=base)
    manifest["commits"], manifest["template_history"] = _bundle(root, directory, base, manifest["head"])
    paths = sorted(set(manifest["included"]) - set(manifest["untracked"]))
    if paths:
        for name, args in (("index", ["--cached", "HEAD"]), ("work", [])):
            diff = _git(root, "diff", "--binary", "--no-renames", "--no-ext-diff", "--no-textconv",
                        "--src-prefix=a/", "--dst-prefix=b/", *args, "--", *paths)
            if diff:
                stats = _git(root, "apply", "--numstat", "-z", data=diff)
                names = {os.fsdecode(row.split(b"\t", 2)[-1]) for row in stats.split(b"\0") if row}
                if not names or names - set(paths):
                    raise ProjectError("Unexpected patch path outside transfer selection")
                (directory / name).write_bytes(diff)
    if sum(path.stat().st_size for path in directory.iterdir()) > MAX_TOTAL:
        raise ProjectError("Transfer payload exceeds 128 MiB")
    manifest["checksums"] = {p.name: _checksum(p) for p in directory.iterdir()}
    verify(root, manifest)
    if branch != _ref(root, "symbolic-ref", "--short", "HEAD"):
        raise ProjectError("Branch changed during transfer")
    return manifest


def verify(root, manifest):
    current = _snapshot(Path(root))
    for key in ("head", "included", "files", "index"):
        if current[key] != manifest[key]:
            raise ProjectError(f"Transfer snapshot mismatch ({key})")


def apply(root, directory, manifest):
    root, directory = Path(root), Path(directory).resolve()
    if (_ref(root, "rev-parse", "HEAD") != manifest["base"] or
            _git(root, "status", "--porcelain", "--ignored", "--untracked-files=all")):
        raise ProjectError("Expected clean worktree at transfer base")
    checksums = manifest["checksums"]
    if {p.name for p in directory.iterdir()} != set(checksums):
        raise ProjectError("Transfer payload contents mismatch")
    for name, digest in checksums.items():
        if not re.fullmatch(r"commits|index|work|extra-[0-9]+", name) or _checksum(directory / name) != digest:
            raise ProjectError("Transfer checksum mismatch")
    if "commits" in checksums:
        _git(root, "bundle", "unbundle", directory / "commits")
    if not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", manifest["head"]):
        raise ProjectError("Invalid transfer head")
    if manifest["head"] != manifest["base"]:
        _git(root, "reset", "--hard", manifest["head"])
    for name, args in (("index", ["--index"]), ("work", [])):
        if name in checksums:
            _git(root, "apply", "--whitespace=nowarn", *args, directory / name)
    for i, name in enumerate(manifest["untracked"]):
        path = _path(root, name)
        kind = manifest["files"][name][1]
        data = (directory / f"extra-{i}").read_bytes()
        path.parent.mkdir(parents=True, exist_ok=True)
        if kind == "link":
            os.symlink(data, bytes(path))
        else:
            with path.open("xb") as stream:
                stream.write(data)
                if kind == "exec":
                    os.fchmod(stream.fileno(), 0o755)
    verify(root, manifest)
