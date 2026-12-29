#!/usr/bin/env bash

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP_DIR=$(mktemp -d)
trap 'rm -rf "$TMP_DIR"' EXIT

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

assert_link() {
  local path="$1"
  local target="$2"
  [ -L "$path" ] || fail "expected symlink: $path"
  [ "$(readlink "$path")" = "$target" ] || fail "unexpected target for $path"
}

assert_absent() {
  [ ! -e "$1" ] && [ ! -L "$1" ] || fail "expected absent: $1"
}

assert_contains() {
  grep -Fq -- "$2" "$1" || fail "expected $1 to contain: $2"
}

assert_not_contains() {
  if grep -Fq -- "$2" "$1"; then
    fail "expected $1 not to contain: $2"
  fi
}

skill_snapshot() {
  local skills_dir="$1"
  find "$skills_dir" -type l -print | sort | while IFS= read -r link; do
    printf '%s -> %s\n' "$(basename "$link")" "$(readlink "$link")"
  done
}

home="$TMP_DIR/home"
codex_home="$home/.codex"
cursor_home="$home/.cursor"
claude_home="$home/.claude"
mkdir -p "$codex_home/skills" "$cursor_home/skills" "$cursor_home/hooks" "$cursor_home/rules" "$claude_home"
jq -n '{beforeSubmitPrompt:[{hooks:[{type:"command",command:"custom-cursor-prompt-hook"}]}]}' \
  > "$cursor_home/hooks/hooks.json"
jq -n '{version:1,hooks:{sessionStart:[{command:"custom-native-cursor-hook"}]}}' \
  > "$cursor_home/hooks.json"
printf '%s\n' '---' 'description: "user authored cursor rule"' 'alwaysApply: true' '---' '' '# keep me' \
  > "$cursor_home/rules/user-authored.mdc"
printf '%s\n' \
  '[[hooks.PreToolUse]]' \
  '[[hooks.PreToolUse.hooks]]' \
  'type = "command"' \
  'command = "agterm-status pre-tool-use"' \
  '[mcp_servers.chrome-devtools]' \
  'command = "npx"' \
  'args = [' \
  '  "chrome-devtools-mcp@latest",' \
  '  "--userDataDir=/tmp/legacy-profile",' \
  '  "--user-data-dir",' \
  '  "/tmp/legacy-profile-2",' \
  '  "--experimentalPageIdRouting",' \
  '  "--headless=false",' \
  '  "--isolated",' \
  '  "--custom-flag"' \
  ']' \
  > "$codex_home/config.toml"
jq -n --arg coder "sh '$ROOT/plugins/core/hooks/coder-gate.sh'" \
  '{hooks:{Stop:[{hooks:[{type:"command",command:"plannotator",timeout:30}]}],PreToolUse:[{hooks:[{type:"command",command:$coder}]}]}}' \
  > "$codex_home/hooks.json"
ln -s "$ROOT/plugins/css/skills/css-expert" "$codex_home/skills/devkit-css--css-expert"
ln -s "$ROOT/plugins/core/skills/coder" "$codex_home/skills/devkit-core--retired"
mkdir -p "$claude_home/skills"
old_wrong="$TMP_DIR/old/agentic-devkit/plugins/core/skills/wrong"
mkdir -p "$old_wrong"
printf -- '---\nname: devkit-wrong\ndescription: Old managed skill.\n---\n' > "$old_wrong/SKILL.md"
for retired in wrong clarify docx xlsx pdf reviewer-logging; do
  ln -s "$ROOT/plugins/core/skills/$retired" "$claude_home/skills/devkit-core--$retired"
  ln -s "$ROOT/plugins/core/skills/$retired" "$codex_home/skills/devkit-core--$retired"
  cursor_retired_source="$ROOT/plugins/core/skills/$retired"
  [ "$retired" = wrong ] && cursor_retired_source="$old_wrong"
  ln -s "$cursor_retired_source" "$cursor_home/skills/devkit-$retired"
done
ln -s "$ROOT/plugins/laravel/skills/architect" "$cursor_home/skills/devkit-laravel--architect"
ln -s "$ROOT/plugins/core/skills/coder" "$codex_home/skills/user-skill"
ln -s "$ROOT/plugins/core/skills/coder" "$cursor_home/skills/devkit-renamed"
ln -s "$ROOT/plugins/core/skills/removed-skill" "$cursor_home/skills/removed"
printf '%s\n' 'personal global guidance' > "$claude_home/CLAUDE.md"
printf '%s\n' 'personal codex guidance' > "$codex_home/AGENTS.md"
legacy_skill_eval="sh $ROOT/plugins/core/hooks/skill-eval.sh"
legacy_feedback_end="python3 $ROOT/plugins/core/hooks/jev-feedback.py session-end"
jq -n --arg legacy "$legacy_skill_eval" --arg oldend "$legacy_feedback_end" '{hooks:{UserPromptSubmit:[{hooks:[{type:"command",command:$legacy},{type:"command",command:"custom-prompt-hook"}]}],SessionEnd:[{hooks:[{type:"command",command:$oldend},{type:"command",command:"custom-session-end-hook"}]}]}}' \
  > "$claude_home/settings.json"

install_output=$(HOME="$home" CODEX_HOME="$codex_home" CURSOR_HOME="$cursor_home" DEVKIT_HOME_DIR="$ROOT" \
  bash "$ROOT/bin/devkit-install")

assert_link "$codex_home/skills/devkit-core--coder" "$ROOT/plugins/core/skills/coder"
assert_link "$codex_home/skills/devkit-core--backlog" "$ROOT/plugins/core/skills/backlog"
assert_link "$codex_home/skills/devkit-core--estimate" "$ROOT/plugins/core/skills/estimate"
assert_link "$codex_home/skills/devkit-core--timesheet" "$ROOT/plugins/core/skills/timesheet"
assert_link "$codex_home/skills/devkit-core--learn" "$ROOT/plugins/core/skills/learn"
assert_link "$codex_home/skills/devkit-core--nontech" "$ROOT/plugins/core/skills/nontech"
assert_link "$codex_home/skills/devkit-core--task" "$ROOT/plugins/core/skills/task"
assert_link "$codex_home/skills/devkit-core--lunaqa" "$ROOT/plugins/core/skills/lunaqa"
assert_link "$codex_home/skills/devkit-core--devkit-router" "$ROOT/plugins/core/skills/devkit-router"
assert_absent "$codex_home/skills/devkit-css--css-expert"
assert_absent "$codex_home/skills/devkit-core--retired"
for retired in wrong clarify docx xlsx pdf reviewer-logging; do
  assert_absent "$claude_home/skills/devkit-core--$retired"
  assert_absent "$codex_home/skills/devkit-core--$retired"
  assert_absent "$cursor_home/skills/devkit-$retired"
  assert_absent "$claude_home/commands/$retired.md"
