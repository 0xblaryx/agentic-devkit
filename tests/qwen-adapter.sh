#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP_DIR=$(mktemp -d)
trap 'rm -rf "$TMP_DIR"' EXIT

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

HOME_DIR="$TMP_DIR/home"
QWEN_DIR="$HOME_DIR/.qwen"
mkdir -p "$QWEN_DIR"
cat > "$QWEN_DIR/settings.json" <<'JSON'
{
  "$version": 4,
  "tools": {
    "toolSearch": { "enabled": true, "threshold": 0 }
  },
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "custom",
        "hooks": [{ "type": "command", "command": "echo keep-me" }]
      }
    ]
  }
}
JSON

HOME="$HOME_DIR" DEVKIT_HOME_DIR="$ROOT" bash "$ROOT/bin/devkit-install" >/dev/null

# Global rule installed with Qwen-specific syntax and no other harness leaks
RULE="$QWEN_DIR/rules/devkit-skill-policy.md"
[ -f "$RULE" ] || fail "missing global Qwen skill policy rule"
grep -Fq '# devkit skill policy' "$RULE" || fail "missing sentinel in Qwen rule"
grep -Fq 'Invoke `skill` with `devkit-coder`' "$RULE" || fail "missing Qwen coder activation rule"
grep -Fq 'Invoke `skill` with `devkit-pair`' "$RULE" || fail "missing Qwen pair activation rule"
grep -Fq 'Invoke `skill` with `devkit-learn`' "$RULE" || fail "missing Qwen learn activation rule"
grep -Fq 'Skill(devkit-core--coder)' "$RULE" && fail "Claude syntax leaked into Qwen rule"
grep -Fq '{{ACTIVATE_' "$RULE" && fail "unexpanded placeholder in Qwen rule"

# Global pdf core skill linked into ~/.agents/skills (Qwen reads ~/.agents/skills)
[ -L "$HOME_DIR/.agents/skills/devkit-pdf" ] || fail "devkit-pdf not linked in ~/.agents/skills"

# Hooks merged cleanly without clobbering user settings or hooks, and idempotent
jq -e '.tools.toolSearch.enabled == true' "$QWEN_DIR/settings.json" >/dev/null \
  || fail "existing Qwen settings lost"
jq -e '[.hooks.PreToolUse[].hooks[].command | select(. == "echo keep-me")] | length == 1' "$QWEN_DIR/settings.json" >/dev/null \
  || fail "user PreToolUse hook lost"
jq -e '[.hooks.PreToolUse[].hooks[].command | select(contains("/adapters/qwen/hook.py"))] | length == 1' "$QWEN_DIR/settings.json" >/dev/null \
  || fail "devkit Qwen PreToolUse hook not installed"
jq -e '[.hooks.UserPromptSubmit[].hooks[].command | select(contains("/plugins/core/hooks/pair-prompt-gate.py"))] | length == 1' "$QWEN_DIR/settings.json" >/dev/null \
  || fail "devkit Qwen pair UserPromptSubmit hook not installed"
jq -e '[.hooks.UserPromptSubmit[].hooks[].command | select(contains("/plugins/core/hooks/jev-feedback.py"))] | length == 1' "$QWEN_DIR/settings.json" >/dev/null \
  || fail "devkit Qwen UserPromptSubmit hook not installed"

HOME="$HOME_DIR" DEVKIT_HOME_DIR="$ROOT" bash "$ROOT/bin/devkit-install" >/dev/null
jq -e '[.hooks.PreToolUse[].hooks[].command | select(contains("/adapters/qwen/hook.py"))] | length == 1' "$QWEN_DIR/settings.json" >/dev/null \
  || fail "Qwen hook install is not idempotent"

# User-authored rule is never overwritten
printf '# my own qwen rule\n' > "$RULE"
HOME="$HOME_DIR" DEVKIT_HOME_DIR="$ROOT" bash "$ROOT/bin/devkit-install" >/dev/null
grep -Fq '# my own qwen rule' "$RULE" || fail "user-authored Qwen rule was overwritten"

