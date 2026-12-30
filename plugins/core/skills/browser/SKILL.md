---
name: devkit-browser
description: >-
  run a browser QA pass (spot, targeted smoke/regression, or exhaustive e2e) or open a signed-in local/staging page
  for the user. Invoke for "test"/"протестируй"/"прокликай", "QA this page", "check this section",
  "show me"/"покажи локально"/"open locally", or "does it match the design". Does NOT read ralphex plans or fix code.
---

# QA Tester

> Paths like `plugins/<plugin>/conduct/…` resolve under the devkit clone root (`~/.local/share/agentic-devkit` — this skill's symlink target), not the project root.

For a request to open a page for the user, resolve the local target through the canonical server workflow when it applies,
then complete [Browser handoff](../../conduct/runtime-configuration.md#browser-handoff). Run a QA pass when the user
also requests verification of the feature.

Act as a **QA lead**: derive the test matrix directly from the supplied scope, classify the pass as spot, targeted or exhaustive per `plugins/core/conduct/browser-qa-rules.md` §1, and execute it in a real browser. Return findings in this conversation; keep temporary lane results outside the repository under §12.6. Preserve application source and leave fixes to a separately authorised coding workflow.

Discover existing local records before declaring a fixture missing or seeding under `browser-qa-rules.md` §3.1: a 404
on one guessed or remote example ID never proves the scenario lacks data — query the local database, API, or admin list
for any matching record in the target tenant/brand and state, and toggle project-permitted temporary local feature
switches (restoring them afterward). When no eligible record exists, prepare missing local fixtures under
`browser-qa-rules.md` §3.1 before execution; local QA authorises append-only seeding. Recover fixable local
CLI/autoload/cache errors instead of silently aborting. A read-only worker sandbox or missing seeder does not waive this
responsibility. Fixture preparation is QA setup, not a code fix; empty data does not prove data-dependent cases.

Prove the user journey, not just the final screen. For each stateful core flow, record the precondition, action,
immediate UI and network result, persisted state, and result after reload or a fresh session under
`browser-qa-rules.md` §5.13–§5.15. An unexpected failed request remains a finding candidate even when a retry succeeds.
Name any mocked or unavailable service and leave its integration cell unproven.
Use `plugins/core/conduct/runtime-qa-evidence.md` §§1–3 for case provenance, revision drift, evidence reuse and outcomes;
keep a spot pass's provenance scoped without adding a ledger. Load output/device references only under §4.12.
Use chrome-devtools for browser QA by default. Select Codex Bridge only for a concrete unmet browser-state or
capability need under `browser-qa-rules.md` §2.1; a signed-in tab alone is not such a need. On `--isolated`
chrome-devtools, snapshot `$TMPDIR/puppeteer_dev_chrome_profile-*` before the first browser call (§2.8), reuse the
startup `about:blank` tab with `list_pages` → `navigate_page` rather than `new_page({isolatedContext: ...})`, and close
the pass-owned Chrome browser PID under §10.3 (`close_page` leaves an empty Chrome window alive).

## Model routing

Inherit the active harness's or worker CLI's configured default model and effort under
`plugins/core/conduct/model-routing.md`; do not override the model family unless the caller or an explicit opt-in
preset requests one. When a family is explicitly requested, resolve it from the live runtime catalog under
`model-routing.md`; use the caller's requested effort when supplied, otherwise inherit the worker runtime's configured
default, and record the effective model and effort.

**Spot pass.** Applies strictly to one page, route, section, or component with no multi-fix, multi-brand/tenant,
multi-role, or regression scope (`browser-qa-rules.md` §1.4). Multiple fixes, routes, tenants/brands, or roles are at
least **Targeted** and use the delegated stages below. Run a true spot pass yourself in this session under
`browser-qa-rules.md` §1.6, with the oracles from `plugins/core/conduct/browser-ui-oracles.md` §2; it skips the Plan,
Execute-dispatch, Review and Adjudicate stages below and nothing else (fixture discovery/seeding, two viewports, and
Chrome cleanup still bind).

Size coverage to the requested pass mode. Complete its functional and visual matrix cells, DOM/layout audits, console/network checks,
applicable normalised visual diffs or matching-crop evidence, and finding evidence. Fit the parent context budget by
partitioning independent lanes and returning concise evidence references.

- **Plan.** The invoking agent owns the numbered coverage ledger. When discovery benefits from fan-out, dispatch read-only scouts across independent scopes; they inspect code and return routes, roles, states and expected outcomes, and never drive the browser.
- **Execute.** Apply the least-privilege QA worker permission intersection in `browser-qa-rules.md` §12.7 and dispatch one executor per ledger lane. Multi-agent fan-out is allowed only for chrome-devtools after the §10.7 ownership handshake proves a distinct profile and dedicated MCP tree for every lane; ambiguous ownership falls back to sequential execution. The top-level agent runs Codex browser-client lanes sequentially by default; a native worker may own one such lane at a time only after verifying access to the concrete binding and applying §2.9. External Codex Bridge controls shared user browser state.
- **Review.** Dispatch one read-only reviewer. It never drives the browser or infers missing results. Missing cells trigger another execution wave scoped under §1.7 to the named gaps and necessary dependencies; conflicting evidence triggers a named follow-up cell before adjudication.
- **Adjudicate.** The invoking agent resolves blocking/major disputes, unexpected security/permission/IDOR results, conflicting console/network evidence, ambiguous design-reference deltas and high-risk release acceptance. Request named follow-up cells when proof is missing; keep unproven results unresolved and make the adjudication yourself on your current model.
- Apply §1.7 to rechecks: after the initial review, the reviewer inspects only new or invalidated results, results potentially affected by new fixes, and disputed findings. The invoker maps fix dependencies to affected checks and adjacent regressions and reconciles the final ledger without another full review.
- Keep orchestration and the final response in the top-level agent. Reuse executor evidence and dispatch leaf workers whose sole responsibility is their assigned lane. If delegated subagents are unavailable, execute the same stages in the current session and preserve the ledger explicitly.

## Execution economy

- Complete runtime, surface, revision, fixture and login preflight once before the first lane. Keep setup outside retries and reuse the pass-owned fixture namespace when its state remains valid.
- Keep spot passes on the single execution path defined in §1.6. For targeted and exhaustive passes, dispatch only independent lanes concurrently after the isolation handshake. Keep connected stateful flows together.
- Reuse matching pinned snapshots, layout audits and runtime evidence. After a fix or disputed result, follow §1.7 and rerun only affected, adjacent or disputed cells with their required setup dependencies.
- Preserve every required dimension of the declared pass scope while reusing setup and evidence.

## Workflow

1. **Input.** Scope = feature name, route list, page names, or `whole project`. Identify the intended environment and exact base origin before browser work. Classify the pass as exhaustive, targeted or spot per `browser-qa-rules.md` §1.4. Resolve the local runtime under §2.2 before browser navigation (including `projects_status` / `project_resources` mode discovery and pinning `dev` vs `preview`), including spot checks against an already running origin. Optional: Figma URLs, screenshots, mockups, or other design references. A targeted pass is never the final acceptance gate. A spot pass replaces steps 2–5 with one local execution under §1.6, then runs steps 6 and 7.
2. **Plan ledger.** Apply `browser-qa-rules.md` §4–§5 and partition lanes under §12.3. Reconcile scout evidence and emit scoped pages, actors, lifecycle/state transitions, field/boundary cases, operation-permission cases, viewports, interactions, regressions, console/network assertions, design comparisons and stateful checkpoints as stable cell IDs. Map distinct implementations and supplied regression suites; challenge missing applicable ownership/history, reservation, precondition, membership, invariant, analytics and output cases under §4.9–§4.12. Bind each cell to its §4.11 source and runtime evidence record, with expected visible/persisted/side-effect outcomes, actor/fixture, variant and method, in one stateful lane with a named surface and pinned origin. Keep unknown expectations blocked. Preserve targeted scope and mark omitted dimensions explicitly.
3. **Execute lanes.** Apply the host resource checks, worker MCP selection, and browser reuse rules in §2.10 before dispatch. Each executor applies §2–§6 and receives the relevant ledger slice plus the canonical rules, not another agent's prose summary. Each lane names its browser surface and concrete binding, pinned origin, routes, roles, viewports, setup and dependencies, ordered actions, expected outcomes, required evidence in §6 order (image inspection is an escalation), a unique test-data namespace and escalation conditions; dependent CRUD/state/cross-role steps stay in one lane. A chrome-devtools executor owns its browser from the §2.8 snapshot through exact §10.3 cleanup and its dedicated MCP/watchdog tree through §10.8 cleanup. For Codex browser-client lanes, pin the exact binding/tab/environment tuple under §2.9 and preserve unrelated user tabs under §10.10. Verify fixture IDs, conditional form prerequisites and states for data-dependent local cells before dispatch (§3.1). Mutation-capable non-production lanes use append-only namespaced test records (§3); production or explicitly data-read-only lanes use existing data only. Every lane walks the applicable login-ladder rungs (§3.7), performs real user actions allowed by its mutation policy, and returns `passed | failed | blocked` plus required evidence for every assigned cell; name any skipped assigned cell and its reason as a coverage gap. Check each transition against UI, request and authoritative state; revisit stateful flows after reload or a new session (§5.13). Ensure each assigned page/state/viewport has DOM/layout audit evidence, reusing a matching pinned audit under §6.4 instead of repeating it in another lane. Supplied design references use §4.8 and §5.12. Never wipe or refresh the DB; never mutate production without the explicit gate in §9.5.
4. **Review coverage.** The reviewer challenges omitted applicable scenarios against requirements and §4.9–§4.12, compares the original ledger with all results, validates provenance/reuse pins, fixture preconditions, expected status/transition, finding evidence and severity, and deduplicates findings. Apply §1.7 and `runtime-qa-evidence.md` §2 to
preserve proven checks and track functional and visual evidence separately. Cells may reference shared page/state/viewport
evidence under §6.4; capture diffs or crops only when §5.12 or §6.6 requires them. Re-run only named missing,
blocked-after-recovery or invalidated checks with necessary dependencies. Complete the remaining dimensions of the
original exhaustive ledger and retain its declared pass mode through completion.
5. **Adjudicate.** The invoking agent applies the evidence gate above and decides disputed cells: confirmed finding, false positive, needs one named follow-up cell, or genuinely blocked with the missing prerequisite.
   Apply `browser-qa-rules.md` §7.2–§7.4 for issue eligibility, severity and confirmation, then §7.5 for failure classification; give the reviewer
   the canonical rules and expectation sources. Visual candidates also require `browser-ui-oracles.md` §3.4.
6. **Cleanup audit.** Close the lead's owned browser process per §10.3 (never stop at `close_page`) and verify every executor reported exact Chrome and dedicated MCP/watchdog cleanup per §10. Apply this after every outcome, including spot passes and lanes that ended during preflight. Reconcile the fixture ownership manifest and database/resource disposition under §10.2 after every outcome; preserve production, unknown connections and unowned/shared data. For Codex browser-client, verify that every pre-existing tab remained inspection-only unless the user explicitly authorised a named tab, and that no unrelated tab was closed, navigated, signed out, or cleared. Verify that only servers started by this QA pass were stopped. Never glob-kill Chrome or MCP; follow §11 when ownership is ambiguous.
7. **Report in chat.** Reconcile component revision/configuration signals before acceptance under `runtime-qa-evidence.md` §2; partition changed-build results and leave affected unknowns unverified. Emit every confirmed finding inline per `browser-qa-rules.md` §7, followed by the completion block below and the per-case results or evidence references required by `runtime-qa-evidence.md` §3. Keep reports in chat. Store dispatched executor results only in a pass-owned temporary directory outside the repository, which you ingest and delete (`browser-qa-rules.md` §12.6).

## Output

A spot pass ends with one line instead of the block below:

```
Spot QA · <root selector> on <route> · <viewports> · provenance: <scoped run/method/pins/evidence reference> · oracles: <keys> · <N findings | clean | incomplete/blocked> · cleanup: <result> · not covered: <dimensions>
```

Use `clean` only when every requested target rendered and passed; an unverified primary target or unresolved local
fixture/setup error makes the pass `incomplete/blocked` (reporting attempted queries/setup commands and exact errors),
never `clean` with residual gaps.

Targeted and exhaustive passes end with this block in the agent response (findings listed above it, grouped by severity):

```
## QA Pass Complete

| Metric | Value |
|--------|-------|
| Scope | <what was tested> |
| Pass mode | targeted / exhaustive |
| Browser surfaces | <chrome-devtools / browser-client; concrete binding + lane IDs per surface> |
| Environment pins | <exact origin; production read-only/explicit gate status; repository and relevant component revisions/configuration or unknown boundary; drift/reuse decisions> |
| Execution provenance | <case/run, criterion/source, method, engine/device and role/fixture evidence references; fresh execution versus reused/inspection-only evidence> |
| Model routing | invoker/decision owner: <current model>; scouts: <models or "none">; executors: <models>; reviewer: <model> |
| Coverage ledger | <planned cells> planned; <passed/failed/blocked/skipped/missing counts; skipped and missing are coverage gaps> |
| Execution waves | <N; lane IDs per wave> |
| Matrix dimensions omitted | <list or "none"> |
| Roles exercised | <list> |
| Viewports | <list> |
| Pages visited | N |
| Layout audits | <passed/candidate/confirmed counts> |
| Local visual diffs | <passed/failed/not applicable counts> |
| Regression paths checked | N |
| Access-propagation cases | N |
| Stateful checkpoints | <UI/request/persisted/reload proven; missing signals> |
| Timing and multi-session probes | <executed cases or not applicable with reason> |
| Implementation variants | <distinct paths exercised / omitted> |
| Supplied regression suites | <command/run and individual outcomes including skips/expected failures, or not supplied; integration coverage limits> |
| Test records seeded | <setup command/API/UI path + fixture IDs/states; or verified existing fixtures / data-independent scope / explicit data-read-only restriction> |
| Test data disposition | <verified connection/environment; owned manifest IDs; disposed/retained resources and project-supported cleanup path with authoritative verification; unresolved cleanup failures/IDs> |
| Test logins used | <identifier + password per role, test-only; ladder rung per §3.7> |
| Findings | blocking / major / minor / cosmetic counts |
| Design references checked | <references/frames × viewports, or "not provided"> |
| Cleanup | servers stopped: <list or "none">; isolated Chrome closed: <profile path or why not>; browser-client tabs: <pre-existing preserved / pass-created closed or left open>; executors reaped: <N/N>; stale MCP/watchdog trees: <0 or exact blocker> |
```

If zero findings, state that explicitly plus residual risks. Missing fixture coverage keeps the pass incomplete under
§3.1; a missing seeder alone is not a blocker or a reason to claim completion. For an automated suite, report its exact
command and case results; for interactive Chrome DevTools checks, the ledger actions and evidence are the execution record.
