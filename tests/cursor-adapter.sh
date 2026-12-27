#!/usr/bin/env bash
# Covers adapters/cursor/generate beyond the skill links and .mdc files that
# codex-adapter.sh already asserts: the hook commands' clone path, paths.skills,
# the SKILL.md requirement, and per-plugin rule globs.
#
# The clone is copied to a non-default location on purpose — a hook command built
# from a hardcoded ~/.claude/agentic-devkit passes every test run from the real one.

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

# A plugin whose skills live outside the conventional ./skills directory, holding one
# real skill and one directory that is not a skill.
mkdir -p "$CLONE/plugins/fixture/custom-skills/real" "$CLONE/plugins/fixture/custom-skills/empty"
mkdir -p "$CLONE/plugins/fixture/custom-skills/audit"
printf -- '---\nname: devkit-fixture-real\ndescription: fixture\n---\n\nbody\n' \
  > "$CLONE/plugins/fixture/custom-skills/real/SKILL.md"
printf -- '---\nname: devkit-fixture-audit\ndescription: audit fixture\nclaudeSubagent: true\nclaudeSubagentTools: Read, Grep, Bash\n---\n\naudit body\n' \
  > "$CLONE/plugins/fixture/custom-skills/audit/SKILL.md"
mkdir -p "$CLONE/plugins/fixture/custom-skills/runner"
printf -- '---\nname: devkit-fixture-runner\ndescription: runner fixture\nclaudeSubagent: true\nclaudeSubagentTools: Read, Grep, Bash\ncursorReadonly: false\n---\n\nrunner body\n' \
  > "$CLONE/plugins/fixture/custom-skills/runner/SKILL.md"
jq -n '{name:"devkit-fixture", version:"1.0.0", description:"fixture plugin",
        layer:"stack", defaultEnabled:false, dependencies:[],
        paths:{skills:"./custom-skills"}}' > "$CLONE/plugins/fixture/plugin.json"

# A directory with no SKILL.md inside a conventional plugin must not be linked either.
mkdir -p "$CLONE/plugins/css/skills/not-a-skill"

printf '%s\n' '{"version":1,"enabled":["devkit-css","devkit-fixture","devkit-nestjs","devkit-nextjs","devkit-tailwind"]}' > "$PROJECT/.devkit/toolkit.json"

run_adapter() {
  DEVKIT_PROJECT_ROOT="$PROJECT" HOME="$HOME_DIR" bash "$CLONE/adapters/$1/generate"
}

out="$TMP_DIR/cursor.out"
run_adapter cursor > "$out" 2>&1 || fail "cursor adapter exited non-zero: $(tail -3 "$out")"

# --- hook commands point at the clone that generated them ----------------------

hooks="$PROJECT/.cursor/hooks.json"
[ -f "$hooks" ] || fail "no .cursor/hooks.json was written"
jq -e '.version == 1 and (.hooks.preToolUse | length) == 3 and all(.hooks.preToolUse[]; has("command") and (has("hooks") | not))' "$hooks" >/dev/null \
  || fail "Cursor hooks are not in native version 1 format"
jq -e '.hooks.preToolUse | any((.command | contains("dev-server-gate.sh")) and (.matcher | contains("Shell")))' "$hooks" >/dev/null \
  || fail "Cursor canonical dev-server gate does not match Shell"
source "$CLONE/adapters/_lib/hooks.sh"
translated=$(translate_hooks_to_cursor '{"PostToolUse":[{"matcher":"Write|Edit|MultiEdit","hooks":[{"type":"command","command":"pnpm lint","timeout":30000}]}]}')
printf '%s\n' "$translated" | jq -e '.postToolUse | any(.command == "pnpm lint" and .timeout == 30 and .matcher == "Write|Edit|MultiEdit")' >/dev/null \
  || fail "Claude PostToolUse hook was not translated to native Cursor postToolUse"
commands=$(jq -r '[.. | objects | select(has("command")) | .command] | join("\n")' "$hooks")
[ -n "$commands" ] || fail "no hook commands in hooks.json"
[[ "$commands" == *"$CLONE/bin/devkit-update"* ]] \
  || fail "the auto-update hook does not point at the clone that generated it: $commands"
for gate in dev-server-gate.sh peer-cli-gate.sh delivery-coord-gate.sh; do
  [[ "$commands" == *"$CLONE/plugins/core/hooks/$gate"* ]] \
    || fail "$gate does not point at the clone that generated it: $commands"