done
assert_absent "$codex_home/skills/devkit-laravel--architect"
assert_link "$codex_home/skills/user-skill" "$ROOT/plugins/core/skills/coder"
assert_link "$cursor_home/skills/devkit-coder" "$ROOT/plugins/core/skills/coder"
assert_link "$cursor_home/skills/devkit-estimate" "$ROOT/plugins/core/skills/estimate"
assert_link "$cursor_home/skills/devkit-timesheet" "$ROOT/plugins/core/skills/timesheet"
assert_link "$cursor_home/skills/devkit-nontech" "$ROOT/plugins/core/skills/nontech"
for link in "$cursor_home"/skills/*; do
  [ -L "$link" ] || continue
  declared=$(sed -n 's/^name:[[:space:]]*//p' "$link/SKILL.md" | head -1)
  [ "$(basename "$link")" = "$declared" ] || fail "Cursor global skill folder differs from frontmatter name: $link"
done
[ -f "$cursor_home/agents/devkit-plan-reviewer.md" ] || fail "global Cursor review subagent missing"
assert_contains "$cursor_home/agents/devkit-plan-reviewer.md" 'readonly: true'
assert_not_contains "$cursor_home/agents/devkit-plan-reviewer.md" 'tools: Read, Glob, Grep, Bash, WebFetch'
assert_absent "$cursor_home/skills/devkit-laravel--architect"
assert_absent "$cursor_home/skills/devkit-renamed"
assert_absent "$cursor_home/skills/removed"
assert_absent "$codex_home/hooks.json"
assert_contains "$codex_home/config.toml" 'command = "agterm-status pre-tool-use"'
assert_contains "$codex_home/config.toml" 'command = "plannotator"'
assert_not_contains "$codex_home/config.toml" 'coder-gate.sh'
assert_not_contains "$codex_home/config.toml" 'comment-gate.sh'
assert_contains "$codex_home/config.toml" 'dev-server-gate.sh'
assert_contains "$codex_home/config.toml" 'peer-cli-gate.sh'
assert_contains "$codex_home/config.toml" 'delivery-coord-gate.sh'
assert_contains "$codex_home/config.toml" 'matcher = "Bash|Shell|exec_command|shell_command"'
assert_contains "$codex_home/config.toml" 'matcher = "Bash|exec_command|shell_command"'
jq -e '[.hooks.PreToolUse[] | select(.matcher == "Bash") | .hooks[] | select(.command | contains("dev-server-gate.sh"))] | length == 1' "$claude_home/settings.json" >/dev/null \
  || fail "expected one Claude canonical dev-server gate on Bash"
assert_contains "$codex_home/config.toml" 'pair-prompt-gate.py'
[ "$(grep -Fc 'pair-prompt-gate.py' "$codex_home/config.toml")" = "1" ] || fail "expected one Codex pair prompt hook"
assert_contains "$codex_home/config.toml" 'jev-feedback.py'
[ "$(grep -Fc 'jev-feedback.py' "$codex_home/config.toml")" = "1" ] || fail "expected only the Codex feedback prompt hook"
assert_contains "$codex_home/config.toml" 'args = ["chrome-devtools-mcp@latest", "--custom-flag", "--headless", "--pageIdRouting", "--isolated"]'
assert_not_contains "$codex_home/config.toml" '--experimentalPageIdRouting'
assert_not_contains "$codex_home/config.toml" '--headless=false'
assert_not_contains "$codex_home/config.toml" '--userDataDir'
assert_not_contains "$codex_home/config.toml" '--user-data-dir'
assert_not_contains "$codex_home/config.toml" '/tmp/legacy-profile'

# Remote-browser Codex config (--browserUrl) must be left untouched (not forced to --headless/--isolated)
remote_home="$TMP_DIR/remote-browser-home"
mkdir -p "$remote_home/.codex" "$remote_home/.claude" "$remote_home/.cursor"
printf '%s\n' \
  '[mcp_servers.chrome-devtools]' \
  'command = "npx"' \
  'args = ["-y", "chrome-devtools-mcp@latest", "--browserUrl=http://127.0.0.1:9222"]' \
  > "$remote_home/.codex/config.toml"
HOME="$remote_home" CODEX_HOME="$remote_home/.codex" CURSOR_HOME="$remote_home/.cursor" DEVKIT_HOME_DIR="$ROOT" \
  bash "$ROOT/bin/devkit-install" >/dev/null
assert_contains "$remote_home/.codex/config.toml" 'args = ["-y", "chrome-devtools-mcp@latest", "--browserUrl=http://127.0.0.1:9222"]'
assert_not_contains "$remote_home/.codex/config.toml" '--isolated'
[ "$(grep -Fc 'dev-server-gate.sh' "$codex_home/config.toml")" = "1" ] || fail "expected one Codex dev-server gate"
python3 -c 'import sys, tomllib; tomllib.load(open(sys.argv[1], "rb"))' "$codex_home/config.toml"
codex_devkit_home=$(python3 -c 'import sys, tomllib; print(tomllib.load(open(sys.argv[1], "rb"))["shell_environment_policy"]["set"]["DEVKIT_HOME"])' "$codex_home/config.toml")
claude_devkit_home=$(jq -r '.env.DEVKIT_HOME' "$claude_home/settings.json")
[ "$codex_devkit_home" = "$ROOT" ] || fail "Codex shell environment does not export DEVKIT_HOME"
[ "$claude_devkit_home" = "$ROOT" ] || fail "Claude settings do not export DEVKIT_HOME"

# Follow both installed skill links from outside the clone and resolve the recipe's actual helper.
check_installed_recipe() {
  local output
  output=$(cd "$TMP_DIR" && python3 "$ROOT/tests/devkit-paths.py" "$2" \
    "$1/skills/devkit-core--lunaqa/references/codex-cli.md") || fail "broken bundled path under $1"
  [[ "$output" =~ ^checked\ [1-9][0-9]*\ literal ]] || fail "no bundled path checked under $1"
}
check_installed_recipe "$claude_home" "$claude_devkit_home"
check_installed_recipe "$codex_home" "$codex_devkit_home"
[[ "$install_output" == *"Cursor stack skills are now project-scoped"* ]] \
  || fail "Cursor project-skill migration notice was not emitted"
assert_contains "$claude_home/CLAUDE.md" 'personal global guidance'
assert_link "$claude_home/skills/devkit-core--backlog" "$ROOT/plugins/core/skills/backlog"
assert_link "$claude_home/skills/devkit-core--estimate" "$ROOT/plugins/core/skills/estimate"
assert_link "$claude_home/skills/devkit-core--timesheet" "$ROOT/plugins/core/skills/timesheet"
assert_link "$claude_home/skills/devkit-core--learn" "$ROOT/plugins/core/skills/learn"
assert_link "$claude_home/skills/devkit-core--nontech" "$ROOT/plugins/core/skills/nontech"
assert_link "$claude_home/skills/devkit-core--task" "$ROOT/plugins/core/skills/task"
for harness_home in "$claude_home" "$codex_home"; do
  python3 "$ROOT/tests/peer-review-output.py" "$harness_home/skills/devkit-core--task" "$ROOT"
