#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP_DIR=$(mktemp -d)
trap 'rm -rf "$TMP_DIR"' EXIT

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

make_project() {
  local project="$1" plugin="$2"
  mkdir -p "$project/.devkit"
  git -C "$project" init -q
  printf '{"version":1,"enabled":["%s"]}\n' "$plugin" > "$project/.devkit/toolkit.json"
}

generate() {
  local adapter="$1" project="$2"
  DEVKIT_PROJECT_ROOT="$project" bash "$ROOT/adapters/$adapter/generate" \
    > "$TMP_DIR/$adapter.log" 2>&1 \
    || fail "$adapter generation failed: $(tail -3 "$TMP_DIR/$adapter.log")"
}

frontend="$TMP_DIR/frontend"
backend="$TMP_DIR/backend"
mkdir -p "$frontend" "$backend"
make_project "$frontend" devkit-nextjs
make_project "$backend" devkit-laravel

frontend_plugins=$(bash "$ROOT/bin/devkit-resolve" --project="$frontend") \
  || fail "frontend plugin resolution failed"
printf '%s\n' "$frontend_plugins" | grep -qx devkit-css \
  || fail "frontend stack did not resolve devkit-css"
backend_plugins=$(bash "$ROOT/bin/devkit-resolve" --project="$backend") \
  || fail "backend plugin resolution failed"
if printf '%s\n' "$backend_plugins" | grep -qx devkit-css; then
  fail "backend-only project resolved devkit-css"
fi

specialist_refs=(css-a11y css-animate css-audit css-debug css-layout css-refactor css-responsive css-theme)
for ref in "${specialist_refs[@]}"; do
  ref_file="$ROOT/plugins/css/skills/css-expert/references/$ref.md"
  [ -f "$ref_file" ] || fail "missing CSS specialist reference: $ref_file"
  grep -Fq "./references/$ref.md" "$ROOT/plugins/css/skills/css-expert/SKILL.md" \
    || fail "css-expert/SKILL.md does not route to ./references/$ref.md"
  if grep -Fq '../css-expert/references/' "$ref_file"; then
    fail "$ref_file still carries stale ../css-expert/references/ relative link"
  fi
  [ ! -d "$ROOT/plugins/css/skills/$ref" ] \
    || fail "retired standalone CSS skill directory still exists: $ref"
done

expert_policy="$ROOT/plugins/css/skills/css-expert/agents/openai.yaml"
if [ -f "$expert_policy" ]; then
  python3 - "$expert_policy" <<'PY' || fail "css-expert must remain implicitly invocable"
import sys, yaml
with open(sys.argv[1], encoding="utf-8") as f:
    data = yaml.safe_load(f)
assert data.get("policy", {}).get("allow_implicit_invocation", True) is True, data
PY
fi
if grep -Fqx 'disable-model-invocation: true' "$ROOT/plugins/css/skills/css-expert/SKILL.md"; then
  fail "css-expert must remain implicitly invocable in Claude and Cursor"
fi

# Seed retired managed links (dangling after consolidation) AND live foreign-fork links
# across all five project adapters before regeneration to prove stale managed links are
# reaped (! -L) while live user forks survive.
foreign_css="$TMP_DIR/other/agentic-devkit/plugins/css/skills/css-a11y"
mkdir -p "$foreign_css" \
  "$frontend/.claude/skills" "$frontend/.cursor/skills" "$frontend/.codex/skills" \
  "$frontend/.agents/skills" "$frontend/.qwen/skills"
