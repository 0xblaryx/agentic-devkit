#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

HOME_DIR="$TMP_DIR/home"
CANON_CFG="$HOME_DIR/.config/agentic-devkit/projects.json"
SHELL_XDG="$TMP_DIR/shell-xdg"
DEV_CLONE="$TMP_DIR/dev-clone"
APP_ROOT="$TMP_DIR/app-root"
GLOBAL_CLONE="$ROOT"
mkdir -p "$HOME_DIR/.qwen" "$HOME_DIR/.config" "$SHELL_XDG" "$APP_ROOT"

# 1. Clean global install (including Qwen because ~/.qwen exists) passes --doctor
HOME="$HOME_DIR" XDG_CONFIG_HOME="$HOME_DIR/.config" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
  bash "$ROOT/bin/devkit-install" >/dev/null \
  || fail "devkit-install failed in isolated HOME"

out="$TMP_DIR/doctor-clean.json"
HOME="$HOME_DIR" XDG_CONFIG_HOME="$HOME_DIR/.config" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
  bash "$ROOT/bin/devkit-install" --doctor --json > "$out" \
  || fail "clean install failed --doctor: $(cat "$out")"

python3 - "$out" <<'PY' || fail "clean doctor JSON assertion failed"
import json, sys
data = json.loads(open(sys.argv[1]).read())
assert data["ok"] is True, data
assert data["issues"] == [], data
assert set(data["harnesses"]) == {"claude", "codex", "cursor", "agy", "qwen"}, data["harnesses"]
PY

# 2. Detect projects.json split-brain between LaunchAgent UI and MCP workers
mkdir -p "$DEV_CLONE/bin" "$HOME_DIR/Library/LaunchAgents" "$HOME_DIR/.cursor"
cat > "$DEV_CLONE/projects.json" <<JSON
{
  "version": 1,
  "projects": [
    {"id": "lineika", "root": "$APP_ROOT", "services": [{"id": "web", "argv": ["true"]}]},
    {"id": "yura-chess", "root": "$APP_ROOT", "services": [{"id": "web", "argv": ["true"]}]},
    {"id": "waxim", "root": "$APP_ROOT", "services": [{"id": "web", "argv": ["true"]}]}
  ]
}
JSON
MCP_CFG="$TMP_DIR/mcp-projects.json"
cat > "$MCP_CFG" <<JSON
{
  "version": 1,
  "projects": [
    {"id": "lineika", "root": "$APP_ROOT", "services": [{"id": "web", "argv": ["true"]}]}
  ]
}
JSON

cat > "$HOME_DIR/Library/LaunchAgents/com.agentic-devkit.projects-ui.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.agentic-devkit.projects-ui</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/python3</string>
    <string>$DEV_CLONE/bin/devkit-projects</string>
    <string>--config</string>
    <string>$DEV_CLONE/projects.json</string>
    <string>ui</string>
  </array>
</dict>
</plist>
PLIST

cat > "$HOME_DIR/.claude.json" <<JSON
{"mcpServers":{"devkit-projects":{"command":"$GLOBAL_CLONE/bin/devkit-projects","args":["--config","$MCP_CFG","mcp"]}}}
JSON
cat > "$HOME_DIR/.cursor/mcp.json" <<JSON
{"mcpServers":{"devkit-projects":{"command":"$GLOBAL_CLONE/bin/devkit-projects","args":["--config","$MCP_CFG","mcp"]}}}
JSON
cat >> "$HOME_DIR/.codex/config.toml" <<TOML

[mcp_servers.devkit-projects]
command = "$GLOBAL_CLONE/bin/devkit-projects"
args = ["--config", "$MCP_CFG", "mcp"]
TOML

split_out="$TMP_DIR/doctor-split.json"
set +e
HOME="$HOME_DIR" XDG_CONFIG_HOME="$HOME_DIR/.config" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
  bash "$ROOT/bin/devkit-install" --doctor --json > "$split_out"