done
assert_link "$claude_home/skills/devkit-core--lunaqa" "$ROOT/plugins/core/skills/lunaqa"
assert_absent "$claude_home/commands/lunaqa.md"
assert_link "$claude_home/commands/wrapup.md" "$ROOT/plugins/core/commands/wrapup.md"
python3 - "$ROOT/bin/devkit-model" <<'PY'
import runpy
import sys

select_model = runpy.run_path(sys.argv[1])["select_model"]

def model(name, hidden=False, effort="medium"):
    return {"model": name, "hidden": hidden, "supportedReasoningEfforts": [{"reasoningEffort": effort}]}

older, current, next_minor, future = [f"gpt-{version}-luna" for version in (1, 2, "2.10", 3)]
other_family = f"gpt-{99}-sol"
catalog = [model(older), model(current), model(other_family)]
assert select_model(catalog, "luna", "medium") == current
catalog += [model(f"gpt-{2}.9-luna"), model(next_minor), model(future, hidden=True)]
assert select_model(catalog, "luna", "medium") == next_minor
catalog.append(model(future))
assert select_model(catalog, "luna", "medium") == future
assert select_model(catalog, "sol", "medium") == other_family
default_catalog = [model(current), model(future, effort="high")]
assert select_model(default_catalog, "luna") == future
assert select_model(default_catalog, "luna", "high") == future
for unavailable in [[], [model(other_family)], [model(current), model(future, effort="high")]]:
    try:
        select_model(unavailable, "luna", "medium")
    except ValueError:
        pass
    else:
        raise AssertionError("Unavailable Luna must block instead of silently falling back")
