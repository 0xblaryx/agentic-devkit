#!/usr/bin/env bash
# devkit-toolkit: shared MCP server merge library
# Sourced by adapters that emit project MCP configuration.
#
# Requires: jq, Python 3.11+, resolve.sh already sourced
#
# Exports:
#   merge_plugin_mcp_servers — merge resolved plugins' mcpServers into one JSON object
#   apply_chrome_devtools_profile — inject per-project Chrome isolation flags
#   sync_project_mcp_servers — synchronize project MCP catalogues for every client

global_chrome_devtools_managed() {
  [ "${DEVKIT_FORCE_PROJECT_CHROME_MCP:-0}" = "1" ] && return 1
  python3 - <<'PY'
import json
import os
from pathlib import Path
import sys
import tomllib

home = Path(os.environ.get("HOME", "")).expanduser()
if not str(home):
    sys.exit(1)

def valid_transport(server):
    if not isinstance(server, dict):
        return False
    cmd = server.get("command")
    url = server.get("url") or server.get("serverUrl")
    has_cmd = isinstance(cmd, str) and bool(cmd.strip())
    has_url = isinstance(url, str) and bool(url.strip())
    return has_cmd != has_url

json_configs = [
    home / ".claude.json",
    Path(os.environ.get("CURSOR_HOME", str(home / ".cursor"))).expanduser() / "mcp.json",
    Path(os.environ.get("AGY_CONFIG_HOME", str(home / ".gemini/config"))).expanduser() / "mcp_config.json",
]
toml_configs = [
    Path(os.environ.get("CODEX_HOME", str(home / ".codex"))).expanduser() / "config.toml",
    Path(os.environ.get("GROK_HOME", str(home / ".grok"))).expanduser() / "config.toml",
]

present = 0
for path in json_configs:
    if not path.is_file():
        continue
    present += 1
    try:
        server = json.loads(path.read_text()).get("mcpServers", {}).get("chrome-devtools")
    except (OSError, ValueError, AttributeError):
        sys.exit(1)
    if not valid_transport(server) or server.get("disabled", False):
        sys.exit(1)

for path in toml_configs:
    if not path.is_file():
        continue
    present += 1
    try:
        server = tomllib.loads(path.read_text()).get("mcp_servers", {}).get("chrome-devtools")
    except (OSError, ValueError, AttributeError):
        sys.exit(1)
    if not valid_transport(server) or server.get("enabled", True) is False:
        sys.exit(1)

sys.exit(0 if present > 0 else 1)
PY
}

merge_plugin_mcp_servers() {
  local plugin_index="$1"
  local resolved_names="$2"
  local plugin_mcp="{}"
  local skip_default_chrome=0
  if global_chrome_devtools_managed; then
    skip_default_chrome=1
  fi

  while IFS= read -r name; do
    [ -z "$name" ] && continue
    local pdata mcp_rel pdir mcp_path servers
    pdata=$(echo "$plugin_index" | jq --arg name "$name" '.[$name]')
    mcp_rel=$(echo "$pdata" | jq -r '.paths.mcpServers // empty')
    [ -n "$mcp_rel" ] || continue
    pdir=$(echo "$pdata" | jq -r '._dir')
    mcp_path="$pdir/${mcp_rel#./}"
    [ -f "$mcp_path" ] || continue
    servers=$(jq '.mcpServers // {}' "$mcp_path")
    if [ ! -d "$PROJECT_ROOT/vendor/laravel/boost" ]; then
      servers=$(echo "$servers" | jq 'del(.["laravel-boost"])')
    fi
    if [ "$skip_default_chrome" -eq 1 ]; then
      servers=$(echo "$servers" | jq 'del(.["chrome-devtools"])')
    fi
    plugin_mcp=$(echo "$plugin_mcp" | jq --argjson s "$servers" '. * $s')
  done <<< "$resolved_names"

  echo "$plugin_mcp"
}

apply_chrome_devtools_profile() {
  local servers_json="$1"
  local os_name="${DEVKIT_OS_NAME:-$(uname -s)}"
  local extra_args="[]"
  if [ "$os_name" = "Linux" ]; then
    extra_args='["--chromeArg=--no-sandbox"]'
  fi

  echo "$servers_json" | jq --argjson extra "$extra_args" '
    if .["chrome-devtools"].command == "npx"
      and ((.["chrome-devtools"].args // []) | index("chrome-devtools-mcp@latest"))
      and ((.["chrome-devtools"].args // []) | all(. == "-y" or . == "chrome-devtools-mcp@latest"
        or . == "--headless" or . == "--pageIdRouting" or . == "--experimentalPageIdRouting"
        or . == "--isolated" or . == "--chromeArg=--no-sandbox"))
    then
      .["chrome-devtools"].args = ([
        "-y",
        "chrome-devtools-mcp@latest",
        "--headless",
        "--pageIdRouting",
        "--isolated"
      ] + $extra)
    else
      .
    end
  '
}

sync_project_mcp_servers() {
  local plugin_mcp prune_default_chrome=0
  if global_chrome_devtools_managed; then
    prune_default_chrome=1
  fi
  plugin_mcp=$(merge_plugin_mcp_servers "$1" "$2")
  plugin_mcp=$(apply_chrome_devtools_profile "$plugin_mcp")
  DEVKIT_PRUNE_DEFAULT_CHROME="$prune_default_chrome" \
    python3 "$(dirname "${BASH_SOURCE[0]}")/mcp.py" "$PROJECT_ROOT" <<< "$plugin_mcp"
  ensure_gitignore_entry ".cursor/chrome-profile/"
  ensure_gitignore_entry ".codex/"
  ensure_gitignore_entry ".grok/"
  ensure_gitignore_entry ".agents/"
}
