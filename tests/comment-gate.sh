#!/usr/bin/env bash
# Covers plugins/core/hooks/comment-gate.sh compatibility shim.
# Ensures stale hook registrations on pull-only installs succeed without blocking edits.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

for payload in \
  '{"tool_name":"Edit","tool_input":{"file_path":"/tmp/a.js","new_string":"// note\nconst x = 1;"}}' \
  '{"tool_name":"write_file","tool_input":{"Path":"/tmp/a.ts","Content":"// line 1\n// line 2\n"}}'; do
  printf '%s' "$payload" | sh "$ROOT/plugins/core/hooks/comment-gate.sh" \
    || fail "retired comment-gate shim must allow edits: $payload"
done

echo "comment gate tests passed"
