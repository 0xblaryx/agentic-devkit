#!/usr/bin/env python3
"""Read-only diagnostic check for devkit-install --doctor.

Verifies:
1. projects.json registry consistency across LaunchAgent UI, MCP configs, and dev-server-gate hooks.
2. devkit-core skill, policy, hook, and subagent parity across Claude, Codex, Antigravity, Cursor, and Qwen.
3. Shared third-party (non-devkit) skill parity across installed harness skill directories.
"""

import argparse
import ast
import json
import os
import plistlib
import re
import shlex
import sys
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:
    tomllib = None

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from project_manager import config as pm_config  # noqa: E402


def _safe_expanduser(path):
    p = Path(path)
    try:
        return p.expanduser()
    except RuntimeError:
        return p


def canonical_projects_config(home, env):
    xdg = env.get("XDG_CONFIG_HOME")
    base = _safe_expanduser(xdg) if xdg else (home / ".config")
    return base / "agentic-devkit" / "projects.json"


def resolve_default_projects_config(binary_or_root, home, env):
    explicit = env.get("DEVKIT_PROJECTS_CONFIG")
    if explicit:
        return _safe_expanduser(explicit)
    canonical = canonical_projects_config(home, env)
    if canonical.exists() or canonical.is_symlink():
        return canonical
    root = _safe_expanduser(binary_or_root)
    if root.name == "devkit-projects" and root.parent.name == "bin":
        root = root.parent.parent
    return root / "projects.json"


def _realpath(path):
    expanded = _safe_expanduser(path)
    try:
        return str(expanded.resolve())
    except (OSError, RuntimeError):
        return str(expanded)


def _extract_flag(args, flag):
    for i, token in enumerate(args):
        if token == flag and i + 1 < len(args):
            return args[i + 1]
        if token.startswith(flag + "="):
            return token.split("=", 1)[1]
    return None


def _extract_gate_config(command):
    if not isinstance(command, str) or not command.strip():
        return None
    try:
        parts = shlex.split(command)
    except ValueError:
        return None
    if any(p.endswith("plugins/core/hooks/dev-server-gate.sh") for p in parts):
        return _extract_flag(parts, "--config")
    if any(p.endswith(("/adapters/qwen/hook.py", "/adapters/grok/hook.py")) for p in parts):
        return _extract_flag(parts, "--server-config")
    return None


def _strip_toml_comment(line):
    quote = None
    escaped = False
    for index, ch in enumerate(line):
        if quote:
            if quote == '"' and escaped:
                escaped = False
            elif quote == '"' and ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
        elif ch in ('"', "'"):
            quote = ch
        elif ch == "#":
            return line[:index]
    return line


def _parse_toml_string(raw):
    raw = raw.strip()
    if raw.startswith('"') and raw.endswith('"'):
        try:
            value = json.loads(raw)
            return value if isinstance(value, str) else None
        except ValueError:
            return None
    if raw.startswith("'") and raw.endswith("'") and len(raw) >= 2:
        return raw[1:-1]
    return None


def _brace_delta(text):
    delta = 0
    quote = None
    escaped = False
    for ch in text:
        if quote:
            if quote == '"' and escaped:
                escaped = False
            elif quote == '"' and ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
        elif ch in ('"', "'"):
            quote = ch
        elif ch == "{":
            delta += 1
        elif ch == "}":
            delta -= 1
    return delta


def _parse_toml_inline_table(raw):
    raw = raw.strip()
    if not (raw.startswith("{") and raw.endswith("}")):
        return {}
    body = raw[1:-1]
    entries = []
    buf = []
    quote = None
    escaped = False
    depth = 0
    for ch in body:
        if quote:
            buf.append(ch)
            if quote == '"' and escaped:
                escaped = False
            elif quote == '"' and ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
        elif ch in ('"', "'"):
            quote = ch
            buf.append(ch)
        elif ch in "{[":
            depth += 1
            buf.append(ch)
        elif ch in "}]":
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0:
            entries.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        entries.append(tail)
    table = {}
    for entry in entries:
        if "=" not in entry:
            continue
        k, v = entry.split("=", 1)
        key = k.strip().strip('"').strip("'")
        val = _parse_toml_string(v)
        if key and val is not None:
            table[key] = val
    return table