printf -- '---\nname: css-a11y\ndescription: user fork css-a11y\n---\n' > "$foreign_css/SKILL.md"
ln -s "$ROOT/plugins/css/skills/css-a11y" "$frontend/.claude/skills/devkit-css--css-a11y"
ln -s "$ROOT/plugins/css/skills/css-a11y" "$frontend/.cursor/skills/css-a11y"
ln -s "$ROOT/plugins/css/skills/css-a11y" "$frontend/.codex/skills/devkit-css--css-a11y"
ln -s "$ROOT/plugins/css/skills/css-a11y" "$frontend/.agents/skills/css-a11y"
ln -s "$ROOT/plugins/css/skills/css-a11y" "$frontend/.qwen/skills/css-a11y"
ln -s "$foreign_css" "$frontend/.claude/skills/devkit-css--css-audit"
ln -s "$foreign_css" "$frontend/.cursor/skills/devkit-css--css-audit"
ln -s "$foreign_css" "$frontend/.codex/skills/devkit-css--css-audit"
ln -s "$foreign_css" "$frontend/.agents/skills/devkit-css--css-audit"
ln -s "$foreign_css" "$frontend/.qwen/skills/devkit-css--css-audit"
# Seed custom user aliases pointing into TOOLKIT_ROOT under non-managed names in
# Claude/Codex (which own only devkit-*--* basenames): must survive regeneration.
for dir in "$frontend/.claude/skills" "$frontend/.codex/skills"; do
  ln -s "$ROOT/plugins/core/skills/review" "$dir/my-review"
done

for adapter in claude cursor codex agy qwen; do
  generate "$adapter" "$frontend"
done

[ -L "$frontend/.claude/skills/devkit-css--css-expert" ] \
  || fail "Claude did not register css-expert as a direct linked skill"
[ -L "$frontend/.cursor/skills/css-expert" ] \
  || fail "Cursor did not register css-expert as a direct linked skill"
[ -L "$frontend/.codex/skills/devkit-css--css-expert" ] \
  || fail "Codex did not register css-expert as a direct linked skill"
[ -L "$frontend/.agents/skills/css-expert" ] \
  || fail "Agy did not register css-expert as a direct linked skill"
[ -L "$frontend/.qwen/skills/css-expert" ] \
  || fail "Qwen did not register css-expert as a direct linked skill"
for linked in \
  "$frontend/.claude/skills/devkit-css--css-expert" \
  "$frontend/.cursor/skills/css-expert" \
  "$frontend/.codex/skills/devkit-css--css-expert" \
  "$frontend/.agents/skills/css-expert" \
  "$frontend/.qwen/skills/css-expert"; do
  target=$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$linked")
  expected=$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' \
    "$ROOT/plugins/css/skills/css-expert")
  [ "$target" = "$expected" ] || fail "$linked does not point directly to its source skill"
  for ref in "${specialist_refs[@]}"; do
    [ -f "$linked/references/$ref.md" ] || fail "$linked cannot resolve references/$ref.md"
  done
done
for ref in "${specialist_refs[@]}"; do
  for stale in \
    "$frontend/.claude/skills/devkit-css--$ref" \
    "$frontend/.cursor/skills/$ref" \
    "$frontend/.codex/skills/devkit-css--$ref" \
    "$frontend/.agents/skills/$ref" \
    "$frontend/.qwen/skills/$ref"; do
    if [ "$ref" = "css-audit" ] && [[ "$stale" == *"/devkit-css--css-audit" ]]; then
      continue
    fi
    [ ! -e "$stale" ] && [ ! -L "$stale" ] || fail "retired CSS sub-skill link survived: $stale"
  done
done
for kept in \
  "$frontend/.claude/skills/devkit-css--css-audit" \
  "$frontend/.cursor/skills/devkit-css--css-audit" \
  "$frontend/.codex/skills/devkit-css--css-audit" \
  "$frontend/.agents/skills/devkit-css--css-audit" \
  "$frontend/.qwen/skills/devkit-css--css-audit"; do
  [ -L "$kept" ] && [ "$(readlink "$kept")" = "$foreign_css" ] \
    || fail "project adapter unlinked live foreign CSS fork: $kept"
done
for alias_link in \
  "$frontend/.claude/skills/my-review" \
  "$frontend/.codex/skills/my-review"; do
  [ -L "$alias_link" ] && [ "$(readlink "$alias_link")" = "$ROOT/plugins/core/skills/review" ] \
    || fail "project adapter unlinked custom user alias: $alias_link"
done

# Active foreign-fork collision on an enabled destination (css-expert) must fail BEFORE
# reaping any sibling stale link and must NEVER write inside the foreign fork directory.
collide="$TMP_DIR/collide-foreign"
foreign_expert="$TMP_DIR/other-fork/css-expert"
mkdir -p "$collide" "$foreign_expert" \
  "$collide/.claude/skills" "$collide/.cursor/skills" "$collide/.codex/skills" \
  "$collide/.agents/skills" "$collide/.qwen/skills"
