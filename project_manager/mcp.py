import json
import subprocess
import sys

from . import core, handoff


def _schema(fields):
    return {"type": "object", "properties": {"project": {"type": "string"}, **fields}, "required": ["project", *fields], "additionalProperties": False}


def _tools():
    string = {"type": "string", "minLength": 1}
    match = {"type": "object", "properties": {"origin": string, "path": string},
             "oneOf": [{"required": ["origin"]}, {"required": ["path"]}], "additionalProperties": False}
    create = _schema({"branch": string, "handoff_id": string})
    create["properties"].update(source=string, origin=string)
    start_schema = {
        "type": "object",
        "properties": {
            "project": {"type": "string"},
            "mode": {"type": "string", "enum": ["dev", "preview"]},
            "rebuild": {"type": "boolean"},
            "expected_generation": string,
        },
        "required": ["project"],
        "additionalProperties": False,
    }
    stop_schema = {
        "type": "object",
        "properties": {
            "project": {"type": "string"},
            "generation": string,
        },
        "required": ["project"],
        "additionalProperties": False,
    }
    return [
        {"name": "project_match", "description": "Resolve a registered Git source by origin or local checkout directory. Check can_create before worktree_create.",
         "inputSchema": match, "annotations": {"readOnlyHint": True}},
        {"name": "worktree_create", "description": "Create a stopped worktree from origin. Pass the matched project, source and origin, a short branch name and a unique handoff ID. Retry with the same ID.",
         "inputSchema": create, "annotations": {"idempotentHint": True}},
        {"name": "project_resources", "description": "Inspect host memory pressure, service health and estimated startup capacity (including preview mode when configured).", "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}, "annotations": {"readOnlyHint": True}},
        {"name": "projects_status", "description": "Check local projects and, with a project ID, its discovered worktrees, available modes, active mode and generation before opening or testing pages.", "inputSchema": {"type": "object", "properties": {"project": {"type": "string"}}, "additionalProperties": False}, "annotations": {"readOnlyHint": True}},
        {"name": "project_start", "description": "Start a configured project or discovered worktree and check readiness before browser testing. Omitting mode preserves an already-running mode (defaulting to dev when stopped). Pass mode='preview' for built serving when supported; cold builds return state='building' so status/logs remain responsive. Open only the returned links as browser entrypoints.", "inputSchema": start_schema},
        {"name": "project_keep_alive", "description": "Protect a running project from idle shutdown for eight hours. Renew during extended unattended tasks.", "inputSchema": _schema({})},
        {"name": "project_stop", "description": "Stop only processes launched by this project manager. Optional generation guards against stopping a replacement runtime.", "inputSchema": stop_schema, "annotations": {"destructiveHint": True, "idempotentHint": True}},
        {"name": "project_logs", "description": "Read recent, redacted output for a managed service (or service='build' for build logs).", "inputSchema": _schema({"service": {"type": "string"}}), "annotations": {"readOnlyHint": True}},
        {"name": "worktree_flags", "description": "Inspect a discovered worktree for modified, untracked, ignored, or unpublished files and commits.", "inputSchema": _schema({}), "annotations": {"readOnlyHint": True}},
        {"name": "worktree_remove", "description": "Remove a stopped worktree checkout and its local files while keeping its branch. Requires the worktree branch name as confirmation when modified, untracked, or ignored files exist.", "inputSchema": {"type": "object", "properties": {"project": {"type": "string"}, "confirmation": {"type": "string"}}, "required": ["project"], "additionalProperties": False}, "annotations": {"destructiveHint": True}},
        {"name": "project_select_profile", "description": "Persist a project profile's local environment settings and restart managed services if running.", "inputSchema": _schema({"profile": {"type": "string"}}), "annotations": {"destructiveHint": True}},
    ]


def _call(projects, name, arguments, config_path=None):
    if name == "project_match":
        return handoff.match(projects, origin=arguments.get("origin"), path=arguments.get("path"))
    if name == "project_resources":
        return core.resource_report(projects)
    if name == "projects_status":
        if arguments.get("project"):
            return core.project_status(projects, arguments["project"])
        return [core.status(project) for project in projects if not project.get("parent_id")]
    project = core.find_project(projects, arguments["project"])
    if name == "worktree_create":
        return handoff.create(project, branch=arguments["branch"], handoff_id=arguments["handoff_id"],
                              source=arguments.get("source"), origin=arguments.get("origin"))
    if name == "project_start":
        return core.start(
            project,
            mode=arguments.get("mode"),
            rebuild=arguments.get("rebuild", False),
            expected_generation=arguments.get("expected_generation"),
            async_config_path=config_path,
        )
    if name == "project_keep_alive":
        return core.keep_alive(project)
    if name == "project_stop":
        return core.stop(project, generation=arguments.get("generation"), nonblocking=(config_path is not None))
    if name == "project_logs":
        return core.logs(project, arguments["service"])
    if name == "worktree_flags":
        return core.worktree_flags(project)
    if name == "worktree_remove":
        if not project.get("parent_id"):
            raise core.ProjectError("Worktree required")
        return core.remove_worktree(project, core.find_project(projects, project["parent_id"]), arguments.get("confirmation"))
    if name == "project_select_profile":
        return core.select_profile(project, arguments["profile"], nonblocking=(config_path is not None))
    raise core.ProjectError(f"Unknown tool: {name}")


def serve(config_path=None):
    for line in sys.stdin:
        if not line.strip():
            continue
        request = None
        try:
            try:
                request = json.loads(line)
            except json.JSONDecodeError as error:
                print(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {error}"}}), flush=True)
                continue
            if not isinstance(request, dict):
                print(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request: expected JSON object"}}), flush=True)
                continue
            has_id = "id" in request
            identifier = request.get("id")
            if has_id and (identifier is None or isinstance(identifier, bool) or not isinstance(identifier, (int, str))):
                print(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request: id must be a string or integer"}}), flush=True)
                continue
            method = request.get("method")
            if not isinstance(method, str) or not method:
                if has_id:
                    print(json.dumps({"jsonrpc": "2.0", "id": identifier, "error": {"code": -32600, "message": "Invalid Request: method must be a nonempty string"}}), flush=True)
                continue
            if method == "notifications/initialized":
                continue
            if method == "initialize":
                result = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}}, "serverInfo": {"name": "devkit-projects", "version": "1.0.0"}}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": _tools()}
            elif method == "tools/call":
                params = request.get("params", {})
                if not isinstance(params, dict):
                    raise ValueError("Invalid params: expected object")
                try:
                    effective_config = core.resolve_config_path() if config_path is None else config_path
                    projects = core.load_config(effective_config)
                    value = _call(projects, params["name"], params.get("arguments", {}), config_path=effective_config)
                    result = {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}]}
                except (core.ProjectError, KeyError, OSError, subprocess.TimeoutExpired) as error:
                    result = {"content": [{"type": "text", "text": str(error)}], "isError": True}
            else:
                if has_id:
                    print(json.dumps({"jsonrpc": "2.0", "id": identifier, "error": {"code": -32601, "message": f"Method not found: {method}"}}), flush=True)
                continue
            if has_id:
                print(json.dumps({"jsonrpc": "2.0", "id": identifier, "result": result}, ensure_ascii=False), flush=True)
        except (ValueError, TypeError, KeyError) as error:
            if isinstance(request, dict) and "id" in request and request["id"] is not None and not isinstance(request["id"], bool):
                print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "error": {"code": -32600, "message": str(error)}}), flush=True)