rc=$?
set -e
[ "$rc" -eq 1 ] || fail "expected exit 1 on projects.json split-brain, got $rc"

python3 - "$split_out" <<'PY' || fail "split-brain doctor assertion failed"
import json, sys
data = json.loads(open(sys.argv[1]).read())
assert data["ok"] is False
split_issues = [i for i in data["issues"] if i["check"] == "projects_json_split_brain"]
assert split_issues, data["issues"]
msg = split_issues[0]["message"]
assert "launchd:projects-ui" in msg and "claude:mcp" in msg and "codex:mcp" in msg, msg
assert "waxim" in msg and "yura-chess" in msg, msg
PY

# 2b. Blocking #1 regression: moving projects.json to canonical XDG WITHOUT rerunning
# devkit-install leaves dev-server-gate hooks pointing at deleted old registry -> MUST FAIL
mkdir -p "$(dirname "$CANON_CFG")"
cp "$DEV_CLONE/projects.json" "$CANON_CFG"
rm -f "$DEV_CLONE/projects.json" "$MCP_CFG"

cat > "$HOME_DIR/Library/LaunchAgents/com.agentic-devkit.projects-ui.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.agentic-devkit.projects-ui</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/python3</string>
    <string>$DEV_CLONE/bin/devkit-projects</string>
    <string>ui</string>
  </array>
</dict>
</plist>
PLIST
cat > "$HOME_DIR/.claude.json" <<JSON
{"mcpServers":{"devkit-projects":{"command":"$GLOBAL_CLONE/bin/devkit-projects","args":["mcp"]}}}
JSON
cat > "$HOME_DIR/.cursor/mcp.json" <<JSON
{"mcpServers":{"devkit-projects":{"command":"$GLOBAL_CLONE/bin/devkit-projects","args":["mcp"]}}}
JSON
python3 - "$HOME_DIR/.codex/config.toml" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
lines = [line for line in p.read_text().splitlines() if not line.startswith("args = [\"--config\"")]
p.write_text("\n".join(lines) + "\n")
PY

stale_hook_out="$TMP_DIR/doctor-stale-hooks.json"
set +e
HOME="$HOME_DIR" XDG_CONFIG_HOME="$HOME_DIR/.config" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
  bash "$ROOT/bin/devkit-install" --doctor --json > "$stale_hook_out"
rc=$?
set -e
[ "$rc" -eq 1 ] || fail "expected exit 1 when dev-server-gate hooks point to deleted old registry, got $rc"

python3 - "$stale_hook_out" <<'PY' || fail "stale hook regression assertion failed"
import json, sys
data = json.loads(open(sys.argv[1]).read())
assert data["ok"] is False
missing_hooks = [i["message"] for i in data["issues"] if i["check"] == "projects_json_missing"]
assert any("claude:dev-server-gate" in m for m in missing_hooks), data["issues"]
assert any("codex:dev-server-gate" in m for m in missing_hooks), data["issues"]
split_issues = [i["message"] for i in data["issues"] if i["check"] == "projects_json_split_brain"]
assert split_issues and "dev-server-gate" in split_issues[0], data["issues"]
PY

# Reinstall hooks so dev-server-gate pins the canonical ~/.config/agentic-devkit/projects.json -> PASSES
HOME="$HOME_DIR" XDG_CONFIG_HOME="$HOME_DIR/.config" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
  bash "$ROOT/bin/devkit-install" >/dev/null

resolved_out="$TMP_DIR/doctor-resolved.json"
HOME="$HOME_DIR" XDG_CONFIG_HOME="$HOME_DIR/.config" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
  bash "$ROOT/bin/devkit-install" --doctor --json > "$resolved_out" \
  || fail "consolidated canonical projects.json still failed --doctor: $(cat "$resolved_out")"

