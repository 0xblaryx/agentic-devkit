#!/usr/bin/env bash
# Covers adapters/agy/generate: skill links, rules, MCP config, hooks, and collision gates.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP_DIR=$(mktemp -d)
trap 'rm -rf "$TMP_DIR"' EXIT

CLONE="$TMP_DIR/relocated-clone"
PROJECT="$TMP_DIR/project"
HOME_DIR="$TMP_DIR/home"

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

mkdir -p "$CLONE" "$HOME_DIR" "$PROJECT/.devkit"
tar -cf - --exclude .git -C "$ROOT" . | tar -xf - -C "$CLONE"
git -C "$PROJECT" init -q

# A fixture plugin with a real skill
mkdir -p "$CLONE/plugins/fixture/custom-skills/real" "$CLONE/plugins/fixture/custom-skills/empty"
printf -- '---\nname: devkit-fixture-real\ndescription: fixture\n---\n\nbody\n' \
  > "$CLONE/plugins/fixture/custom-skills/real/SKILL.md"
fixture_description='Fixture "quoted" \ path'
jq -n --arg description "$fixture_description" '{name:"devkit-fixture", version:"1.0.0", description:$description,
        layer:"stack", defaultEnabled:false, dependencies:[],
        paths:{skills:"./custom-skills", conduct:"./conduct", hooks:"./hooks/hooks.json"}}' > "$CLONE/plugins/fixture/plugin.json"
mkdir -p "$CLONE/plugins/fixture/conduct" "$CLONE/plugins/fixture/hooks"
printf -- '# Fixture conduct\n' > "$CLONE/plugins/fixture/conduct/overview.md"
jq -n '{hooks:{PostToolUse:[
  {matcher:"Write|Edit|MultiEdit",hooks:[{type:"command",command:"pnpm lint | cat",timeout:30000}]},
  {matcher:"Write",hooks:[{type:"command",command:"echo write-only",timeout:5000}]},
  {matcher:"edit_file",hooks:[{type:"command",command:"echo native-edit",timeout:5000}]},
  {matcher:"Read|Write",hooks:[{type:"command",command:"echo read-or-write",timeout:5000}]}
]}}' > "$CLONE/plugins/fixture/hooks/hooks.json"

printf '%s\n' '{"version":1,"enabled":["devkit-css","devkit-fixture","devkit-nestjs","devkit-nextjs","devkit-tailwind"]}' > "$PROJECT/.devkit/toolkit.json"

run_adapter() {
  DEVKIT_PROJECT_ROOT="$PROJECT" HOME="$HOME_DIR" bash "$CLONE/adapters/$1/generate"
}

out="$TMP_DIR/agy.out"
run_adapter agy > "$out" 2>&1 || fail "agy adapter exited non-zero: $(tail -3 "$out")"

# --- Skill links in .agents/skills/<skill-name> ---
skills_dir="$PROJECT/.agents/skills"
[ -d "$skills_dir" ] || fail ".agents/skills directory missing"
[ -L "$skills_dir/devkit-fixture-real" ] || fail "devkit-fixture-real was not linked"
[ ! -e "$skills_dir/empty" ] || fail "directory without SKILL.md was linked"

# --- Single compact rule in .agents/rules/devkit-project-index.md ---
rules_dir="$PROJECT/.agents/rules"
[ -d "$rules_dir" ] || fail ".agents/rules directory missing"
index_rule="$rules_dir/devkit-project-index.md"
[ -f "$index_rule" ] || fail "devkit-project-index.md rule missing"
[ "$(find "$rules_dir" -maxdepth 1 -name 'devkit-*.md' | wc -l | tr -d ' ')" = "1" ] \
  || fail "expected single compact devkit-project-index.md rule"
grep -Fq 'trigger: always_on' "$index_rule" || fail "devkit-project-index.md missing trigger: always_on"
! grep -Fq 'alwaysApply: true' "$index_rule" || fail "devkit-project-index.md must not emit Cursor alwaysApply"
grep -Fq 'devkit-fixture:' "$index_rule" || fail "devkit-project-index.md missing devkit-fixture entry"
grep -Fq 'overview.md' "$index_rule" || fail "devkit-project-index.md missing conduct link"

