# Move task to Firebat

The Mac action copies a Git snapshot to a project-manager worktree on
`dev-blaryx`. A new Codex conversation reads your summary from a private
`HANDOFF.md` beside that checkout. Conversation history, local processes,
and unsaved editor buffers stay on the Mac. Services require separate startup
through the project manager.

## Configure agterm

Use a Mac checkout with `bin/devkit-transfer`, a working SSH and agterm
connection to `dev-blaryx`, and an authenticated remote Codex, AgY, Claude, Cursor, Grok or Qwen CLI. The Git origin must uniquely
match a registered Firebat project or a development clone directly under
`~/projects`. Both the new-session shortcut and the move action use this lookup.
Unregistered clones support checkout-only transfers. The installed toolkit
under `~/.claude` stays separate from `~/projects/agentic-devkit`. The client sends a temporary
copy of the project manager over SSH, using the Firebat registry and state.
Projects without service templates receive checkout-only worktrees. These
are visible in Git and have no project-manager service controls.

Add this line once to `~/.config/agterm/keymap.conf`, adjusting the checkout
path and shortcut as needed.

```text
command "Move task to Firebat" ctrl+shift+f --error-hud "$HOME/www/agentic-devkit/bin/devkit-move-task"
```

Run `agtermctl keymap check ~/.config/agterm/keymap.conf` and then
`agtermctl keymap reload`. Check `agtermctl keymap list` for conflicts.

## Use it

1. From a local primary or split pane (not scratch or an overlay), select
   **Move task to Firebat** or press **Control-Shift-F**. The action acquires
   ordered session + worktree locks and verifies positive idle state before any
   SSH preview.
2. If local work is still active, choose **Wait for idle**, **Stop all
   processes** (destructive: terminates verified pane-owned local jobs while
   preserving `gh run watch`, MCP infrastructure, pane leaders, and
   untransferred same-root siblings; stopped runs do not auto-resume), or
   Lineika's cooperative drain when eligible.
3. Confirm the transfer. `HANDOFF.md` is generated deterministically from the
   verified Git snapshot plus the redacted tail of the active pane's transcript
   (when bound to a trusted store). No prompts are typed into your local agent.
4. Confirm with **Move to Firebat** (replaces this row via immediate checked
   close `--expect-companions ''`, no ⌘Z undo, when zero companions and no
   untransferred surfaces exist) or **Move (keep local)**. Once Firebat accepts,
   the Firebat row takes the same sidebar slot and name so subsequent actions go
   directly to Firebat.

## Paired sessions

When both `left` and `right` split panes run pairable agents (`claude`, `agy`,
`codex`) in the same worktree, the action asks which pane is **sole writer** and
which is the **read-only peer**. After the Firebat writer accepts takeover, the
action opens a matching remote split and launches the peer by verified `paneID`
(Codex uses `--no-daemon --sandbox read-only`; Claude uses
`--permission-mode plan`). Firebat paired mode requires `mailbox-chat.py` on
`PATH`, harness hooks, and `agterm-mailbox-bridge.service` for Codex wakeups. If
Firebat paired setup is incomplete or peer startup fails after primary
acceptance, the local row is preserved with a warning.

## Interrupted transfers

Reopen **Move task to Firebat** in the original pane and directory.
**Resume verification** reuses the ID, snapshot and session. A private
receipt under `~/.local/state/agentic-devkit/projects/moves` holds the task
summary until upload is confirmed. The recovery dialog shows the destination
and session ID when available. If agterm lost the launch response, the action
refuses a second launch. Check Firebat's sessions and the worktree first.
**I checked, clear record** removes only the Mac retry record. Invoke the
action again to begin a different handoff.

Inspect the private directory beside the destination checkout on Firebat.
Its name is the SHA-256 digest of the handoff ID. To locate it from a
Firebat shell with the ID assigned to `HANDOFF_ID`, run

```sh
key=$(printf %s "$HANDOFF_ID" | sha256sum | cut -d' ' -f1)
ls -la "${XDG_STATE_HOME:-$HOME/.local/state}/agentic-devkit/projects/handoffs/$key"
```