print("Luna model selection tests passed")
PY
assert_absent "$claude_home/commands/nontech.md"
assert_absent "$claude_home/commands/xlsx.md"
for cmd in "$claude_home"/commands/*.md; do
  iconv -f UTF-8 -t UTF-8 < "$cmd" > /dev/null 2>&1 \
    || fail "generated command is not valid UTF-8: $cmd"
done
assert_contains "$claude_home/CLAUDE.md" '<!-- devkit-skill-policy:start -->'
assert_contains "$claude_home/CLAUDE.md" 'Activate the smallest relevant skill set'
assert_not_contains "$claude_home/CLAUDE.md" 'learning-capture-gate.md'
assert_contains "$claude_home/CLAUDE.md" 'Skill(devkit-core--pair)'
assert_not_contains "$claude_home/CLAUDE.md" 'Cursor invokes `/devkit-coder`'
assert_not_contains "$claude_home/CLAUDE.md" '{{DEVKIT_HOME}}'
assert_not_contains "$claude_home/CLAUDE.md" '{{ACTIVATE_'
assert_contains "$codex_home/AGENTS.md" 'personal codex guidance'
assert_contains "$codex_home/AGENTS.md" '<!-- devkit-skill-policy:start -->'
assert_contains "$codex_home/AGENTS.md" 'Activate the smallest relevant skill set'
assert_not_contains "$codex_home/AGENTS.md" 'learning-capture-gate.md'
assert_contains "$codex_home/AGENTS.md" 'Codex loads `devkit-pair`'
assert_not_contains "$codex_home/AGENTS.md" 'Skill(devkit-core--coder)'
assert_not_contains "$codex_home/AGENTS.md" 'Cursor invokes `/devkit-coder`'
assert_not_contains "$codex_home/AGENTS.md" '{{DEVKIT_HOME}}'
assert_not_contains "$codex_home/AGENTS.md" '{{ACTIVATE_'
assert_contains "$cursor_home/rules/devkit-skill-policy.mdc" 'alwaysApply: true'
assert_contains "$cursor_home/rules/devkit-skill-policy.mdc" 'Activate the smallest relevant skill set'
assert_contains "$cursor_home/rules/devkit-skill-policy.mdc" 'Cursor invokes `/devkit-pair`'
assert_not_contains "$cursor_home/rules/devkit-skill-policy.mdc" 'learning-capture-gate.md'
assert_not_contains "$cursor_home/rules/devkit-skill-policy.mdc" 'Skill(devkit-core--coder)'
assert_not_contains "$cursor_home/rules/devkit-skill-policy.mdc" '{{DEVKIT_HOME}}'
assert_not_contains "$cursor_home/rules/devkit-skill-policy.mdc" '{{ACTIVATE_'
assert_contains "$cursor_home/rules/user-authored.mdc" '# keep me'
assert_contains "$claude_home/settings.json" 'skill-eval.sh'
assert_contains "$claude_home/settings.json" 'pair-prompt-gate.py'
assert_contains "$claude_home/settings.json" 'jev-feedback.py'
[ "$(jq '[.hooks.UserPromptSubmit[]?.hooks[]? | select(.command | contains("pair-prompt-gate.py"))] | length' "$claude_home/settings.json")" = "1" ] \
  || fail "expected one Claude pair prompt hook"
[ "$(jq '[.hooks.UserPromptSubmit[]?.hooks[]? | select(.command | contains("jev-feedback.py"))] | length' "$claude_home/settings.json")" = "1" ] \
  || fail "expected one Claude feedback prompt hook"
[ "$(jq '[.hooks.SessionEnd[]?.hooks[]? | select(.command | contains("jev-feedback.py"))] | length' "$claude_home/settings.json")" = "0" ] \
  || fail "old Claude feedback session-end hook was not removed"
assert_contains "$claude_home/settings.json" 'custom-session-end-hook'
assert_contains "$claude_home/settings.json" 'custom-prompt-hook'
[ "$(jq '[.hooks.beforeSubmitPrompt[]? | select(.command | contains("jev-feedback.py"))] | length' "$cursor_home/hooks.json")" = "1" ] \
  || fail "expected one Cursor beforeSubmitPrompt feedback hook"
assert_contains "$cursor_home/hooks.json" 'custom-cursor-prompt-hook'
assert_contains "$cursor_home/hooks.json" 'custom-native-cursor-hook'
[ "$(jq --arg cmd "$ROOT/bin/devkit-update --if-stale" '[.hooks.sessionStart[]? | select(.command == $cmd)] | length' "$cursor_home/hooks.json")" = "1" ] \
  || fail "expected one Cursor sessionStart auto-update hook"
[ ! -f "$cursor_home/hooks/hooks.json" ] || fail "legacy Cursor hooks remained active after migration"
[ "$(jq -r '.hooks.beforeSubmitPrompt[]? | select(.command | contains("jev-feedback.py")) | .command' "$cursor_home/hooks.json")" = "python3 '$ROOT/plugins/core/hooks/jev-feedback.py' prompt" ] \
  || fail "Cursor beforeSubmitPrompt feedback command does not point at this clone"
jq -e '.version == 1 and all(.hooks.preToolUse[]; has("command") and (has("hooks") | not))' "$cursor_home/hooks.json" >/dev/null \
  || fail "global Cursor hooks are not in native version 1 format"
[ "$(jq '[.hooks.UserPromptSubmit[]?.hooks[]? | select(.command | contains("skill-eval.sh"))] | length' "$claude_home/settings.json")" = "1" ] \
  || fail "expected one skill-eval hook"
assert_absent "$claude_home/output-styles/laconica.md"
assert_link "$claude_home/output-styles/senior.md" "$ROOT/plugins/core/output-styles/senior.md"
assert_absent "$claude_home/output-styles/laconica-ru.md"
[ "$(jq -r '.outputStyle' "$claude_home/settings.json")" = "Senior" ] \
  || fail "expected Senior default output style"

skill_eval_output=$(sh "$ROOT/plugins/core/hooks/skill-eval.sh" < /dev/null)
[[ "$skill_eval_output" == *"DEVKIT TURN GATE"* ]] \
  || fail "skill-eval hook did not emit the turn gate"
[[ "$skill_eval_output" != *"learning-capture-gate.md"* ]] \
  || fail "skill-eval hook must not inject routine learning-capture-gate reads"

first_claude_guidance=$(cksum < "$claude_home/CLAUDE.md")
first_codex_config=$(cksum < "$codex_home/config.toml")
codex_coder_link="$codex_home/skills/devkit-core--coder"
python3 - "$codex_coder_link" <<'PY'
import os
import sys

timestamp_ns = 946684800_000_000_000
os.utime(sys.argv[1], ns=(timestamp_ns, timestamp_ns), follow_symlinks=False)
PY
codex_coder_link_mtime=$(python3 -c 'import os, sys; print(os.lstat(sys.argv[1]).st_mtime_ns)' "$codex_coder_link")
jq '.outputStyle = "Laconica"' "$claude_home/settings.json" > "$claude_home/settings.json.tmp"
mv "$claude_home/settings.json.tmp" "$claude_home/settings.json"
HOME="$home" CODEX_HOME="$codex_home" CURSOR_HOME="$cursor_home" DEVKIT_HOME_DIR="$ROOT" \
  bash "$ROOT/bin/devkit-install" >/dev/null
[ "$codex_coder_link_mtime" = "$(python3 -c 'import os, sys; print(os.lstat(sys.argv[1]).st_mtime_ns)' "$codex_coder_link")" ] \
  || fail "global Codex core skill links were replaced during idempotent install"
[ "$first_claude_guidance" = "$(cksum < "$claude_home/CLAUDE.md")" ] || fail "global CLAUDE.md generation is not idempotent"
[ "$first_codex_config" = "$(cksum < "$codex_home/config.toml")" ] || fail "global Codex hook installation is not idempotent"
[ "$(jq '[.hooks.SessionEnd[]?.hooks[]? | select(.command | contains("jev-feedback.py"))] | length' "$claude_home/settings.json")" = "0" ] \
  || fail "removed feedback session-end hook reappeared"
[ "$(jq '[.hooks.UserPromptSubmit[]?.hooks[]? | select(.command | contains("skill-eval.sh"))] | length' "$claude_home/settings.json")" = "1" ] \
  || fail "skill-eval hook installation is not idempotent"
[ "$(jq -r '.outputStyle' "$claude_home/settings.json")" = "Senior" ] \
  || fail "previous devkit Laconica output style was not migrated to Senior"
jq '.outputStyle = "Explanatory"' "$claude_home/settings.json" > "$claude_home/settings.json.tmp"
mv "$claude_home/settings.json.tmp" "$claude_home/settings.json"
HOME="$home" CODEX_HOME="$codex_home" CURSOR_HOME="$cursor_home" DEVKIT_HOME_DIR="$ROOT" \
  bash "$ROOT/bin/devkit-install" >/dev/null
[ "$(jq -r '.outputStyle' "$claude_home/settings.json")" = "Explanatory" ] \
  || fail "explicit non-devkit output style was overwritten"

# Three installs have now run against this home. inject_cursor_edit_gates and the
# Claude hook injectors are all re-entrant by construction; assert that, or a
# regression duplicating an entry on every install goes unnoticed.
for cmd in dev-server-gate.sh peer-cli-gate.sh delivery-coord-gate.sh jev-feedback.py; do
  n=$(jq --arg c "$cmd" '
    [(.hooks.preToolUse[]?), (.hooks.beforeSubmitPrompt[]?)]
    | map(select(.command | contains($c)))
    | length
  ' "$cursor_home/hooks.json")
  [ "$n" = "1" ] || fail "expected 1 $cmd entry in Cursor hooks after three installs, found $n"
done
for retired in coder-gate.sh comment-gate.sh; do
  n=$(jq --arg c "$retired" '[.hooks.preToolUse[]? | select(.command | contains($c))] | length' "$cursor_home/hooks.json")
  [ "$n" = "0" ] || fail "retired $retired was still registered in Cursor hooks"
done
assert_contains "$cursor_home/hooks.json" 'custom-cursor-prompt-hook'
for event in UserPromptSubmit PreToolUse SessionStart Stop SessionEnd; do
  n=$(jq --arg e "$event" '[.hooks[$e][]?.hooks[]? | select(.command | test("devkit"))] | length' \
    "$claude_home/settings.json")
  dupes=$(jq --arg e "$event" '[.hooks[$e][]?.hooks[]?.command | select(test("devkit"))] | length - (unique | length)' \
    "$claude_home/settings.json")
  [ "$n" -gt 0 ] || fail "no devkit $event hook in settings.json"
  [ "$dupes" = "0" ] || fail "three installs left $dupes duplicate devkit $event hook(s)"
done
python3 - "$codex_home/config.toml" <<'PY'
from pathlib import Path
import sys
import tomllib

hooks = tomllib.loads(Path(sys.argv[1]).read_text())["hooks"]
for event in ("Stop", "Interrupt", "SessionEnd"):
    commands = [hook["command"] for group in hooks[event] for hook in group["hooks"]]
    cleanup_hooks = [hook for group in hooks[event] for hook in group["hooks"] if "browser-cleanup.py" in hook["command"]]
    assert len(cleanup_hooks) == 1, event
    expected_timeout = 5 if event == "Stop" else 3
    assert cleanup_hooks[0]["timeout"] == expected_timeout, (event, cleanup_hooks[0])
PY

project="$TMP_DIR/project"
mkdir -p "$project/.devkit" "$project/.codex/skills/custom-skill" "$project/.cursor/skills/custom-skill"
git -C "$project" init -q
printf '%s\n' 'project-local-entry' > "$project/.gitignore"
printf '%s\n' '{"version":1,"enabled":["devkit-laravel","devkit-vue","devkit-inertia","devkit-tailwind"]}' \
  > "$project/.devkit/toolkit.json"
ln -s "$ROOT/plugins/css/skills/css-expert" "$project/.codex/skills/devkit-css--css-expert"
ln -s "$ROOT/plugins/express/skills/architect" "$project/.codex/skills/devkit-express--architect"

clean_codex_home="$TMP_DIR/clean-codex-home"
mkdir -p "$clean_codex_home"
DEVKIT_PROJECT_ROOT="$project" HOME="$clean_codex_home" CODEX_HOME="$clean_codex_home/.codex" bash "$ROOT/adapters/codex/generate" >/dev/null

assert_contains "$project/.gitignore" 'project-local-entry'
# Exact-line count, not a substring: codex/generate runs three times against this
# project, so a regression in ensure_gitignore_entry's normalisation awk would append
# on every run and a presence check would still pass. '.codex/skills' also satisfies
# a substring match without the entry ever being written.
[ "$(grep -cxF '.codex/' "$project/.gitignore")" = "1" ] \
  || fail "expected exactly one '.codex/' line in .gitignore, found $(grep -cxF '.codex/' "$project/.gitignore")"

assert_absent "$project/.codex/skills/devkit-core--coder"
assert_link "$project/.codex/skills/devkit-frontend--pixel-build" "$ROOT/plugins/frontend/skills/pixel-build"
assert_link "$project/.codex/skills/devkit-laravel--architect" "$ROOT/plugins/laravel/skills/architect"
assert_link "$project/.codex/skills/devkit-css--css-expert" "$ROOT/plugins/css/skills/css-expert"
assert_absent "$project/.codex/skills/devkit-express--architect"
[ -d "$project/.codex/skills/custom-skill" ] || fail "custom skill directory was removed"
assert_contains "$project/AGENTS.md" '### devkit-core'
assert_contains "$project/AGENTS.md" '### devkit-frontend'
assert_contains "$project/AGENTS.md" '### devkit-vue'
assert_contains "$project/AGENTS.md" '### devkit-inertia'
assert_contains "$project/AGENTS.md" '### devkit-laravel'
assert_contains "$project/AGENTS.md" '### devkit-tailwind'
assert_contains "$project/AGENTS.md" '### devkit-css'
assert_contains "$project/AGENTS.md" 'plugins/core/conduct/overview.md'
assert_contains "$project/AGENTS.md" 'Codex loads `devkit-pair`'
assert_not_contains "$project/AGENTS.md" 'learning-capture-gate.md'
assert_not_contains "$project/AGENTS.md" 'Cursor invokes `/devkit-pair`'
assert_not_contains "$project/AGENTS.md" '{{DEVKIT_HOME}}'
assert_contains "$project/AGENTS.md" 'plugins/laravel/conduct/overview.md'
assert_not_contains "$project/AGENTS.md" 'plugins/core/conduct/docker-deployment.md'
assert_not_contains "$project/AGENTS.md" 'plugins/laravel/conduct/architecture.md'

clean_cursor_home="$TMP_DIR/clean-cursor-home"
mkdir -p "$clean_cursor_home"
DEVKIT_PROJECT_ROOT="$project" HOME="$clean_cursor_home" CURSOR_HOME="$clean_cursor_home/.cursor" bash "$ROOT/adapters/cursor/generate" >/dev/null
assert_absent "$project/.cursor/skills/devkit-coder"
assert_link "$project/.cursor/skills/devkit-pixel-build" "$ROOT/plugins/frontend/skills/pixel-build"
assert_link "$project/.cursor/skills/devkit-architect" "$ROOT/plugins/laravel/skills/architect"
for link in "$project"/.cursor/skills/*; do
  [ -L "$link" ] || continue
  declared=$(sed -n 's/^name:[[:space:]]*//p' "$link/SKILL.md" | head -1)
  [ "$(basename "$link")" = "$declared" ] || fail "Cursor project skill folder differs from frontmatter name: $link"