def _parse_codex_toml_fallback(text):
    """Minimal Python 3.9/3.10 fallback extracting devkit-projects MCP & PreToolUse hooks."""
    mcp_entry = {}
    mcp_env = {}
    pre_tool_hooks = []
    section = None
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        stripped = _strip_toml_comment(lines[index]).strip()
        index += 1
        if not stripped:
            continue
        if stripped.startswith("[[") and stripped.endswith("]]"):
            header = stripped[2:-2].strip()
            if header == "hooks.PreToolUse.hooks":
                section = "pre_hook"
                pre_tool_hooks.append({})
            else:
                section = None
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            header = stripped[1:-1].strip()
            normalized = header.replace('"', "").replace("'", "")
            if normalized == "mcp_servers.devkit-projects":
                section = "mcp"
            elif normalized == "mcp_servers.devkit-projects.env":
                section = "mcp_env"
            else:
                section = None
            continue
        if section is None or "=" not in stripped:
            continue
        key, raw_val = stripped.split("=", 1)
        key = key.strip().strip('"').strip("'")
        raw_val = raw_val.strip()
        if raw_val.startswith("["):
            buf = raw_val
            while buf.count("[") > buf.count("]") and index < len(lines):
                buf += " " + _strip_toml_comment(lines[index]).strip()
                index += 1
            try:
                parsed = ast.literal_eval(buf)
            except (SyntaxError, ValueError):
                parsed = None
            if section == "mcp" and key == "args" and isinstance(parsed, list):
                mcp_entry["args"] = [str(item) for item in parsed]
            continue
        if raw_val.startswith("{"):
            buf = raw_val
            while _brace_delta(buf) > 0 and index < len(lines):
                buf += " " + _strip_toml_comment(lines[index]).strip()
                index += 1
            if section == "mcp" and key == "env":
                mcp_env.update(_parse_toml_inline_table(buf))
            continue
        str_val = _parse_toml_string(raw_val)
        if str_val is None:
            continue
        if section == "mcp" and key == "command":
            mcp_entry["command"] = str_val
        elif section == "mcp_env":
            mcp_env[key] = str_val
        elif section == "pre_hook" and pre_tool_hooks and key == "command":
            pre_tool_hooks[-1]["command"] = str_val

    result = {}
    if mcp_entry or mcp_env:
        if mcp_env:
            mcp_entry["env"] = mcp_env
        result["mcp_servers"] = {"devkit-projects": mcp_entry}
    if pre_tool_hooks:
        result["hooks"] = {"PreToolUse": [{"hooks": pre_tool_hooks}]}
    return result


def _load_codex_toml(path):
    try:
        text = path.read_text()
    except OSError:
        return {}
    if tomllib is not None:
        try:
            return tomllib.loads(text)
        except tomllib.TOMLDecodeError:
            return {}
    return _parse_codex_toml_fallback(text)


def _projects_summary(path):
    p = _safe_expanduser(path)
    if not p.exists():
        return {"exists": False, "valid": False, "count": 0, "ids": []}
    try:
        projects = pm_config.load_config(p)
        ids = [proj["id"] for proj in projects if not proj.get("parent_id")]
        return {"exists": True, "valid": True, "count": len(ids), "ids": ids}
    except (pm_config.ProjectError, OSError, ValueError, RuntimeError) as exc:
        ids = []
        try:
            raw = json.loads(p.read_text())
            if isinstance(raw, dict) and isinstance(raw.get("projects"), list):
                for item in raw["projects"]:
                    if not isinstance(item, dict):
                        continue
                    pid = item.get("id")
                    if not isinstance(pid, str) or not pid:
                        pid = item.get("name")
                    ids.append(pm_config.redact(pid) if isinstance(pid, str) and pid else "?")
        except (OSError, ValueError):
            pass
        return {"exists": True, "valid": False, "count": len(ids), "ids": ids, "error": pm_config.redact(str(exc))}