make_project "$collide" devkit-css
printf -- '---\nname: css-expert\ndescription: user fork expert\n---\n' > "$foreign_expert/SKILL.md"
ln -s "$foreign_expert" "$collide/.claude/skills/devkit-css--css-expert"
ln -s "$foreign_expert" "$collide/.codex/skills/devkit-css--css-expert"
ln -s "$foreign_expert" "$collide/.cursor/skills/css-expert"
ln -s "$foreign_expert" "$collide/.agents/skills/css-expert"
ln -s "$foreign_expert" "$collide/.qwen/skills/css-expert"
ln -s "$ROOT/plugins/css/skills/css-a11y" "$collide/.claude/skills/devkit-css--css-a11y"
ln -s "$ROOT/plugins/css/skills/css-a11y" "$collide/.codex/skills/devkit-css--css-a11y"
ln -s "$ROOT/plugins/css/skills/css-a11y" "$collide/.cursor/skills/css-a11y"
ln -s "$ROOT/plugins/css/skills/css-a11y" "$collide/.agents/skills/css-a11y"
ln -s "$ROOT/plugins/css/skills/css-a11y" "$collide/.qwen/skills/css-a11y"
for adapter in claude codex cursor agy qwen; do
  if DEVKIT_PROJECT_ROOT="$collide" bash "$ROOT/adapters/$adapter/generate" >/dev/null 2>&1; then
    fail "$adapter accepted active foreign-fork collision on css-expert"
  fi
done
[ ! -e "$foreign_expert/css-expert" ] && [ ! -L "$foreign_expert/css-expert" ] \
  || fail "adapter wrote nested symlink inside live foreign fork directory"
for intact in \
  "$collide/.claude/skills/devkit-css--css-a11y" \
  "$collide/.codex/skills/devkit-css--css-a11y" \
  "$collide/.cursor/skills/css-a11y" \
  "$collide/.agents/skills/css-a11y" \
  "$collide/.qwen/skills/css-a11y"; do
  [ -L "$intact" ] || fail "preflight failure performed partial cleanup on $intact"
done

css_rule="$frontend/.cursor/rules/devkit-css.mdc"
[ -f "$css_rule" ] || fail "frontend Cursor project has no CSS rule"
globs=$(sed -n 's/^globs:[[:space:]]*//p' "$css_rule" | head -1)
for extension in css scss sass less vue tsx jsx html; do
  printf '%s\n' "$globs" | jq -e --arg extension "$extension" \
    'index("**/*." + $extension) != null' >/dev/null \
    || fail "CSS rule does not cover .$extension files: $globs"
done
for extension in ts js; do
  printf '%s\n' "$globs" | jq -e --arg extension "$extension" \
    'index("**/*." + $extension) == null' >/dev/null \
    || fail "CSS rule activates for every .$extension file: $globs"
done

css_body_marker=$(awk 'BEGIN { frontmatter = 0; closed = 0 }
  /^---$/ { if (!frontmatter) frontmatter = 1; else if (!closed) closed = 1; next }
  closed && NF { print; exit }' "$ROOT/plugins/css/skills/css-expert/SKILL.md")
[ -n "$css_body_marker" ] || fail "CSS expert has no body marker"
if grep -Fq "$css_body_marker" "$frontend/AGENTS.md" "$css_rule"; then
  fail "generated discovery indexes contain the CSS skill body"
fi

for adapter in claude cursor codex; do
  generate "$adapter" "$backend"
done
for target in \
  "$backend/.claude/skills/devkit-css--css-expert" \
  "$backend/.cursor/skills/css-expert" \
  "$backend/.codex/skills/devkit-css--css-expert" \
  "$backend/.cursor/rules/devkit-css.mdc"; do
  [ ! -e "$target" ] && [ ! -L "$target" ] || fail "backend-only project received CSS discovery: $target"
done
if grep -Fq '### devkit-css' "$backend/AGENTS.md"; then
  fail "backend-only Codex index received CSS conduct"
fi

echo "css-routing: all assertions passed"
