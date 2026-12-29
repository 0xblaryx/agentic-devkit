# Git Commit Workflow

Only create commits when the user explicitly asks (including by invoking an authorized delivery workflow such as `wrapup` or `devkit-followup` with a resolved destination). If the request is ambiguous, ask first — never commit proactively. The user must request a commit in the current query or in a standing user rule; otherwise do not commit.

## 1. Safety protocol

- Never update the git config.
- Never run destructive or irreversible git commands (`push --force`, `reset --hard`, etc.) unless the user explicitly requests them in the query or a standing user rule.
- Never skip hooks (`--no-verify`, `--no-gpg-sign`, etc.) unless the user explicitly requests it.
- Never force-push to `main`/`master`; warn the user if they request it.
- Use non-interactive git commands with explicit targets; `git rebase -i` and `git add -i` require input this environment cannot provide.
- Never resolve merge or rebase conflicts blindly with wholesale `--ours`/`--theirs` or blanket "keep `master`/branch" overrides on shared files. Inspect both parents' intent against the merge base per conflicted hunk, preserve expected functionality from both sides unless one side explicitly supersedes the other, check for unresolved entries and leftover conflict markers in both the working tree and index (`git ls-files -u`, `git diff --check`, and `git diff --cached --check`), and run the verification loop (`verification-loop.md`) before reporting the merge complete.
- Never commit files that likely contain secrets (`.env`, `credentials.json`, tokens). Warn the user if they specifically request committing those.

## 2. Amend rules

Avoid `git commit --amend`. Use `--amend` only when ALL of these hold:

1. The user explicitly requested amend, OR the commit SUCCEEDED but a pre-commit hook auto-modified files that must be included.
2. HEAD was created by you in this conversation (verify: `git log -1 --format='%an %ae'`).
3. The commit has NOT been pushed (verify: `git status` shows "Your branch is ahead").

- If a commit FAILED or was REJECTED by a hook, never amend — fix the issue and create a NEW commit.
- If the commit was already pushed, never amend unless the user explicitly requests it (it requires a force push).

## 3. Steps when asked to commit

