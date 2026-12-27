#!/usr/bin/env bash
# Shared harness-specific renderer for plugins/core/hooks/skill-eval.txt.
# Emits only the activation syntax relevant to the target harness so prompts do
# not spend tokens explaining other harnesses' skill invocation mechanics.

render_skill_policy() {
  local harness="$1"
  local devkit_ref="$2"
  local template="$3"

  local activate_skill activate_coder activate_router activate_pair activate_learn
  case "$harness" in
    claude)
      activate_skill='Claude Code calls `Skill(<catalog-slug>)` (directory slugs such as `devkit-core--coder`, not frontmatter names).'
      activate_coder='Claude Code invokes `Skill(devkit-core--coder)`.'
      activate_router='`Skill(devkit-core--devkit-router)`.'
      activate_pair='Claude Code calls `Skill(devkit-core--pair)`.'
      activate_learn='Claude Code calls `Skill(devkit-core--learn)`.'
      ;;
    codex)
      activate_skill='Codex loads the skill by frontmatter name (e.g. `devkit-coder`).'
      activate_coder='Codex loads `devkit-coder`.'
      activate_router='`devkit`.'
      activate_pair='Codex loads `devkit-pair`.'
      activate_learn='Codex loads `devkit-learn`.'
      ;;
    cursor)
      activate_skill='Cursor invokes `/<name>` or reads `~/.cursor/skills/<name>/SKILL.md`.'
      activate_coder='Cursor invokes `/devkit-coder` or reads its skill file.'
      activate_router='`/devkit`.'
      activate_pair='Cursor invokes `/devkit-pair` or reads its skill file.'
      activate_learn='Cursor invokes `/devkit-learn` or reads its skill file.'
      ;;
    agy)
      activate_skill='Read the selected skill'\''s `SKILL.md` from `~/.agents/skills/<name>/SKILL.md`.'
      activate_coder='Read `~/.agents/skills/devkit-coder/SKILL.md`.'
      activate_router='`~/.agents/skills/devkit/SKILL.md`.'
      activate_pair='Read `~/.agents/skills/devkit-pair/SKILL.md`.'
      activate_learn='Read `~/.agents/skills/devkit-learn/SKILL.md`.'
      ;;
    qwen)
      activate_skill='Qwen Code invokes `skill` with the skill name (e.g. `devkit-coder`) or reads `~/.agents/skills/<name>/SKILL.md`.'
      activate_coder='Invoke `skill` with `devkit-coder` or read `~/.agents/skills/devkit-coder/SKILL.md`.'
      activate_router='`skill` with `devkit`.'
      activate_pair='Invoke `skill` with `devkit-pair` or read `~/.agents/skills/devkit-pair/SKILL.md`.'
      activate_learn='Invoke `skill` with `devkit-learn`.'
      ;;
    *)
      echo "ERROR: render_skill_policy: unsupported harness: $harness" >&2
      return 1
      ;;
  esac

  local rendered
  rendered=$(< "$template")
  rendered=${rendered//\{\{DEVKIT_HOME\}\}/$devkit_ref}
  rendered=${rendered//\{\{ACTIVATE_SKILL\}\}/$activate_skill}
  rendered=${rendered//\{\{ACTIVATE_CODER\}\}/$activate_coder}
  rendered=${rendered//\{\{ACTIVATE_ROUTER\}\}/$activate_router}
  rendered=${rendered//\{\{ACTIVATE_PAIR\}\}/$activate_pair}
  rendered=${rendered//\{\{ACTIVATE_LEARN\}\}/$activate_learn}
  printf '%s' "$rendered"
}

global_skill_policy_current() {
  local harness="$1"
  local template="$2"
  local project_target="${3:-}"
  local global_file header_check
  case "$harness" in
    agy)
      global_file="${AGY_CONFIG_HOME:-$HOME/.gemini/config}/rules/devkit-skill-policy.md"
      header_check=$'---\ntrigger: always_on\ndescription: "devkit skill selection policy"\n---\n\n# devkit skill policy\n\n'
      ;;
    cursor)
      global_file="${CURSOR_HOME:-$HOME/.cursor}/rules/devkit-skill-policy.mdc"
      header_check=$'---\ndescription: "devkit skill selection policy"\nalwaysApply: true\n---\n\n# devkit skill policy\n\n'
      ;;
    codex)
      global_file="${CODEX_HOME:-$HOME/.codex}/AGENTS.md"
      header_check=$'<!-- devkit-skill-policy:start -->\n## devkit skill policy\n\n'
      ;;
    *)
      return 1
      ;;
  esac

  [ -f "$global_file" ] && [ ! -L "$global_file" ] && [ -r "$global_file" ] || return 1

  if [ -n "$project_target" ]; then
    local global_dir_real project_dir_real
    global_dir_real=$(cd "$(dirname "$global_file")" 2>/dev/null && pwd -P) || return 1
    if [ "$harness" = "codex" ]; then
      project_dir_real=$(cd "$(dirname "$project_target")" 2>/dev/null && pwd -P) || project_dir_real="$(dirname "$project_target")"
      if [ "$global_dir_real/$(basename "$global_file")" = "$project_dir_real/$(basename "$project_target")" ]; then
        return 1
      fi
    else
      project_dir_real=$(cd "$project_target" 2>/dev/null && pwd -P) || project_dir_real="$project_target"
      if [ "$global_dir_real" = "$project_dir_real" ]; then
        return 1
      fi
    fi
  fi

  local actual candidate ref expected
  if [ "$harness" = "codex" ]; then
    actual=$(awk '
      /^<!-- devkit-skill-policy:start -->$/ { in_block=1 }
      in_block { print }
      /^<!-- devkit-skill-policy:end -->$/ { if (in_block) exit }
    ' "$global_file")
    [ -n "$actual" ] || return 1
  else
    actual=$(< "$global_file")
  fi

  # shellcheck disable=SC2088
  for ref in \
    "${DEVKIT_HOME_DIR:-$HOME/.local/share/agentic-devkit}" \
    "$HOME/.claude/agentic-devkit" \
    "${TOOLKIT_ROOT:-}" \
    "${DEVKIT_REF:-~/.local/share/agentic-devkit}" \
    '~/.claude/agentic-devkit'; do
    [ -n "$ref" ] || continue
    candidate=$(render_skill_policy "$harness" "$ref" "$template")
    if [ "$harness" = "codex" ]; then
      expected="${header_check}${candidate}"$'\n<!-- devkit-skill-policy:end -->'
    else
      expected="${header_check}${candidate}"
    fi
    if [ "$actual" = "$expected" ]; then
      return 0
    fi
  done
  return 1
}
