import contextlib
import hashlib
import json
import pkgutil
import tempfile
from pathlib import Path

from . import checkpoint, core, follow, handoff, payload


def preview(projects, origin, branch):
    match = handoff.match(projects, origin=origin)
    handoff._validate_branch(match["root"], branch)
    name, base = handoff._base(match["root"], branch, fetch=False)
    return dict(project=match["project"], source=match["source"], branch=branch, base_branch=name,
                base=base, checkout_only=not match["can_create"])


def _rollback(request, folder, result, expected_root):
    root = result["root"]
    if root != str(expected_root) or Path(root).is_symlink():
        return
    if (handoff._git(root, "symbolic-ref", "HEAD") != "refs/heads/" + result["branch"]
            or handoff._git(root, "rev-parse", "HEAD") != result["head"]
            or handoff._git(root, "status", "--porcelain", "--ignored=matching")):
        return
    handoff._git(request["root"], "worktree", "remove", "--", root, timeout=30)
    (folder / "request").unlink(missing_ok=True)
    handoff._git(request["root"], "update-ref", "-d", "refs/heads/" + result["branch"], result["head"])
    try:
        Path(root).parent.rmdir()
    except OSError:
        pass


def _stage(path, data):
    with path.open("xb") as file:
        path.chmod(0o600)
        file.write(data)


def _unlink_owned(path, source, digest):
    if path.is_file() and not path.is_symlink() and path.samefile(source):
        if hashlib.sha256(path.read_bytes()).digest() == digest:
            path.unlink()


def _publish(stage, folder):
    paths = sorted(stage.rglob("*"))
    paths.remove(stage / "transfer.json")
    with contextlib.ExitStack() as cleanup:
        for source in [*paths, stage / "transfer.json"]:
            target = folder / source.relative_to(stage)
            if source.is_dir():
                target.mkdir(mode=0o700)
                cleanup.callback(target.rmdir)
            else:
                digest = hashlib.sha256(source.read_bytes()).digest()
                target.hardlink_to(source)
                cleanup.callback(_unlink_owned, target, source, digest)
        cleanup.pop_all()


def _replay(receipt, digest, manifest, document, metadata, expected_root):
    record = json.loads(receipt.read_text())
    if record["digest"] != digest:
        raise core.ProjectError("Handoff ID already used for a different transfer")
    result = record["result"]
    root = Path(expected_root)
    registration = document.parent / "registration"
    if registration.is_symlink() or not registration.is_dir():
        raise core.ProjectError("Missing or unsafe registration directory")
    for name, data in metadata.items():
        path = document.parent / name
        if path.is_symlink() or not path.is_file() or path.read_bytes() != data:
            raise core.ProjectError(f"Destination metadata changed after transfer ({name})")
    if (result["root"] != str(root) or root.is_symlink() or not root.is_dir() or result["document"] != str(document)
            or handoff._git(root, "symbolic-ref", "HEAD") != "refs/heads/" + result["branch"]):
        raise core.ProjectError("Destination changed after transfer")
    raw = handoff._git(root, "status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all",
                       "--ignored=matching", "--ignore-submodules=none")
    if sorted(row[3:] for row in raw.split("\0") if row) != manifest["included"]:
        raise core.ProjectError("Destination paths changed after transfer")
    payload.verify(root, manifest)
    if manifest.get("benchmark"):
        target = document.parent / "checkpoint"
        expected = {"cases", *manifest["benchmark"]["files"]}
        if (target.is_symlink() or {str(p.relative_to(target)) for p in target.rglob("*")} != expected
                or any((target / name).is_symlink() for name in expected)):
            raise core.ProjectError("Checkpoint paths changed after transfer")
        checkpoint.verify(target, manifest["benchmark"])
    return dict(result, created=False, replayed=True)


def receive(projects, manifest, directory, summary):
    runs = manifest.get("runs", [])
    for job in runs:
        follow.parse(job)
    match = handoff.match(projects, origin=manifest["origin"])
    if manifest["checkout_only"] != (not match["can_create"]):
        raise core.ProjectError("Worktree configuration changed since preview")
    if any(match[k] != manifest[k] for k in ("project", "source")):
        raise core.ProjectError("Project or source changed since preview")
    project = core.find_project(projects, match["project"])
    options = {k: manifest[k] for k in ("branch", "handoff_id", "origin", "source", "checkout_only")}
    digest = hashlib.sha256(json.dumps([manifest, summary], sort_keys=True).encode()).hexdigest()
    with handoff._locked_destination(project, **options) as (request, folder, key, checkout_path):
        receipt = folder / "transfer.json"
        document = folder / "HANDOFF.md"
        text = (f"# Task handoff\n\n{summary}\n\n## Snapshot\n\n"
                f"Source branch {manifest['branch']} at {manifest['head']}\n\n"
                f"Excluded {len(manifest['excluded'])} paths. See manifest.json beside this document for details.\n")
        if runs:
            text += f"\nExisting GitHub Actions runs to follow (never relaunch)\n\n    {json.dumps(runs)}\n"
        benchmark = manifest.get("benchmark")
        if benchmark:
            if project["id"] != "lineika":
                raise core.ProjectError("Unrecognized checkpoint destination")
            text += (f"\n## Lineika benchmark\n\nOriginal run {benchmark['name']}. Saved {len(benchmark['files']) - 1} cases. "
                     f"Use --resume {folder / 'checkpoint'} --missing-only after validating the original flags, "
                     "corpus, judge, models, setup helper, local database and Firebat environment. "
                     "Do not launch paid work without explicit authorization or while the Mac run is active.\n")
        metadata = {
            "HANDOFF.md": text.encode(),
            "follow.py": pkgutil.get_data("project_manager", "follow.py"),
            "runs.json": json.dumps(runs).encode(),
            "manifest.json": json.dumps(manifest, sort_keys=True).encode(),
        }
        if receipt.is_symlink():
            raise core.ProjectError("Unsafe handoff receipt")
        if receipt.exists():
            return _replay(receipt, digest, manifest, document, metadata, checkout_path)
        for name in ("request", "checkpoint", "registration", *metadata):
            path = folder / name
            if path.exists() or path.is_symlink():
                raise core.ProjectError("Destination already exists without completed transfer, inspect before retrying")
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            stage = Path(temp)
            (stage / "registration").mkdir(mode=0o700)
            if benchmark:
                checkpoint.restore(directory, stage / "checkpoint", benchmark)
            for name, data in metadata.items():
                _stage(stage / name, data)
            result = handoff._checkout(project, request, folder, key, checkout_path,
                                       expected_base=(manifest["base_branch"], manifest["base"]))
            try:
                final = dict(result, handoff_id=manifest["handoff_id"], head=manifest["head"],
                             document=str(document), replayed=False)
                _stage(stage / receipt.name, json.dumps(dict(result=final, digest=digest)).encode())
                payload.apply(Path(result["root"]), directory, manifest)
                _publish(stage, folder)
            except Exception:
                if result["created"]:
                    _rollback(request, folder, result, checkout_path)
                raise
            return final