# --- MCP config in .agents/mcp_config.json ---
mcp_file="$PROJECT/.agents/mcp_config.json"
[ -f "$mcp_file" ] || fail ".agents/mcp_config.json missing"
jq -e 'has("mcpServers")' "$mcp_file" >/dev/null || fail ".agents/mcp_config.json missing mcpServers"

# --- Hooks in .agents/hooks.json ---
hooks_file="$PROJECT/.agents/hooks.json"
[ -f "$hooks_file" ] || fail ".agents/hooks.json missing"
jq -e '.devkit.PreToolUse | length >= 3' "$hooks_file" >/dev/null || fail "PreToolUse command safety gates missing in .agents/hooks.json"
jq -e '[.devkit.PreToolUse[].matcher | select(. == "run_command")] | length >= 3' "$hooks_file" >/dev/null \
  || fail "run_command matcher missing for server/peer/delivery gates"
jq -e '[.devkit.PreToolUse[].hooks[].command | select(contains("coder-gate.sh") or contains("comment-gate.sh"))] | length == 0' "$hooks_file" >/dev/null \
  || fail "retired coder-gate/comment-gate must not be registered in .agents/hooks.json"
jq -e '.devkit.SessionStart | length >= 1' "$hooks_file" >/dev/null || fail "SessionStart hook missing"
jq -e '[.devkit.UserPromptSubmit[].command | select(contains("pair-prompt-gate.py"))] | length == 1' "$hooks_file" >/dev/null \
  || fail "pair-prompt-gate.py hook missing in .agents/hooks.json"
jq -e '[.devkit.UserPromptSubmit[].command | select(contains("jev-feedback.py"))] | length == 1' "$hooks_file" >/dev/null \
  || fail "jev-feedback.py hook missing in .agents/hooks.json"
jq -e '[.devkit.PostToolUse[] | select(.matcher == "edit_file|write_file") | .hooks[] | select(.command == "pnpm lint | cat" and .timeout == 30)] | length == 1' "$hooks_file" >/dev/null \
  || fail "Write|Edit|MultiEdit PostToolUse hook was not normalized to edit_file|write_file"
jq -e '[.devkit.PostToolUse[] | select(.matcher == "write_file") | .hooks[] | select(.command == "echo write-only")] | length == 1' "$hooks_file" >/dev/null \
  || fail "lone Write matcher did not preserve write_file identity"
jq -e '[.devkit.PostToolUse[] | select(.matcher == "edit_file") | .hooks[] | select(.command == "echo native-edit")] | length == 1' "$hooks_file" >/dev/null \
  || fail "native edit_file matcher did not preserve edit_file identity"
jq -e '[.devkit.PostToolUse[] | select(.matcher == "read_file|write_file") | .hooks[] | select(.command == "echo read-or-write")] | length == 1' "$hooks_file" >/dev/null \
  || fail "Read|Write matcher did not normalize to read_file|write_file"

# --- Native Agy payload -> handler -> verdict round-trip for command safety gates ---
python3 - "$hooks_file" "$TMP_DIR" <<'PY'
import json, os, subprocess, sys
from pathlib import Path

hooks_file = Path(sys.argv[1])
tmp = Path(sys.argv[2])
hooks = json.loads(hooks_file.read_text())["devkit"]["PreToolUse"]
run_cmds = [h["command"] for g in hooks if g["matcher"] == "run_command" for h in g["hooks"]]

server_cmd = next(c for c in run_cmds if "dev-server-gate.sh" in c)
peer_cmd = next(c for c in run_cmds if "peer-cli-gate.sh" in c)
delivery_cmd = next(c for c in run_cmds if "delivery-coord-gate.sh" in c)

def invoke(cmd, payload, env=None):
    merged_env = dict(os.environ)
    if env:
        merged_env.update(env)
    return subprocess.run(["sh", "-c", cmd], input=json.dumps(payload), text=True, capture_output=True, env=merged_env)