done
[ -d "$project/.cursor/skills/custom-skill" ] || fail "custom Cursor skill directory was removed"
assert_contains "$project/.cursor/rules/devkit-core.mdc" 'plugins/core/conduct/overview.md'
assert_contains "$project/.cursor/rules/devkit-core.mdc" 'Cursor invokes `/devkit-pair`'
assert_not_contains "$project/.cursor/rules/devkit-core.mdc" 'learning-capture-gate.md'
assert_not_contains "$project/.cursor/rules/devkit-core.mdc" '{{DEVKIT_HOME}}'
assert_contains "$project/.cursor/rules/devkit-laravel.mdc" 'plugins/laravel/conduct/overview.md'
assert_not_contains "$project/.cursor/rules/devkit-core.mdc" 'plugins/core/conduct/docker-deployment.md'
assert_not_contains "$project/.cursor/rules/devkit-laravel.mdc" 'plugins/laravel/conduct/architecture.md'

first_cursor_skills=$(skill_snapshot "$project/.cursor/skills")
first_cursor_core_rule=$(cksum < "$project/.cursor/rules/devkit-core.mdc")
DEVKIT_PROJECT_ROOT="$project" HOME="$clean_cursor_home" CURSOR_HOME="$clean_cursor_home/.cursor" bash "$ROOT/adapters/cursor/generate" >/dev/null
[ "$first_cursor_skills" = "$(skill_snapshot "$project/.cursor/skills")" ] || fail "Cursor skill regeneration is not idempotent"
[ "$first_cursor_core_rule" = "$(cksum < "$project/.cursor/rules/devkit-core.mdc")" ] || fail "Cursor rule regeneration is not idempotent"

# Deduplicate project devkit-core.mdc when current global policy is installed, and fall back when stale/removed
DEVKIT_PROJECT_ROOT="$project" HOME="$home" CURSOR_HOME="$cursor_home" bash "$ROOT/adapters/cursor/generate" >/dev/null
assert_not_contains "$project/.cursor/rules/devkit-core.mdc" 'Activate the smallest relevant skill set'
assert_contains "$project/.cursor/rules/devkit-core.mdc" 'plugins/core/conduct/overview.md'
printf '\n# stale edit\n' >> "$cursor_home/rules/devkit-skill-policy.mdc"
DEVKIT_PROJECT_ROOT="$project" HOME="$home" CURSOR_HOME="$cursor_home" bash "$ROOT/adapters/cursor/generate" >/dev/null
assert_contains "$project/.cursor/rules/devkit-core.mdc" 'Activate the smallest relevant skill set'
rm -f "$cursor_home/rules/devkit-skill-policy.mdc"
DEVKIT_PROJECT_ROOT="$project" HOME="$home" CURSOR_HOME="$cursor_home" bash "$ROOT/adapters/cursor/generate" >/dev/null
assert_contains "$project/.cursor/rules/devkit-core.mdc" 'Activate the smallest relevant skill set'

first_skills=$(skill_snapshot "$project/.codex/skills")
first_agents=$(cksum < "$project/AGENTS.md")
DEVKIT_PROJECT_ROOT="$project" HOME="$clean_codex_home" CODEX_HOME="$clean_codex_home/.codex" bash "$ROOT/adapters/codex/generate" >/dev/null
[ "$first_skills" = "$(skill_snapshot "$project/.codex/skills")" ] || fail "skill regeneration is not idempotent"
[ "$first_agents" = "$(cksum < "$project/AGENTS.md")" ] || fail "AGENTS.md regeneration is not idempotent"

