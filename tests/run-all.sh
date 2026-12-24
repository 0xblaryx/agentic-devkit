#!/usr/bin/env bash
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPTS=(
  agy-adapter.sh
  babysit-skill.sh
  browser-oracles.sh
  browser-policy.sh
  claude-adapter.sh
  cleanup-visual-loop.sh
  coder-gate.sh
  codex-adapter.sh
  comment-gate.sh
  context-efficiency.sh
  css-routing.sh
  delivery-coord.sh
  delivery-coord-gate.sh
  delivery-peers.sh
  cursor-adapter.sh
  demo-skill.sh
  grok-adapter.sh
  dev-server-gate.sh
  devkit-update.sh
  doc-canaries.sh
  estimate-skill.sh
  jev-skill.sh
  jev-feedback.sh
  learn-skill.sh
  mcp-parity.sh
  no-clobber.sh
  nontech.sh
  output-style.sh
  plan-format.sh
  pair-prompt-gate.sh
  mailbox-chat.sh
  peer-chat.sh
  peer-cli-gate.sh
  project-manager.sh
  qwen-adapter.sh
  resolve.sh
  review-qa.sh
  shellcheck.sh
  session-recovery.sh
  skill-catalog.sh
  skill-eval.sh
  stack-plugins.sh
  timesheet-skill.sh
)

# One preflight for the whole suite. Individual scripts used to handle interpreter
# dependencies inconsistently — some fell back with a message, some imported blind —
# so a missing one surfaced as an unrelated assertion failure or, worse, as a check
# that silently searched nothing.
missing=()
for bin in jq git python3; do
  command -v "$bin" >/dev/null 2>&1 || missing+=("$bin")
done
if command -v python3 >/dev/null 2>&1; then
  python3 -c 'import tomllib' 2>/dev/null || missing+=("python3 tomllib (needs Python 3.11+)")
  # PyYAML specifically, not "PyYAML or ruby": context-efficiency.sh measures the
  # catalog metadata budget with it and has no ruby path, so ruby-only would pass
  # the preflight and then skip the budget silently.
  python3 -c 'import yaml' 2>/dev/null || missing+=("python3 PyYAML (YAML frontmatter parsing)")
fi
if [ "${#missing[@]}" -gt 0 ]; then
  printf 'MISSING DEPENDENCY: %s\n' "${missing[@]}" >&2
  exit 1
fi
command -v rg >/dev/null 2>&1 || echo "NOTE: ripgrep not found — conduct-loading checks fall back to grep"

failures=()
for script in "${SCRIPTS[@]}"; do
  echo "=== $script ==="
  if bash "$ROOT/tests/$script"; then
    echo "PASS: $script"
  else
    echo "FAIL: $script"
    failures+=("$script")
  fi
  echo
done

if [ "${#failures[@]}" -gt 0 ]; then
  echo "FAILED: ${failures[*]}"
  exit 1
fi

echo "All tests passed."
