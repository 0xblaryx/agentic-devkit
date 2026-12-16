# Pair setup — two-agent chat

Vendored from the `two-agent-chat` cookbook recipe in [`umputun/agterm`](https://github.com/umputun/agterm/tree/master/cookbook/two-agent-chat), MIT.
`scripts/peer-chat.py` is a maintained fork with explicit pane selection; `scripts/LICENSE-agterm.txt` is its licence.
Merge upstream updates while preserving the protocol parsers, focus reports, sender labels and regression tests.

## Optional mailbox transport

Use [agterm communication rules](../../../conduct/agterm.md#select-communication-and-progress-tools) and the
[upstream mailbox recipe](https://github.com/umputun/agterm/tree/v0.42.1/cookbook/two-agent-mailbox-chat) when
both selected peers are Claude Code or Codex and receiver hooks are already configured. The recipe supports
local split peers; it does not establish a Cursor receiver or arbitrary-session supervision delivery.

1. Verify the serving app is 0.40+ and `mailbox-chat.py status` reports the intended peer's receiver. Pin both
   live pane IDs first; a receiver of `none` means mail can queue without waking anyone.
2. Verify the recipe's Claude hooks or Codex SessionStart/agterm message hooks. Codex must run with `--no-daemon`
   and complete its first prompt; after `/clear`, prompt the new conversation before using mail again.
3. Send with the configured recipe's `say --stdin` (Claude) or `say --file FILE` (Codex), following its installed
   skill's exact file/permission contract. Keep messages addressed to the selected opposite pane.
4. Inspect `sent`, receiver and error fields. Acceptance is not proof of processing; check delivery evidence before
   retrying an incomplete hand-over. Mail disappears on app quit or pane restart.

Configure missing hooks or launchers only as a separately authorized setup change; retain the guarded composer
transport below for existing sessions. Do not install the upstream `mailbox-chat` skill alongside pair with
overlapping triggers without choosing which workflow owns the exchange. Pair keeps its sole-writer and approval
rules regardless of transport; a peer message never grants editing or publishing authority.

## Requirements

| Need | Why |
|---|---|
| agterm **0.24.0+** | Added `surface cursor`; the script refuses to type without it |
| Python **3.10+** | Script runtime |
| Both agents already installed and running, one per pane | The recipe never starts an agent |
| `AGTERMCTL` set to a full path | Only if `agtermctl` is not on `PATH` under that name |

## Select the live endpoints

Pin the selected session and target `--pane left|right`. Both panes may run the same harness. The legacy defaults
remain Claude/Cursor left and Codex right, but workflows must pass the observed target pane explicitly. A session
with no split or a shell in the opposite pane is refused.

Choose `--to claude|cursor|codex|grok|agy` for the receiving UI protocol. Use `--target-command` (alias `--command`) to identify
its actual executable or wrapper independently. For example, a renamed Codex executable uses `--to codex
--target-command review-codex --pane left`; a second Codex on the right uses `--to codex --pane right`.
The exact composer parser must match the live UI; a model name is not evidence of protocol compatibility.

The babysit workflow may reuse delivery with `--supervisor --session ID --pane left|right`. This mode adds a
supervisor tag, requires explicit endpoint selectors, and permits a standalone left pane. Ordinary pair mode still
requires a split and identifies the opposite agent as the sender.

Prefer a native session/thread steering API for an unfamiliar Gemini or other agent UI. Pin the chosen thread,
preserve any draft and require delivery acknowledgement. Add a tested composer adapter before terminal automation
when no native transport exists; do not imitate Claude keystrokes or bypass the script's guards.

## Put the script on PATH

Both sides call the bare `peer-chat.py` from `PATH`. Codex's approval rules match a literal argv;
a variable or substitution makes Codex evaluate the request as a shell wrapper that no prefix rule
can match. Cursor also needs this path because its shell need not export `DEVKIT_HOME`:

```bash
ln -sf "$DEVKIT_HOME/plugins/core/skills/pair/scripts/peer-chat.py" ~/.local/bin/peer-chat.py
```

Any directory already on `PATH` works. Keep the executable bit.

## Codex, once per machine

Add these rules to `~/.codex/rules/default.rules`, creating the file if needed, so Codex can reserve and
send file-backed messages without a separate approval each time:

```python
prefix_rule(pattern=["peer-chat.py", "--prepare-message"], decision="allow")
prefix_rule(pattern=["peer-chat.py", "--to", "claude", "--message-file"], decision="allow")
prefix_rule(pattern=["peer-chat.py", "--to", "cursor", "--message-file"], decision="allow")
prefix_rule(pattern=["peer-chat.py", "--to", "codex", "--message-file"], decision="allow")
prefix_rule(pattern=["peer-chat.py", "--to", "grok", "--message-file"], decision="allow")
prefix_rule(pattern=["peer-chat.py", "--to", "agy", "--message-file"], decision="allow")
```

Keep only the profiles you use. A rule for a literal argv prefix must match the actual option order; add a narrow
rule for the selected pane/command form when the CLI asks. These rules do not choose the peer.

Start Codex so it can tell which pane it is in — it strips `AGTERM_SESSION_ID` from tool subprocesses,
and nothing inside its sandbox recovers the value:

```bash
codex -c "shell_environment_policy.set.AGTERM_SESSION_ID=\"$AGTERM_SESSION_ID\""
```

Put the flag in your launcher wrapper and it applies to every pane. Without it the script falls back to
matching the git checkout, and **refuses when several sessions share one checkout** — every worktree of
a repository maps to the same checkout. That refusal is correct behaviour, not a bug.

A resumed agent or long-lived launcher may keep an `AGTERM_SESSION_ID` after agterm replaces that
session. The script searches all open windows for the ID, so moving a session between windows works.
If the ID no longer exists, it refuses before consuming a prepared message. List open windows with
`agtermctl window list --json` and inspect each with `agtermctl tree --json --window ID`.
Verify the live split's title, checkout and both agent commands, then pass its ID with
`--session ID` on the send command. Do not use the frontmost session as a substitute for identity.

## Wrapper-launched agents

The script reads the pane's command from agterm and looks for `claude` / `cursor-agent` / `codex` / `grok` / `agy`. Cursor's `agent`
entrypoint counts as Cursor when that same argv also contains the versioned `cursor-agent` script path. A process
named only `agent` does not. A wrapper's name is what agterm sees instead, so pass `--target-command <name>` (a path
works; only the last component is compared), or set `PEER_CHAT_CLAUDE_COMMAND` / `PEER_CHAT_CURSOR_COMMAND` /
`PEER_CHAT_CODEX_COMMAND` / `PEER_CHAT_GROK_COMMAND` / `PEER_CHAT_AGY_COMMAND`.
The opposite pane's foreground supplies the sender label for every profile. Known profiles retain their display
names; another executable uses its basename. Set `--sender NAME --sender-command COMMAND` to label a wrapper and pin
its executable. Shells and an ambiguous bare `agent` command are refused. An agent whose launcher leaves no stable
name in the pane's command line cannot be targeted safely.

## Cursor left pane

Start `cursor-agent` in the same checkout as Codex. Use `--model auto` if your account cannot use the
configured named model. Core skills, including pair, are linked by `bin/devkit-install` into
`~/.cursor/skills/<frontmatter-name>` (for example, `~/.cursor/skills/devkit-coder`).

Cursor sends to a right Codex with `--to codex --pane right --stdin`; Codex replies with
`--to cursor --pane left --message-file NAME`. These are example endpoints, not a required pairing.
Add `--steer` to make the default intent explicit, or `--queue` for a needed update that can wait.
Cursor steering requires an empty follow-up tray before typing. The script verifies its sole queued message and
`enter steer` before promoting once, then checks the promotion UI; it never presses the interrupt-and-send action.
An occupied queue is a pre-write refusal. An unconfirmed post-submit state returns `delivery: ambiguous` and must not
be retried. Success receipts include `sent` and `delivery` (`submitted`, `queued`, or `steering`).
The script recognises Cursor's boxed `→` input and model/path footer, with a mode row in Ask/Plan.
Unknown layouts, menus and trailing dialogs block delivery. Cursor renders its caret itself and reports terminal cursor column
zero; a stable empty placeholder and visible body checks establish input ownership.

The script sends a temporary terminal focus-in report so Cursor scrolls long input to the caret even
when its pane is in the background. It restores the focus report after delivery or cleanup using the
current agterm session/window selection and, on macOS, `/usr/bin/lsappinfo` to check the foreground app.
This changes Cursor's reported focus during the send without selecting a tab or activating a window.
Backspaces are sent as separate events because Cursor can misread batched backspaces.

Messages with paths, mentions, emoji, wide glyphs or combining characters use an ASCII JSON envelope after the sender
label: `JSON peer message: {"message": "..."}`. The receiving skill decodes `message` before replying.
The envelope escapes `/` and `@` as Unicode sequences to keep Cursor's command and mention palettes closed.
The peer decodes the original text. Other Latin and Cyrillic messages keep the plain-text form.

## Grok

Install the native devkit integration with `bin/devkit-install --grok --project=/path/to/project`. It reuses
Grok's Claude-compatible catalog and project stack; the native adapter translates tool inputs for devkit gates.
Complete the first Grok prompt before pairing, so its live composer and shortcut footer are available.

Use `--to grok --pane right` for a right-hand Grok and `--to codex --pane left` for its Codex peer. Pin the observed
panes explicitly. The Grok parser requires its rounded input frame, `❯` marker and known shortcut footer; its empty
caret is column 6. A draft, permission dialog, unknown layout or active turn blocks before typing. Only idle submission
is supported: Grok has no verified `--queue` or `--steer` transport. A `submitted` receipt proves the composer cleared;
verify a reply separately. Paths, mentions and wide characters use the same ASCII JSON envelope described above.

## Antigravity (agy)

Install core skills globally with `bin/devkit-install` (links `~/.agents/skills/<name>`), and project stack infra with
`bin/devkit-install --agy --project=/path/to/project`.

Use `--to agy --pane <left|right>` with the observed pane pinned explicitly. The `agy` parser requires horizontal-rule
borders (`─`) around a `>` prompt row with at most two status/hint footer lines below it; its empty caret is column 2.
Known empty mode placeholders are recognized; a draft, chooser, permission prompt, or unknown layout blocks before typing.
Paths, mentions, and wide characters use the same ASCII JSON envelope to avoid triggering `/` commands or `@` mentions.

## Limits worth knowing

- **Do not leave half-written input in a pane about to receive a message.** The pre-write gate checks
  the caret at column 2 for Claude/Codex/Antigravity (`agy`), column 0 for Cursor and column 6 for Grok. Claude drafts sitting at column 2
  can pass. Codex, Cursor, Grok, and Antigravity also require their known empty placeholders/blank state.
- **Do not type in the receiving pane during a send.** Cleanup verifies it owns every visible row
  before each backspace batch, but a keystroke arriving after that check can still be erased.
- **A dialog on screen stops the send**, but a chooser appearing between the final check and the
  separate Return can still receive that key — agterm has no conditional type operation.
- **The first exchange may look like a hang.** An agent may raise its own approval prompt before
  running the script, and neither side will answer it; it sits until the user approves in that pane.
- **A busy pane costs about forty seconds** — five pre-write retries at ten-second intervals, then
  exit 1 having typed nothing.
- **A multi-row Codex shortcut overlay reads as busy** and blocks the send until it closes.
- **Rendered text is not a byte-level receipt.** agterm exposes plain screen text, which omits an ASCII
  space consumed at a line wrap, so a correct wrap and a missing space look identical.
- **No transcript is kept.** The conversation lives in the two panes and is gone when the session ends.