done
for retired in coder-gate.sh comment-gate.sh; do
  [[ "$commands" != *"$retired"* ]] || fail "retired $retired should not be registered in Cursor hooks"
done
[[ "$commands" == *"$HOME_DIR/.claude/agentic-devkit"* || "$commands" == *"$HOME_DIR/.local/share/agentic-devkit"* ]] \
  && fail "a hook command still uses the hardcoded default clone location"
while IFS= read -r cmd; do
  script=$(python3 -c 'import shlex,sys; a=shlex.split(sys.argv[1]); print(a[1] if a[0] == "sh" else a[0])' "$cmd")
  [ -e "$script" ] || fail "hook command target does not exist: $script"
done <<< "$commands"

mkdir -p "$PROJECT/.cursor/hooks"
jq -n '{preToolUse:[{matcher:"Shell",hooks:[{type:"command",command:"custom-legacy-hook",timeout:60000}]}]}' \
  > "$PROJECT/.cursor/hooks/hooks.json"
run_adapter cursor > "$out" 2>&1 || fail "Cursor legacy hook migration failed"
jq -e '.hooks.preToolUse | any(.command == "custom-legacy-hook" and .matcher == "Shell" and .timeout == 60)' "$hooks" >/dev/null \
  || fail "legacy Cursor hook was not preserved and converted"
[ ! -f "$PROJECT/.cursor/hooks/hooks.json" ] || fail "legacy Cursor hook file still active after migration"

old_update="$TMP_DIR/old-clone/bin/devkit-update --if-stale"
jq --arg old "$old_update" '
  .hooks.sessionStart += [{command: $old, timeout: 60}, {command: "custom-session-hook", timeout: 10}]
  | .hooks.workspaceOpen += [{command: $old, timeout: 60}, {command: "custom-workspace-hook", timeout: 10}]
' "$hooks" > "$TMP_DIR/hooks-with-old-update.json"
mv "$TMP_DIR/hooks-with-old-update.json" "$hooks"
run_adapter cursor > "$out" 2>&1 || fail "Cursor adapter failed to replace old clone update hooks"
for event in sessionStart workspaceOpen; do
  jq -e --arg event "$event" --arg current "$CLONE/bin/devkit-update --if-stale" --arg old "$old_update" '
    (.hooks[$event] | map(.command)) as $commands |
    ($commands | map(select(. == $current)) | length) == 1 and
    ($commands | index($old)) == null and
    ($commands | index(if $event == "sessionStart" then "custom-session-hook" else "custom-workspace-hook" end)) != null
  ' "$hooks" >/dev/null || fail "Cursor $event hooks lost a custom command or retained the old clone update"
done

# --- paths.skills and the SKILL.md requirement ---------------------------------

[ -L "$PROJECT/.cursor/skills/devkit-fixture-real" ] \
  || fail "a skill under a declared paths.skills directory was not linked"
[ -L "$PROJECT/.cursor/skills/devkit-fixture-audit" ] \
  || fail "Cursor subagent skill was not linked for inline use"
agent_file="$PROJECT/.cursor/agents/devkit-fixture-audit.md"
[ -f "$agent_file" ] || fail "Cursor stack subagent was not generated"
grep -Eq '^description: audit fixture$' "$agent_file" || fail "Cursor subagent description was not a single line"
grep -Fq 'description: >-' "$agent_file" && fail "Cursor CLI would read a folded description as >-"
grep -Fq 'readonly: true' "$agent_file" || fail "read-only Cursor subagent lost its write restriction"
grep -Fq 'audit body' "$agent_file" || fail "Cursor subagent lost its skill workflow"
[ -f "$PROJECT/.cursor/agents/devkit-plan-reviewer.md" ] || fail "core Cursor subagent was not written into the project"
grep -Eq '^description: review a plan' "$PROJECT/.cursor/agents/devkit-plan-reviewer.md" \
  || fail "core Cursor subagent description is not on one line"
grep -Fq 'readonly: true' "$PROJECT/.cursor/agents/devkit-plan-reviewer.md" \
  || fail "core Cursor review subagent lost its write restriction"
