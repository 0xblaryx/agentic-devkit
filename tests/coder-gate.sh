#!/usr/bin/env bash
# Covers plugins/core/hooks/coder-gate.sh compatibility shim.
# Ensures stale hook registrations on pull-only installs succeed without deadlocking fresh edits.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP_DIR=$(mktemp -d)
trap 'rm -rf "$TMP_DIR"' EXIT

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

empty_transcript="$TMP_DIR/empty.jsonl"
: > "$empty_transcript"

for payload in \
  "{\"tool_name\":\"apply_patch\",\"session_id\":\"fresh\",\"transcript_path\":\"$empty_transcript\"}" \
  "{\"toolName\":\"StrReplace\",\"session_id\":\"fresh\",\"transcript_path\":\"$empty_transcript\"}" \
  "{\"tool_name\":\"edit_file\",\"session_id\":\"fresh\"}"; do
  printf '%s\n' "$payload" | TMPDIR="$TMP_DIR" sh "$ROOT/plugins/core/hooks/coder-gate.sh" \
    || fail "retired coder-gate shim must allow fresh edits: $payload"
done

echo "coder gate tests passed"