# 2c. Blocking #2 regression: shell-only XDG_CONFIG_HOME must NOT mask LaunchAgent fallback mismatch
mkdir -p "$SHELL_XDG/agentic-devkit"
mv "$CANON_CFG" "$SHELL_XDG/agentic-devkit/projects.json"
HOME="$HOME_DIR" XDG_CONFIG_HOME="$SHELL_XDG" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
  bash "$ROOT/bin/devkit-install" >/dev/null

shell_xdg_out="$TMP_DIR/doctor-shell-xdg.json"
set +e
HOME="$HOME_DIR" XDG_CONFIG_HOME="$SHELL_XDG" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
  bash "$ROOT/bin/devkit-install" --doctor --json > "$shell_xdg_out"
rc=$?
set -e
[ "$rc" -eq 1 ] || fail "expected exit 1 when LaunchAgent lacks shell-only XDG_CONFIG_HOME, got $rc"

python3 - "$shell_xdg_out" "$DEV_CLONE" "$SHELL_XDG" <<'PY' || fail "LaunchAgent shell env isolation assertion failed"
import json, sys
from pathlib import Path
data = json.loads(open(sys.argv[1]).read())
dev_clone = str(Path(sys.argv[2]).resolve())
shell_xdg = str(Path(sys.argv[3]).resolve())
assert data["ok"] is False
launchd = next(c for c in data["projects_consumers"] if c["name"] == "launchd:projects-ui")
assert launchd["realpath"] == f"{dev_clone}/projects.json", launchd
assert shell_xdg not in launchd["realpath"], launchd
assert any(i["check"] == "projects_json_missing" and "launchd:projects-ui" in i["message"] for i in data["issues"]), data["issues"]
PY

# Move registry back to ~/.config/agentic-devkit/projects.json and refresh hooks
mv "$SHELL_XDG/agentic-devkit/projects.json" "$CANON_CFG"
HOME="$HOME_DIR" XDG_CONFIG_HOME="$HOME_DIR/.config" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
  bash "$ROOT/bin/devkit-install" >/dev/null

# 2d. Significant #3 regression: invalid registry schema (e.g. version: 2 or missing services) fails doctor
cp "$CANON_CFG" "$TMP_DIR/canon-backup.json"
printf '%s\n' '{"version": 2, "projects": []}' > "$CANON_CFG"
invalid_out="$TMP_DIR/doctor-invalid.json"
set +e
HOME="$HOME_DIR" XDG_CONFIG_HOME="$HOME_DIR/.config" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
  bash "$ROOT/bin/devkit-install" --doctor --json > "$invalid_out"
rc=$?
set -e
[ "$rc" -eq 1 ] || fail "expected exit 1 on version:2 projects.json, got $rc"

python3 - "$invalid_out" <<'PY' || fail "invalid schema (version 2) assertion failed"
import json, sys
data = json.loads(open(sys.argv[1]).read())
assert data["ok"] is False
assert any(i["check"] == "projects_json_invalid" and "version 1" in i["message"] for i in data["issues"]), data["issues"]
PY

printf '%s\n' "{\"version\": 1, \"projects\": [{\"id\": \"broken\", \"root\": \"$APP_ROOT\"}]}" > "$CANON_CFG"
set +e
HOME="$HOME_DIR" XDG_CONFIG_HOME="$HOME_DIR/.config" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
  bash "$ROOT/bin/devkit-install" --doctor --json > "$invalid_out"
rc=$?
set -e
[ "$rc" -eq 1 ] || fail "expected exit 1 on project missing services, got $rc"

python3 - "$invalid_out" <<'PY' || fail "invalid schema (missing services) assertion failed"
import json, sys
data = json.loads(open(sys.argv[1]).read())
assert data["ok"] is False
assert any(i["check"] == "projects_json_invalid" and "services" in i["message"] for i in data["issues"]), data["issues"]
PY

mv "$TMP_DIR/canon-backup.json" "$CANON_CFG"

