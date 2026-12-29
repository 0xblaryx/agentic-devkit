# Delivery coordination

Use this procedure inside an already-authorized push or deployment workflow (`wrapup`, `devkit-followup`, or an explicit
deploy request). Discovery or messaging never grants publication authority. Keep manual pair programming (`[peer chat]`)
in `devkit-pair`; delivery coordination uses its own transactional ledger (`delivery-coord.py`) and `[delivery coord]`
mailbox wakeups.

## Core loop

```text
submit ready intent -> act on decision -> monitor once (owner) or wait idle (passenger) -> resume by intent_id -> verify live
```

Finish your own implementation, local checks, and pre-push review loop **before** entering this loop — never push
iterative review fixes onto a shared auto-deploy branch while your review pass is still running.

### 1. Submit a ready intent

Run the transactional coordinator (`~/Library/Application Support/agterm-delivery-coord/ledger.db`) before every push,
CI rerun, cancel, or deployment dispatch:

```bash
python3 ~/.local/share/agentic-devkit/plugins/core/skills/git/scripts/delivery-coord.py submit \
  --repo <checkout> --branch <branch> [--destination <env-key>] \
  --required-sha <commit-sha> [--artifact-scope <all|brands>] \
  [--harness <harness> --command <cmd>] \
  [--green-run-id <id> --green-sha <sha>] [--runner-busy]
```

`submit` atomically claims/renews the resource lease with a monotonic `generation`, auto-registers the `agy` doorbell
endpoint when running in Antigravity CLI, and issues a scoped decision token for `delivery-coord-gate.py`. Act on its
returned `decision`:

| Decision | Required action |
|---|---|
| `already_delivered` | Required SHA is already served — proceed directly to live verification. |
| `coalesce_wait` | Shared runner is busy and no green build covers your commit yet. Wait `wait_seconds` (30–60s window, capped at 90s from oldest intent) so concurrent ready commits combine into one push, then re-run `submit` passing `--intent-id <intent_id>`. |
| `owner` | You hold the single lease (`generation`) for this resource. Fold ready commits onto `<branch>`, push/dispatch through the typed guards below (`guard-dispatch` is required before deploying), and launch **one** background monitor (`delivery-coord.py monitor --daemon --generation <gen> --deployed-scope <all|brands>`) — or call `delivery-coord.py release --resource <key> --delivered-sha <sha>` after a push-only closeout with no monitor. |
| `queue_push` | An active owner is already monitoring a non-cancelling CI run on `<branch>` and your commit is a clean fast-forward descendant. Push immediately using the issued `push` decision token so GitHub Actions queues your build behind the active run; do **not** launch a second monitor or release the owner's lease. If awaiting the queued CI run, stop idle for the `[delivery coord]` `lease_released` wakeup; if push-only or proceeding to an independent destination, close your intent with `delivery-coord.py ack --intent <intent_id> --delivered-sha <sha>`. |
| `passenger` | Record `intent_id` in your notes and stop idle. Do **not** push duplicates, attach `gh run watch`, or dispatch a second deploy. Wait for the `[delivery coord]` mailbox wakeup (plus at most one 15–20 min fallback timer). |
| `blocked` | Active conflict or stale lease — reconcile GitHub runs and destination state before acting. |

### 2. Typed guards for mutations

Never run bare `gh run rerun`, `gh workflow run`, or `gh run cancel` on a shared pipeline; use the atomic guards so
obsolete reruns and duplicate dispatches are blocked before consuming runner capacity:

- **Rerun:** `delivery-coord.py guard-rerun --repo <checkout> --branch <branch> --run-id <id> [--workflow-file <wf.yml>] [--required-sha <sha>]`
  Refuses obsolete reruns when an already-green build (`use_green`), active successor (`adopt_successor`), or newer
  branch tip (`awaiting_successor`) exists, and refuses rerunning a SHA that lacks `--required-sha`; issues a run-scoped
  decision token only on `allow_rerun`.
