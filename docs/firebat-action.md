# Move task to Firebat

The Mac action copies a Git snapshot to a project-manager worktree on
`dev-blaryx`. Eligible Codex sessions can resume natively from a rewritten
copy of their local rollout JSONL; summary-only Codex moves and other
providers start fresh from a private redacted `HANDOFF.md` beside that
checkout. Local processes and unsaved editor buffers stay on the Mac.
Services require separate startup through the project manager.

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
   (when bound to a trusted store). For eligible Codex sessions, the confirm
   dialog defaults to native resume (copying the full unredacted local rollout
   to `~/.codex/sessions` at `0600`, retained if the move is cancelled after
   upload) and offers **Summary only** to transfer only the redacted
   `HANDOFF.md` without copying the rollout. No prompts are typed into your
   local agent.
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
(Codex uses `--no-daemon` without `--sandbox read-only` so Linux sandbox rules
do not block `agterm.sock` or AgY's loopback doorbell; Claude uses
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

`transfer.json` records the verified copy. Before starting the remote agent
CLI, the Firebat launch shell runs `follow.py bind` and `follow.py accept`
with `AGENT_HANDOFF_SHELL_BIND=1` inside the bound remote pane, writing
`registration/binding.json` (`session`, `pane`, `token`, `provider`) and
waiting for Mac release. `monitor.json` tracks pending GitHub workflow IDs
and durable delivery state. The action checks both the running monitor's lock
and the live remote `accept` gate process in the bound pane before retiring
any local watcher. A leftover file alone cannot establish readiness.

`registration/accepted.json` proves that takeover authorization succeeded in
the bound remote pane — not that the remote agent CLI booted cleanly. After
release, `devkit-move-task` verifies the live writer process in that bound
pane (`AGENT_HANDOFF_ROLE=writer`, `AGENT_HANDOFF_TOKEN`, `AGTERM_SESSION_ID`,
`AGTERM_PANE_ID`, and process generation) before launching any paired peer or
closing the local row. If the remote CLI fails to start (for example, exit
127 or auth failure) or exits before close, the local row stays open and the
journal remains in `accepted` state with **Reconcile & resume** available.
Note that **Reconcile & resume** re-checks the bound writer process
(`AGENT_HANDOFF_ROLE=writer` + `AGENT_HANDOFF_TOKEN`), so starting the CLI
manually in the fallback shell will not satisfy the automated probe — if the
launched CLI exited and you prefer to continue manually in the Firebat
terminal, verify the Firebat checkout and choose **Clear record only** on Mac
(or close the Firebat session and start a fresh transfer).

If the pre-release `accept` gate times out or is interrupted before release,
reopening **Move task to Firebat** first verifies via SSH that neither
`release.json` nor `accepted.json` exists and that the bound pane is idle,
then offers **Restart Firebat gate** in the same pane (`agtermctl session
restart --pane-id`), preserving the bound pane ID and any active remote
watcher monitor. If SSH or receipt state is uncertain, recovery stops with
the journal intact. Transfers with GitHub watchers withhold **Cancel & clear
record** during missing-gate recovery so retired watchers are never abandoned.

## Watchers and runners

The action checks the selected agterm pane, live child processes, hook
records and `codex-notify-on-exit` registrations. Ambiguous ownership and
unrecognized jobs block takeover. Detached processes outside these sources
may be invisible. Leave unrelated work running on a powered Mac.

For GitHub Actions, use `codex-notify-on-exit` to launch
`gh run watch RUN -R OWNER/REPO --interval N --exit-status` directly.
Transferring active GitHub watchers requires an auto-wakeable Firebat
receiver (`codex` or `claude`), authenticated `gh`, `mailbox-chat.py` on
`PATH`, the provider's mailbox hook (`codex-hook` or `claude-hook`), and
`agterm-mailbox-bridge.service` for Codex; watched Codex sessions always
launch with `--no-daemon`. (AgY does not auto-register its idle doorbell
endpoint, so active watcher transfers are rejected for AgY until supported.)
Review the repository and run ID before confirming. The Mac checks Firebat
receiver capability before retiring local watchers, verifies the remote
accept gate and monitor, retires one matching local watcher at a time and
confirms exit. The workflow itself keeps running. Only the repository, run ID
and outcome are used for remote monitoring. Keep logs outside the checkout.
Review arbitrary filenames and commits for secrets before approving the Git
copy.

The source agent provider is preserved on Firebat. For **Codex** sessions
with a trusted, fully validated local rollout JSONL (`<= 32 MiB`) and
Firebat `codex-hook` installed, the action re-mints a fresh UUIDv7 thread ID,
structurally rewrites only metadata and generated environment records to the
Firebat worktree path, uploads it atomically (`0600`, no-clobber, symlink-safe
FD walk) to `~/.codex/sessions/...` on Firebat without touching
`state_5.sqlite`, verifies the uploaded rollout digest pre-release, and
launches `codex resume --no-daemon -C <worktree> <new-id>`. Readiness and
pre-close verification require positive `SessionStart` registration of that
exact reminted thread ID on the bound writer PID. Note that native Codex
resume copies the full unredacted local rollout before launch (retained at
`0600` on Firebat if the transfer is cancelled or interrupted after upload)
and does not guarantee provider prompt-cache reuse; choose **Summary only** in
the confirm dialog to transfer only the redacted `HANDOFF.md` snapshot and
excerpt. Malformed or ineligible Codex rollouts and all other providers
(AgY, Claude, Cursor, Grok, Qwen) start fresh from the redacted `HANDOFF.md`
snapshot and transcript excerpt. No handoff prompts or monitor notices are
typed into live panes; post-accept GitHub run completions are held durably in
`monitor.json` until the bound writer receiver registers and is pinned right
after acceptance (which `devkit-move-task` verifies for watched moves before
declaring takeover ready). For Codex, completions are delivered directly to
the pinned thread via `codex queue --thread <id>` so a later `/clear` cannot
drain an unread notice into a new thread (and native resume enforces the exact
expected reminted thread before pinning or sending). For Claude, receiver
identity is PID-based (rejecting a restarted process/pane, though same-PID
conversation switches such as `/clear` are not isolated by conversation ID);
completions are sent once with `messageID` retained and cleared from `pending`
only after confirmed acknowledgement.

If registration times out or a trust prompt remains open, keep the Mac
awake. Resolve it and resume verification from the original pane. Monitoring
retries temporary errors every 30 seconds. A Firebat reboot can interrupt
monitoring. If the remote pane is restarted with a different thread or
conversation, the monitor refuses to misroute pending completions to the
unrelated session.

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
