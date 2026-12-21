# Delivery coordination

Use this procedure inside an already-authorized push or deployment workflow. Bounded contact with verified eligible
delivery owners is part of that workflow; an explicit user restriction on messaging still applies. Discovery does not
authorize publication, and sending a message does not authorize another agent's edits or solo deployment.
When two or more peers each hold verified user authorization (confirmed from pane text) for ready, locally-checked
commits targeting the same branch and destination, combining those commits into one superset push, build, and rollout
is the default fast path — it does not expand scope or require another user prompt.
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
- **Batch ready authorized commits by default.** When multiple peers have ready, locally-checked, user-authorized
  commits for the same target branch/destination — before a push/build starts, or when a failed build requires a new
  push — fold (cherry-pick/fast-forward) those commits onto the target branch under one agreed owner, verify the
  combined revision once, and ship one push, one build, and one rollout instead of separate sequential rollouts.
- **Pipeline instead of waiting through an entire rollout.**
  - When a peer has already pushed and is only waiting on a non-cancelling CI build or manual deploy, a clean
    fast-forward commit on top of `origin/<branch>` whose push does not auto-deploy or cancel the peer's active build
    (such as a push-only commit or one queuing its own CI build) may push directly without asking permission or waiting for that peer's rollout —
    coordinate only when dispatching a shared deploy.
  - When a peer's CI build is already running (deploy not yet dispatched) and a compatible authorized commit becomes
    ready for the same target branch and also needs deployment, do not sit idle through the entire build + deploy cycle:
    push the superset commit now so CI builds it right away, and coordinate to ship one rollout of that superset
    revision instead of back-to-back deploys.
  - When a deploy workflow or server config/env reload is already executing on the shared destination, wait only on the
    conflicting deploy dispatch. Reconcile your authorized commit onto a clean `origin/<branch>` worktree (cherry-picking
    only your session's commit when the local branch carries unrelated divergence) and start a non-deploying push/build
    immediately when the repo's workflow allows it so the image is ready as soon as the in-flight deploy/reload clears.
  - **Holder-side hold limits:** Scope any hold to the conflicting deploy or reload window only.
    Never ask a peer to hold a non-deploying `git push` or CI build (unless pushing to that ref auto-triggers a
    conflicting deploy), and never extend a hold through post-change verification, browser QA, or tracker updates.
    Name the concrete observable boundary (such as a deploy run ID or container reload) so the peer can proceed once it
    clears; if you hold a peer for a non-CI operation (such as an SSH env/config reload), send a one-line clear signal immediately when that reload completes — before starting verification or other work (the peer does not reply to that clear signal).
  - Never block a peer's push or build on another peer's post-deploy remote QA or tracker comments.
- **Keep solo rollouts with their authorized owner.** Execute your own authorized push/build/deploy directly when no
  active peer rollout is combining with yours; do not delegate a solo rollout to a finished peer who has no user
  authorization for your task.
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
transport states, not that the peer read or agreed. Obtain a received reply naming the push/deploy owner, exact revision
or compatible artifacts, and batching or hold decision. A proposal left in a follow-up queue is not an agreement.

## 5. Proceed or hold the affected stage

Recheck remote destination state before the agreed owner publishes. Reuse a matching active run, batch compatible
authorized commits into one superset rollout whenever possible, and serialize only conflicting deploys that cannot be
combined. Keep conflicting candidates held until ownership, compatibility, and validation are resolved; never merge
unrelated or unauthorized source branches merely to coordinate, and never cancel/retry a peer's run to win the
destination.

Record the successful discovery, peer decision and receipt/reply evidence with the task's existing delivery notes.
When no eligible peer exists, record that bounded evidence. If an eligible owner is unreachable or candidates remain
incompatible, continue independent work and request only the actual missing owner/revision decision.
