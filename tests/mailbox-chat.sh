#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -q "$ROOT/plugins/core/skills/pair/scripts/test_mailbox_chat.py"
echo "mailbox-chat tests passed"