# 1. peer-cli-gate: deny codex exec without stdin redirect, allow with < /dev/null
r_deny = invoke(peer_cmd, {"tool_name": "run_command", "tool_input": {"CommandLine": 'codex exec "review"'}})
r_allow = invoke(peer_cmd, {"tool_name": "run_command", "tool_input": {"CommandLine": 'codex exec "review" < /dev/null'}})
assert r_deny.returncode == 2, f"peer-cli-gate did not deny Agy run_command: {r_deny.returncode} {r_deny.stderr}"
assert r_allow.returncode == 0, f"peer-cli-gate falsely blocked allowed Agy run_command: {r_allow.returncode} {r_allow.stderr}"

# 2. delivery-coord-gate: deny fast gh run watch, allow --interval 30
r_deny = invoke(delivery_cmd, {"tool_name": "run_command", "tool_input": {"CommandLine": "gh run watch 12345"}})
r_allow = invoke(delivery_cmd, {"tool_name": "run_command", "tool_input": {"CommandLine": "gh run watch 12345 --interval 30"}})
assert r_deny.returncode == 2, f"delivery-coord-gate did not deny Agy fast watch: {r_deny.returncode} {r_deny.stderr}"
assert r_allow.returncode == 0, f"delivery-coord-gate falsely blocked allowed Agy watch: {r_allow.returncode} {r_allow.stderr}"

# 3. dev-server-gate on Darwin (with temp opted-in projects.json)
if sys.platform == "darwin":
    cfg = tmp / "canonical-on.json"
    cfg.write_text(json.dumps({"canonical_dev_servers": True}))
    # Override --config in generated hook or invoke handler directly with --config
    py_gate = Path(hooks_file).parents[1]  # not needed; extract script path from server_cmd
    import shlex
    parts = shlex.split(server_cmd)
    sh_gate = parts[1]
    r_deny = subprocess.run(
        ["sh", sh_gate, "--config", str(cfg)],
        input=json.dumps({"tool_name": "run_command", "tool_input": {"CommandLine": "pnpm dev"}}),
        text=True, capture_output=True,
    )
    r_allow = subprocess.run(
        ["sh", sh_gate, "--config", str(cfg)],
        input=json.dumps({"tool_name": "run_command", "tool_input": {"CommandLine": "pnpm test"}}),
        text=True, capture_output=True,
    )
    assert r_deny.returncode == 2, f"dev-server-gate did not deny Agy run_command: {r_deny.returncode} {r_deny.stderr}"
    assert r_allow.returncode == 0, f"dev-server-gate falsely blocked allowed Agy run_command: {r_allow.returncode} {r_allow.stderr}"
PY

# --- .gitignore entry ---
grep -Fq '.agents/' "$PROJECT/.gitignore" || fail ".agents/ missing from .gitignore"

# --- Clean stale links and preserve user files ---
ln -s "$CLONE/plugins/core/skills/coder" "$skills_dir/stale-skill"
mkdir -p "$skills_dir/user-skill"
touch "$skills_dir/user-skill/SKILL.md"

run_adapter agy > "$out" 2>&1 || fail "second agy adapter run failed"
[ ! -L "$skills_dir/stale-skill" ] || fail "stale skill link was not reaped"
[ -d "$skills_dir/user-skill" ] || fail "user skill was reaped"

# --- Collision check: non-symlink collision fails safely ---
touch "$skills_dir/devkit-fixture-real.tmp"
rm -f "$skills_dir/devkit-fixture-real"
touch "$skills_dir/devkit-fixture-real" # regular file now occupies the skill path
if run_adapter agy > "$out" 2>&1; then
  fail "agy adapter should have failed on non-symlink collision"
fi
grep -Fq 'occupied by a non-symlink' "$out" || fail "wrong error message for collision: $(cat "$out")"

