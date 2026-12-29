---
name: wrapup
description: >-
  close out finished work — sweep this session's leftovers, verify, commit, push, clean up the worktree, and
  report SHAs. Invoke on "wrapup", "commit and push", "коммить и пушь", "remove worktree", or any request to
  finish/ship the current task. Do NOT invoke on a status question ("did you push?"). Does NOT deploy, review
  code, or open PRs.
---

# Wrapup

> Paths like `plugins/<plugin>/…` resolve under the devkit clone root (`~/.local/share/agentic-devkit` — this skill's symlink target), not the project root.

Ship the finished task and prove it shipped. Every claim in the final report comes from a command you ran.

Invoking wrapup authorizes commit and push (`git-commit-workflow.md` §4). It does not authorize deployment. If the same prompt also asks to deploy, continue into the project's deployment flow (§6) after pushing; resolve the destination from the prompt, the environment where the active reported issue emerged (task discussion, QA remarks, URLs, or attachments), active release context, or a single project target, and ask only if staging vs production remains unclear after checking that context. A status question is not an invocation: when the user only asks whether something was pushed, answer from `git rev-parse` and `git status`, and change nothing.

## Step 1 — Scope: this session's task, not the repository

The commit list comes from what **this session** changed. `git status` is a detector, never the source of truth.

1. List the paths you created or modified in this session, plus the artifacts your changes generated (migrations, lockfiles, generated clients).
2. Group them by repository — a session often spans backend + frontend, or a main checkout plus a worktree. Run `git worktree list` in each.
3. State the scope (repos + session paths) before touching git. Ask via `plugins/core/conduct/clarification-protocol.md` when a path's ownership is unclear.

## Step 2 — Sweep and triage (per repo)

```bash
git status --porcelain=v1 -unormal                          # modified, deleted, untracked, unmerged
git stash list
upstream=$(git rev-parse --abbrev-ref --symbolic-full-name @{u} 2>/dev/null)
if [ -n "$upstream" ]; then git log --oneline "$upstream"..HEAD; else echo "no upstream — every local commit is unpushed"; fi
```

Every dirty path outside the session list gets triaged before anything is staged:

| Bucket     | Test                                                                                                     | Action                                                         |
|------------|----------------------------------------------------------------------------------------------------------|----------------------------------------------------------------|
| `session`  | In the session list                                                                                        | Commit (Step 4)                                                |
| `related`  | Not this session's, but same feature/module/branch — and no signal of a live owner                          | Report it, say why it looks related **and that its owner is unverified**, offer to include; commit only on an explicit yes |
| `parallel` | Any live-owner signal, or the user said another session is running here                                     | Inform only. Never offer to commit, never drop                 |
| `drop`     | Untracked scratch, debug output, or temp artifact created by this session                                | Remove and list in Step 7 report                               |

Ownership evidence, strongest first:

| Signal | Proves | Use |
|--------|--------|-----|
| Your own session list (files you wrote) | Session ownership | Commit (or remove, for untracked scratch/temp files) |
| `git worktree list --porcelain` | Which paths and branches are checked out elsewhere | Another worktree's dirt is never yours — report that worktree, never sweep it |
| `test -e "$(git rev-parse --git-path index.lock)"` | A git process is mid-operation here | Stop; report contention, do not stage |
| File mtime, `pgrep claude/codex`, git author identity | Nothing about ownership — parallel agents share your identity and touch files for many reasons | Never use as commit evidence |

- **`parallel` wins ties.** A path outside the session list is `related` only when it is task-related and nothing suggests a live owner; anything else is `parallel`. Ownership cannot be proven for a path you did not write, so every `related` offer states that out loud — the user, not the skill, resolves it.
- **Triage applies to uncommitted/pre-staged working-tree paths only.** Commits already on the target branch (e.g. `master` / `main`, including other sessions' local commits shown by `git log "$upstream"..HEAD`) are not `parallel` dirt — they ship together with this task in Step 5.
- **Never sweep on the user's behalf.** No `related` path is staged without a yes naming it.
- A path already dirty **before** this session and edited by it carries mixed hunks; path-level staging cannot separate them. Report the mix and let the user decide.
- Deleted and unmerged paths are leftovers too. Resolve or report them; never resolve a conflict blind.
- When asked to reconcile leftover edits, verify the target branch against its remote and compare the actual hunks
  and their purpose against that revision. If shipped from another checkout, check the delivery commit too. Record
  which hunks are duplicates and which still fix a present problem. Apply the ownership and cleanup rules to each action.
- Sweep debris inside the code you wrote: debug prints, commented-out code, TODO markers you introduced, disabled tests.
- Remove untracked scratch, debug, or temp files this session created without asking, and list them in the Step 7 report. Never drop tracked, pre-existing, or unowned paths without explicit confirmation.

## Step 3 — Verify

Run `plugins/core/conduct/verification-loop.md` (lint → typecheck → test → security) **before** the push, not after.

Skip only for docs-only or config-only changes, and say that you skipped it.

## Step 4 — Commit

Follow `plugins/core/conduct/git-commit-workflow.md` for commit mechanics — safety protocol (§1), amend rules (§2), ordered steps (§3), scope discipline (§4: literal pathspecs, never a bare `git commit`), HEREDOC message. §4's "do not push unless asked" default is lifted by the wrapup request itself; every other rule applies unchanged.

Commit the `session` bucket plus any `related` paths the user approved. Split into logical commits when the groups are unrelated. Never stage a `parallel` path.

## Step 5 — Push

- Run the delivery coordination gate in `plugins/core/conduct/git-commit-workflow.md` §4 before pushing. Use
  `delivery-coord.py submit` per `plugins/core/skills/git/references/coordination.md`, and apply
  `git-commit-workflow.md` §6 (`guard-dispatch` / `guard-rerun`) before any separately authorized deployment dispatch or
  build rerun. This user-invoked workflow authorizes bounded delivery coordination; manual pair selection is not
  required.
  Act on the returned decision:
  - **`already_delivered`**: verify the target ref/revision and proceed to Step 6–7 without a redundant push.
  - **`coalesce_wait`**: wait the short coalescing window (`wait_seconds`) so concurrent ready commits batch into one
    push, then re-run `submit`.
  - **`passenger`**: record `intent_id`, the active `owner`, and the tracked run/SHA in Step 7 and exit cleanly without
    pushing a duplicate or attaching a duplicate `gh run watch` (resume via `delivery-coord.py resume --intent <id>` if
    post-deploy verification is also requested).
  - **`queue_push`**: push your fast-forward commit using the issued `push` decision token so CI queues it behind the
    active non-cancelling run (do not launch a second monitor or release the owner's lease); for push-only closeout or
    an independent destination, close your intent with `delivery-coord.py ack --intent <intent_id> --delivered-sha <pushed-sha>`.
  - **`owner`**: proceed with the push below and start one locked monitor (`delivery-coord.py monitor --daemon`) if
    watching CI/deploy, or close out a push-only lease with `delivery-coord.py release --resource <key> --delivered-sha <pushed-sha>`.
  - **`blocked`**: resolve the conflict before pushing; treat incomplete discovery or an unresolved conflict as blocked.
- **Ship commits already on the target branch together.** Other sessions' commits already committed on the target branch (`master` / `main` / deploy branch, local or pushed) push and deploy with this task — never cherry-pick, isolate your single commit, or block the push/deploy to exclude them. If local `<branch>` diverged from `origin/<branch>`, reconcile all commits on `<branch>` with `origin/<branch>` per `git-commit-workflow.md` §4 (merge `origin/<branch>` in place when clean, or in a temporary detached worktree at `<branch>` pushing `HEAD:refs/heads/<branch>` when uncommitted changes exist, then remove the temp worktree). Only an unresolved merge conflict or failing required check blocks pushing.
- Push the current branch. With no upstream, push with `-u` (`git push -u origin HEAD`) so the tracking ref exists; then verify `git rev-parse HEAD` equals `git rev-parse @{u}` (or verify `origin/<branch>` includes your commit SHA when pushed via a temporary detached worktree from a dirty checkout).
- Never open a PR/MR unless the user asked. Push to the branch directly.
- Merge into another branch (`dev`, `master`, a downstream repo) only when the user asked or the project's documented flow requires it. Never invent a branch flow.
- Force-push only on an explicit request in this turn.

## Step 6 — Worktree cleanup

Follow `plugins/core/conduct/parallel-sessions.md` for every worktree or temporary clone created in this session. After Step 5, remove each clean session worktree even when its branch is unmerged; verify it is absent from `git worktree list`. Keep the branch unless the user asks to delete it. Remove a temporary clone only after confirming it holds no unique work. Never force-remove a dirty, locked, or ambiguously owned checkout; report its path and state as a leftover.

## Step 7 — Report (the deliverable)

One row per repo, every cell taken from a command:

| Repo | Branch | Commits | HEAD | Remote | Verify | Leftovers |
|------|--------|---------|------|--------|--------|-----------|
| `api-x` | `feature/y` | 2 | `a1b2c3d` | `a1b2c3d` ✅ | tests 42 ✅ | none |

Then list: scratch files removed, leftovers left behind and why, steps skipped, actions the user must take.
Report the coordination result: confirmed peers and push owner, or the evidence that no eligible peer was found.

Never write "pushed" without the local/remote SHA match beside it. Apply `plugins/core/conduct/readiness-gate.md` before handoff.

## Hard rules

- Do not run reviewer skills, browser QA, or refactors here. Wrapup ships what exists.
- Do not fix unrelated defects found mid-sweep. Report them. Exception: when a required CI/build gate blocks an
  authorized push or deployment on an unrelated failure, check local branches/peers for an existing fix and propose fixing or cherry-picking the CI blocker instead of abandoning the rollout silently.
- Do not commit secrets (`.env`, credentials, tokens) or machine-local artifacts.
- Do not run `reset --hard`, `clean -fd`, or `push --force` without an explicit request in this turn.
- Stop and ask when the branch target or a leftover's owner is ambiguous.
