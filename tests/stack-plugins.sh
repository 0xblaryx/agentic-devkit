#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP_DIR=$(mktemp -d)
trap 'rm -rf "$TMP_DIR"' EXIT
PROJECT="$TMP_DIR/project"

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

mkdir -p "$PROJECT/.devkit"
git -C "$PROJECT" init -q
cp "$ROOT/examples/express-native-desktop.json" "$PROJECT/.devkit/toolkit.json"
bash "$ROOT/bin/devkit-resolve" --validate --project="$PROJECT" > "$TMP_DIR/validate.log" 2>&1 \
  || fail "stack schema validation failed: $(tail -3 "$TMP_DIR/validate.log")"
resolved=$(bash "$ROOT/bin/devkit-resolve" --project="$PROJECT")
for plugin in core frontend react drizzle express nextjs react-native electron tailwind css; do
  printf '%s\n' "$resolved" | grep -qx "devkit-$plugin" || fail "missing resolved $plugin"
done
[ "$(printf '%s\n' "$resolved" | wc -l | tr -d ' ')" = 10 ] || fail "unexpected resolved plugin set: $resolved"

generate() {
  DEVKIT_PROJECT_ROOT="$PROJECT" bash "$ROOT/adapters/$1/generate" > "$TMP_DIR/$1.log" 2>&1 \
    || fail "$1 generation failed: $(tail -3 "$TMP_DIR/$1.log")"
}

for adapter in claude cursor codex; do
  generate "$adapter"
done

for plugin in express react-native electron; do
  for workflow in architect reviewer-deep reviewer-business-logic tester; do
    skill="$ROOT/plugins/$plugin/skills/$workflow/SKILL.md"
    name=$(sed -n 's/^name: //p' "$skill" | head -1)
    for adapter in claude cursor; do
      agent="$PROJECT/.$adapter/agents/$name.md"
      [ -f "$agent" ] || fail "$adapter missing $name agent"
      if [ "$workflow" != tester ] && [ "$adapter" = cursor ]; then
        grep -Fq 'readonly: true' "$agent" || fail "$name lost read-only restriction"
      fi
    done
    [ -f "$PROJECT/.cursor/skills/$name/SKILL.md" ] || fail "Cursor missing $name skill"
    [ -f "$PROJECT/.codex/skills/devkit-$plugin--$workflow/SKILL.md" ] || fail "Codex missing $name skill"
  done
  grep -Fq '## Fast-review checklist' "$ROOT/plugins/$plugin/conduct/overview.md" \
    || fail "$plugin conduct/overview.md missing Fast-review checklist"
  [ ! -d "$ROOT/plugins/$plugin/skills/reviewer-fast" ] \
    || fail "$plugin still has retired reviewer-fast skill directory"
done

for workflow in design-critique pixel-build; do
  skill="$ROOT/plugins/frontend/skills/$workflow/SKILL.md"
  name=$(sed -n 's/^name: //p' "$skill" | head -1)
  [ -f "$PROJECT/.cursor/skills/$name/SKILL.md" ] || fail "Cursor missing shared $name"
  [ -f "$PROJECT/.codex/skills/devkit-frontend--$workflow/SKILL.md" ] || fail "Codex missing shared $name"
  if grep -Fq 'claudeSubagent: true' "$skill"; then
    [ -f "$PROJECT/.claude/agents/$name.md" ] || fail "Claude missing shared $name agent"
  else
    [ -f "$PROJECT/.claude/skills/devkit-frontend--$workflow/SKILL.md" ] || fail "Claude missing shared $name skill"
  fi
done
grep -Fq 'Guarded change mode' "$ROOT/plugins/frontend/skills/pixel-build/SKILL.md" \
  || fail "pixel-build missing folded guarded-change mode"
grep -Fq '## Motion review mode' "$ROOT/plugins/frontend/conduct/motion.md" \
  || fail "frontend motion.md missing folded motion-review mode"
grep -Fq '## Fast-review checklist' "$ROOT/plugins/frontend/conduct/overview.md" \
  || fail "frontend conduct/overview.md missing Fast-review checklist"

for plugin in react drizzle express react-native electron; do
  grep -Fq "plugins/$plugin/conduct" "$PROJECT/AGENTS.md" || fail "Codex missing $plugin conduct"
  rule="$PROJECT/.cursor/rules/devkit-$plugin.mdc"
  [ -f "$rule" ] || fail "Cursor missing $plugin rule"
  globs=$(sed -n 's/^globs:[[:space:]]*//p' "$rule" | head -1)
  case "$globs" in
    '' | '**/*' | '["**/*"]') fail "$plugin has no scoped glob" ;;
  esac
done

grep -Fq '"**/main.js"' "$PROJECT/.cursor/rules/devkit-electron.mdc" || fail "Electron main.js glob was split"
grep -Fq '"**/main.ts"' "$PROJECT/.cursor/rules/devkit-electron.mdc" || fail "Electron main.ts glob was split"

cp "$PROJECT/AGENTS.md" "$TMP_DIR/AGENTS.before"
for adapter in claude cursor codex; do
  generate "$adapter"
done
cmp -s "$PROJECT/AGENTS.md" "$TMP_DIR/AGENTS.before" || fail "Codex generation is not idempotent"