# --- Global devkit-install: ~/.gemini/config/rules with trigger: always_on ---
INSTALL_HOME="$TMP_DIR/install-home"
unset AGY_HOME AGY_CONFIG_HOME CODEX_HOME CURSOR_HOME GROK_HOME
mkdir -p "$INSTALL_HOME/.agents/rules" "$INSTALL_HOME/.agents/skills" "$INSTALL_HOME/.claude" "$INSTALL_HOME/.codex" "$INSTALL_HOME/.cursor"
printf '%s\n' '---' 'description: "devkit skill selection policy"' 'alwaysApply: true' '---' '' '# devkit skill policy' > "$INSTALL_HOME/.agents/rules/devkit-skill-policy.md"
printf '%s\n' '# user note' > "$INSTALL_HOME/.agents/rules/user-note.md"
ln -s "$CLONE/plugins/core/skills/retired-skill" "$INSTALL_HOME/.agents/skills/devkit-retired-skill"
ln -s "$CLONE/plugins/core/skills/coder" "$INSTALL_HOME/.agents/skills/devkit-renamed"
ln -s "$CLONE/plugins/core/skills/coder" "$INSTALL_HOME/.agents/skills/user-skill"

HOME="$INSTALL_HOME" DEVKIT_HOME_DIR="$CLONE" bash "$CLONE/bin/devkit-install" > "$out" 2>&1 \
  || fail "devkit-install failed: $(tail -5 "$out")"

[ ! -L "$INSTALL_HOME/.agents/skills/devkit-retired-skill" ] || fail "retired core skill symlink in ~/.agents/skills was not reaped"
[ ! -L "$INSTALL_HOME/.agents/skills/devkit-renamed" ] || fail "renamed core skill symlink in ~/.agents/skills was not reaped"
[ -L "$INSTALL_HOME/.agents/skills/user-skill" ] || fail "user skill symlink in ~/.agents/skills was removed"

global_policy="$INSTALL_HOME/.gemini/config/rules/devkit-skill-policy.md"
[ -f "$global_policy" ] || fail "global agy rule missing at ~/.gemini/config/rules/devkit-skill-policy.md"
grep -Fq 'trigger: always_on' "$global_policy" || fail "global agy rule missing trigger: always_on"
! grep -Fq 'alwaysApply: true' "$global_policy" || fail "global agy rule must not emit alwaysApply: true"
[ ! -f "$INSTALL_HOME/.agents/rules/devkit-skill-policy.md" ] || fail "legacy devkit-managed ~/.agents/rules/devkit-skill-policy.md was not removed"
[ -f "$INSTALL_HOME/.agents/rules/user-note.md" ] || fail "user file in ~/.agents/rules was removed"

custom_policy="$INSTALL_HOME/agy-custom-policy.md"
printf '%s\n' '---' 'trigger: always_on' '---' '' '# devkit skill policy' 'User override' > "$custom_policy"
rm -f "$global_policy"
ln -s "$custom_policy" "$global_policy"
legacy_policy="$INSTALL_HOME/.agents/rules/devkit-skill-policy.md"
linked_legacy_policy="$INSTALL_HOME/agy-legacy-policy.md"
printf '%s\n' '---' 'alwaysApply: true' '---' '' '# devkit skill policy' > "$linked_legacy_policy"
ln -s "$linked_legacy_policy" "$legacy_policy"
HOME="$INSTALL_HOME" DEVKIT_HOME_DIR="$CLONE" bash "$CLONE/bin/devkit-install" > "$out" 2>&1 \
  || fail "second devkit-install failed: $(tail -5 "$out")"
[ -L "$global_policy" ] || fail "global agy policy symlink was replaced"
grep -Fxq 'User override' "$custom_policy" || fail "symlinked global agy policy was overwritten"
[ -L "$legacy_policy" ] || fail "legacy agy policy symlink was removed"

# --- Project devkit-core deduplication vs fallback ---
rm -f "$global_policy" "$legacy_policy"
DEDUP_PROJECT="$TMP_DIR/dedup-project"
mkdir -p "$DEDUP_PROJECT/.devkit"
git -C "$DEDUP_PROJECT" init -q
printf '%s\n' '{"version":1,"enabled":[]}' > "$DEDUP_PROJECT/.devkit/toolkit.json"