# 2e. Significant #4 + Blocking #2 regression: Python 3.9 fallback TOML parser (including inline env table) + /usr/bin/python3
python3 - "$ROOT" "$HOME_DIR/.codex/config.toml" <<'PY' || fail "TOML fallback parser assertion failed"
import importlib.util, sys
from pathlib import Path

root = Path(sys.argv[1])
spec = importlib.util.spec_from_file_location("doctor", root / "adapters/_lib/doctor.py")
doctor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(doctor)

sample = """
[mcp_servers.devkit-projects]
command = "/tmp/devkit/bin/devkit-projects"
args = [
  "--config",
  "/tmp/custom-projects.json",
  "mcp",
]
env = { DEVKIT_PROJECTS_CONFIG = "/tmp/inline-projects.json", EXTRA = "a, b" }

[[hooks.PreToolUse]]
matcher = "Bash"

[[hooks.PreToolUse.hooks]]
type = "command"
command = "sh '/tmp/devkit/plugins/core/hooks/dev-server-gate.sh' --config /tmp/gate.json"
"""
parsed = doctor._parse_codex_toml_fallback(sample)
assert parsed["mcp_servers"]["devkit-projects"]["command"] == "/tmp/devkit/bin/devkit-projects", parsed
assert parsed["mcp_servers"]["devkit-projects"]["args"] == ["--config", "/tmp/custom-projects.json", "mcp"], parsed
assert parsed["mcp_servers"]["devkit-projects"]["env"]["DEVKIT_PROJECTS_CONFIG"] == "/tmp/inline-projects.json", parsed
assert parsed["mcp_servers"]["devkit-projects"]["env"]["EXTRA"] == "a, b", parsed
assert "dev-server-gate.sh" in parsed["hooks"]["PreToolUse"][0]["hooks"][0]["command"], parsed

# Subtable [mcp_servers.devkit-projects.env] also works
subtable_sample = """
[mcp_servers.devkit-projects]
command = "/tmp/devkit/bin/devkit-projects"

[mcp_servers.devkit-projects.env]
DEVKIT_PROJECTS_CONFIG = "/tmp/subtable-projects.json"
"""
parsed_sub = doctor._parse_codex_toml_fallback(subtable_sample)
assert parsed_sub["mcp_servers"]["devkit-projects"]["env"]["DEVKIT_PROJECTS_CONFIG"] == "/tmp/subtable-projects.json", parsed_sub

# Also verify fallback matches real Codex config.toml written by devkit-install
real_text = Path(sys.argv[2]).read_text()
fallback_real = doctor._parse_codex_toml_fallback(real_text)
assert "devkit-projects" in fallback_real.get("mcp_servers", {}), fallback_real
hook_cmds = [h.get("command", "") for g in fallback_real.get("hooks", {}).get("PreToolUse", []) for h in g.get("hooks", [])]
assert any("dev-server-gate.sh" in c for c in hook_cmds), hook_cmds
PY

if [ -x /usr/bin/python3 ]; then
  py39_out="$TMP_DIR/doctor-py39.json"
  HOME="$HOME_DIR" XDG_CONFIG_HOME="$HOME_DIR/.config" \
    /usr/bin/python3 "$ROOT/adapters/_lib/doctor.py" --devkit-home "$GLOBAL_CLONE" --self-root "$ROOT" --json > "$py39_out" \
    || fail "doctor.py failed under /usr/bin/python3: $(cat "$py39_out")"
  python3 - "$py39_out" <<'PY' || fail "/usr/bin/python3 doctor JSON assertion failed"
import json, sys
data = json.loads(open(sys.argv[1]).read())
assert data["ok"] is True, data
assert any(c["name"] == "codex:mcp" for c in data["projects_consumers"]), data["projects_consumers"]
assert any(c["name"] == "codex:dev-server-gate" for c in data["projects_consumers"]), data["projects_consumers"]
PY
fi

