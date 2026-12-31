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
XDG_CFG="$TMP_DIR/xdg-config"
DEV_CLONE="$TMP_DIR/dev-clone"
GLOBAL_CLONE="$ROOT"
mkdir -p "$HOME_DIR/.qwen" "$XDG_CFG"

# 1. Clean global install (including Qwen because ~/.qwen exists) passes --doctor
HOME="$HOME_DIR" XDG_CONFIG_HOME="$XDG_CFG" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
  bash "$ROOT/bin/devkit-install" >/dev/null \
  || fail "devkit-install failed in isolated HOME"

out="$TMP_DIR/doctor-clean.json"
HOME="$HOME_DIR" XDG_CONFIG_HOME="$XDG_CFG" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
  bash "$ROOT/bin/devkit-install" --doctor --json > "$out" \
  || fail "clean install failed --doctor: $(cat "$out")"

python3 - "$out" <<'PY' || fail "clean doctor JSON assertion failed"
import json, sys
data = json.loads(open(sys.argv[1]).read())
assert data["ok"] is True, data
assert data["issues"] == [], data
assert set(data["harnesses"]) == {"claude", "codex", "cursor", "agy", "qwen"}, data["harnesses"]
PY

# 2. Detect projects.json split-brain between LaunchAgent UI (9 projects) and MCP workers (7 projects)
mkdir -p "$DEV_CLONE/bin" "$HOME_DIR/Library/LaunchAgents" "$HOME_DIR/.cursor"
cat > "$DEV_CLONE/projects.json" <<'JSON'
{"version":1,"projects":[{"id":"lineika"},{"id":"yura-chess"},{"id":"waxim"}]}
JSON
MCP_CFG="$TMP_DIR/mcp-projects.json"
cat > "$MCP_CFG" <<'JSON'
{"version":1,"projects":[{"id":"lineika"}]}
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
HOME="$HOME_DIR" XDG_CONFIG_HOME="$XDG_CFG" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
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

# Consolidate onto canonical XDG config without hardcoded --config -> split-brain clears
mkdir -p "$XDG_CFG/agentic-devkit"
cp "$DEV_CLONE/projects.json" "$XDG_CFG/agentic-devkit/projects.json"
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
# Reinstall hooks so dev-server-gate pins the canonical XDG projects.json
HOME="$HOME_DIR" XDG_CONFIG_HOME="$XDG_CFG" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
  bash "$ROOT/bin/devkit-install" >/dev/null

resolved_out="$TMP_DIR/doctor-resolved.json"
HOME="$HOME_DIR" XDG_CONFIG_HOME="$XDG_CFG" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
  bash "$ROOT/bin/devkit-install" --doctor --json > "$resolved_out" \
  || fail "consolidated canonical projects.json still failed --doctor: $(cat "$resolved_out")"

# 3. Detect missing third-party skills (agterm, plannotator*) in ~/.codex/skills and ~/.qwen/skills
for skill in agterm plannotator plannotator-review; do
  mkdir -p "$HOME_DIR/.claude/skills/$skill"
  printf '%s\n' "---" "name: $skill" "description: test" "---" > "$HOME_DIR/.claude/skills/$skill/SKILL.md"
  ln -s "$HOME_DIR/.claude/skills/$skill" "$HOME_DIR/.agents/skills/$skill"
  ln -s "$HOME_DIR/.claude/skills/$skill" "$HOME_DIR/.cursor/skills/$skill"
done

parity_out="$TMP_DIR/doctor-parity.json"
set +e
HOME="$HOME_DIR" XDG_CONFIG_HOME="$XDG_CFG" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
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

HOME="$HOME_DIR" XDG_CONFIG_HOME="$XDG_CFG" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
  bash "$ROOT/bin/devkit-install" --doctor --json > "$parity_out" \
  || fail "restored third-party parity still failed --doctor: $(cat "$parity_out")"

# 4. Detect missing devkit core skill, dangling symlink, and missing Qwen rule (and stay read-only)
rm -f "$HOME_DIR/.codex/skills/devkit-core--git"
ln -s "$TMP_DIR/does-not-exist" "$HOME_DIR/.agents/skills/dangling-skill"
rm -f "$HOME_DIR/.qwen/rules/devkit-skill-policy.md"

drift_out="$TMP_DIR/doctor-drift.json"
set +e
HOME="$HOME_DIR" XDG_CONFIG_HOME="$XDG_CFG" DEVKIT_HOME_DIR="$GLOBAL_CLONE" \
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
