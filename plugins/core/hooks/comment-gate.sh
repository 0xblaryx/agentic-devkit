#!/bin/sh
# comment-gate.sh — Retired compatibility shim.
# Retained as a no-op so stale hook registrations on pull-only installs succeed cleanly.
if [ ! -t 0 ]; then
  cat >/dev/null
fi
exit 0