1. Run in parallel: `git status` (untracked files and the pre-existing index), `git diff` (staged + unstaged changes), `git log` (match this repo's message style).
2. Draft the message from the intended commit scope:
   - Classify the change: `add` = wholly new feature, `update` = enhancement to existing feature, `fix` = bug fix; also `refactor`, `test`, `docs`.
   - Keep it concise (1–2 sentences) and focus on the **why**, not the **what**.
   - Ensure it accurately reflects the changes and their purpose.
3. Run sequentially: stage only the intended paths → commit only those paths → inspect the committed path list → run `git status` to verify success and preserve unrelated staged work.
4. If the commit fails on a pre-commit hook, stop. Fix the issue and create a NEW commit (see §2); never let the next commit carry the rejected commit's staged files.
5. If there is nothing to commit (no untracked files, no modifications), do not create an empty commit.

## 4. Scope discipline

- Run the transactional coordinator and delivery gate in the owning Git skill's
  [delivery coordination procedure](../skills/git/references/coordination.md) (`delivery-coord.py submit` /
  `guard-rerun` / `guard-dispatch` / `guard-cancel`) when its delivery gate applies.
- Treat every path staged before the current task as foreign work unless the user explicitly includes it.
- Keep scope isolation limited to uncommitted and pre-staged working-tree paths. Any commit already committed on the
  target release/default branch (such as `master` or `main` — whether already on `origin/<branch>` or committed locally
  on `<branch>` by another session) ships and deploys together with the current task. Never cherry-pick, isolate a
  single commit, or block pushing/deploying to exclude other sessions' commits already on that branch, and do not
  require peer confirmation or extra user authorization to include them.
- When local `<branch>` has diverged from `origin/<branch>` (behind and ahead with local commits), reconcile **all
  commits already on `<branch>`** with `origin/<branch>` instead of cherry-picking only your commit onto
  `origin/<branch>`:
  - If the checkout is clean, fetch and merge `origin/<branch>` (or rebase onto `origin/<branch>` when the repository
    mandates linear history), run required checks if incoming changes affect them, and push `<branch>`.
  - If the checkout has uncommitted changes, create a temporary detached worktree at local `<branch>`
    (`git worktree add --detach <tmp> <branch>`), merge `origin/<branch>` there (preserving every local commit SHA so
    local `<branch>` becomes an ancestor of `origin/<branch>`), verify if needed, push `HEAD:refs/heads/<branch>`, and
    remove the temporary worktree without touching the dirty checkout. Only an unresolved merge conflict or a failing
    required check blocks the push.
- Pass intended paths to both `git add --` and `git commit --`. A bare `git commit` sweeps the whole index, including unrelated work staged before this task. Exception: completing an active merge or rebase (`MERGE_HEAD` or rebase in progress) forbids partial pathspec commits; inspect the entire resolved index (`git status --short`, `git diff --cached --stat`), verify ownership of every staged path, and finalize with `git commit` (or `git rebase --continue`) only when no foreign paths are mixed in.
- Pass file names as literal pathspecs (`:(literal)path`) when constructing commands. Reject empty path arguments; an empty pathspec can match the whole current directory.
- After any hook runs, inspect `git show --name-status --format= HEAD` and `git status --short`. Hooks can modify or stage files; never discard, unstage, or absorb unexpected paths without inspecting them.
- Limit commit-phase commands to git commands and use their output for inspection; conduct code exploration before the commit phase.
- Do not push to the remote unless the user explicitly asks (including via an authorized delivery workflow such as `wrapup` or `devkit-followup` with a resolved destination).
- Before preparing a staging-only delivery, identify the project's staging integration ref and the refs that trigger
  production builds or releases. Use the documented staging path and limit remote writes to the refs it requires.
  A source branch based on the release branch can preserve the required ancestry without updating the remote release
  branch. If staging requires a push that also triggers production work, state the side effect and get authorization
  for that push before proceeding.
- Before merging or pushing into a shared integration branch (such as `dev` or `staging`), finish any open pre-push
  review loop (do not push iterative fixes onto a shared auto-deploy branch while your review pass is still running)
  and check that branch's latest CI run status and same-repo peers working on that branch. If the latest run already
  failed on an unrelated gate and a peer is actively fixing it, coordinate and batch onto that fix instead of pushing
  straight into the broken gate and queueing a duplicate doomed build.
- After the session's own required local checks pass and its delivery is authorized, discover possible same-host peers
  through read-only session inventory and recent task output. Before sending any message, verify that each recipient is
  currently preparing an authorized push to the same repository and Git target under the same publishing account, with
  implementation complete and required local checks passed.
- Exclude idle sessions, completed tasks, sessions awaiting user input, read-only tasks, and peers still implementing
  or running local checks — after verifying from recent pane text, never from agterm's `status` (`completed`/idle) or
  title alone (agents waiting on background CI/deploy watchers show as `completed` or idle between wakes). Treat
  missing, stale, or ambiguous activity or delivery evidence as ineligible. A shared cwd, session title, running agent
  process, or UI selection (`active`) does not establish delivery readiness. Re-run discovery before each subsequent push.
- Contact only eligible peers individually to confirm readiness. Never broadcast readiness probes, type into idle
  composers, or submit queued text to discover whether a session wants to participate. Recheck eligibility before sending
  a follow-up or Enter; a previous probe does not authorize waking an excluded session.
- Treat bounded contact with verified eligible delivery peers as part of the user-invoked publishing workflow. Honor
  explicit user restrictions; do not ask for a second messaging approval within that authorized scope. Manual pairing
  and supervision are separate workflows and are not prerequisites for this contact.
- Use native steering with identity and delivery receipts, or the verified sender's `--coordination` mode with both
  sender and target endpoints pinned. Preserve drafts and queue ownership; do not improvise terminal typing. Verify a
  received reply before treating transport delivery as an ownership agreement.
- Include additional live peers' separate-branch or unpushed work from other checkouts only when those peers confirm
  readiness (commits already committed on the target branch, locally or on `origin/<branch>`, are included
  automatically without peer confirmation or extra user approval); agree one push owner and verify the combined
  candidate within the authorized branch flow, preserving each session's commit ownership (combining independently
  authorized commits onto the same target branch does not require another user prompt). When a peer has already pushed
  and is only monitoring a non-cancelling CI build or manual deploy, a clean fast-forward push that neither auto-deploys
  nor cancels that build proceeds directly without asking that peer for a hold. Proceed independently when no eligible
  peer is evident or promptly confirms; do not poll or remind excluded peers. The current session's required checks and
  verification of any combined candidate remain mandatory. Participants confirm inclusion instead of pushing duplicates,
  and stop without replying to pure acknowledgments or final receipts.