runner_file="$PROJECT/.cursor/agents/devkit-fixture-runner.md"
[ -f "$runner_file" ] || fail "Cursor subagent with cursorReadonly: false was not generated"
if grep -Eq '^(readonly|cursorReadonly):' "$runner_file"; then
  fail "cursorReadonly: false did not lift the Cursor write restriction"
fi
if grep -Fq 'tools: Read, Grep, Bash' "$agent_file"; then
  fail "Claude-only tools frontmatter leaked into Cursor subagent"
fi
[ -e "$PROJECT/.cursor/skills/devkit-fixture-empty" ] \
  && fail "a directory without SKILL.md was linked as a skill"
[ -e "$PROJECT/.cursor/skills/css-not-a-skill" ] \
  && fail "a directory without SKILL.md was linked as a skill"

# --- rule globs ----------------------------------------------------------------

css_rule="$PROJECT/.cursor/rules/devkit-css.mdc"
[ -f "$css_rule" ] || fail "no rule file for devkit-css"
globs=$(sed -n 's/^globs:[[:space:]]*//p' "$css_rule" | head -1)
case "$globs" in
  '**/*' | '["**/*"]') fail "devkit-css still falls through to the catch-all glob" ;;
esac
printf '%s\n' "$globs" | grep -q '\*\*/\*\.css' || fail "devkit-css globs do not include css: $globs"
for plugin in nestjs nextjs tailwind; do
  rule="$PROJECT/.cursor/rules/devkit-$plugin.mdc"
  [ -f "$rule" ] || fail "no rule file for devkit-$plugin"
  globs=$(sed -n 's/^globs:[[:space:]]*//p' "$rule" | head -1)
  case "$globs" in
    '**/*' | '["**/*"]') fail "devkit-$plugin still falls through to the catch-all glob" ;;
  esac
done
grep -Fq '"apps/api/**"' "$PROJECT/.cursor/rules/devkit-nestjs.mdc" \
  || fail "NestJS rule does not cover the API workspace"
grep -Fq '"apps/web/**"' "$PROJECT/.cursor/rules/devkit-nextjs.mdc" \
  || fail "Next.js rule does not cover the web workspace"
grep -Fq '"**/*.tsx"' "$PROJECT/.cursor/rules/devkit-tailwind.mdc" \
  || fail "Tailwind rule does not cover TSX components"

# --- the Codex adapter shares both skill-linking defects ------------------------

run_adapter codex > "$TMP_DIR/codex.out" 2>&1 || fail "codex adapter exited non-zero"
[ -L "$PROJECT/.codex/skills/devkit-fixture--real" ] \
  || fail "codex ignored paths.skills"
[ -e "$PROJECT/.codex/skills/devkit-fixture--empty" ] \
  && fail "codex linked a directory without SKILL.md"
[ -e "$PROJECT/.codex/skills/devkit-css--not-a-skill" ] \
  && fail "codex linked a directory without SKILL.md"

canonical_config="$TMP_DIR/canonical-projects.json"
printf '%s\n' '{"canonical_dev_servers":true}' > "$canonical_config"
DEVKIT_PROJECTS_CONFIG="$canonical_config" run_adapter cursor > "$out" 2>&1 || fail "Cursor opt-in refresh failed"
jq -e '.hooks.preToolUse | any((.command | contains("dev-server-gate.sh")) and (.command | contains("--require-config")))' "$hooks" >/dev/null \
  || fail "Cursor did not remember canonical opt-in"
printf '%s\n' '{"canonical_dev_servers":"true"}' > "$canonical_config"
DEVKIT_PROJECTS_CONFIG="$canonical_config" run_adapter cursor > "$out" 2>&1 || fail "Cursor broken registry refresh failed"
jq -e '.hooks.preToolUse | any((.command | contains("dev-server-gate.sh")) and (.command | contains("--require-config")))' "$hooks" >/dev/null \
  || fail "Cursor lost remembered opt-in on invalid registry"
printf '%s\n' '{"canonical_dev_servers":false}' > "$canonical_config"
DEVKIT_PROJECTS_CONFIG="$canonical_config" run_adapter cursor > "$out" 2>&1 || fail "Cursor opt-out refresh failed"
jq -e '.hooks.preToolUse | any((.command | contains("dev-server-gate.sh")) and ((.command | contains("--require-config")) | not))' "$hooks" >/dev/null \
  || fail "Cursor did not clear remembered opt-in"

echo "cursor adapter tests passed"