`transfer.json` records the verified copy. The new Codex process receives write access to the checkout and a private
`registration` directory. Its `binding.json` identifies the remote conversation. `monitor.json` tracks pending workflow IDs. The action
checks the running monitor's lock before retiring any local watcher.
A leftover file alone cannot establish readiness.

## Watchers and runners

The action checks the selected agterm pane, live child processes, hook
records and `codex-notify-on-exit` registrations. Ambiguous ownership and
unrecognized jobs block takeover. Detached processes outside these sources
may be invisible. Leave unrelated work running on a powered Mac.

For GitHub Actions, use `codex-notify-on-exit` to launch
`gh run watch RUN -R OWNER/REPO --interval N --exit-status` directly.
Firebat needs authenticated `gh` and `codex` on its noninteractive SSH path.
Review the repository and run ID before confirming. The helper checks GitHub
access and queues a registration notice. The Mac verifies the remote thread
and monitor, retires one matching local watcher at a time and confirms exit.
The workflow itself keeps running. Only the repository, run ID and outcome
are used for remote monitoring. Keep logs outside the checkout. Review
arbitrary filenames and commits for secrets before approving the Git copy.
Include any follow-up instructions in your summary.

The source agent provider is preserved on Firebat while native conversation
history stays local unless you explicitly opt in to include redacted transcript
excerpts in `HANDOFF.md`. No handoff prompts or monitor notices are typed into
live panes; post-accept GitHub run completions are delivered out-of-band via
`codex queue` or `agtermctl msg send`.

If registration times out or a trust prompt remains open, keep the Mac
awake. Resolve it and resume verification from the original pane. Monitoring
retries temporary errors every 30 seconds. A Firebat reboot can interrupt
monitoring. A crash between queuing a notice and recording delivery can
duplicate a notification.

## Lineika benchmarks

Use the updated Lineika v5 runner in a clean checkout. An older running
process cannot adopt the drain protocol. Let it finish locally. New managed
runs must use the updated Mac watcher if observed via `codex-notify-on-exit`.
For eligible fresh or matching missing-only runs, **Finish active cases and
stop** requests a cooperative pause. The runner stops scheduling, completes
in-flight cases, cleans up, records the counts and exits with code 75.
The action checks the acknowledgement and process exit before offering the
checkpoint. If you cancel later, the run remains paused. An interrupted
or incompatible run requires inspection. Never remove ownership markers
to force a transfer.

For previously stopped runs, **Code only** is the default. Selecting a run
copies its manifest and completed case JSON into a private directory beside
the checkout. Review these artifacts for sensitive test data. Confirm no
other machine owns the run.

Before resuming, prepare Firebat's own database, environment and dependencies.
Verify the same compiled runner, preload helper, corpus, arms, tier, provider,
models and judge settings. Ignored helpers and environment files stay local.
With authorization for the remaining work, use the original runner options
plus `--resume <remote-checkpoint-directory> --missing-only`. Verify the
first new result and register its new watcher in the remote Codex thread.
The action never launches a paid benchmark automatically.

## Transfer boundaries and retry

Preview with `bin/devkit-transfer --path PATH`. Use the returned ID with
`bin/devkit-transfer --path PATH --apply --id ID --summary-file NOTE` to copy
without launching an agent. Repeat with the same ID, snapshot, summary and
options after an interrupted response. The CLI operates on Git files only
unless given explicit options. The palette owns process checks and attachment.

Files above 16 MiB, ignored entries and common credential paths are excluded.
The total payload limit is 128 MiB. Private paths or oversized objects in
unpublished history stop transfer. Committed root `.env.example` history
requires separate consent via the labeled button or `--allow-template-history`.
Review other files and commits for embedded secrets. Filtering is by path.
Conflicts, submodule changes and detached HEAD require resolution first.

Failed clean checkouts are removed when safe. A dirty or partially restored
checkout is retained for inspection. The private handoff directory contains
the checkout, request, task summary and completion receipt. Never reuse an
ID for a different task.
