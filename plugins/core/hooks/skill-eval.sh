#!/bin/sh
# skill-eval.sh — UserPromptSubmit hook for Claude Code.
#
# Reasserts the small per-turn activation gate. The durable routing policy lives
# in ~/.claude/CLAUDE.md; this reminder keeps it salient in long sessions.
# Debounced per session_id: skipped inside the stale window, refired once stale.
# Adapted from umputun/cc-thingz (MIT). Instruction only — no permissions; the only write is the per-session debounce marker under TMPDIR.

STALE_SECONDS=1200

gate() {
  printf '%s\n' "DEVKIT TURN GATE: Before responding or calling any non-Skill tool, compare the request with available skill descriptions. If any match, first call Skill(<catalog-slug>) for the smallest directly relevant set. Mentioning a skill is not activation. If none match, proceed directly."
}

if ! command -v jq >/dev/null 2>&1; then
  gate
  exit 0
fi

# No hook payload can arrive on a terminal, and `cat` would wait for one forever.
# Undebounced is the right fallback here: the gate is the hook's whole output.
if [ -t 0 ]; then
  gate
  exit 0
fi

input=$(cat)
sid=$(printf '%s' "$input" | jq -r '.session_id // .sessionId // .conversation_id // empty' 2>/dev/null)

if [ -z "$sid" ]; then
  gate
  exit 0
fi

safe_sid=$(printf '%s' "$sid" | tr -c 'A-Za-z0-9._-' '_')
marker="${TMPDIR:-/tmp}/devkit-skill-gate-last-$safe_sid"
now=$(date +%s)

if [ -f "$marker" ]; then
  last=$(cat "$marker" 2>/dev/null || echo 0)
  case "$last" in ''|*[!0-9]*) last=0 ;; esac
  if [ $(( now - last )) -lt "$STALE_SECONDS" ]; then
    exit 0
  fi
fi

printf '%s' "$now" > "$marker"
gate