- Apply §6 separately when deployment is authorized; shared deployment destinations can collide across Git targets.
- Pass every commit message via a HEREDOC to preserve formatting:

```bash
git commit -m "$(cat <<'EOF'
Commit message here.

EOF
)" -- ':(literal)path/to/file'
```

## 5. Release tag safety

- Before preparing a release or deployment, compare Git refs and the target's existing builds, releases and deployed revision. Reuse matching published artifacts and perform only the remaining authorized steps; a matching version label alone does not prove matching contents.
- For a request to promote or deploy an existing commit, verify the revision and the supported delivery path for the exact
  target before editing code. Use an existing supported path when available. If delivery requires a code or workflow
  change outside the authorized scope, identify the prerequisite and ask before making that change.
- Publish tags or forge releases only when the user explicitly asks.
- Abort the release workflow on any failed prerequisite or helper command. Never continue with an empty version, platform, notes value, or target revision.
- Verify the proposed tag is absent both locally and on the remote before creating it. An existing tag on another history line is still a collision.
- Preview the exact target commit SHA before confirmation. Create the tag at that reviewed commit and pass the existing tag or explicit target to the forge CLI; never rely on the forge's default-branch target.
- Verify the final tag resolves to the intended commit before reporting the release as complete.

## 6. Shared deployment destinations

- Apply this gate before **every** authorized deployment dispatch, build rerun tied to that destination, retry,
  cancellation, or replacement — including standalone deploy requests where `wrapup` was not invoked, and again after
  waiting on a CI build or monitor. A commit/push request does not authorize deployment or peer messages about deployment.
- Follow the [delivery coordination procedure](../skills/git/references/coordination.md) (`delivery-coord.py submit`,
  `guard-dispatch`, `guard-rerun`, `guard-cancel`, `monitor --daemon`, and `resume --intent`) to atomically claim
  ownership or join as a passenger, pin exact release SHAs, and avoid duplicate watchers or obsolete reruns. Fall back
  to `peers.py` + `peer-chat.py --coordination` only when a target lacks ledger/mailbox support. The authorized
  deployment workflow includes that bounded coordination; the transport itself grants no deployment or supervisory
  authority.
- Pin the repository, publishing account, destination environment, tenant/brand or service, and intended immutable
  revision. Different source branches or commit SHAs can still collide at that destination.
- Inspect queued/running deployment records and recent same-host session output read-only. Match the destination,
  not just a branch or workflow name; independent core/theme workflows can write to the same environment. Record run
  IDs, intended revisions, and verified live session/pane owners before acting.
- Contact only peers whose recent output establishes an authorized delivery to that destination under the same
  publishing account, with implementation complete and required local checks passed. Include owners already monitoring a queued or running delivery
  (read recent pane text for every same-repo peer even when agterm `status` is `completed` or idle, because background
  watchers leave the pane idle between wakes);
  exclude truly idle/completed sessions (verified from pane text), sessions awaiting input, read-only work, and peers still implementing or checking.
  Apply §4's pinned sender, empty-composer, separate Return, submission verification, and recheck rules to every message.