# 2f. Blocking #1 (existing shadowed hook target) + Significant #3 (malformed ~user & non-string IDs) + Significant #4 (secret redaction)
SHADOW_HOME="$TMP_DIR/shadow-home"
mkdir -p "$SHADOW_HOME/.config/agentic-devkit"
OLD_REG="$TMP_DIR/old-shadowed-projects.json"
cat > "$OLD_REG" <<JSON
{"version": 1, "projects": [{"id": "old_proj", "root": "$APP_ROOT", "services": [{"id": "web", "argv": ["true"]}]}]}
JSON
# Install hooks pinned to OLD_REG (no MCP/LaunchAgent configured)
HOME="$SHADOW_HOME" XDG_CONFIG_HOME="$SHADOW_HOME/.config" DEVKIT_HOME_DIR="$GLOBAL_CLONE" DEVKIT_PROJECTS_CONFIG="$OLD_REG" \
  bash "$ROOT/bin/devkit-install" >/dev/null
# Now place a canonical XDG registry while OLD_REG STILL exists -> hooks read shadowed OLD_REG -> MUST FAIL
cat > "$SHADOW_HOME/.config/agentic-devkit/projects.json" <<JSON
{"version": 1, "projects": [{"id": "new_proj", "root": "$APP_ROOT", "services": [{"id": "web", "argv": ["true"]}]}]}
JSON
shadow_out="$TMP_DIR/doctor-shadow.json"
set +e
HOME="$SHADOW_HOME" XDG_CONFIG_HOME="$SHADOW_HOME/.config" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
  bash "$ROOT/bin/devkit-install" --doctor --json > "$shadow_out"
rc=$?
set -e
[ "$rc" -eq 1 ] || fail "expected exit 1 when hooks read shadowed existing registry, got $rc"
python3 - "$shadow_out" <<'PY' || fail "shadowed hook target assertion failed"
import json, sys
data = json.loads(open(sys.argv[1]).read())
assert data["ok"] is False
assert any(
    i["check"] == "projects_json_split_brain" and "shadowed" in i["message"] and "dev-server-gate" in i["message"]
    for i in data["issues"]
), data["issues"]
PY

# Malformed inputs:
# (a) DEVKIT_PROJECTS_CONFIG with unknown ~user must not crash at import time
unknown_env_out="$TMP_DIR/doctor-unknown-env.json"
set +e
HOME="$SHADOW_HOME" XDG_CONFIG_HOME="$SHADOW_HOME/.config" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
  DEVKIT_PROJECTS_CONFIG="~no_such_user_devkit_test/projects.json" \
  bash "$ROOT/bin/devkit-install" --doctor --json > "$unknown_env_out"
rc=$?
set -e
[ "$rc" -eq 0 ] || [ "$rc" -eq 1 ] || fail "doctor crashed on unknown ~user DEVKIT_PROJECTS_CONFIG (rc=$rc)"
python3 - "$unknown_env_out" <<'PY' || fail "unknown ~user DEVKIT_PROJECTS_CONFIG JSON assertion failed"
import json, sys
data = json.loads(open(sys.argv[1]).read())
assert "issues" in data, data
PY

# (b) Valid project ID with unknown ~user root must not crash load_config/doctor
cat > "$SHADOW_HOME/.config/agentic-devkit/projects.json" <<'JSON'
{
  "version": 1,
  "projects": [
    {"id": "valid_id", "root": "~no_such_user_devkit_test/repo", "services": [{"id": "web", "argv": ["true"]}]}
  ]
}
JSON
malformed_root_out="$TMP_DIR/doctor-malformed-root.json"
set +e
HOME="$SHADOW_HOME" XDG_CONFIG_HOME="$SHADOW_HOME/.config" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
  bash "$ROOT/bin/devkit-install" --doctor --json > "$malformed_root_out"
