---
name: devkit-followup
description: >-
  publish task estimates or implementation/bugfix follow-ups. Use for "followup estimate", "implementation follow-up",
  "переоцени задачу", or "исправь замечания QA". Comment-only: devkit-comment; full pipeline: devkit-task.
---

# Followup

Complete the requested follow-up on each named tracker task and verify its saved tracker updates.
For estimation requests, gather the task context and publish the resulting estimate using **Estimation follow-up** below.
For implementation reports, resolve remaining implementation gaps and post verified work answering the QA remarks;
when none exist, use the task description as the report source. Adding "deploy", "deploy to production", or
"deploy to staging" sets step 6's destination — it never skips implementation (step 4) or local verification (step 5).
For user-visible fixes, complete step 5's local browser/runtime retest before calling the work locally verified or
pushing it. Track that check and its evidence in the persistent finding checklist so it survives context pruning.
Finish the selected path with its required tracker writes and read-back: estimates publish through **Estimation follow-up**;
implementation and bugfix reports publish only after step 6's deployment and remote-check gate or an explicit waiver.
A combined request remains open until its requested tracker updates are verified. Honor draft-only restrictions and
suppress equivalent updates already saved. If the gate blocks publication, keep the report pending and explain the
blocker in chat; never substitute a local-progress, blocker, or evidence-gap comment to bypass the gate.
Keep tracker state and environment deployment separate from implementation and local verification.
For tracker access and data preparation, prefer MCP tools, authenticated APIs, and repository/runtime CLIs. Use a browser
for visual behavior and flows that require UI evidence, including step 5's retest. Follow project-specific tracker
fallback instructions when a connector is unavailable; keep credentials out of output and skill files.

## Estimation follow-up

Select this path when the user requests an estimate or re-estimate, including obvious misspellings such as `estimage`
and `reestimage`, or asks to answer an estimation request in the linked discussion. Complete the tracker interactions
even when the calculation is performed as a separate part of the request.

1. **Read the current task.** Apply workflow step 1 to resolve the exact task and complete discussion. Read linked
   specifications, attachments, the current estimate field, and later scope decisions. For a comment anchor, read that
   comment in the full discussion. Identify what changed since the latest scoped estimate.
2. **Finish the calculation and draft before writing.** Pass the current scope, earlier estimate and new evidence to
   [devkit-estimate](../estimate/SKILL.md). Complete its calculation and final checks before publishing. Use its
   paste-ready result for the comment and keep working calculations in the session. Record whether the figure is total
   implementation time or remaining work before selecting the tracker field value.
   Estimation alone requires no implementation, deployment, or remote smoke checks; the QA reporting gates below
   apply to claims of completed fixes. Do not use `devkit-comment`'s verified-fix format for an estimation reply.
3. **Publish the result.** Running this workflow for estimation authorizes one estimate comment and an estimate-field
   update on each named task, unless the user requests draft-only, comment-only, or another explicit restriction.
   Discover the tracker's actual estimate field, unit, and total-versus-remaining meaning through tool schemas,
   metadata, and project policy. Select the single figure matching that field and the confirmed scope; do not sum
   mutually exclusive options or put remaining time into a total estimate field. If scope or field semantics leave
   multiple materially different values, ask only about that ambiguity before the affected write. Keep a supported
   comment update independent of an unavailable or ambiguous estimate field and report any incomplete field update.
   Post a concise estimate with its scope and material prerequisites; for re-estimation, explain the change from the
   previous figure. Skip an equivalent comment already posted for the same scope and evidence. Update only the
   estimate field, preserving status, assignees, spent time, and unrelated fields. Honor project mention policy.
4. **Read back both updates.** Verify the saved comment and numeric estimate with its unit against the intended result.
   If a write has an uncertain result, inspect the task before retrying to avoid duplicate comments. Report the task
   link, estimate, and verified comment/field outcome in chat, including any blocker. A chat-only estimate does not
   complete this path unless the user requested draft-only output. Stop here; skip the implementation workflow below.

## Implementation workflow

Maintain a persistent finding checklist in the existing task note or session scratchpad; record its location in the
conversation. Before the first edit, give every selected finding a source reference, triage disposition (`fix`,
`reject`, or `clarify`) with spec/risk rationale, expected behavior, owning repository/branch/worktree, implementation
state, verification evidence, and next action or concrete blocker.
Track deployment and tracker publication separately from implementation. Update the checklist after each finding
and before a handoff; read it when resuming after an interruption, then continue the next actionable item.
Treat a narrow correction as an update to the active follow-up unless the user explicitly cancels or replaces it.
For an explanatory question, answer the question first; do not infer a requested edit from criticism alone.

