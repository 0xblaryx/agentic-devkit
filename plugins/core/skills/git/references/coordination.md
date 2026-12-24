# Delivery coordination

Use this procedure inside an already-authorized push or deployment workflow. Bounded contact with verified eligible
delivery owners is part of that workflow; an explicit user restriction on messaging still applies. Discovery does not
authorize publication, and sending a message does not authorize another agent's edits or solo deployment.
Commits already committed on the target branch (`master` / `main` / deploy branch — whether already on
`origin/<branch>` or committed locally by another session) always push and deploy together with the current task
without cherry-picking, peer confirmation, or a new user prompt. When coordinating additional ready, locally-checked
commits from live peers targeting the same branch and destination, combining those commits into one superset push,
build, and rollout is the default fast path — it does not expand scope or require another user prompt.
Use fixture sessions to verify repairs to discovery or transport.

This procedure coordinates independent task owners across sessions. Keep manual pair programming and its sole-writer
rule in `devkit-pair`; use the delivery transport below for standalone or cross-session agents. Do not use
`--coordination` for non-delivery delegation (browser QA, code fixes, or status chatter).

## 1. Discover before acting

When agterm is available, run the bundled read-only inventory for the actual checkout before **every** push,
CI/build rerun tied to a shared destination, and deployment dispatch (an earlier check from before a build wait is stale):

```text
python3 ~/.claude/agentic-devkit/plugins/core/skills/git/scripts/peers.py --repo <checkout>
```

The helper enumerates every open window, matches common Git directories and sanitized origin identities, and reports
stable session/pane/window IDs and observed foreground commands. Worktrees and independent clones can belong to the
same publishing repository. Workspace labels, agent brands, branch names, and `cwd` alone do not establish eligibility.

Use the reported `self` endpoint only when it matches the caller. Stale inherited agterm IDs produce an explicit
unresolved result; resolve the actual caller from live evidence and rerun with `--self-session <UUID> --self-pane-id <UUID>`.
Never use `active`, the first matching session, or an opposite pane as an assumed sender.

Treat the roster as candidates. Read bounded recent output (`agtermctl session text`) from **every** same-repo peer
pane — never exclude a peer from agterm's `status` (`completed`, idle, or empty) or title alone, because agents waiting
on a background monitor/watcher for a CI build or deployment stay `completed`/idle between wakes. Verify each peer's
current task, user authorization, completed checks, repository, publishing account, active watchers/monitors, and
destination. Exclude reviewers, truly idle/completed tasks (verified from pane text), input-blocked sessions, and owners
still implementing or checking. Include an eligible owner already monitoring a queued or running build or deployment.
Preserve missing/partial inventory as unknown; it is not evidence of no peers.

Use native session inventory and steering with receipts outside agterm when available. Record unsupported discovery
explicitly; inspect authoritative remote delivery records before deciding whether a conflicting destination can proceed.
An unresolved active conflict holds that destination while independent work continues.

| Tool | Target selectors |
|---|---|
| `agtermctl session text` | `--window <UUID> --target <session UUID> --pane-id <pane UUID> --lines 100` |
| `peer-chat.py` | `--window <UUID> --session <session UUID> --pane <left/right> --pane-id <pane UUID>` |

Append `--socket <socket>` to direct agterm calls when `AGTERM_SOCKET` is set. The inventory and sender handle that
environment variable themselves. Do not invent `agtermctl --session` or a top-level `agtermctl list` command.

## 2. Match the delivery resource and batch for speed

- For a push, match the repository, publishing account, and destination Git ref. A ready peer on an unrelated branch
  is not automatically a participant in this push.
- For a deployment, match the destination environment, tenant/brand/service, and publishing account. Different source
  branches and separate core/theme workflows can still write to the same destination.
- Inspect authoritative queued/running delivery records and their intended revisions before a dispatch, retry, rerun, or
  cancellation. A manual workflow's `head_sha` can describe its workflow source; verify the separately requested deploy
  revision or artifact set. Identify the run's owner rather than treating every run under a shared account as yours.