printf '%s\n' '{"version":1,"enabled":["devkit-nextjs"]}' > "$PROJECT/.devkit/toolkit.json"
for adapter in claude cursor codex; do
  generate "$adapter"
done
for plugin in express react-native electron; do
  [ ! -e "$PROJECT/.codex/skills/devkit-$plugin--architect" ] || fail "disabled $plugin Codex skill remains"
  [ ! -e "$PROJECT/.cursor/skills/devkit-architect-$plugin" ] || fail "disabled $plugin Cursor skill remains"
  for adapter in claude cursor; do
    [ ! -e "$PROJECT/.$adapter/agents/devkit-architect-$plugin.md" ] || fail "disabled $plugin $adapter agent remains"
  done
done
grep -Fq 'plugins/react/conduct' "$PROJECT/AGENTS.md" || fail "Next.js lost its transitive React conduct"

for plugin in react-native electron; do
  printf '{"version":1,"enabled":["devkit-%s"]}\n' "$plugin" > "$PROJECT/.devkit/toolkit.json"
  resolved=$(bash "$ROOT/bin/devkit-resolve" --project="$PROJECT")
  printf '%s\n' "$resolved" | grep -qx devkit-frontend || fail "$plugin lost shared UI conduct dependency"
  for adapter in claude cursor codex; do
    generate "$adapter"
  done
  [ -f "$PROJECT/.codex/skills/devkit-frontend--pixel-build/SKILL.md" ] || fail "$plugin cannot discover shared visual build"
  [ -f "$PROJECT/.cursor/skills/devkit-pixel-build/SKILL.md" ] || fail "$plugin cannot discover shared visual build in Cursor"
  [ -f "$PROJECT/.claude/agents/devkit-pixel-build.md" ] || fail "$plugin cannot discover shared Claude visual agent"
done

# 5d30fc5 upgrade fixture: stale retired project links + stale copied Claude pixel-build agent
# referencing retired devkit-pixel-guard are cleaned/refreshed on project regeneration.
upgrade_proj="$TMP_DIR/upgrade-5d30fc5"
mkdir -p "$upgrade_proj/.devkit" "$upgrade_proj/.claude/agents" "$upgrade_proj/.claude/skills" \
  "$upgrade_proj/.cursor/skills" "$upgrade_proj/.codex/skills"
git -C "$upgrade_proj" init -q
printf '%s\n' '{"version":1,"enabled":["devkit-express","devkit-frontend"]}' > "$upgrade_proj/.devkit/toolkit.json"
ln -s "$ROOT/plugins/frontend/skills/pixel-guard" "$upgrade_proj/.codex/skills/devkit-frontend--pixel-guard"
ln -s "$ROOT/plugins/frontend/skills/reviewer-motion" "$upgrade_proj/.codex/skills/devkit-frontend--reviewer-motion"
ln -s "$ROOT/plugins/frontend/skills/reviewer-motion" "$upgrade_proj/.claude/skills/devkit-frontend--reviewer-motion"
ln -s "$ROOT/plugins/express/skills/reviewer-fast" "$upgrade_proj/.codex/skills/devkit-express--reviewer-fast"
ln -s "$ROOT/plugins/frontend/skills/pixel-guard" "$upgrade_proj/.cursor/skills/devkit-pixel-guard"
cat > "$upgrade_proj/.claude/agents/devkit-pixel-build.md" <<'EOF'
---
name: devkit-pixel-build
description: old agent pointing at devkit-pixel-guard
---
<!-- devkit-managed: regenerated by devkit (do not edit) -->
Visual-preserving refactors belong to devkit-pixel-guard.
EOF
cat > "$upgrade_proj/.claude/agents/devkit-pixel-guard.md" <<'EOF'
---
name: devkit-pixel-guard
description: retired agent
---
<!-- devkit-managed: regenerated by devkit (do not edit) -->
retired
EOF
for adapter in claude cursor codex; do
  DEVKIT_PROJECT_ROOT="$upgrade_proj" bash "$ROOT/adapters/$adapter/generate" \
    > "$TMP_DIR/upgrade-$adapter.log" 2>&1 \
    || fail "upgrade $adapter generation failed: $(tail -3 "$TMP_DIR/upgrade-$adapter.log")"
done
for stale in \
  "$upgrade_proj/.codex/skills/devkit-frontend--pixel-guard" \
  "$upgrade_proj/.codex/skills/devkit-frontend--reviewer-motion" \
  "$upgrade_proj/.claude/skills/devkit-frontend--reviewer-motion" \
  "$upgrade_proj/.codex/skills/devkit-express--reviewer-fast" \
  "$upgrade_proj/.cursor/skills/devkit-pixel-guard" \
  "$upgrade_proj/.claude/agents/devkit-pixel-guard.md"; do
  [ ! -e "$stale" ] && [ ! -L "$stale" ] || fail "upgrade left retired artifact behind: $stale"
done
grep -Fq 'Guarded change mode' "$upgrade_proj/.claude/agents/devkit-pixel-build.md" \
  || fail "upgrade did not refresh copied Claude devkit-pixel-build agent"
if grep -Fq 'devkit-pixel-guard' "$upgrade_proj/.claude/agents/devkit-pixel-build.md"; then
  fail "refreshed Claude devkit-pixel-build agent still references retired devkit-pixel-guard"
fi
echo "stack-plugins: all assertions passed"