- Agree one deploy owner, exact revision or compatible artifact set, and rollout order with each confirmed participant.
  Reuse a matching active run. Commits already committed on the target branch (`master` / `main` / deploy branch,
  whether local or already pushed by another session) always deploy together with the task in one rollout — never
  cherry-pick, split out your commit, or hold deployment to exclude other sessions' commits already on that branch.
  When multiple peers have ready commits for the same target branch and destination,
  combining their ready commits onto that target branch into one superset push, build, and rollout is preferred over
  separate sequential rollouts and does not require a new user prompt (including when a failed build requires a
  re-push, or when a newer commit can supersede a still-building revision before deploy).
  **Never starve an already-green build:** superset batching applies before a build is green, not as an unbounded hold
  on an already-green deployable release. Once your build is green and ready to deploy, ship it immediately unless a
  superseding build is already green too — never hold an already-green release waiting on a queued, newly started, or
  failed descendant build. If you waited once for a superseding build and it fails or is superseded again, deploy the
  existing green release immediately and hand off the newer chain to its authors.
  Never merge source branches merely to coordinate deployment. Scope any hold to the conflicting deploy or reload window only:
  never ask a peer to hold a non-deploying push or CI build, never extend a hold through post-change verification,
  remote QA, or tracker comments, and send an immediate clear signal when a non-CI reload finishes (before starting
  verification) so no peer is left stranded. When a deploy or reload is executing, wait only on the conflicting deploy
  dispatch — push/build right away when non-deploying (reconciling all commits already on local `<branch>` with
  `origin/<branch>` in a temporary detached worktree at `<branch>` if the checkout is dirty or diverged — never
  cherry-picking to drop other sessions' commits on `<branch>`), and serialize only incompatible candidates through the
  project's deployment mechanism after rechecking destination state.
  Keep coordination exchanges minimal (1 proposal + 1 decision reply, plus at most 1 final receipt to included peers or
  1 unhold signal); never reply to pure acknowledgments, confirmations, clear signals, or completion receipts.
- Hold the affected destination when an active delivery conflicts and its owner, authorization, or intended order is
  unresolved — including when `peer-chat.py` exits non-zero or an ownership proposal goes unanswered (retry once only
  when nothing was typed/submitted; on ambiguous exits observe without resending, and never silently race a shared
  manual deploy dispatch without rechecking peer panes and `gh run list` first). A stalled, errored, or interrupted
  peer with no executing deploy is not an active holder — a superset on the same target branch includes its commits
  already on `<branch>` (local or pushed) and may push and roll out directly. Continue independent work; ask the user
  to settle incompatible target revisions when peers cannot.
  Never cancel, replace, or repeatedly redispatch another session's run to make your candidate win. A cancellation or
  replacement requires authorization covering that action and agreement with the verified active owner, or an explicit
  user decision resolving the conflict. Conversely, cancel your own doomed run immediately when a required gate job
  already failed (so remaining parallel jobs do not hold shared runner mutexes), and cancel your own superseded build
  run once a newer superset build containing all batched commits is queued or running on the same branch and no active
  owner still needs the older revision. When an active build owned by another peer inherits a broken ancestor commit or
  is superseded by your newly queued superset fix, send that peer one short coordination message naming the doomed run
  and the fixed superset run so they can cancel their doomed run and batch into the superset build. Before running
  `gh run rerun` on a failed build, check for a newer superset build already queued or running on a descendant commit of
  the same branch; verify it covers your required commits, and if a live same-host owner exists obtain their ownership
  agreement before dropping your watcher (otherwise own the existing superset run solo instead of rerunning the stale
  revision).
- Proceed independently when no conflicting delivery or eligible peer is evident. Report the owner/order or the
  no-conflict evidence, then verify the final deployed revision and required remote checks before claiming delivery.