1. **Resolve each task.** Discover the available tracker MCP or CLI tools and inspect their schemas. For a human-facing
   task key, search by the exact key, select the exact matching key, then use the internal ID returned by search for every
   read or write. Preserve its native type; never derive internal IDs from visible keys. Always read the task
   description, acceptance criteria, linked specifications/attachments, and complete discussion (following all pages and
   text chunks) so later QA triage has the authoritative baseline; if completeness cannot be verified, say so and do not
   assume omitted comments are absent.
   Fix the tracker write scope to the tasks explicitly named by the user or unambiguously selected from the current
   task context. Reading linked tasks or finding owners during investigation does not authorize writing to those tasks.
2. **Select and triage the report source.** Follow the newest comments and status changes. Treat open or reopened QA
   remarks and QA questions (`❓`) as the active QA report; older fixed notes are context, not new work. Triage every
   open item against the baseline (task description, specs, later decisions, codebase contracts) per
   [QA remark triage](references/qa-triage.md): classify each as `fix` (spec violation, evidenced functional/security/
   data failure regardless of input realism, or layout/usability breakage under realistic inputs/viewports), `reject`
   (out-of-spec QA invention/fantasy, cosmetic-only breakage under synthetic stress input, risky unapproved heuristic,
   or spec contradiction), or `clarify` (ambiguous polish/product call). Split mixed bullets (real defect vs unrequested
   remedy) and triage separately. Treat dispositions as provisional until read-only codebase inspection in Step 3
   confirms them; never implement `reject` or `clarify` items without explicit operator approval. Only when the complete
   discussion contains no QA remarks or QA questions, use the task description and acceptance criteria as the report
   source (resolved QA items do not trigger this fallback). Populate the checklist before editing; retain unfinished
   items across corrections.
3. **Find the owning checkout.** Inspect repository and worktree metadata, branches, and recent history to locate the
   implementation associated with the selected report. Corroborate the candidate with task references, affected paths, and
   commit/worktree evidence; a branch name or date alone is not proof. Read that checkout's `AGENTS.md`, project guidance,
   and hard Git rules before changing files. Preserve unrelated dirty changes and use the correct existing branch/worktree.
   Map each implementation variant to its owning branch; a shared backend and its client or theme may have separate
   source branches. Integrate through their contracts rather than copying whole trees or merging unrelated history.
   Record the verified source-branch decision for each variant before changing files. Continue that existing branch;
   create a replacement only when evidence shows why it cannot be used and record the reason and safe source.
   Keeping the current checkout untouched or separating findings is not by itself a reason to create new branches.
   Resolve checkout conflicts without disturbing unrelated work; ask about an unresolved ownership/access conflict
   while continuing independent findings.
   Follow the project's operator and designer Git routes. When operators may work directly on the default branch,
   do not require a PR solely for deployment. Preserve an active checkout's uncommitted changes — when that checkout is
   dirty and the branch must be reconciled or pushed, use a temporary detached worktree at the local branch HEAD to
   reconcile all commits on that branch with `origin/<branch>` rather than cherry-picking onto `origin/<branch>`; retain
   any separate designer PR requirements.
   If ownership remains ambiguous, continue independent findings and ask about only the blocked one.