# Hook bridge behavior: deny edit before coder activation, allow after skill(devkit-coder)
SID="qwen-test-$$"
TMPDIR="$TMP_DIR" python3 - "$ROOT/adapters/qwen/hook.py" "$SID" <<'PY'
import json, subprocess, sys

hook, sid = sys.argv[1], sys.argv[2]

def run(payload):
    r = subprocess.run(["python3", hook], input=json.dumps(payload), capture_output=True, text=True, check=True)
    return json.loads(r.stdout) if r.stdout.strip() else {}

res = run({"session_id": sid, "tool_name": "edit", "tool_input": {"file_path": "/tmp/app.py", "new_string": "x = 1"}})
assert res.get("hookSpecificOutput", {}).get("permissionDecision") == "deny", f"expected deny before coder: {res}"

res = run({"session_id": sid, "tool_name": "notebook_edit", "tool_input": {"file_path": "/tmp/nb.ipynb", "new_source": "x = 1"}})
assert res.get("hookSpecificOutput", {}).get("permissionDecision") == "deny", f"expected notebook_edit deny before coder: {res}"

res = run({"session_id": sid, "tool_name": "skill", "tool_input": {"skill": "devkit-coder"}})
assert res == {}, f"expected allow on skill(devkit-coder): {res}"

res = run({"session_id": sid, "tool_name": "edit", "tool_input": {"file_path": "/tmp/app.py", "new_string": "x = 1"}})
assert res == {}, f"expected allow after coder activation: {res}"

res = run({"session_id": sid, "tool_name": "notebook_edit", "tool_input": {"file_path": "/tmp/nb.ipynb", "new_source": "x = 1"}})
assert res == {}, f"expected notebook_edit allow after coder activation: {res}"

res = run({"session_id": sid, "tool_name": "run_shell_command", "tool_input": {"command": "git status"}})
assert res == {}, f"expected allow on normal shell command: {res}"
PY

# Per-project adapter: stack skills, conditional paths: rules, .gitignore
PROJECT="$TMP_DIR/proj"
mkdir -p "$PROJECT/.devkit"
git -C "$PROJECT" init -q
printf '{"version": 1, "enabled": ["devkit-laravel", "devkit-vue"]}\n' > "$PROJECT/.devkit/toolkit.json"
DEVKIT_PROJECT_ROOT="$PROJECT" bash "$ROOT/bin/devkit-resolve" --adapter=qwen >/dev/null

[ -f "$PROJECT/.qwen/rules/devkit-core.md" ] || fail "missing project .qwen/rules/devkit-core.md"
[ -f "$PROJECT/.qwen/rules/devkit-laravel.md" ] || fail "missing project .qwen/rules/devkit-laravel.md"
grep -Fq 'paths:' "$PROJECT/.qwen/rules/devkit-laravel.md" || fail "stack rule missing conditional paths:"
grep -Fq '"**/*.php"' "$PROJECT/.qwen/rules/devkit-laravel.md" || fail "laravel rule missing php glob"
[ -L "$PROJECT/.qwen/skills/devkit-architect" ] || fail "laravel stack skill not linked in .qwen/skills"
grep -Fqx '.qwen/' "$PROJECT/.gitignore" || fail ".qwen/ not added to .gitignore"

# User-authored devkit-*.md rule must never be deleted on re-generate
printf '# my custom project rule\n' > "$PROJECT/.qwen/rules/devkit-custom.md"
DEVKIT_PROJECT_ROOT="$PROJECT" bash "$ROOT/bin/devkit-resolve" --adapter=qwen >/dev/null
grep -Fq '# my custom project rule' "$PROJECT/.qwen/rules/devkit-custom.md" \
  || fail "user-authored .qwen/rules/devkit-custom.md was deleted"

echo "qwen-adapter: all assertions passed"