def _discover_project_consumers(home, devkit_home, env, claude_dir, codex_dir, cursor_dir, qwen_dir):
    consumers = []

    # 1. macOS LaunchAgent UI (com.agentic-devkit.projects-ui.plist)
    # launchd does NOT inherit interactive shell exports (e.g. shell-only XDG_CONFIG_HOME
    # or DEVKIT_PROJECTS_CONFIG); resolve using ONLY the plist's own EnvironmentVariables + HOME.
    plist_path = home / "Library/LaunchAgents/com.agentic-devkit.projects-ui.plist"
    if plist_path.is_file():
        try:
            plist = plistlib.loads(plist_path.read_bytes())
            prog_args = [str(a) for a in plist.get("ProgramArguments", [])]
            plist_env = {str(k): str(v) for k, v in (plist.get("EnvironmentVariables") or {}).items()}
            plist_home = _safe_expanduser(plist_env["HOME"]) if plist_env.get("HOME") else home
            explicit_cfg = _extract_flag(prog_args, "--config")
            bin_arg = next((a for a in prog_args if a.endswith("devkit-projects")), str(devkit_home))
            cfg = _safe_expanduser(explicit_cfg) if explicit_cfg else resolve_default_projects_config(bin_arg, plist_home, plist_env)
            consumers.append({"name": "launchd:projects-ui", "source": str(plist_path), "path": str(cfg), "realpath": _realpath(cfg)})
        except (OSError, ValueError, RuntimeError, plistlib.InvalidFileException):
            consumers.append({"name": "launchd:projects-ui", "source": str(plist_path), "path": None, "realpath": None, "error": "unreadable plist"})

    # 2. MCP server registrations
    def _inspect_json_mcp(label, file_path, server_key="devkit-projects"):
        if not file_path.is_file():
            return
        try:
            data = json.loads(file_path.read_text())
        except (OSError, ValueError):
            return
        servers = data.get("mcpServers") if isinstance(data, dict) else None
        if not isinstance(servers, dict) or server_key not in servers:
            return
        entry = servers[server_key]
        if not isinstance(entry, dict):
            return
        cmd = str(entry.get("command", ""))
        args = [str(a) for a in (entry.get("args") or [])]
        merged_env = dict(env)
        for k, v in (entry.get("env") or {}).items():
            merged_env[str(k)] = str(v)
        explicit_cfg = _extract_flag(args, "--config")
        cfg = _safe_expanduser(explicit_cfg) if explicit_cfg else resolve_default_projects_config(cmd or devkit_home, home, merged_env)
        consumers.append({"name": label, "source": str(file_path), "path": str(cfg), "realpath": _realpath(cfg)})

    _inspect_json_mcp("claude:mcp", home / ".claude.json")
    _inspect_json_mcp("cursor:mcp", cursor_dir / "mcp.json")
    _inspect_json_mcp("agy:mcp", home / ".gemini/antigravity/mcp_config.json")
    _inspect_json_mcp("agy-cli:mcp", home / ".gemini/antigravity-cli/mcp_config.json")
    _inspect_json_mcp("qwen:mcp", qwen_dir / "settings.json")

    # Codex MCP + dev-server-gate in config.toml
    codex_cfg_path = codex_dir / "config.toml"
    if codex_cfg_path.is_file():
        codex_data = _load_codex_toml(codex_cfg_path)
        mcp_servers = codex_data.get("mcp_servers")
        if isinstance(mcp_servers, dict) and isinstance(mcp_servers.get("devkit-projects"), dict):
            entry = mcp_servers["devkit-projects"]
            cmd = str(entry.get("command", ""))
            args = [str(a) for a in (entry.get("args") or [])]
            merged_env = dict(env)
            for k, v in (entry.get("env") or {}).items():
                merged_env[str(k)] = str(v)
            explicit_cfg = _extract_flag(args, "--config")
            cfg = _safe_expanduser(explicit_cfg) if explicit_cfg else resolve_default_projects_config(cmd or devkit_home, home, merged_env)
            consumers.append({"name": "codex:mcp", "source": str(codex_cfg_path), "path": str(cfg), "realpath": _realpath(cfg)})
        for group in (codex_data.get("hooks") or {}).get("PreToolUse") or []:
            if not isinstance(group, dict):
                continue
            for hook in group.get("hooks") or []:
                cfg_str = _extract_gate_config((hook or {}).get("command", ""))
                if cfg_str:
                    consumers.append({"name": "codex:dev-server-gate", "source": str(codex_cfg_path), "path": cfg_str, "realpath": _realpath(cfg_str)})

    # Claude dev-server-gate
    claude_settings = claude_dir / "settings.json"
    if claude_settings.is_file():
        try:
            data = json.loads(claude_settings.read_text())
            for group in (data.get("hooks") or {}).get("PreToolUse") or []:
                for hook in (group or {}).get("hooks") or []:
                    cfg_str = _extract_gate_config((hook or {}).get("command", ""))
                    if cfg_str:
                        consumers.append({"name": "claude:dev-server-gate", "source": str(claude_settings), "path": cfg_str, "realpath": _realpath(cfg_str)})
        except (OSError, ValueError):
            pass

    # Cursor dev-server-gate
    cursor_hooks = cursor_dir / "hooks.json"
    if cursor_hooks.is_file():
        try:
            data = json.loads(cursor_hooks.read_text())
            for hook in (data.get("hooks") or {}).get("preToolUse") or []:
                cfg_str = _extract_gate_config((hook or {}).get("command", ""))
                if cfg_str:
                    consumers.append({"name": "cursor:dev-server-gate", "source": str(cursor_hooks), "path": cfg_str, "realpath": _realpath(cfg_str)})
        except (OSError, ValueError):
            pass

    # Qwen dev-server-gate
    qwen_settings = qwen_dir / "settings.json"
    if qwen_settings.is_file():
        try:
            data = json.loads(qwen_settings.read_text())
            for group in (data.get("hooks") or {}).get("PreToolUse") or []:
                for hook in (group or {}).get("hooks") or []:
                    cfg_str = _extract_gate_config((hook or {}).get("command", ""))
                    if cfg_str:
                        consumers.append({"name": "qwen:dev-server-gate", "source": str(qwen_settings), "path": cfg_str, "realpath": _realpath(cfg_str)})
        except (OSError, ValueError):
            pass

    return consumers