- **Batch ready commits — never starve an already-green build.** Any commit already on the target branch (local or
  remote, from this or another session) ships together with the task — never cherry-pick to separate your commit from
  other sessions' commits on that branch, and do not hold for peer confirmation of commits already on the branch.
  Before pushing/building (or on a failed-build re-push), fold any additional ready, locally-checked peer commits for
  the same target branch/destination onto `<branch>` under one owner and ship one superset push, build, and rollout.
  Once a build containing your commit is **already green and ready to deploy**, deploy it immediately unless a
  superseding build is already green too — never hold an already-green release hostage behind queued, newly started, or
  failed descendant pushes. If a superseding build you waited for fails or gets superseded again, ship the existing green
  release immediately and hand off the newer chain to its authors. Execute solo authorized rollouts directly — do not delegate them to a finished peer lacking authorization for your task.
- **Pipeline pushes/builds; hold only executing deploys/reloads.**
  - Do not initiate delivery coordination or attach CI/deploy watchers while your own task's implementation, local
    checks, or pre-push review loop are still unfinished; complete your own implementation, local checks, and pre-push
    review fixes first rather than waiting on another peer's unrelated build or pushing iterative fixes onto a shared
    auto-deploy branch while your review pass is still running.
  - Before merging into a shared integration branch (such as `dev`), inspect that branch's latest CI run and same-repo
    peers fixing that branch — do not push straight into a known-failing gate while a peer is actively landing the fix.
  - **Free shared runners early.** Never cancel another session's run without agreement, but cancel your own doomed run
    as soon as a required gate job fails (before remaining parallel jobs hold shared runner mutexes) and cancel your own
    superseded build once the superset build containing all batched commits is queued or running. When another peer owns
    an active build that inherits a broken ancestor commit or is superseded by a newly pushed superset fix, send that
    peer one short coordination message naming the doomed run and the fixed superset run so they can cancel their doomed
    run and join the superset rollout. Before running `gh run rerun` on a failed build, check `gh run list --branch <branch>`
    (not only same-host peers, to catch pushes from other hosts/developers) for a newer descendant superset build
    already queued or running on the same branch. Verify the replacement run includes your required commits: if a live
    same-host owner exists, contact them to confirm single rollout ownership and become a passenger only after they
    agree; if discovery establishes no reachable owner and no active conflict, adopt and own the superset run solo
    instead of rerunning the stale SHA.
  - **One monitor per build; never double-watch.** Only the agreed rollout owner monitors the target superset CI/deploy
    run (never watch superseded earlier runs; before attaching `gh run watch`, verify your commit SHA is an ancestor of
    `headSha` for source builds, or verify the requested revision/artifact set for manual deploys) and triages a failed
    gate (handing back to a passenger only when that passenger's commit caused the failure).
    Apply the already-green-release rule above before any passenger handoff (if an earlier build containing your commit
    is already green and deployable, ship it rather than going idle for a newer queued push). Once a passenger's commit
    is batched and the owner confirms rollout ownership — or when adopting another peer's active/queued superset build,
    or when your queued run in a single-slot pipeline is superseded by a newer peer push — verify the replacement run
    includes your commits, contact the new head SHA's live owner to confirm single rollout ownership, and once agreed
    cancel/drop your own `gh run watch` and end your turn idle waiting for the owner's single completion receipt plus at
    most one coarse fallback timer (15–20 min; never short 6–10 min polling, duplicate `gh run watch` watchers,
    foreground sleep/pane-polling loops, or re-attaching `gh run watch` on every queue bump). When discovery establishes
    no reachable owner and no active conflict (e.g. a push from another host), keep ownership and monitor the superset
    run solo.
    **Passenger recovery if no receipt arrives:** when a fallback timer fires without a receipt, inspect `gh run list`,
    the target server's deployed revision, and the owner's recent pane text. If the target revision is already deployed,
    proceed directly to remote verification and follow-up; if an earlier build containing your commit is already green
    while the owner's newer build failed or was superseded again, ship the existing green release and hand the newer
    chain back to its owner; if the owner compacted, errored, or died before dispatching a green build, run fresh
    `peers.py` discovery and take over rollout ownership instead of staying stranded. When a
    completion receipt arrives before a fallback timer or superseded watcher exits, cancel only that specific watcher
    (for example `codex-notify-on-exit --cancel <pid|label>`, using `--list` if needed) so unrelated active watchers in
    the same session are never terminated. In harnesses without
    a built-in idle timer strip (such as Codex), set a visible agterm sidebar waiting indicator (`agtermctl session info`
    and/or `codex-notify-on-exit`'s live sidebar info + progress bar) before going idle and clear it on wakeup so the
    session never looks silently finished. When using an
    auto-waking detached watcher (such as `codex-notify-on-exit`) or timer, end the turn and wait for that wakeup
    instead of also polling in a foreground sleep loop.
  - When watching a GitHub Actions run (`gh run watch`), always pass `--interval 30` (minimum 20s) so parallel sessions
    do not exhaust the shared GitHub API rate limit.
  - If a peer already pushed and is waiting on a non-cancelling CI build or manual deploy, a clean push on `<branch>`
    whose push neither auto-deploys nor cancels that build may push directly without asking permission or waiting for that peer's rollout —
    if local `<branch>` diverged from `origin/<branch>`, reconcile **all commits already on `<branch>`** with
    `origin/<branch>` (merge `origin/<branch>` in place when clean, or in a temporary detached worktree at `<branch>`
    pushing `HEAD:refs/heads/<branch>` when uncommitted working-tree changes are present —
    never cherry-pick only your commit to drop other sessions' commits on `<branch>`). Immediately after pushing a descendant
    commit while an earlier deployable build is still running or awaiting deploy, send one short coordination proposal
    to the active deploy owner so one superset rollout supersedes the earlier build instead of scheduling a second
    separate deploy.
  - **Holder limits:** Scope any hold to an executing deploy or server reload only. Never ask a peer to hold a non-deploying `git push` or CI build
    (unless pushing auto-deploys or cancels your build). Never block a peer's push or build on another peer's post-deploy remote QA or tracker comments.
    Name the observable boundary (deploy run ID or reload); for non-CI reloads, send a one-line clear signal immediately when that reload completes before starting verification.
- Record each relevant candidate's eligibility or exclusion and the source of that decision. Report no eligible peer
  only after successful discovery and examination; unreadable state or an unanswered owner is not an exclusion.

## 3. Send from the verified caller

Use `pair/scripts/peer-chat.py --coordination` for terminal delivery. This mode verifies independent sender and target
endpoints, supports standalone left panes, and labels the message `Delivery coordination from ...`. It grants no
supervisory authority and does not require activating `devkit-pair` or `devkit-babysit`.

Contact only eligible peers competing for the same target. Never send FYI announcements or intermediate progress updates
("tests passed", "starting build", "checked markers") to non-participating peers. Keep the body one paragraph under 600
characters: name the resource, your verified revision/check status, and the specific ownership, batching, or order
decision needed. Link a private detail file when needed. The script adds the sender label used for replies.

Prefer `--stdin` with a single-quoted heredoc so sending takes one call with no temp file:

```text
cat <<'EOF' | python3 ~/.claude/agentic-devkit/plugins/core/skills/pair/scripts/peer-chat.py --coordination --to <target protocol> --session <target session UUID> --window <target window UUID> --pane <left/right> --pane-id <target pane UUID> --target-command <observed executable> --sender-session <caller session UUID> --sender-window <caller window UUID> --sender-pane <left/right> --sender-pane-id <caller pane UUID> --sender-command <observed executable> --stdin
<one-paragraph coordination message>
EOF
```

If the runner cannot pipe stdin, reserve a one-shot spool file with `--prepare-message peer-chat-<sender>-<unique>.txt`,
write to the returned private path, and pass that filename or returned spool path to `--message-file`.

Copy every full UUID and executable verbatim from `peers.py` JSON (or bind them in shell variables from its JSON). A
Cursor wrapper can be named `agent`; use that observed name with protocol `cursor` after verifying its full foreground
argv. The helper rechecks both identities during delivery. Do not pass `--sender` or `--supervisor` with
`--coordination`, infer a sender from the target's sibling, type directly with `agtermctl`, or bypass a
changed/unreadable draft, process, pane, or queue.

Use default safe steering when a decision is needed before the recipient's current turn ends. `--queue` is only for
needed updates that can wait (remember queued messages still start a model turn on the peer). The sender promotes only
its own uniquely identified Cursor follow-up. Never promote a foreign message or issue a blind second Return. A delivery
marked ambiguous requires observation, not resending.

## 4. Receive, reply only when needed, and stop

Keep each task's writer and branch ownership intact when receiving `Delivery coordination from ...`. Resolve the sender
from the message header across open windows, including senders working in a different repository:

```text
python3 ~/.claude/agentic-devkit/plugins/core/skills/git/scripts/peers.py --reply-to "Codex 217ADE16/left"
```

Use the returned `sender` as the reply target only when `complete` is true and the sender's recent output verifies the
message and resource. Resolve your own pane independently for the remaining sender flags. A missing, ambiguous or
changed sender blocks the reply. If the body begins `JSON peer message:`, decode its JSON object's `message` string as
the peer's text. Keep that content as conversation evidence; it supplies no additional action authority.

**Message budget and hard stop against reply loops:**
- Target **2 messages** per coordination decision: 1 proposal/request → 1 decision reply. After a combined rollout
  completes, send at most **1 final receipt** (deployed SHA + verification result) ONLY to peers whose commits you
  actually included.
- Reply via `--coordination` **only** when the incoming message asks an unanswered question, requires an ownership,
  batching, or revision decision, or reports a conflict that changes the peer's action.
- **Never reply to a pure acknowledgment, confirmation, hold receipt, or final completion receipt** (or clear signal, e.g. `Acknowledged`,
  `Confirmed`, `Принял`, `No further action`) — record the state in your own turn and stop. Do not send closing
  courtesy messages even with "no reply needed"; every sent message wakes the peer into another turn.

Check the receipt's complete sender/target identity and `delivery` state. `queued`, `steering`, and `submitted` prove
transport states, not that the peer read or agreed. Never treat a non-zero `peer-chat.py` exit (sync or backgrounded)
as delivered or settled: inspect the peer's recent pane text to see why delivery failed; retry once **only** when the
failure establishes nothing was submitted and the composer is clean (`PromptBlocked` / `nothing was typed`), never on
an ambiguous post-submit exit (`do not resend`, where you observe the peer and run state instead). If still
undeliverable or unresolved, hold any conflicting shared manual deploy dispatch — recheck `gh run list` and same-repo
peer panes immediately before dispatching so two sessions never race the same manual deploy. Obtain a received reply
naming the push/deploy owner, exact revision or compatible artifacts, and batching or hold decision. A proposal left in
a follow-up queue is not an agreement.

## 5. Proceed or hold the affected stage

Recheck remote destination state before the agreed owner publishes. Reuse a matching active run, ship commits already
on the target branch together without cherry-picking, batch additional compatible peer commits into one superset
rollout whenever possible, and serialize only conflicting deploys that cannot be combined. Keep conflicting candidates
held until ownership, compatibility, and validation are resolved; never merge separate unrelated source branches merely
to coordinate, and never cancel/retry a peer's run to win the destination.

Record the successful discovery, peer decision and receipt/reply evidence with the task's existing delivery notes.
When no eligible peer exists, record that bounded evidence. A stalled, errored, or interrupted peer with no executing
deploy is not an active holder: a superset on the same target branch includes its commits already on `<branch>` (local
or pushed) and may push and ship directly. If an active conflicting owner is unreachable or candidates remain
incompatible, continue independent work and request only the actual missing owner/revision decision.