4. **Reconcile existing fixes, then close gaps.** Process every `fix` item (plus any operator-approved item) — never
   unilaterally narrow scope or drop low-priority/minor `fix` items without explicit operator approval; never
   implement `reject` or `clarify` items without explicit approval. Compare the full text of each selected QA remark,
   anchored comment, or description requirement with the associated implementation, relevant development-session evidence,
   and resulting behavior. When a selected remark or requirement has no existing implementation yet (no commit, branch, or local fix),
   implement it in this step with `devkit-coder` and complete step 5 local checks before entering step 6 — missing
   implementation is unfinished work, never a blocker to stop on or report back, even when the prompt also says
   "deploy to production" or "deploy and followup". Never deploy an unrelated commit that lacks the task's fix, and
   never coordinate on or attach watchers to another peer's unrelated CI/deploy run before your own fix is implemented
   and locally verified. Support invocation after fixes were
   completed: establish which remarks are fully addressed, partially addressed, or still open. Reuse supported
   verification results; when all findings are already resolved, proceed to the deployment gate and reply without
   making redundant edits or repeating adequate checks. Treat verified, unreported existing fixes as eligible for the
   reply even when this invocation makes no code changes. Apply the same reconciliation to completed description requirements.
   Pass the selected report source and development-session scope to `devkit-comment`.
   Use `devkit-coder` for every open implementation gap. Make the smallest complete change that addresses the
   reproduced cause; preserve the project's conventions and existing tests. Do not broaden the task to unrelated cleanup.
   Keep staging configuration, credentials, deploy failures, and application defects as distinct findings: diagnose and
   report environment/deployment problems without disguising them as code fixes or implying that a local fix deployed.
5. **Verify locally.** Use `devkit-verify` for requested verification and `devkit-lunaqa` by default for local
   browser/runtime retests of user-visible findings. Prefer native APIs, fixtures, or CLI tools for setup and data
   preparation; use the browser for behavior that needs runtime/UI evidence. Pin the checkout, origin, tenant, and
   application variant through runtime evidence before dispatching dependent checks; a listening port or HTTP 200 alone
   does not prove the right implementation is running. Match package/API contract artifacts to the tested source
   revision before using them for build checks. Follow each project's authorized local
   login and fixture path, walking `browser-qa-rules.md` §3.7 (including reading or configuring any project-documented
   local env/master-password login mechanism) before treating local auth as blocked. Record the actual checks and results; never claim a pass for an unexecuted or blocked check.
   Honor the requested verification scope. Run focused checks first, then expand to a full suite only when the user
   requests it or project policy or risk requires it. An explicit request for the suite in the current turn is the
   required confirmation for that run. A focused check may establish a narrow fix, but must not be presented as full
   task acceptance.