# Deduplicate project AGENTS.md when current global ~/.codex/AGENTS.md policy is installed, and fall back when stale/removed
DEVKIT_PROJECT_ROOT="$project" HOME="$home" CODEX_HOME="$codex_home" bash "$ROOT/adapters/codex/generate" >/dev/null
assert_not_contains "$project/AGENTS.md" 'Activate the smallest relevant skill set'
assert_contains "$project/AGENTS.md" 'plugins/core/conduct/overview.md'
python3 - "$codex_home/AGENTS.md" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
p.write_text(p.read_text().replace("<!-- devkit-skill-policy:end -->", "- stale line\n<!-- devkit-skill-policy:end -->", 1))
PY
DEVKIT_PROJECT_ROOT="$project" HOME="$home" CODEX_HOME="$codex_home" bash "$ROOT/adapters/codex/generate" >/dev/null
assert_contains "$project/AGENTS.md" 'Activate the smallest relevant skill set'
rm -f "$codex_home/AGENTS.md"
DEVKIT_PROJECT_ROOT="$project" HOME="$home" CODEX_HOME="$codex_home" bash "$ROOT/adapters/codex/generate" >/dev/null
assert_contains "$project/AGENTS.md" 'Activate the smallest relevant skill set'

printf '%s\n' '{"version":1,"enabled":["devkit-css"]}' > "$project/.devkit/toolkit.json"
DEVKIT_PROJECT_ROOT="$project" bash "$ROOT/adapters/codex/generate" >/dev/null
DEVKIT_PROJECT_ROOT="$project" bash "$ROOT/adapters/cursor/generate" >/dev/null

assert_link "$project/.codex/skills/devkit-css--css-expert" "$ROOT/plugins/css/skills/css-expert"
assert_absent "$project/.codex/skills/devkit-frontend--pixel-build"
assert_absent "$project/.codex/skills/devkit-laravel--architect"
assert_contains "$project/AGENTS.md" '### devkit-css'
assert_not_contains "$project/AGENTS.md" '### devkit-laravel'
[ -d "$project/.codex/skills/custom-skill" ] || fail "custom skill directory was removed"
assert_link "$project/.cursor/skills/css-expert" "$ROOT/plugins/css/skills/css-expert"
assert_absent "$project/.cursor/skills/devkit-pixel-build"
assert_absent "$project/.cursor/skills/devkit-architect"
[ -d "$project/.cursor/skills/custom-skill" ] || fail "custom Cursor skill directory was removed"
assert_contains "$project/.cursor/rules/devkit-core.mdc" 'plugins/core/conduct/overview.md'
assert_contains "$project/.cursor/rules/devkit-css.mdc" 'plugins/css/conduct/overview.md'
for disabled_rule in frontend inertia laravel tailwind vue; do
  assert_absent "$project/.cursor/rules/devkit-${disabled_rule}.mdc"
done

collision_project="$TMP_DIR/collision-project"
mkdir -p "$collision_project/.devkit" \
  "$collision_project/.codex/skills/devkit-css--css-expert" \
  "$collision_project/.cursor/skills/css-expert"
printf '%s\n' '{"version":1,"enabled":["devkit-css"]}' > "$collision_project/.devkit/toolkit.json"
if DEVKIT_PROJECT_ROOT="$collision_project" bash "$ROOT/adapters/codex/generate" >/dev/null 2>&1; then
  fail "Codex adapter accepted an occupied enabled-skill destination"
fi
if DEVKIT_PROJECT_ROOT="$collision_project" bash "$ROOT/adapters/cursor/generate" >/dev/null 2>&1; then
  fail "Cursor adapter accepted an occupied enabled-skill destination"
fi
[ -d "$collision_project/.codex/skills/devkit-css--css-expert" ] \
  || fail "Codex collision path was mutated"
[ -d "$collision_project/.cursor/skills/css-expert" ] \
  || fail "Cursor collision path was mutated"

own_env_home="$TMP_DIR/own-env-home"
mkdir -p "$own_env_home/.codex" "$own_env_home/.claude"
printf '%s\n' '[shell_environment_policy]' 'set = { EDITOR = "vim" }' > "$own_env_home/.codex/config.toml"
own_env_output=$(HOME="$own_env_home" CODEX_HOME="$own_env_home/.codex" CURSOR_HOME="$own_env_home/.cursor" DEVKIT_HOME_DIR="$ROOT" \
  bash "$ROOT/bin/devkit-install")
python3 -c 'import sys, tomllib; tomllib.load(open(sys.argv[1], "rb"))' "$own_env_home/.codex/config.toml" \
  || fail "installer broke a Codex config that owns shell_environment_policy.set"
assert_contains "$own_env_home/.codex/config.toml" 'set = { EDITOR = "vim" }'
[[ "$own_env_output" == *"add DEVKIT_HOME"* ]] || fail "installer did not report the skipped Codex DEVKIT_HOME"

canonical_config="$TMP_DIR/canonical-projects.json"
printf '%s\n' '{"canonical_dev_servers":true}' > "$canonical_config"
for stage in opted-in missing opted-out; do
  case "$stage" in
    missing) rm "$canonical_config" ;;
    opted-out) printf '%s\n' '{"canonical_dev_servers":false}' > "$canonical_config" ;;
  esac
  HOME="$home" CODEX_HOME="$codex_home" CURSOR_HOME="$cursor_home" DEVKIT_HOME_DIR="$ROOT" DEVKIT_PROJECTS_CONFIG="$canonical_config" \
    bash "$ROOT/bin/devkit-install" > "$TMP_DIR/canonical-install.out" 2>&1 \
    || fail "canonical global reinstall failed at $stage"
  required=$(jq -r '[.hooks.PreToolUse[]?.hooks[]? | select(.command | contains("dev-server-gate.sh")) | .command | contains("--require-config")] | any' "$claude_home/settings.json")
  if [ "$stage" = opted-out ]; then
    [ "$required" = false ] || fail "global installer did not clear opt-out"
    python3 - "$codex_home/config.toml" "$cursor_home/hooks.json" <<'PY'
import json
import shlex
import sys
import tomllib
from pathlib import Path

codex = tomllib.loads(Path(sys.argv[1]).read_text())
cursor = json.loads(Path(sys.argv[2]).read_text())
commands = {
    "Codex": [hook["command"] for group in codex["hooks"]["PreToolUse"] for hook in group["hooks"]],
    "Cursor": [hook["command"] for hook in cursor["hooks"]["preToolUse"]],
}
for harness, values in commands.items():
    gates = [parts for value in values if len(parts := shlex.split(value)) > 1 and Path(parts[1]).name == "dev-server-gate.sh"]
    assert len(gates) == 1, f"expected one {harness} dev-server gate"
    assert "--require-config" not in gates[0], f"{harness} retained opt-in after opt-out"
PY
  else
    [ "$required" = true ] || fail "global installer lost opt-in at $stage"
    assert_contains "$codex_home/config.toml" '--require-config'
    assert_contains "$cursor_home/hooks.json" '--require-config'
  fi
done

ROOT="$ROOT" python3 - <<'PY'
import errno
import io
import os
import tempfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