# Fallback when global policy is missing
DEVKIT_PROJECT_ROOT="$DEDUP_PROJECT" HOME="$INSTALL_HOME" AGY_CONFIG_HOME="$INSTALL_HOME/.gemini/config" \
  bash "$CLONE/adapters/agy/generate" > "$out" 2>&1 || fail "agy fallback generate failed"
grep -Fq 'Activate the smallest relevant skill set' "$DEDUP_PROJECT/.agents/rules/devkit-project-index.md" \
  || fail "project devkit-project-index.md missing fallback skill policy when global policy is absent"

# Deduplicate when current global policy is installed
HOME="$INSTALL_HOME" DEVKIT_HOME_DIR="$CLONE" bash "$CLONE/bin/devkit-install" > "$out" 2>&1 \
  || fail "reinstall global agy policy failed"
DEVKIT_PROJECT_ROOT="$DEDUP_PROJECT" HOME="$INSTALL_HOME" AGY_CONFIG_HOME="$INSTALL_HOME/.gemini/config" \
  bash "$CLONE/adapters/agy/generate" > "$out" 2>&1 || fail "agy dedup generate failed"
! grep -Fq 'Activate the smallest relevant skill set' "$DEDUP_PROJECT/.agents/rules/devkit-project-index.md" \
  || fail "project devkit-project-index.md duplicated current global skill policy"
grep -Fq 'overview.md' "$DEDUP_PROJECT/.agents/rules/devkit-project-index.md" \
  || fail "project devkit-project-index.md lost conduct overview index when deduplicated"

# Fallback when global policy is stale or custom-edited
printf '\n# stale edit\n' >> "$global_policy"
DEVKIT_PROJECT_ROOT="$DEDUP_PROJECT" HOME="$INSTALL_HOME" AGY_CONFIG_HOME="$INSTALL_HOME/.gemini/config" \
  bash "$CLONE/adapters/agy/generate" > "$out" 2>&1 || fail "agy stale-global generate failed"
grep -Fq 'Activate the smallest relevant skill set' "$DEDUP_PROJECT/.agents/rules/devkit-project-index.md" \
  || fail "project devkit-project-index.md did not fall back when global policy was stale"

# Fallback when global policy is removed
rm -f "$global_policy"
DEVKIT_PROJECT_ROOT="$DEDUP_PROJECT" HOME="$INSTALL_HOME" AGY_CONFIG_HOME="$INSTALL_HOME/.gemini/config" \
  bash "$CLONE/adapters/agy/generate" > "$out" 2>&1 || fail "agy post-removal generate failed"
grep -Fq 'Activate the smallest relevant skill set' "$DEDUP_PROJECT/.agents/rules/devkit-project-index.md" \
  || fail "project devkit-project-index.md did not restore fallback after global policy removal"

# Narrow profile via bin/devkit-install --agy --profile=narrow must override conflicting DEVKIT_PROFILE=full
DEVKIT_PROFILE=full HOME="$INSTALL_HOME" AGY_CONFIG_HOME="$INSTALL_HOME/.gemini/config" DEVKIT_HOME_DIR="$CLONE" \
  bash "$CLONE/bin/devkit-install" --agy --profile=narrow --project="$DEDUP_PROJECT" > "$out" 2>&1 \
  || fail "devkit-install --agy --profile=narrow failed: $(tail -5 "$out")"
[ -f "$DEDUP_PROJECT/.agents/agents/devkit-verify.md" ] || fail "agy narrow profile lost devkit-verify subagent"
[ -f "$DEDUP_PROJECT/.agents/agents/devkit-plan-reviewer.md" ] || fail "agy narrow profile lost devkit-plan-reviewer subagent"
[ ! -e "$DEDUP_PROJECT/.agents/agents/devkit-mine.md" ] || fail "agy narrow profile must skip devkit-mine subagent"
[ ! -e "$DEDUP_PROJECT/.agents/agents/devkit-test-case-creator.md" ] || fail "agy narrow profile must skip devkit-test-case-creator subagent"

echo "agy-adapter: all assertions passed"
