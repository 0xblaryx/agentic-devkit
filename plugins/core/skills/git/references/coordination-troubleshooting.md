# Delivery coordination — manual fallback & troubleshooting

Use this reference only when the primary `delivery-coord.py` ledger or `[delivery coord]` mailbox wakeup cannot reach a
peer (for example: Cursor/Grok without mailbox hooks, unregistered pane, or manual peer triage).

## 1. Read-only peer inventory (`peers.py`)

```bash
python3 ~/.local/share/agentic-devkit/plugins/core/skills/git/scripts/peers.py --repo <checkout>
```

- Enumerates every open agterm window, matches common Git directories and sanitized push `origin` identities, and flags
  unreadable checkouts in `unresolved` (`complete: false`).
- If `self` is unresolved due to inherited `AGTERM_*` vars, rerun with `--self-session <UUID> --self-pane-id <UUID>`.
- Inspect recent pane text of every candidate (`agtermctl session text --window <UUID> --target <session UUID> --pane-id <pane UUID> --lines 100`, appending `--socket "$AGTERM_SOCKET"` when set) — never exclude a peer from agterm `status` (`completed`/idle) alone because waiting monitors stay idle between wakes.

## 2. Direct terminal fallback (`peer-chat.py --coordination`)

Contact only verified eligible peers competing for the same target (1 proposal + 1 decision reply; never reply to pure
acknowledgments or final receipts):

```bash
cat <<'EOF' | python3 ~/.local/share/agentic-devkit/plugins/core/skills/pair/scripts/peer-chat.py --coordination \
  --to <target harness> --session <target session UUID> --window <target window UUID> \
  --pane <left|right> --pane-id <target pane UUID> --target-command <observed executable> \
  --sender-session <caller session UUID> --sender-window <caller window UUID> \
  --sender-pane <left|right> --sender-pane-id <caller pane UUID> --sender-command <observed executable> \
  --max-wait 15 --stdin
<one-paragraph coordination message under 600 chars>
EOF
```

- Resolve a reply target from a `Delivery coordination from <Harness> <8hex>/<pane>:` header with
  `peers.py --reply-to "<Harness> <8hex>/<pane>"`.
- If `body` begins `JSON peer message:`, decode its JSON object's `message` string as the peer's text.
- `peer-chat.py` serializes writes per recipient via a lock file and injects an early `[msg:<8hex>]` ID for Cursor
  steering so clipped previews cannot promote the wrong queued message.

## 3. Transport error handling

`peer-chat.py` emits structured `delivery` outcomes on stdout (`submitted`, `queued`, `steering`, `blocked_before_write`,
`body_dirty`, `ambiguous`):

- **`blocked_before_write` (`PromptBlocked` / `nothing was typed`):** inspect the peer's pane text and retry at most
  once if transient.
- **`ambiguous` (`do not resend`) or `body_dirty`:** never blindly resend; observe the peer pane and GitHub run state.
- Never ignore a non-zero exit (sync or backgrounded) on a shared manual deploy — reconcile `gh run list` and peer panes
  before dispatching.

## 4. Mailbox receiver checks

- Check `mailbox-chat.py` receivers: `agy` registers via `~/.gemini/config/hooks.json` (`agy-hook`) + `agy-register`
  (auto-called by `delivery-coord.py submit`), Codex registers via `SessionStart` (`codex-hook`) + agterm `on message`
  (`agterm-hook`), Claude Code via `claude-hook` (`asyncRewake`).
- Cursor and Grok have no mailbox receivers; they read pending events from the SQLite ledger via
  `delivery-coord.py resume --intent <intent_id>` (with optional `peer-chat.py --coordination` wakeup).