root = Path(os.environ["ROOT"])
installer = (root / "bin/devkit-install").read_text()
section = installer.split("# --- Codex defaults + PreToolUse hooks", 1)[1]
source = section.split("python3 - <<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
with tempfile.TemporaryDirectory() as temporary:
    config = Path(temporary) / "config.toml"
    environment = {
        "CODEX_CONFIG_FILE": str(config),
        "CODEX_LEGACY_HOOKS_FILE": str(Path(temporary) / "hooks.json"),
        "CODEX_DEVKIT_HOME": str(root),
        **{f"CODEX_{name}_CMD": "test-command" for name in (
            "CODER_GATE", "COMMENT_GATE", "PEER_CLI_GATE", "SERVER_GATE", "DELIVERY_GATE", "PAIR_PROMPT", "FEEDBACK", "BROWSER_CLEANUP",
        )},
    }
    with patch.dict(os.environ, environment), redirect_stdout(io.StringIO()):
        exec(source, {})
    current = config.read_text()
    write_text = Path.write_text

    def readonly_write(path, *args, **kwargs):
        if path == config:
            raise OSError(errno.EROFS, "Read-only file system")
        return write_text(path, *args, **kwargs)

    for initial, expected in (("", 1), (current, 0)):
        config.write_text(initial)
        with patch.dict(os.environ, environment), redirect_stdout(io.StringIO()), \
                patch.object(Path, "replace", side_effect=OSError(errno.EBUSY, "Mount target")), \
                patch.object(Path, "write_text", readonly_write):
            try:
                exec(source, {})
            except SystemExit as error:
                code = error.code if isinstance(error.code, int) else 1
                if expected:
                    assert "owning host" in str(error.code), error.code
            else:
                code = 0
        assert code == expected, f"readonly config: expected exit {expected}, got {code}"
        assert config.read_text() == initial
        assert not config.with_name("config.toml.devkit.tmp").exists()
print("read-only Codex config checks passed")
PY

# Round-trip test: regex alternation in matcher (Write|Edit|MultiEdit) + shell pipe in command
pipe_clone="$TMP_DIR/pipe-clone"
pipe_proj="$TMP_DIR/pipe-proj"
mkdir -p "$pipe_clone" "$pipe_proj/.devkit"
tar -cf - --exclude .git -C "$ROOT" . | tar -xf - -C "$pipe_clone"
mkdir -p "$pipe_clone/plugins/pipefix/conduct" "$pipe_clone/plugins/pipefix/hooks"
printf '# Pipefix\n' > "$pipe_clone/plugins/pipefix/conduct/overview.md"
jq -n '{name:"devkit-pipefix",version:"1.0.0",description:"pipe fixture",layer:"stack",defaultEnabled:false,dependencies:[],paths:{conduct:"./conduct",hooks:"./hooks/hooks.json"}}' \
  > "$pipe_clone/plugins/pipefix/plugin.json"
jq -n '{hooks:{PostToolUse:[{matcher:"Write|Edit|MultiEdit",hooks:[{type:"command",command:"printf '\''%s\\n'\'' ok | tee /tmp/lint.log"}]}]}}' \
  > "$pipe_clone/plugins/pipefix/hooks/hooks.json"
git -C "$pipe_proj" init -q
printf '%s\n' '{"version":1,"enabled":["devkit-nuxt","devkit-pipefix"]}' > "$pipe_proj/.devkit/toolkit.json"
DEVKIT_PROJECT_ROOT="$pipe_proj" HOME="$clean_codex_home" CODEX_HOME="$clean_codex_home/.codex" \
  bash "$pipe_clone/adapters/codex/generate" >/dev/null
assert_contains "$pipe_proj/AGENTS.md" '**PostToolUse** (when tool matches `Write|Edit|MultiEdit`):'
assert_contains "$pipe_proj/AGENTS.md" '- `pnpm run --if-present lint --quiet`'
assert_contains "$pipe_proj/AGENTS.md" "- \`printf '%s\\n' ok | tee /tmp/lint.log\`"
assert_not_contains "$pipe_proj/AGENTS.md" 'Edit|MultiEdit|pnpm'

# Narrow <-> full profile reconciliation preserves user symlinks AND separate-fork symlinks,
# filters core subagents consistently, and keeps read-only estimate auto-invocable.
profile_home="$TMP_DIR/profile-home"
other_fork="$TMP_DIR/other-fork/plugins/core/skills/dialectic"
offline_fork="$TMP_DIR/offline-fork/plugins/core/skills/offline-skill"
named_fork="$TMP_DIR/other/agentic-devkit/plugins/core/skills/fork-only"
named_fork_pdf="$TMP_DIR/other/agentic-devkit/plugins/core/skills/pdf"
mkdir -p "$other_fork" "$named_fork" "$named_fork_pdf" "$profile_home/.claude/skills" "$profile_home/.codex/skills" "$profile_home/.cursor/skills" "$profile_home/.agents/skills"
printf -- '---\nname: devkit-dialectic\ndescription: user fork dialectic\n---\n' > "$other_fork/SKILL.md"
printf -- '---\nname: devkit-fork-only\ndescription: user fork-only skill\n---\n' > "$named_fork/SKILL.md"
printf -- '---\nname: devkit-pdf\ndescription: user fork pdf skill\n---\n' > "$named_fork_pdf/SKILL.md"
ln -s "$ROOT/plugins/core/skills/coder" "$profile_home/.codex/skills/user-kept"
ln -s "$ROOT/plugins/core/skills/coder" "$profile_home/.agents/skills/user-kept"
ln -s "$other_fork" "$profile_home/.claude/skills/devkit-core--dialectic"
ln -s "$other_fork" "$profile_home/.codex/skills/devkit-core--dialectic"
ln -s "$other_fork" "$profile_home/.cursor/skills/devkit-dialectic"
ln -s "$other_fork" "$profile_home/.agents/skills/devkit-dialectic"
ln -s "$offline_fork" "$profile_home/.codex/skills/devkit-core--offline-skill"
ln -s "$offline_fork" "$profile_home/.agents/skills/devkit-offline-skill"
ln -s "$named_fork" "$profile_home/.claude/skills/devkit-core--fork-only"
ln -s "$named_fork" "$profile_home/.codex/skills/devkit-core--fork-only"
ln -s "$named_fork" "$profile_home/.cursor/skills/devkit-fork-only"
ln -s "$named_fork" "$profile_home/.agents/skills/devkit-fork-only"
ln -s "$named_fork_pdf" "$profile_home/.claude/skills/devkit-core--pdf"
ln -s "$named_fork_pdf" "$profile_home/.codex/skills/devkit-core--pdf"
ln -s "$named_fork_pdf" "$profile_home/.cursor/skills/devkit-pdf"
ln -s "$named_fork_pdf" "$profile_home/.agents/skills/devkit-pdf"
ln -s "$named_fork" "$profile_home/.cursor/skills/my-custom-fork"
ln -s "$named_fork" "$profile_home/.agents/skills/my-custom-fork"

HOME="$profile_home" CODEX_HOME="$profile_home/.codex" CURSOR_HOME="$profile_home/.cursor" AGY_HOME="$profile_home/.agents" DEVKIT_HOME_DIR="$ROOT" \
  bash "$ROOT/bin/devkit-install" --profile=full >/dev/null
assert_link "$profile_home/.codex/skills/devkit-core--review" "$ROOT/plugins/core/skills/review"
assert_link "$profile_home/.codex/skills/devkit-core--estimate" "$ROOT/plugins/core/skills/estimate"
assert_link "$profile_home/.codex/skills/devkit-core--office-docs" "$ROOT/plugins/core/skills/office-docs"
assert_link "$profile_home/.agents/skills/devkit-office-docs" "$ROOT/plugins/core/skills/office-docs"
assert_link "$profile_home/.claude/skills/devkit-core--pdf" "$named_fork_pdf"
assert_link "$profile_home/.codex/skills/devkit-core--pdf" "$named_fork_pdf"
assert_link "$profile_home/.cursor/skills/devkit-pdf" "$named_fork_pdf"
assert_link "$profile_home/.agents/skills/devkit-pdf" "$named_fork_pdf"
assert_link "$profile_home/.codex/skills/devkit-core--dialectic" "$other_fork"
assert_link "$profile_home/.agents/skills/devkit-dialectic" "$other_fork"
assert_link "$profile_home/.cursor/skills/devkit-dialectic" "$other_fork"
assert_link "$profile_home/.claude/skills/devkit-core--dialectic" "$other_fork"
[ -f "$profile_home/.claude/agents/devkit-mine.md" ] || fail "full profile must generate devkit-mine subagent"
[ -f "$profile_home/.claude/agents/devkit-verify.md" ] || fail "full profile must generate devkit-verify subagent"

HOME="$profile_home" CODEX_HOME="$profile_home/.codex" CURSOR_HOME="$profile_home/.cursor" AGY_HOME="$profile_home/.agents" DEVKIT_HOME_DIR="$ROOT" \
  bash "$ROOT/bin/devkit-install" --profile=narrow >/dev/null
assert_link "$profile_home/.codex/skills/devkit-core--review" "$ROOT/plugins/core/skills/review"
assert_link "$profile_home/.agents/skills/devkit-review" "$ROOT/plugins/core/skills/review"
assert_link "$profile_home/.codex/skills/devkit-core--estimate" "$ROOT/plugins/core/skills/estimate"
assert_link "$profile_home/.agents/skills/devkit-estimate" "$ROOT/plugins/core/skills/estimate"
assert_link "$profile_home/.codex/skills/devkit-core--office-docs" "$ROOT/plugins/core/skills/office-docs"
assert_link "$profile_home/.agents/skills/devkit-office-docs" "$ROOT/plugins/core/skills/office-docs"
assert_link "$profile_home/.claude/skills/devkit-core--pdf" "$named_fork_pdf"
assert_link "$profile_home/.codex/skills/devkit-core--pdf" "$named_fork_pdf"
assert_link "$profile_home/.cursor/skills/devkit-pdf" "$named_fork_pdf"
assert_link "$profile_home/.agents/skills/devkit-pdf" "$named_fork_pdf"
assert_absent "$profile_home/.codex/skills/devkit-core--crosscheck"
assert_absent "$profile_home/.agents/skills/devkit-crosscheck"
assert_link "$profile_home/.claude/skills/devkit-core--dialectic" "$other_fork"
assert_link "$profile_home/.codex/skills/devkit-core--dialectic" "$other_fork"
assert_link "$profile_home/.cursor/skills/devkit-dialectic" "$other_fork"
assert_link "$profile_home/.agents/skills/devkit-dialectic" "$other_fork"
assert_link "$profile_home/.claude/skills/devkit-core--fork-only" "$named_fork"
assert_link "$profile_home/.codex/skills/devkit-core--fork-only" "$named_fork"
assert_link "$profile_home/.cursor/skills/devkit-fork-only" "$named_fork"
assert_link "$profile_home/.agents/skills/devkit-fork-only" "$named_fork"
assert_link "$profile_home/.cursor/skills/my-custom-fork" "$named_fork"
assert_link "$profile_home/.agents/skills/my-custom-fork" "$named_fork"
assert_link "$profile_home/.codex/skills/devkit-core--offline-skill" "$offline_fork"
assert_link "$profile_home/.agents/skills/devkit-offline-skill" "$offline_fork"
assert_link "$profile_home/.codex/skills/user-kept" "$ROOT/plugins/core/skills/coder"
assert_link "$profile_home/.agents/skills/user-kept" "$ROOT/plugins/core/skills/coder"
assert_absent "$profile_home/.claude/agents/devkit-mine.md"
assert_absent "$profile_home/.claude/agents/devkit-test-case-creator.md"
assert_absent "$profile_home/.cursor/agents/devkit-mine.md"
[ -f "$profile_home/.claude/agents/devkit-verify.md" ] || fail "narrow profile lost devkit-verify subagent"
[ -f "$profile_home/.claude/agents/devkit-plan-reviewer.md" ] || fail "narrow profile lost devkit-plan-reviewer subagent"

HOME="$profile_home" CODEX_HOME="$profile_home/.codex" CURSOR_HOME="$profile_home/.cursor" AGY_HOME="$profile_home/.agents" DEVKIT_HOME_DIR="$ROOT" \
  bash "$ROOT/bin/devkit-install" --profile=full >/dev/null
assert_link "$profile_home/.codex/skills/devkit-core--crosscheck" "$ROOT/plugins/core/skills/crosscheck"
assert_link "$profile_home/.agents/skills/devkit-crosscheck" "$ROOT/plugins/core/skills/crosscheck"
assert_link "$profile_home/.codex/skills/devkit-core--dialectic" "$other_fork"
[ -f "$profile_home/.claude/agents/devkit-mine.md" ] || fail "full profile did not restore devkit-mine subagent"

# Preflight: stale read-only ~/.codex/config.toml aborts BEFORE mutating Claude/Cursor/Agy/Codex skills
ro_home="$TMP_DIR/ro-preflight-home"
mkdir -p "$ro_home/.codex"
printf '# devkit-hooks:start\n# stale hooks\n# devkit-hooks:end\n' > "$ro_home/.codex/config.toml"
chmod 444 "$ro_home/.codex/config.toml"
set +e
ro_out=$(HOME="$ro_home" CODEX_HOME="$ro_home/.codex" CURSOR_HOME="$ro_home/.cursor" AGY_HOME="$ro_home/.agents" DEVKIT_HOME_DIR="$ROOT" \
  bash "$ROOT/bin/devkit-install" 2>&1)
ro_rc=$?
set -e
chmod 644 "$ro_home/.codex/config.toml"
[ "$ro_rc" -ne 0 ] || fail "stale read-only Codex config must abort devkit-install"
printf '%s\n' "$ro_out" | grep -Fq "owning host" || fail "stale read-only Codex preflight error missing guidance: $ro_out"
[ ! -e "$ro_home/.claude" ] || fail "preflight failure still mutated ~/.claude"
[ ! -e "$ro_home/.cursor" ] || fail "preflight failure still mutated ~/.cursor"
[ ! -e "$ro_home/.agents" ] || fail "preflight failure still mutated ~/.agents"
[ ! -e "$ro_home/.codex/skills" ] || fail "preflight failure still mutated ~/.codex/skills"

echo "codex adapter tests passed"
