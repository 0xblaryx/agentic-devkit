import hashlib
import json
import shlex
import shutil
import subprocess
import tempfile
import uuid
import zipfile
from pathlib import Path

from . import checkpoint, core, follow, handoff, payload, state


BOOT = """
import os, shutil, sys, tempfile
from pathlib import Path
os.umask(0o077)
_xdg = os.environ.get('XDG_CONFIG_HOME')
_canon = (Path(_xdg).expanduser() if _xdg else Path.home()/'.config')/'agentic-devkit/projects.json'
_cfg = _canon if (_canon.exists() or _canon.is_symlink()) else Path.home()/'.local/share/agentic-devkit/projects.json'
os.environ.setdefault('DEVKIT_PROJECTS_CONFIG', str(_cfg))
with tempfile.TemporaryDirectory() as tmp:
    archive = Path(tmp)/'request.zip'
    with archive.open('wb') as out:
        shutil.copyfileobj(sys.stdin.buffer, out)
    sys.path.insert(0, str(archive))
    from project_manager.transfer import serve
    serve(archive)
"""
COMMAND = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "dev-blaryx",
           "python3 -I -c " + shlex.quote(BOOT)]
MODULES = (
    "__init__", "resources", "config", "state", "builds", "worktrees",
    "services", "idle", "runtime", "core", "handoff", "payload",
    "destination", "transfer", "follow", "checkpoint",
)


def firebat_projects(projects):
    identifiers = {project["id"] for project in projects}
    registered = {source["root"] for project in projects for source in handoff._sources(project)}
    directory = Path.home() / "projects"
    extras = directory.iterdir() if directory.is_dir() else ()
    candidates = [dict(id=path.name, root=str(path)) for path in extras
                  if path.name not in identifiers and str(path) not in registered
                  and not path.is_symlink() and not (path / ".git").is_symlink() and (path / ".git").is_dir()]
    return projects + candidates


def serve(archive):
    from . import destination

    try:
        projects = firebat_projects(core.load_config())
        with zipfile.ZipFile(archive) as packet:
            request = json.loads(packet.read("request.json"))
            if request.keys() == {"session_origin"}:
                result = dict(root=handoff.match(projects, origin=request["session_origin"])["root"])
            elif request.keys() == {"session_path"}:
                path = Path(request["session_path"])
                if not path.is_absolute() or not path.is_dir():
                    raise core.ProjectError("Firebat working directory unavailable")
                root = handoff._git(path, "rev-parse", "--show-toplevel")
                if Path(root) == Path.home() / ".local/share/agentic-devkit":
                    root = handoff.match(projects, origin=handoff._origin(root))["root"]
                else:
                    root = handoff.match(projects, path=root)["root"]
                result = dict(root=root)
            elif "manifest" not in request:
                result = destination.preview(projects, **request)
            else:
                directory = archive.parent / "payload"
                directory.mkdir()
                for item in packet.infolist():
                    if item.filename.startswith("data/"):
                        name = item.filename[5:]
                        if not name or name in (".", "..") or "/" in name:
                            raise core.ProjectError("Invalid payload entry")
                        with packet.open(item) as src, (directory / name).open("xb") as dst:
                            shutil.copyfileobj(src, dst)
                result = destination.receive(projects, directory=directory, **request)
        print(json.dumps(dict(result=result)))
    except (core.ProjectError, ValueError, OSError, zipfile.BadZipFile) as exc:
        print(json.dumps(dict(error=core.redact(str(exc)))))


def remote(request, directory=None, before_upload=None):
    with tempfile.TemporaryFile() as stream:
        with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as packet:
            for module in MODULES:
                packet.write(Path(__file__).with_name(module + ".py"), f"project_manager/{module}.py")
            packet.writestr("request.json", json.dumps(request))
            if directory:
                for path in directory.iterdir():
                    if path.is_symlink() or not path.is_file():
                        raise core.ProjectError("Invalid staging file")
                    packet.write(path, "data/" + path.name)
        stream.seek(0)
        if before_upload:
            before_upload()
        try:
            proc = subprocess.run(COMMAND, stdin=stream, capture_output=True, timeout=240)
            if proc.returncode:
                raise core.ProjectError("Firebat connection or receiver failed: " +
                                        core.redact(proc.stderr.decode(errors="replace")[-500:]))
            reply = json.loads(proc.stdout)
        except (subprocess.TimeoutExpired, ValueError) as exc:
            raise core.ProjectError("No valid Firebat response. Retry with the same handoff ID.") from exc
        if "error" in reply:
            raise core.ProjectError(reply["error"])
        return reply["result"]


def _source_hash(snapshot, benchmark):
    fields = {key: snapshot[key] for key in ("head", "files", "index", "included")}
    return hashlib.sha256(json.dumps([fields, benchmark], sort_keys=True).encode()).hexdigest()