- **Deploy dispatch:** `delivery-coord.py guard-dispatch --repo <checkout> --workflow <wf> --branch <branch> --destination <env-key> --expected-sha <sha> [--build-run-id <id>] [--pin-expected-sha] --execute`
  Acquires the destination lock, checks for an already in-flight rollout, persists `operation_id`, rejects stale
  generations, and pins `expected_sha` / `build_run_id` when the workflow supports them. If dispatch times out
  (`reconcile_needed`), inspect GitHub and the target server before retrying.
- **Cancel:** `delivery-coord.py guard-cancel --repo <checkout> --run-id <id> --reason failed_gate|superseded [--required-job <name>] [--allow-superseded-cancel]`
  Allows cancelling a doomed run whose named `--required-job` gate already failed on the current attempt; refuses
  cancelling an active healthy run merely for a newer revision unless explicitly authorized under project policy.

### 3. Monitor once and wake passengers

Only the `owner` starts the single locked background monitor:

```bash
python3 ~/.local/share/agentic-devkit/plugins/core/skills/git/scripts/delivery-coord.py monitor \
  --resource <resource_key> --repo <checkout> --branch <branch> --workflow <wf> --run-id <id> \
  --generation <gen> --deployed-scope <all|brands> --interval 30 --daemon
```

- Enforces one monitor per resource via `flock` and minimum `--interval 20` (default `30s`).
- **End your turn after launching `--daemon`:** stop idle and let the `[delivery coord]` mailbox wakeup resume you. Never
  stay mid-turn in a `sleep` or polling loop while a notifying monitor is running — `codex queue` only drains between
  turns, so already-handled events pile up and replay in a burst when the turn ends. Pass `--no-notify` only if you
  intentionally poll in-turn without mailbox wakeups.
- On single-slot queue replacement (`cancelled` + newer descendant run), seamlessly adopts the successor run in SQLite
  with **zero passenger wakeups**.
- On terminal completion, persists the outcome in SQLite first, then delivers deduplicated `[delivery coord]` wakeups
  (at most one per `(session_id, pane_id)` per run) via `mailbox-chat.py send-to` (`agy` doorbell / `codex queue` /
  Claude `asyncRewake`), falling back to hardened `peer-chat.py` or the durable ledger inbox — waking both covered
  intents (`delivery_completed`) and waiting uncovered or requeued passengers (`lease_released`, on both uncovered
  success and failure/release). `delivery-coord.py release` never self-notifies the caller.

### 4. Resume after wakeup, compaction, or fallback timer

Reload exact state from the ledger instead of scraping terminal scrollback:

```bash
python3 ~/.local/share/agentic-devkit/plugins/core/skills/git/scripts/delivery-coord.py resume --intent <intent_id>
```

- `verify_live`: proceed to remote checks and ack the event (`delivery-coord.py ack --event <event_id>`). Never reply
  to `[delivery coord]` completion notices.
- `triage_failure`: inspect the failed run; fix only if your commit caused it.
- `takeover_eligible`: owner lease expired or released without covering your intent (`lease_released`) — verify live GitHub/server state, then call `delivery-coord.py claim --resource <key> --expected-generation <gen>` (or re-run `submit --intent-id <intent_id>`) atomically before taking over.

## Canonical rules

- **Ship commits already on the target branch together:** Any commit already on `<branch>` (local or `origin/<branch>`)
  ships with the task — never cherry-pick to drop another session's commits or ask peer confirmation for them. When
  local `<branch>` diverged in a dirty checkout, reconcile in a temporary detached worktree at `<branch>`.
- **Never starve an already-green build:** Coalescing and superset batching apply *before* a build is green. Once a build
  covering your commit is already green and deployable, ship it immediately rather than waiting on a queued, newly
  started, or failed descendant push.
- **Scope holds to executing deploys/reloads only:** Never block a peer's independent work or post-deploy remote QA.
- **Cross-host caveat:** The local SQLite ledger arbitrates same-host sessions; always verify remote GitHub runs and
  target server revision before mutating when another host or human operator may also publish.

For manual peer inspection (`peers.py`), direct `peer-chat.py --coordination` fallback, Cursor/Grok handling, and
transport error recovery, see [coordination-troubleshooting.md](coordination-troubleshooting.md).