def _parse_frontmatter(skill_md):
    text = skill_md.read_text(errors="replace")
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}
    meta = {}
    for line in parts[1].splitlines():
        match = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
        if match:
            meta[match.group(1)] = match.group(2).strip().strip("\"'")
    return meta


def _expected_core_skills(devkit_home, profile):
    skills_root = devkit_home / "plugins/core/skills"
    expected = []
    if not skills_root.is_dir():
        return expected
    for skill_dir in sorted(skills_root.iterdir()):
        skill_md = skill_dir / "SKILL.md"
        if not skill_md.is_file():
            continue
        meta = _parse_frontmatter(skill_md)
        if profile == "narrow" and meta.get("disable-model-invocation", "").lower() == "true":
            continue
        expected.append({
            "slug": skill_dir.name,
            "name": meta.get("name", skill_dir.name),
            "target": str(skill_dir.resolve()),
            "subagent": meta.get("claudeSubagent", "").lower() == "true",
        })
    return expected


def _is_devkit_managed_entry(entry, devkit_home_real, devkit_slugs, devkit_names):
    base = entry.name
    if entry.is_symlink():
        raw = os.readlink(entry)
        resolved = _realpath(entry)
        if resolved.startswith(devkit_home_real + "/plugins/core/skills/"):
            return True
        if "/agentic-devkit/plugins/core/skills/" in raw:
            return True
    if base.startswith("devkit-core--") and base[len("devkit-core--"):] in devkit_slugs:
        return True
    if base in devkit_names:
        return True
    return False