rc=$?
set -e
[ "$rc" -eq 1 ] || fail "expected clean exit 1 on valid_id with unknown ~user root, got $rc"
python3 - "$malformed_root_out" <<'PY' || fail "unknown ~user root assertion failed"
import json, sys
data = json.loads(open(sys.argv[1]).read())
assert data["ok"] is False
assert any(i["check"] == "projects_json_invalid" for i in data["issues"]), data["issues"]
PY

# (c) Non-string project IDs during multi-consumer split-brain must not crash set()/sorted()
cat > "$SHADOW_HOME/.claude.json" <<JSON
{"mcpServers":{"devkit-projects":{"command":"$GLOBAL_CLONE/bin/devkit-projects","args":["mcp"]}}}
JSON
cat > "$SHADOW_HOME/.config/agentic-devkit/projects.json" <<JSON
{
  "version": 1,
  "projects": [
    {"id": ["not-a-string"], "name": 42, "root": "$APP_ROOT", "services": [{"id": "web", "argv": ["true"]}]}
  ]
}
JSON
malformed_id_out="$TMP_DIR/doctor-malformed-id.json"
set +e
HOME="$SHADOW_HOME" XDG_CONFIG_HOME="$SHADOW_HOME/.config" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
  bash "$ROOT/bin/devkit-install" --doctor --json > "$malformed_id_out"
rc=$?
set -e
[ "$rc" -eq 1 ] || fail "expected clean exit 1 on non-string project IDs, got $rc"
python3 - "$malformed_id_out" <<'PY' || fail "non-string project ID crash-safety assertion failed"
import json, sys
data = json.loads(open(sys.argv[1]).read())
assert data["ok"] is False
assert any(i["check"] == "projects_json_invalid" for i in data["issues"]), data["issues"]
assert any(i["check"] == "projects_json_split_brain" for i in data["issues"]), data["issues"]
PY

# (d) Credential redaction in BOTH validation errors (check URL) and fallback string IDs
cat > "$SHADOW_HOME/.config/agentic-devkit/projects.json" <<JSON
{
  "version": 1,
  "projects": [
    {
      "id": "leakcheck",
      "root": "$APP_ROOT",
      "services": [
        {
          "id": "web",
          "argv": ["true"],
          "checks": [{"type": "http", "url": "https://admin:super-secret-pass@db.local/app", "allow_statuses": ["bad"]}]
        }
      ]
    }
  ]
}
JSON
redact_out="$TMP_DIR/doctor-redact.json"
set +e
HOME="$SHADOW_HOME" XDG_CONFIG_HOME="$SHADOW_HOME/.config" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
  bash "$ROOT/bin/devkit-install" --doctor --json > "$redact_out"
rc=$?
set -e
[ "$rc" -eq 1 ] || fail "expected exit 1 on invalid check with credentials, got $rc"
python3 - "$redact_out" <<'PY' || fail "validation error credential redaction assertion failed"
import json, sys
raw = open(sys.argv[1]).read()
assert "super-secret-pass" not in raw, raw
assert "[redacted]" in raw, raw
data = json.loads(raw)
assert any(i["check"] == "projects_json_invalid" for i in data["issues"]), data["issues"]
PY

cat > "$SHADOW_HOME/.config/agentic-devkit/projects.json" <<JSON
{
  "version": 1,
  "projects": [
    {"id": "https://admin:id-secret-pass@db.local/app", "root": "$APP_ROOT", "services": [{"id": "web", "argv": ["true"]}]}
  ]
}
JSON
set +e
HOME="$SHADOW_HOME" XDG_CONFIG_HOME="$SHADOW_HOME/.config" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
  bash "$ROOT/bin/devkit-install" --doctor --json > "$redact_out"
rc=$?
set -e
[ "$rc" -eq 1 ] || fail "expected exit 1 on invalid ID with credentials, got $rc"
python3 - "$redact_out" <<'PY' || fail "fallback ID credential redaction assertion failed"
import json, sys
raw = open(sys.argv[1]).read()
assert "id-secret-pass" not in raw, raw
assert "[redacted]" in raw, raw
data = json.loads(raw)
assert any(i["check"] == "projects_json_invalid" for i in data["issues"]), data["issues"]
PY