def verify_source(path, handoff_id):
    key = hashlib.sha256(handoff_id.encode()).hexdigest()
    saved = json.loads((state.STATE_PATH / ("preview-" + key + ".json")).read_text())
    root = Path(saved["root"])
    if (Path(handoff._git(path, "rev-parse", "--show-toplevel")).resolve() != root
            or handoff._origin(root) != saved["origin"]
            or handoff._git(root, "symbolic-ref", "--short", "HEAD") != saved["plan"]["branch"]):
        raise core.ProjectError("Source checkout changed. Inspect both copies.")
    current = payload._snapshot(root)
    benchmark = checkpoint.capture(root, current["head"], saved["benchmark"]) if saved["benchmark"] else None
    if _source_hash(current, benchmark) != saved["source_hash"]:
        raise core.ProjectError("Source changed since transfer. Keep the Mac awake and inspect both copies.")


def run(path, handoff_id=None, summary_file=None, watches=(), allow_template_history=False, benchmark=None,
        *, before_upload=None):
    runs = sorted(set(watches))
    for job in runs:
        follow.parse(job)
    applying = summary_file is not None
    if applying and not handoff_id:
        raise core.ProjectError("Preview the transfer first and supply its --id")
    handoff_id = handoff_id or uuid.uuid4().hex
    key = hashlib.sha256(handoff_id.encode()).hexdigest()
    root = Path(handoff._git(Path(path).resolve(), "rev-parse", "--show-toplevel")).resolve()
    origin = handoff._origin(root)
    branch = handoff._git(root, "symbolic-ref", "--short", "HEAD", optional=True)
    if not origin or not branch:
        raise core.ProjectError("A named branch and a canonical origin are required")
    with state._locked({"id": ".preview-" + key}), tempfile.TemporaryDirectory() as tmp:
        receipt = state.STATE_PATH / ("preview-" + key + ".json")
        if applying:
            if not receipt.is_file():
                raise core.ProjectError("Missing preview for this ID")
            saved = json.loads(receipt.read_text())
            plan = saved["plan"]
            if saved["root"] != str(root) or saved["origin"] != origin or plan["branch"] != branch:
                raise core.ProjectError("Repository or branch changed after preview")
            summary = Path(summary_file).read_text().strip()
            if not summary or len(summary.encode()) > 16384 or "\0" in summary:
                raise core.ProjectError("Supply a nonempty task summary up to 16 KiB")
        else:
            plan = remote(dict(origin=origin, branch=branch))
        base = plan["base"]
        if handoff._git(root, "cat-file", "-t", base, optional=True) != "commit":
            handoff._git(root, "fetch", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules",
                         "--refmap=", "origin", base, timeout=120)
        directory = Path(tmp)
        snapshot = payload.capture(root, directory, base)
        if snapshot["branch"] != branch or handoff._origin(root) != origin:
            raise core.ProjectError("Source repository changed during preview")
        manifest = {**snapshot, **plan, "origin": origin, "handoff_id": handoff_id, "runs": runs}
        if benchmark:
            if plan["project"] != "lineika" or snapshot["included"]:
                raise core.ProjectError("Benchmark transfer requires a clean Lineika worktree")
            manifest["benchmark"] = checkpoint.capture(root, snapshot["head"], benchmark, directory)
            if sum(p.stat().st_size for p in directory.iterdir()) > payload.MAX_TOTAL:
                raise core.ProjectError("Combined transfer exceeds 128 MiB")
        fingerprint = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
        output = {k: manifest[k] for k in ("project", "branch", "head", "base_branch", "base",
                                           "included", "excluded", "handoff_id", "checkout_only", "commits", "template_history")}
        if benchmark:
            output["case_count"] = len(manifest["benchmark"]["files"]) - 1
        elif plan["project"] == "lineika" and not snapshot["included"]:
            output["checkpoints"] = checkpoint.choices(root, snapshot["head"])
        if not applying:
            with receipt.open("x") as file:
                json.dump(dict(plan=plan, root=str(root), origin=origin, fingerprint=fingerprint,
                               benchmark=benchmark, source_hash=_source_hash(snapshot, manifest.get("benchmark"))), file)
            return output
        if saved["fingerprint"] != fingerprint:
            raise core.ProjectError("Source changed after preview. Review a fresh preview before transferring.")
        if manifest["template_history"] and not allow_template_history:
            raise core.ProjectError("Review committed .env.example history and opt in with --allow-template-history")
        result = remote(dict(manifest=manifest, summary=summary), directory, before_upload)
        try:
            payload.verify(root, manifest)
            if benchmark and checkpoint.capture(root, snapshot["head"], benchmark) != manifest["benchmark"]:
                raise core.ProjectError("Benchmark changed")
            if handoff._git(root, "symbolic-ref", "--short", "HEAD") != branch:
                raise core.ProjectError("Changed branch")
        except (core.ProjectError, OSError) as exc:
            raise core.ProjectError(f"Source changed during upload. Snapshot saved at {result['root']}. "
                                    "Keep the local session open and review both copies.") from exc
        return {**output, **result}