def _scan_third_party_skills(skills_dir, devkit_home_real, devkit_slugs, devkit_names):
    found = {}
    dangling = []
    if not skills_dir.is_dir():
        return found, dangling
    for entry in sorted(skills_dir.iterdir()):
        if entry.name.startswith("."):
            continue
        if entry.is_symlink() and not entry.exists():
            dangling.append(entry.name)
            continue
        if _is_devkit_managed_entry(entry, devkit_home_real, devkit_slugs, devkit_names):
            continue
        if entry.is_dir() and (entry / "SKILL.md").is_file():
            found[entry.name] = _realpath(entry)
    return found, dangling


def run_doctor(devkit_home, self_root, profile="full", env=None):
    env = dict(os.environ if env is None else env)
    home = _safe_expanduser(env.get("HOME") or Path.home())
    devkit_home = _safe_expanduser(devkit_home)
    devkit_home_real = _realpath(devkit_home)
    self_root = _safe_expanduser(self_root)
    claude_dir = home / ".claude"
    codex_dir = _safe_expanduser(env.get("CODEX_HOME") or (home / ".codex"))
    cursor_dir = _safe_expanduser(env.get("CURSOR_HOME") or (home / ".cursor"))
    agy_dir = _safe_expanduser(env.get("AGY_HOME") or (home / ".agents"))
    agy_cfg_dir = _safe_expanduser(env.get("AGY_CONFIG_HOME") or (home / ".gemini/config"))
    qwen_dir = _safe_expanduser(env.get("QWEN_HOME") or (home / ".qwen"))

    issues = []
    warnings = []

    # --- 1. projects.json split-brain & validity check ---
    canonical_cfg = canonical_projects_config(home, env)
    candidate_files = []
    summary_cache = {}

    def _cached_summary(rp):
        if rp not in summary_cache:
            summary_cache[rp] = _projects_summary(rp)
        return summary_cache[rp]

    for label, p in [
        ("canonical", canonical_cfg),
        ("global_clone", devkit_home / "projects.json"),
        ("self_clone", self_root / "projects.json"),
    ]:
        if p.exists() or p.is_symlink():
            rp = _realpath(p)
            candidate_files.append({"label": label, "path": str(p), "realpath": rp, "summary": _cached_summary(rp)})

    distinct_files = {}
    for item in candidate_files:
        distinct_files.setdefault(item["realpath"], []).append(item)

    if len(distinct_files) > 1:
        details = "; ".join(
            f"{rp} ({items[0]['summary']['count']} projects)"
            for rp, items in sorted(distinct_files.items())
        )
        issues.append({
            "check": "projects_json_split_brain",
            "message": f"Multiple competing projects.json files exist: {details}",
            "remediation": f"Consolidate into {canonical_cfg} and remove stale clone-local projects.json copies.",
        })

    invalid_reported = set()
    for rp, items in sorted(distinct_files.items()):
        summary = items[0]["summary"]
        if summary["exists"] and not summary["valid"]:
            invalid_reported.add(rp)
            detail = f" ({summary['error']})" if summary.get("error") else ""
            issues.append({
                "check": "projects_json_invalid",
                "message": f"Invalid projects.json at {rp}{detail}",
            })

    consumers = _discover_project_consumers(home, devkit_home, env, claude_dir, codex_dir, cursor_dir, qwen_dir)
    for consumer in consumers:
        if not consumer.get("error"):
            consumer["summary"] = _cached_summary(consumer["realpath"])

    has_active_registry = any(item["summary"]["exists"] for item in candidate_files) or any(
        (c.get("summary") or {}).get("exists") for c in consumers
    )

    consumer_realpaths = {}
    for consumer in consumers:
        if consumer.get("error"):
            issues.append({
                "check": "projects_json_consumer",
                "message": f"{consumer['name']} ({consumer['source']}): {consumer['error']}",
            })
            continue
        rp = consumer["realpath"]
        summary = consumer["summary"]
        is_hook = consumer["name"].endswith(":dev-server-gate")
        if not summary["exists"]:
            if consumer["name"].endswith(":mcp") or consumer["name"] == "launchd:projects-ui":
                issues.append({
                    "check": "projects_json_missing",
                    "message": f"{consumer['name']} resolves to missing projects.json: {rp}",
                })
            elif is_hook and has_active_registry:
                issues.append({
                    "check": "projects_json_missing",
                    "message": f"{consumer['name']} points to stale/missing projects.json: {rp}",
                    "remediation": "Run bin/devkit-install so dev-server-gate hooks pin the active registry.",
                })
        elif not summary["valid"] and rp not in invalid_reported:
            detail = f" ({summary['error']})" if summary.get("error") else ""
            issues.append({
                "check": "projects_json_invalid",
                "message": f"{consumer['name']} resolves to invalid projects.json: {rp}{detail}",
            })
        if summary["exists"] or (is_hook and has_active_registry):
            consumer_realpaths.setdefault(rp, []).append(consumer)

    if len(consumer_realpaths) > 1:
        all_ids = set()
        for rp in consumer_realpaths:
            all_ids.update(_cached_summary(rp)["ids"])
        parts = []
        for rp, group in sorted(consumer_realpaths.items()):
            summary = _cached_summary(rp)
            names = ", ".join(c["name"] for c in group)
            if not summary["exists"]:
                parts.append(f"[{names}] -> {rp} (missing)")
            else:
                missing = sorted(all_ids - set(summary["ids"]))
                suffix = f"; missing: {', '.join(missing)}" if missing else ""
                parts.append(f"[{names}] -> {rp} ({summary['count']} projects{suffix})")
        issues.append({
            "check": "projects_json_split_brain",
            "message": "Consumers read different projects.json files: " + " vs ".join(parts),
            "remediation": f"Move the authoritative registry to {canonical_cfg}, remove clone-local copies, drop hardcoded --config overrides, and rerun bin/devkit-install.",
        })

    effective_cfg = resolve_default_projects_config(devkit_home, home, env)
    effective_rp = _realpath(effective_cfg)
    if _cached_summary(effective_rp)["exists"] and effective_rp not in consumer_realpaths:
        stale_hooks = [
            c for c in consumers
            if not c.get("error") and c["name"].endswith(":dev-server-gate") and c["realpath"] != effective_rp
        ]
        if stale_hooks:
            by_rp = {}
            for c in stale_hooks:
                by_rp.setdefault(c["realpath"], []).append(c["name"])
            stale_desc = ", ".join(f"[{', '.join(names)}] -> {rp}" for rp, names in sorted(by_rp.items()))
            issues.append({
                "check": "projects_json_split_brain",
                "message": f"Dev-server gate hook(s) read a shadowed registry instead of {effective_rp}: {stale_desc}",
                "remediation": "Run bin/devkit-install so dev-server-gate hooks pin the active registry.",
            })

    # --- 2. Core skills, policy, hooks, and subagents parity ---
    expected_skills = _expected_core_skills(devkit_home, profile)
    devkit_slugs = {s["slug"] for s in expected_skills}
    devkit_names = {s["name"] for s in expected_skills}

    harnesses = [
        {"id": "claude", "dir": claude_dir, "skills_dir": claude_dir / "skills", "key": "prefixed", "active": True},
        {"id": "codex", "dir": codex_dir, "skills_dir": codex_dir / "skills", "key": "prefixed", "active": True},
        {"id": "cursor", "dir": cursor_dir, "skills_dir": cursor_dir / "skills", "key": "frontmatter", "active": True},
        {"id": "agy", "dir": agy_dir, "skills_dir": agy_dir / "skills", "key": "frontmatter", "active": True},
        {"id": "qwen", "dir": qwen_dir, "skills_dir": qwen_dir / "skills", "key": "none", "active": qwen_dir.is_dir()},
    ]

    core_report = {}
    third_party_by_harness = {}
    for h in harnesses:
        if not h["active"]:
            continue
        hid = h["id"]
        sdir = h["skills_dir"]
        missing_core = []
        wrong_target = []
        if h["key"] != "none":
            for skill in expected_skills:
                link_name = f"devkit-core--{skill['slug']}" if h["key"] == "prefixed" else skill["name"]
                dest = sdir / link_name
                if not dest.exists() and not dest.is_symlink():
                    missing_core.append(link_name)
                elif dest.is_symlink():
                    if not dest.exists():
                        wrong_target.append(f"{link_name} (dangling)")
                    elif _realpath(dest) != skill["target"]:
                        wrong_target.append(f"{link_name} -> {_realpath(dest)}")
            if missing_core:
                issues.append({
                    "check": "core_skills_parity",
                    "harness": hid,
                    "message": f"{hid}: missing {len(missing_core)} devkit core skill(s) in {sdir}: {', '.join(missing_core[:8])}{'...' if len(missing_core) > 8 else ''}",
                    "remediation": "Run bin/devkit-install to restore global core skill links.",
                })
            if wrong_target:
                issues.append({
                    "check": "core_skills_target",
                    "harness": hid,
                    "message": f"{hid}: {len(wrong_target)} core skill link(s) point outside {devkit_home_real}: {', '.join(wrong_target[:5])}",
                    "remediation": "Run bin/devkit-install to repoint links to the active global clone.",
                })

        third_party, dangling = _scan_third_party_skills(sdir, devkit_home_real, devkit_slugs, devkit_names)
        third_party_by_harness[hid] = third_party
        if dangling:
            issues.append({
                "check": "dangling_skill_links",
                "harness": hid,
                "message": f"{hid}: dangling symlink(s) in {sdir}: {', '.join(dangling)}",
            })
        core_report[hid] = {
            "skills_dir": str(sdir),
            "missing_core": missing_core,
            "wrong_target": wrong_target,
            "dangling": dangling,
            "third_party_skills": sorted(third_party.keys()),
        }

    # Global policy / hooks / subagents presence checks
    policy_checks = [
        ("claude", claude_dir / "CLAUDE.md", "<!-- devkit-skill-policy:start -->"),
        ("codex", codex_dir / "AGENTS.md", "<!-- devkit-skill-policy:start -->"),
        ("cursor", cursor_dir / "rules/devkit-skill-policy.mdc", "# devkit skill policy"),
        ("agy", agy_cfg_dir / "rules/devkit-skill-policy.md", "# devkit skill policy"),
    ]
    if qwen_dir.is_dir():
        policy_checks.append(("qwen", qwen_dir / "rules/devkit-skill-policy.md", "# devkit skill policy"))

    for hid, pfile, marker in policy_checks:
        if not pfile.is_file() or marker not in pfile.read_text(errors="replace"):
            issues.append({
                "check": "policy_parity",
                "harness": hid,
                "message": f"{hid}: missing or unmanaged skill policy at {pfile}",
                "remediation": "Run bin/devkit-install to sync global skill policy.",
            })

    if qwen_dir.is_dir():
        qwen_settings = qwen_dir / "settings.json"
        has_qwen_hook = False
        if qwen_settings.is_file():
            has_qwen_hook = "/adapters/qwen/hook.py" in qwen_settings.read_text(errors="replace")
        if not has_qwen_hook:
            issues.append({
                "check": "hooks_parity",
                "harness": "qwen",
                "message": f"qwen: missing devkit PreToolUse hook in {qwen_settings}",
                "remediation": "Run bin/devkit-install --qwen (or bin/devkit-install) to install Qwen hooks.",
            })

    codex_cfg_file = codex_dir / "config.toml"
    if not codex_cfg_file.is_file() or "# devkit-hooks:start" not in codex_cfg_file.read_text(errors="replace"):
        issues.append({
            "check": "hooks_parity",
            "harness": "codex",
            "message": f"codex: missing managed devkit hooks block in {codex_cfg_file}",
            "remediation": "Run bin/devkit-install to sync Codex hooks.",
        })

    expected_subagents = [s["name"] for s in expected_skills if s["subagent"]]
    for hid, adir in (("claude", claude_dir / "agents"), ("cursor", cursor_dir / "agents")):
        missing_agents = [name for name in expected_subagents if not (adir / f"{name}.md").is_file()]
        if missing_agents:
            issues.append({
                "check": "subagents_parity",
                "harness": hid,
                "message": f"{hid}: missing core subagent(s) in {adir}: {', '.join(missing_agents)}",
                "remediation": "Run bin/devkit-install to regenerate core subagents.",
            })

    # --- 3. Third-party / shared skill parity across active harnesses ---
    skill_sources = {}
    for hid, skills_map in third_party_by_harness.items():
        for name, target in skills_map.items():
            skill_sources.setdefault(name, {})[hid] = target

    # Any non-devkit skill installed in 2+ harnesses is treated as a shared machine skill
    # expected across all active skill-capable harnesses.
    shared_skills = {name: owners for name, owners in skill_sources.items() if len(owners) >= 2}
    active_ids = [h["id"] for h in harnesses if h["active"]]
    third_party_drift = {}
    for hid in active_ids:
        present = third_party_by_harness.get(hid, {})
        missing_shared = sorted(name for name in shared_skills if name not in present)
        if missing_shared:
            third_party_drift[hid] = missing_shared
            sample_skill = missing_shared[0]
            sample_src = next(iter(shared_skills[sample_skill].values()))
            target_dir = next(h["skills_dir"] for h in harnesses if h["id"] == hid)
            issues.append({
                "check": "third_party_skill_parity",
                "harness": hid,
                "missing": missing_shared,
                "message": f"{hid}: missing {len(missing_shared)} shared non-devkit skill(s) in {target_dir}: {', '.join(missing_shared)}",
                "remediation": f"Symlink shared skills into {target_dir} (e.g. ln -s '{sample_src}' '{target_dir / sample_skill}').",
            })

    return {
        "ok": len(issues) == 0,
        "devkit_home": str(devkit_home),
        "canonical_projects_config": str(canonical_cfg),
        "projects_files": candidate_files,
        "projects_consumers": consumers,
        "harnesses": core_report,
        "third_party_drift": third_party_drift,
        "issues": issues,
        "warnings": warnings,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Audit devkit cross-agent install parity and projects.json consistency")
    parser.add_argument("--devkit-home", required=True)
    parser.add_argument("--self-root", required=True)
    parser.add_argument("--profile", choices=("full", "narrow"), default="full")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)

    report = run_doctor(args.devkit_home, args.self_root, profile=args.profile)
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("==> devkit-install --doctor")
        print(f"    Clone:            {report['devkit_home']}")
        print(f"    Canonical config: {report['canonical_projects_config']}")
        if report["projects_consumers"]:
            print("    Project registry consumers:")
            for c in report["projects_consumers"]:
                summary = c.get("summary") or {}
                detail = f"{summary.get('count', 0)} projects" if summary.get("valid") else ("missing" if not summary.get("exists") else "invalid")
                print(f"      - {c['name']}: {c.get('realpath') or c.get('error')} ({detail})")
        if report["issues"]:
            print(f"\nFAIL: {len(report['issues'])} parity/config issue(s) found:")
            for issue in report["issues"]:
                print(f"  - [{issue['check']}] {issue['message']}")
                if issue.get("remediation"):
                    print(f"    Fix: {issue['remediation']}")
        else:
            print("\nOK: all cross-agent parity and projects.json checks passed.")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