6. **Deploy if needed, confirm deployment, and fast-test the target.** Before deploying an affected rollout or posting,
   confirm that every actionable `fix` item from the active QA report (including low-priority/minor `fix` items) is
   implemented and locally verified — never ship a partial subset of `fix` items or defer remaining `fix` items without
   explicit operator approval. Also, if unconfirmed `reject` or `clarify` items could change that rollout's contents or reply, finish Steps 4–5 for all
   `fix` items first, then present the triage table with spec/risk evidence to the operator per
   [QA remark triage](references/qa-triage.md) (do not block unrelated targets; route any newly approved additions back
   through Steps 4–5 and recheck/reuse matching deployments). Skip deployment only for all-declined tasks with zero fixes.
   Apply `plugins/core/conduct/git-commit-workflow.md` §6
   and §4 before every push or deployment action. Use `plugins/core/skills/git/references/coordination.md`
   to discover and contact eligible owners across sessions, including other source refs and already active deliveries.
   That bounded contact belongs to the authorized deployment stage; do not invoke manual pairing or impersonate a supervisor.
   Invoking an implementation or bugfix follow-up authorizes committing the task's changes (preserving unrelated dirty
   changes), pushing, deploying to the resolved target(s), verifying the deployment, and running remote functional
   checks — unless the user restricts it (e.g. draft-only or do-not-deploy). Commits already committed on the target
   branch (such as `master` / `main`, whether on `origin/<branch>` or committed locally by other sessions) push and
   deploy together with the task — never cherry-pick to separate your commit or block deployment to exclude other
   sessions' commits already on that branch. When local `<branch>` diverged from `origin/<branch>` (even with
   uncommitted working-tree changes), reconcile all commits on `<branch>` with `origin/<branch>` per
   `git-commit-workflow.md` §4 (using a temporary detached worktree at `<branch>` when dirty) and ship the combined
   revision.
   Before drafting or posting any implementation or bugfix report — and before asking the user for a destination —
   inspect the task discussion and active session evidence to resolve the destination environment (`production`,
   `staging`, or both) where reporters can check the result:
   - **Resolve the destination from where the active problem emerged.** Check where the active reported issue or QA
     remark emerged or was reproduced (prioritizing the current remark over older resolved deployment comments):
     explicit environment wording (e.g. test stand / staging vs production / live), URLs or hostnames in the task
     description, anchored comment, QA remarks, attachments, or active release context, plus whether the project has
     only one remote target. When that evidence identifies `staging` or `production`, the destination is clear — bare
     `"deploy"` (including combined `wrapup deploy` + `devkit-followup`) means deploy to that resolved destination,
     never "destination missing, stop and ask". Proceed directly: if the claimed fixes are uncommitted, unpushed, or
     not yet deployed to that destination, commit only the task's files (preserving unrelated dirty changes), push,
     and deploy to that destination per `plugins/core/conduct/git-commit-workflow.md` §4 and §6 without asking for a
     second deploy confirmation; then verify that the deployment succeeded and run remote checks. Use that
     destination: a staging bug or request needs verified staging deployment and checks, not an additional production
     release.
   - When the destination (`production` vs `staging`) is not clear even after inspecting the task discussion, active
     problem environment, and session context (for example, a new feature with no environment mentions or URLs in a
     project with both staging and production), ask the user which environment to deploy/verify
     (using the environment's structured question tool when available, offering `Staging`, `Production`, `Staging and
     Production`, plus a separate explicit gate-waiver option) and keep the report pending until they answer — do not
     guess between environments or stop as blocked without asking. Phrase destination options strictly as targets to
     deploy/verify (never as already deployed or verified). Once the user selects target(s), immediately commit (task
     files only), push, and deploy any uncommitted/undeployed fixes to every chosen target per `git-commit-workflow.md`
     §4 and §6 — never stop with "not deployed yet" after they choose a destination.
   A user selecting a destination or naming scenarios specifies where and what to ship/verify — it is neither
   verification evidence nor a waiver of step 6. Independently verify every chosen destination: match the deployed
   revision to the fixes through deployment records and the running process/container using the project's documented
   access path, including SSH when required, and confirm that the deployment has already succeeded (not queued, pending, or in progress)
   before running remote checks or drafting a comment.
   Treat core versions, active themes, artifact readiness, and health/readiness endpoints as rollout evidence only;
   they do not establish that the feature is available or works for its users.
   By default, map every proposed completion claim to a task-specific scenario on that deployed target: resolve the
   tenant, brand, application variant, and role from where the issue was reported (task description, QA remarks, URLs,
   screenshots, or attachments), log in or switch into that reported tenant through the project's authorized auth path,
   and record the tenant or application variant, actual role, prerequisites, action, expected outcome, and observed
   result. Before treating remote login as blocked or asking the user for credentials, read `AGENTS.md` and the
   project's operational runbooks to exhaust its documented target-environment auth path under `browser-qa-rules.md`
   §3.7 (including reading a master password or runtime auth secret from the target environment's serving container via
   the project's documented SSH and runtime-resolution helpers, passing it directly in memory into the browser form or
   HTTP client without echoing it to stdout, logs, or chat). Never treat a stale QA file, another environment's
   password, or a swallowed remote-command error (`2>/dev/null` hiding a wrong container name) as unavailable SSH or
   auth. Never substitute a convenient default or empty tenant to avoid logging into the reported tenant; guest probes
   do not cover authenticated behavior. Check required module availability, feature settings and permissions, then
   exercise the affected UI flow or API/runtime behavior and inspect its functional result. An HTTP 200, a page shell
   loading, or an empty state where the changed component or items never render does not establish that result — the
   live probe must actually render and exercise the fixed behavior or element (e.g. populated cards/rows/badges,
   submitted state, or executed API path) on the deployed target. Only when no specific tenant was reported (or the
   reported tenant on a non-production/staging target genuinely lacks the needed records), check another permitted
   tenant/section with existing data or create minimal, clearly-marked, reversible test data (such as uploading
   temporary test files via the UI/API) to verify the fix live and remove it afterward when safe; on production, stay
   read-only and never mutate data.
   For a feature rollout, cover its main user journey across the applicable deployed components, including the
   backend and active frontend/theme. Claim only the scope supported by these checks; a narrow smoke check cannot
   support a statement that the full task functionality is available. Record the target, deployed revisions,
   scenarios, and results in the user conversation.
   Local verification, green test jobs, a push, or an older successful deployment do not satisfy this gate. Apply it to
   existing fixes too; reuse remote results only when they cover the claimed fixes on the confirmed deployed revision.
   Monitor only a queued, pending, or in-progress deployment that actually contains your task's fix (never attach
   watchers to another peer's unrelated run while your task is unimplemented). Use `delivery-coord.py submit` /
   `guard-dispatch` / `guard-rerun` per `plugins/core/skills/git/references/coordination.md`: when `owner`, run one
   locked monitor (`delivery-coord.py monitor --daemon --interval 30`); when `passenger`, record `intent_id` and wait
   idle for the `[delivery coord]` wakeup (plus at most one 15–20m fallback timer) instead of attaching duplicate
   `gh run watch` tasks or foreground sleep loops, and reload state via `delivery-coord.py resume --intent <id>` on
   wakeup or compaction. Any manual `gh run watch` must pass `--interval 30` (minimum 20s). Run remote checks or post
   only after the deployment succeeds. If polling hits HTTP 403 rate limiting, stop repeated `gh` calls and check reset
   time or alternative status sources instead of treating the exit as a workflow failure.
   If a scenario still cannot be exercised because the feature is hidden, disabled, shows an empty state with no data
   that can be safely prepared, or requires unavailable access or setup, treat the remote check as unmet: withhold the
   tracker reply (never post a comment with an "empty list / not reproduced / not checked on staging" disclaimer to
   bypass the gate), explain in chat what was confirmed and what remains untested, and ask the user for a test path or
   explicit permission to report the confirmed deployment without that functional check. Keep the reply pending until
   they answer; do not enable features or change production settings without authorization. An approved exception permits
   reporting the supported deployment scope, but does not establish user availability or a functional pass.
   If deployment fails, is blocked by a missing prerequisite/access/conflict, cannot be verified, or a remote check
   fails, withhold implementation/bugfix drafts and tracker replies and report the blocker to the user.
   Waive deployment confirmation or remote checks only when the user explicitly asks to skip them; a request for
   comments, choosing a destination environment, or stating scenarios/status in a reply is not a waiver and never
   substitutes for observed tool evidence. Honor an explicit exception without adding "Deploy is pending",
   equivalent caveats, or unsupported deployment or verification claims.
7. **Update the tracker.** Before calling `devkit-comment` or posting, confirm that zero actionable `fix` items from
   the active QA report were left unimplemented without explicit operator approval (never post a partial reply that
   lists skipped `fix` items as "not closed / left for later"), and confirm you hold observed tool/command evidence
   for every claimed deployed revision, target environment, reported tenant/variant, role, and passing remote scenario
   result that actually rendered and exercised each claimed fix (unless an explicit waiver applies, in which case omit
   all deployment and remote-check claims). If any claimed fix was observed only against an empty state, a substituted
   default tenant, a page shell, or an unexercised path without an explicit user waiver, stop here and do not post.
   After the deployment and remote-check gate or its explicit exception, read `plugins/core/skills/comment/SKILL.md`
   and use `devkit-comment` to post one concise
   reply per requested task, describing verified, unreported fixes or completed requirements for that task's
   report, plus — for confirmed `reject` QA remarks unless the operator opted out — a concise neutral
   explanation that the requirement was not specified and is not considered a bug, with the concrete reason (never
   report declined items as fixes or post unconfirmed pushback; pass explicit publication approval to `devkit-comment`). A request to run this
   workflow authorizes those comments only; honor an explicit draft-only request instead.
   Use the same comment format for QA replies and description-based reports. Start the comment by explicitly tagging
   the person(s) you are responding to — the author of the anchored comment (`#comment-…`) or QA remarks being
   addressed — using their resolved native tracker mention identity (never post an untagged reply to a person's
   comment, and never open with boilerplate or internal comment IDs such as `"Продолжение по QA-комментарию #…"`).
   When the source is the task description with no QA remarks, resolve recipients under `devkit-comment` without
   inventing a QA reporter. Pass the project's task-comment policy, verified deployment/runtime
   identifiers and rollout times, and remote-check scenarios/results/roles to `devkit-comment` for any required details.
   When the claimed fixes are confirmed deployed to production, require the draft or posted comment to say so explicitly.
   Identify the production environment by its established name or URL when useful; staging evidence alone does not qualify.
   Write the tracker comment for the product team and task stakeholders following `plugins/core/skills/comment/SKILL.md`
   (## Comment style): provide only task-relevant, product-specific outcomes — never expose a step-by-step worklog of
   your actions, investigation chronology, intermediate rollouts/retries, or internal engineering/ops diagnostics.
   Confine QA screenshots/images and any project-required deployment/stand-check fields strictly to the separate
   trailing QA block defined in `devkit-comment`. Then read the comment back and
   verify its content and mentions. Never infer deployment from a branch or local check. Change a task to a discovered “Testing” status only when the user explicitly
   authorized that status change; resolve the exact status through tracker metadata and read back the saved status. Do not
   change assignees or other fields. If neither unreported verified work nor operator-approved declined-remark
   explanations exist, do not post a generic update.
8. **Close out.** Check the entire finding checklist before ending the turn: finish every actionable implementation
   and local-verification item, including those outside the latest correction. "Not implemented yet" is unfinished
   work, not a blocker. Pause unfinished work only for explicit user direction or a concrete missing input,
   authorization, access, or external dependency; record the affected item, attempted resolution, and next action.
   Continue independent items when one is blocked. A deployment or publication gate blocks that stage, not
   independent implementation or local checks. Report a blocked follow-up as pending, not complete.
   Summarize each finding as deployed and remotely verified, fixed and locally verified only, fixed with
   a verification gap, rejected (out-of-spec / synthetic / risky), awaiting product decision, still blocked, or not
   addressed, with concise evidence and relevant file references.
   Separate implementation, QA, task comment/status, and deployment evidence. Do not mutate production data or perform
   unauthorized actions outside the resolved follow-up destination. Report each task's publication outcome: posted and
   read back, equivalent update
   already saved and verified, draft-only, triage complete with no tracker update, or the explicit
   deployment/check/write/read-back blocker. A blocked or unverified publication is not a completed follow-up.

## Boundaries

- Invoke this skill for multi-task tracker QA repair requests such as “fix QA issues in these tasks” and “исправь
  замечания QA”, including reconciliation after fixes are already complete and tasks with no QA remarks.
  Keep that reconciliation in this workflow; invoke `devkit-comment` alone for a fix-report-only request. Invoke
  `devkit-task` for a full specification-to-pushed-branch pipeline.
- Route estimate and re-estimate follow-ups through **Estimation follow-up**. Preparing an estimate does not complete
  the requested tracker interactions.
- Follow the current task discussion over stale task descriptions and earlier QA remarks.
- Distinguish spec requirements and real defects from out-of-spec QA inventions, risky unapproved heuristics, and
  cosmetic-only breakage under synthetic stress inputs per [QA remark triage](references/qa-triage.md); never silently
  implement `reject` or `clarify` items or post unapproved pushback in the tracker.
- Keep unrelated CI failures, baseline test failures, deployment diagnostics and investigation notes in the user
  conversation. Do not post them to the requested task or to other feature tasks, create tickets for them, or tag owners
  as an ancillary action of this workflow. A generic request to "hand off blockers" is not authorization for tracker
  writes or mentions; a separate tracker request must identify its destination and intended content.
- Use the task description as the report source only after confirming that the complete discussion contains no QA
  remarks or QA questions.
- Draft or post implementation and bugfix reports only after deployment is green and focused checks of the claimed fixes
  pass on the deployed remote target, unless the user explicitly waives the missing gate. Local checks alone are insufficient.
  Deploy (when fixes are uncommitted or undeployed) and verify automatically when the destination (`production`,
  `staging`, or both) is clear from the prompt, the environment where the active issue emerged, or release context;
  ask the user only after checking that context when the destination remains unclear instead of stopping as blocked, and
  immediately deploy and verify every target they choose — never treat a destination reply as verification evidence or
  a waiver, and never dead-end on "not deployed yet".
  For hidden or disabled features, empty states that cannot be safely populated, and unavailable test prerequisites,
  use step 6's user fallback and keep the tracker comment withheld — never post a comment noting that remote verification
  was skipped or not performed.
  Keep deployment blockers and pending-deployment wording out of tracker comments. When this gate blocks a comment,
  report in chat and withhold the tracker write; do not redirect it to another task or reclassify it as a diagnostic handoff.
- Do not post a comment when the user asked only for a draft. For implementation reports, require unreported verified
  completed work unless posting an operator-approved declined-only QA reply with no fix or deployment claims.
- Do not move tasks to “Testing” merely because code or tests are complete; require explicit user authorization.
- Do not deploy to an unconfirmed destination when `staging` vs `production` is unclear, and never change production
  data as part of this workflow. Establish server availability through deployment and environment evidence before
  claiming it.

