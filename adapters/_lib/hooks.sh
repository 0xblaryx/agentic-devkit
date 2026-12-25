#!/usr/bin/env bash
# devkit-toolkit: shared hook merging library
# Sourced by adapters that need to merge hooks from resolved plugins.
#
# Requires: jq, resolve.sh already sourced (for _build_plugin_index)
#
# Exports:
#   merge_plugin_hooks  — merge all resolved plugins' hooks into a single JSON object
#   merge_hooks_preserving_existing — merge new hooks into an existing hooks-by-event object
#   translate_hooks_to_claude — convert manifest timeouts to the seconds Claude Code reads
#
# Plugin hooks format (Claude Code shape; `timeout` is in milliseconds and each adapter converts it):
#   {
#     "hooks": {
#       "EventName": [
#         {
#           "matcher": "regex",
#           "hooks": [
#             { "type": "command", "command": "...", "timeout": 60000 }
#           ]
#         }
#       ]
#     }
#   }
#
# Each event contains an array of matcher objects.
# Each matcher object has a "matcher" regex and a "hooks" array of command objects.
# The merged output has the same shape, with matcher entries concatenated per event type.
# Each adapter is responsible for translating event names to its target tool's format.

merge_plugin_hooks() {
  local plugin_index="$1"
  local resolved_names="$2"
  local merged='{}'

  while IFS= read -r name; do
    [ -z "$name" ] && continue
    local plugin_data
    plugin_data=$(echo "$plugin_index" | jq --arg name "$name" '.[$name]')
    local plugin_dir
    plugin_dir=$(echo "$plugin_data" | jq -r '._dir')
    local hooks_path
    hooks_path=$(echo "$plugin_data" | jq -r '.paths.hooks // empty')

    if [ -z "$hooks_path" ]; then
      continue
    fi

    local hooks_file="$plugin_dir/$hooks_path"
    if [ ! -f "$hooks_file" ]; then
      continue
    fi

    local plugin_hooks
    if ! plugin_hooks=$(jq '.hooks // {}' "$hooks_file" 2>/dev/null); then
      echo "WARN: $hooks_file is not valid JSON — its hooks were skipped." >&2
      plugin_hooks='{}'
    fi

    if [ "$plugin_hooks" = '{}' ]; then
      continue
    fi

    merged=$(echo "$merged" | jq --argjson new "$plugin_hooks" '
      reduce ($new | to_entries[]) as $entry (
        .;
        .[$entry.key] = ((.[$entry.key] // []) + $entry.value)
      )
    ')
  done <<< "$resolved_names"

  echo "$merged"
}

# merge_hooks_preserving_existing <existing_hooks_json> <new_hooks_json> — per event, drops existing matcher entries whose command also appears in <new_hooks_json> for that event, then appends <new_hooks_json>'s entries; both args and the result are hooks-by-event objects
merge_hooks_preserving_existing() {
  local existing="$1"
  local new="$2"

  jq -n --argjson existing "$existing" --argjson new "$new" '
    $existing as $base |
    reduce ($new | to_entries[]) as $entry (
      $base;
      ($entry.value | map(.hooks[]?.command)) as $new_cmds |
      .[$entry.key] = (
        ((.[$entry.key] // [])
          | map(.hooks = ((.hooks // []) | map(select(.command as $c | ($new_cmds | index($c)) | not))))
          | map(select((.hooks // []) | length > 0))
        ) + $entry.value
      )
    )
  '
}

translate_hooks_to_claude() {
  printf '%s\n' "$1" | jq '
    map_values(map(.hooks = [(.hooks // [])[] |
      if (.timeout | type) == "number" then .timeout = ((.timeout / 1000) | ceil) else . end
    ]))
  '
}

normalize_cursor_hooks() {
  printf '%s\n' "$1" | jq '
    def flatten:
      if (.hooks? | type) == "array" then
        . as $group | [.hooks[] |
          . + (if $group.matcher? then {matcher: $group.matcher} else {} end) |
          if (.timeout | type) == "number" and .timeout >= 1000
          then .timeout = ((.timeout / 1000) | ceil) else . end
        ]
      else [.] end;
    (.hooks // .) | with_entries(.value |= [.[] | flatten[]])
  '
}

merge_cursor_hooks_preserving_existing() {
  jq -n --argjson existing "$1" --argjson new "$2" '
    reduce ($new | to_entries[]) as $entry ($existing;
      ($entry.value | map(.command // empty)) as $commands |
      .[$entry.key] = ([ (.[$entry.key] // [])[] |
        select((.command // "") as $command | ($commands | index($command)) | not)
      ] + $entry.value)
    )
  '
}

translate_hooks_to_cursor() {
  local merged_hooks="$1"

  echo "$merged_hooks" | jq '
    {
      "PreToolUse":    "preToolUse",
      "PostToolUse":   "postToolUse",
      "UserPromptSubmit": "beforeSubmitPrompt",
      "Stop":          "stop",
      "SessionStart":  "sessionStart",
      "SessionEnd":    "sessionEnd",
      "SubagentStop":   "subagentStop",
      "PreCompact":    "preCompact"
    } as $event_map |

    reduce (to_entries[]) as $entry (
      {};
      if ($event_map[$entry.key] != null) then
        .[$event_map[$entry.key]] = (
          (.[$event_map[$entry.key]] // []) +
          [$entry.value[] as $group | $group.hooks[] |
            . + (if $group.matcher? then {matcher: $group.matcher} else {} end) |
            if (.timeout | type) == "number"
            then .timeout = ((.timeout / 1000) | ceil) else . end
          ]
        )
      else . end
    )
  '
}

inject_cursor_edit_gates() {
  local hooks_json="$1"
  local coder_cmd="$2"
  local comment_cmd="$3"
  local server_cmd="$4"
  local peer_cmd="$5"
  local delivery_cmd="${6:-}"

  echo "$hooks_json" | jq --arg coder "$coder_cmd" --arg comment "$comment_cmd" --arg server "$server_cmd" --arg peer "$peer_cmd" --arg delivery "$delivery_cmd" '
    .preToolUse = (
      [(.preToolUse // [])[] |
        select((.command // "" | contains("plugins/core/hooks/coder-gate.sh")) | not) |
        select((.command // "" | contains("plugins/core/hooks/comment-gate.sh")) | not) |
        select((.command // "" | contains("plugins/core/hooks/dev-server-gate.sh")) | not) |
        select((.command // "" | contains("plugins/core/hooks/peer-cli-gate.sh")) | not) |
        select((.command // "" | contains("plugins/core/hooks/delivery-coord-gate.sh")) | not)
      ] + [
        {command: $coder, matcher: "Read|ReadFile", timeout: 60},
        {command: $coder, matcher: "Write|StrReplace|Edit|MultiEdit|Delete|EditNotebook|apply_patch", timeout: 60},
        {command: $comment, matcher: "Write|StrReplace|Edit|MultiEdit|Delete|EditNotebook|apply_patch", timeout: 60},
        {command: $server, matcher: "Shell|Bash|exec_command|shell_command", timeout: 60},
        {command: $peer, matcher: "Shell|Bash|exec_command|shell_command", timeout: 60}
      ] + (if $delivery != "" then [{command: $delivery, matcher: "Shell|Bash|exec_command|shell_command", timeout: 60}] else [] end)
    )
  '
}

translate_hooks_to_agy() {
  local merged_hooks="$1"

  echo "$merged_hooks" | jq '
    def map_token:
      if . == "Bash" or . == "Shell" or . == "exec_command" or . == "shell_command" or . == "run_command" then ["run_command"]
      elif . == "Edit" or . == "StrReplace" or . == "edit_file" then ["edit_file"]
      elif . == "Write" or . == "write_file" then ["write_file"]
      elif . == "MultiEdit" or . == "apply_patch" then ["edit_file", "write_file"]
      elif . == "Read" or . == "ReadFile" or . == "read_file" then ["read_file"]
      else [.] end;

    def map_matcher:
      if . == null then "*"
      else
        (split("|") | map(gsub("^\\s+|\\s+$"; "")) | map(select(length > 0)) | map(map_token) | add // []) as $mapped |
        if ($mapped | length) == 0 then .
        else ($mapped | unique | join("|"))
        end
      end;

    reduce (to_entries[]) as $entry (
      {};
      if $entry.key == "PreToolUse" or $entry.key == "PostToolUse" then
        .[$entry.key] = [
          $entry.value[] | {
            matcher: (.matcher | map_matcher),
            hooks: [
              .hooks[] |
              if (.timeout | type) == "number" and .timeout >= 1000
              then .timeout = ((.timeout / 1000) | ceil) else . end
            ]
          }
        ]
      elif $entry.key == "SessionStart" or $entry.key == "Stop" then
        .[$entry.key] = [
          $entry.value[].hooks[] |
          if (.timeout | type) == "number" and .timeout >= 1000
          then .timeout = ((.timeout / 1000) | ceil) else . end
        ]
      elif $entry.key == "UserPromptSubmit" then
        .[$entry.key] = [
          $entry.value[].hooks[] |
          if (.timeout | type) == "number" and .timeout >= 1000
          then .timeout = ((.timeout / 1000) | ceil) else . end
        ]
      else . end
    )
  '
}

inject_agy_edit_gates() {
  local hooks_json="$1"
  local coder_cmd="$2"
  local comment_cmd="$3"
  local server_cmd="$4"
  local peer_cmd="$5"
  local delivery_cmd="${6:-}"

  echo "$hooks_json" | jq --arg coder "$coder_cmd" --arg comment "$comment_cmd" --arg server "$server_cmd" --arg peer "$peer_cmd" --arg delivery "$delivery_cmd" '
    .PreToolUse = (
      [(.PreToolUse // [])[] |
        .hooks = [
          .hooks[] |
          select((.command // "" | contains("plugins/core/hooks/coder-gate.sh")) | not) |
          select((.command // "" | contains("plugins/core/hooks/comment-gate.sh")) | not) |
          select((.command // "" | contains("plugins/core/hooks/dev-server-gate.sh")) | not) |
          select((.command // "" | contains("plugins/core/hooks/peer-cli-gate.sh")) | not) |
          select((.command // "" | contains("plugins/core/hooks/delivery-coord-gate.sh")) | not)
        ] | select((.hooks | length) > 0)
      ] + [
        {matcher: "edit_file|write_file", hooks: [{type: "command", command: $coder, timeout: 60}]},
        {matcher: "edit_file|write_file", hooks: [{type: "command", command: $comment, timeout: 60}]},
        {matcher: "run_command", hooks: [{type: "command", command: $server, timeout: 60}]},
        {matcher: "run_command", hooks: [{type: "command", command: $peer, timeout: 60}]}
      ] + (if $delivery != "" then [{matcher: "run_command", hooks: [{type: "command", command: $delivery, timeout: 60}]}] else [] end)
    )
  '
}

dev_server_gate_command() {
  python3 - "$1" "${2:-[]}" <<'PY'
import json
import os
import shlex
import sys
from pathlib import Path

root = Path(sys.argv[1]).absolute()
config = os.environ.get("DEVKIT_PROJECTS_CONFIG")
selected = Path(config).expanduser().resolve() if config else (root / "projects.json").resolve()
command = ["sh", str(root / "plugins/core/hooks/dev-server-gate.sh"), "--config", str(selected)]


def previous_requirement(value):
    if not isinstance(value, str):
        return False
    try:
        parts = shlex.split(value)
        if len(parts) < 2 or Path(parts[0]).name != "sh" or Path(parts[1]).parts[-4:] != ("plugins", "core", "hooks", "dev-server-gate.sh"):
            return False
        prior_path = Path(parts[parts.index("--config") + 1]).expanduser().resolve()
        return "--require-config" in parts and prior_path == selected
    except (ValueError, IndexError, OSError):
        return False


try:
    required = json.loads(selected.read_text()).get("canonical_dev_servers", False)
    if type(required) is not bool:
        raise ValueError("canonical_dev_servers must be boolean")
except (OSError, ValueError, AttributeError):
    try:
        previous = json.loads(sys.argv[2])
    except ValueError:
        previous = []
    required = isinstance(previous, list) and any(previous_requirement(value) for value in previous)
if required:
    command.append("--require-config")
print(" ".join(shlex.quote(part) for part in command))
PY
}

# Render structured hook events directly as Markdown bullets without delimiter flattening,
# preserving regex alternations (e.g. Write|Edit|MultiEdit) and shell pipes in commands.
render_hooks_for_text() {
  local merged_hooks="$1"

  echo "$merged_hooks" | jq -r '
    to_entries[] |
    .key as $event |
    .value[] |
    (.matcher // "") as $matcher |
    .hooks[] |
    if $matcher != "" then
      "\n**\($event)** (when tool matches `\($matcher)`):\n- `\(.command)`"
    else
      "\n**\($event):**\n- `\(.command)`"
    end
  '
}

# Structured JSONL hook stream for callers needing programmatic access without pipe splitting.
flatten_hooks_for_text() {
  local merged_hooks="$1"

  echo "$merged_hooks" | jq -c '
    to_entries[] |
    .key as $event |
    .value[] |
    (.matcher // "") as $matcher |
    .hooks[] |
    {event: $event, matcher: $matcher, command: .command}
  '
}