# 3. Detect missing third-party skills (agterm, plannotator*) in ~/.codex/skills and ~/.qwen/skills
for skill in agterm plannotator plannotator-review; do
  mkdir -p "$HOME_DIR/.claude/skills/$skill"
  printf '%s\n' "---" "name: $skill" "description: test" "---" > "$HOME_DIR/.claude/skills/$skill/SKILL.md"
  ln -s "$HOME_DIR/.claude/skills/$skill" "$HOME_DIR/.agents/skills/$skill"
  ln -s "$HOME_DIR/.claude/skills/$skill" "$HOME_DIR/.cursor/skills/$skill"
done

parity_out="$TMP_DIR/doctor-parity.json"
set +e
HOME="$HOME_DIR" XDG_CONFIG_HOME="$HOME_DIR/.config" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
  bash "$ROOT/bin/devkit-install" --doctor --json > "$parity_out"
rc=$?
set -e
[ "$rc" -eq 1 ] || fail "expected exit 1 on missing third-party skills in codex/qwen, got $rc"

python3 - "$parity_out" <<'PY' || fail "third-party skill parity assertion failed"
import json, sys
data = json.loads(open(sys.argv[1]).read())
assert data["ok"] is False
assert data["third_party_drift"]["codex"] == ["agterm", "plannotator", "plannotator-review"], data["third_party_drift"]
assert data["third_party_drift"]["qwen"] == ["agterm", "plannotator", "plannotator-review"], data["third_party_drift"]
PY

# Link missing third-party skills into codex and qwen -> parity passes
mkdir -p "$HOME_DIR/.qwen/skills"
for skill in agterm plannotator plannotator-review; do
  ln -s "$HOME_DIR/.claude/skills/$skill" "$HOME_DIR/.codex/skills/$skill"
  ln -s "$HOME_DIR/.claude/skills/$skill" "$HOME_DIR/.qwen/skills/$skill"
done

HOME="$HOME_DIR" XDG_CONFIG_HOME="$HOME_DIR/.config" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
  bash "$ROOT/bin/devkit-install" --doctor --json > "$parity_out" \
  || fail "restored third-party parity still failed --doctor: $(cat "$parity_out")"

# 4. Detect missing devkit core skill, dangling symlink, and missing Qwen rule (and stay read-only)
rm -f "$HOME_DIR/.codex/skills/devkit-core--git"
ln -s "$TMP_DIR/does-not-exist" "$HOME_DIR/.agents/skills/dangling-skill"
rm -f "$HOME_DIR/.qwen/rules/devkit-skill-policy.md"

drift_out="$TMP_DIR/doctor-drift.json"
set +e
HOME="$HOME_DIR" XDG_CONFIG_HOME="$HOME_DIR/.config" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
  bash "$ROOT/bin/devkit-install" --doctor --json > "$drift_out"
rc=$?
set -e
[ "$rc" -eq 1 ] || fail "expected exit 1 on core/dangling/policy drift, got $rc"

python3 - "$drift_out" <<'PY' || fail "core/dangling/policy drift assertion failed"
import json, sys
data = json.loads(open(sys.argv[1]).read())
checks = {(i["check"], i.get("harness")) for i in data["issues"]}
assert ("core_skills_parity", "codex") in checks, checks
assert ("dangling_skill_links", "agy") in checks, checks
assert ("policy_parity", "qwen") in checks, checks
PY

# Verify --doctor did not mutate anything
[ ! -e "$HOME_DIR/.codex/skills/devkit-core--git" ] || fail "--doctor mutated codex skills"
[ ! -e "$HOME_DIR/.qwen/rules/devkit-skill-policy.md" ] || fail "--doctor mutated qwen rules"

echo "install-doctor tests passed"
