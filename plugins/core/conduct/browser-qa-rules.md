# Browser QA

Canonical rules for the `devkit-browser` QA skill. Cite the relevant sections from the skill and keep these rules canonical here.

## 1. Scope

1.1. Input is always a scope: a feature name, a route/page set, or `whole project`.

1.2. Discover routes, roles, entities, and credentials from the codebase — never hardcode project-specific names or secrets.

1.3. Apply `plugins/core/conduct/inputs-grounding-gate.md` before mapping the QA surface.

1.4. Classify the pass before preflight; the first match wins, and the skill cites this list instead of restating it.

1. **Exhaustive** — the request says `full`, `e2e`, `exhaustive` or `final`, names the whole project, or asks for feature
   QA with no narrower boundary.
2. **Targeted** — the request covers multiple fixes, routes, tenants/brands, or roles, names a user flow or entity
   lifecycle, a regression set, permissions or security, a design reference, or says `smoke`, `only` or incremental.
3. **Spot** — the scope is strictly one page, route, section or component and none of the above applies.

1.5. A targeted pass verifies every explicitly selected matrix cell plus its directly adjacent regression path, reports every omitted dimension, and never claims final acceptance. Run the exhaustive pass once the implementation is stable; scope intermediate rechecks to affected cells under §1.7.

1.6. A spot pass drops only the coverage ledger and the planner, executor and reviewer dispatch; run it in the current
session. Every other rule still binds: §2 preflight, environment pin and surface choice, §3 fixture discovery,
preparation and login, §6 evidence, all §9 hard rules, and §10 cleanup of whatever the pass started. Choose oracles by
`browser-ui-oracles.md` §2, scope the probe to the changed root, measure at two viewports, exercise the changed
interaction once for real, and check console errors. Report findings with the §7 fields and end with the skill's
one-line spot result. Keep scoped provenance under `runtime-qa-evidence.md` §1 without introducing a ledger or dispatch.
A spot pass never claims acceptance and never replaces a targeted or exhaustive pass. Mark a spot result `clean` only
after rendering and checking the requested target; an unverified target or unresolved local fixture/setup error makes
the outcome `incomplete/blocked`, never `clean` with residual gaps.

1.7. **Resume and rechecks** — preserve the original ledger, evidence references and proven checks. Track functional
outcomes and visual/runtime audit dimensions separately: a missing hover or layout check leaves that dimension
incomplete, without erasing an evidenced functional result. The pass remains incomplete until all required dimensions
are reconciled. A deliberately skipped planned cell remains a coverage gap with its reason, not a PASS. Follow-up briefs name exact missing, conflicting or invalidated cell/dimension IDs and only the setup
dependencies needed to reach them; collect the missing audit while preserving completed functional results. A changed
implementation, fixture state, origin or role invalidates only the checks it can affect; apply `runtime-qa-evidence.md`
§2 to reuse and revision/configuration drift, and record why each check needs rerunning. A resume or permission/config
recovery alone does not invalidate earlier application evidence. A new full pass requires an explicit request or a
documented change affecting the whole matrix.

Before redispatching a still-blocked or unproven check, record the previous attempt's result, the exact remaining gap,
and either a verified recovered prerequisite or a specific alternative method supported by the application/tools.
Verify fixture IDs and required persisted state before dependent execution (§3.1); a fresh worker or another report
of the same gap is not recovery. Attempt authorised fixture/setup recovery before declaring blocked (§2.5). If those
paths fail and no concrete recovery method remains, retain the blocked cells and finish with QA Pass Incomplete after
the other lanes and cleanup conclude. Treat evidenced failures as findings and exhausted recovery paths as incomplete outcomes.

Review the aggregated first-wave results for coverage and finding evidence, then review only new or invalidated
cell/dimension results, results potentially affected by new fixes, and newly disputed findings. Before selecting
follow-ups, map each fix's changed behaviour and shared dependencies to affected original cells, roles, states,
viewports and adjacent regressions. Previously passed results in that impact map need recheck and review; record
the dependency or risk connecting each selected check to the fix. Supply the reviewer the accepted ledger, impact map
and evidence references; reuse the original reviewer where possible. Previously adjudicated unaffected results
stay accepted. The invoker performs the final ledger reconciliation without commissioning another full review. A conclusive product failure
stays failed until an implementation change or genuinely conflicting evidence warrants a recheck. Once all required
dimensions have evidenced outcomes, finish QA with the confirmed findings; findings do not require another QA wave.

## 2. Preflight

2.1. Choose and record one interactive browser authority per lane with this precedence:

1. **Explicit choice.** Explicit user choice is a hard constraint and wins first: chrome-devtools, external
   Chrome/extension (Codex Bridge), or the in-app Browser. If that exact surface is unavailable, report it unavailable;
   never substitute another surface without user approval.
2. **chrome-devtools.** Default to chrome-devtools MCP for QA, including authenticated stage flows that can log in with
   test accounts. Use it for isolated or mutation-heavy flows, append-only test data, multi-role work, viewport
   emulation, DOM/layout evaluation, console/network evidence, and parallel lanes. An already signed-in user tab alone
   does not justify switching surfaces.
3. **Codex browser-client.** Use the browser-client only when the lane requires an existing user-browser session that
   cannot safely be recreated in isolated Chrome, extension/browser-native behaviour, or visible user-browser state;
   or when chrome-devtools is unavailable and the selected binding supports every required action and evidence type.
   Record the specific unmet need before switching. Follow its installed Browser/Chrome skill to select and record the
   concrete binding; Codex Bridge means only the external Chrome/extension binding.
4. **Mixed pass.** Assign one surface to each tab and dependent stateful lane; use different surfaces only across
   independent lanes. Probe required capabilities before execution. A missing capability does not waive evidence.
   Move the entire dependent lane to a capable surface when the user's explicit choice permits it, or report it blocked.

A request to **show a screenshot** stays on the selected surface and returns captured evidence in chat.
When the user wants to **watch QA** and the project has a headed isolated chrome-devtools launcher, use that launcher
and close its browser after the pass. A request to **open the page in my Chrome** selects external Codex Bridge.

Finish non-browser preflight before the first chrome-devtools call. For an isolated launcher, take the §2.8 profile
snapshot, call `list_pages`, and immediately take the §2.8 delta. Once ownership is verified, open the target under §6.1.
For parallel lanes, complete the §10.7 ownership handshake before opening the target. A browser launched during the
handshake needs cleanup even if the lane stops before navigation. For browser-client lanes, complete §2.9 before acting.

2.2. Discover the intended environment and exact base origin from the user's scope, env, README, or project config;
record both before browser work. Apply `runtime-qa-evidence.md` §§1–2 for repository and relevant component revisions,
configuration, entry-point readiness and drift checks before/after connected lanes, between waves and before acceptance.
Record unknown identity at its component boundary; do not equate a local commit with a deployed build. For local QA,
apply [runtime-configuration.md](./runtime-configuration.md#canonical-local-servers) → **Canonical local servers**
even when an origin already responds. Resolve the registered checkout through the manager before probing the origin
in a canonical setup; then probe that configured origin first and use its existing env and database.
Do not start an alternate server, switch databases, or override session configuration just for browser QA. If the
configured origin is not up, use the registered manager when explicitly canonical. Otherwise use existing
project/dev-runtime commands. Wait for a real HTTP readiness signal and record exactly what this QA pass started.

When the registered checkout exposes `"preview"` in `projects_status["modes"]`, the QA lead selects and pins one
serving mode **once** after scoping the pass (§1.4) and estimating route/lane concurrency — before browser startup,
with workers inheriting that decision (do not delegate mode routing to Jev):

1. **Explicit user choice** ("in dev mode", "on built/preview") wins, subject to resource admission.
2. **`Exhaustive` pass** → `mode="preview"` (built serving).
3. **`Targeted` pass** → `mode="preview"` when planned scope spans **≥ 5 distinct routes**, OR **≥ 2 concurrent browser
   lanes**, OR `project_resources` shows `dev` startup is capacity-deferred while the complete `preview` path fits;
   otherwise reuse a compatible healthy runtime or use `mode="dev"`.
4. **`Spot` pass or browser handoff** → reuse a compatible healthy runtime (in either mode on a matching revision),
   otherwise `mode="dev"`.

Record `{mode, generation, was_running, previous_mode}` in environment pins and cleanup state using the **final**
`generation` and verified `mode` once `projects_status` reaches `state="running"` (if an async preview build ends in
`state="failed"`, inspect `project_logs` `service="build"` and treat the pass preflight as blocked rather than polling
indefinitely). During cleanup, stop only runtimes this pass started (§10.1), passing the recorded `generation` to
`project_stop` so a replacement runtime started by another session is never stopped.

2.3. Verify fixture readiness for every data-dependent local lane under §3.1–§3.2 before execution. An existing
seeder/factory is preferred; use the supported ORM/console, API or UI when one is unavailable. Prepare required local
fixtures even for read-only browser assertions or workers with read-only shell sandboxes. Production observation and explicitly data-read-only scopes use existing data only.

2.4. When the user supplies a design reference, verify it is accessible before starting. Figma URLs require Figma MCP;
attached or repository screenshots/mockups require a readable image at its original resolution.

2.5. Recover missing local fixtures through §3.1–§3.2 before declaring a prerequisite missing. If safe setup remains
unavailable, stop via `plugins/core/conduct/clarification-protocol.md` with the attempted paths and exact denial/error.
Verify the environment before testing and count only evidenced cells as passed.

2.6. Keep the surface selected under §2.1 as the lane's sole interactive browser authority throughout each stateful
flow, including tab recovery. Run an existing project or user-supplied Playwright suite as a separate pinned regression
lane when its target origin, credentials, fixture mutations and assertions are understood and permitted. Perform
exploratory QA and user actions on the selected surface; a passing suite does not replace its uncovered browser cells.
If the selected surface's connection is unavailable, recover that connection or report the lane blocked under §11.5.

2.7. chrome-devtools MCP defaults use `--headless --isolated`. The project entry can override the global entry and
keep `--isolated` with a visible browser. Project MCP sync preserves that choice. Reconnect the MCP server after
changing launcher arguments. For fixed-profile collisions, follow §11.

2.8. Identify this pass's Chrome profile, so §10.3 can close exactly that instance. Run step 1 before the first chrome-devtools call of the pass; run step 2 immediately after it. The one new directory is this pass's profile — `--isolated` places it at `$TMPDIR/puppeteer_dev_chrome_profile-<random>`, and Chrome runs with it as `--user-data-dir`.

Pick a `$PASS` slug unique to this QA pass (scope name + start time). `$TMPDIR` is shared by every session on the machine, so a fixed filename lets one pass read another pass's profile and kill its browser — the exact damage §10.4 forbids.

Strip the trailing slash from `$TMPDIR` (macOS sets one). A path recorded as `…/T//puppeteer_…` never matches Chrome's own `--user-data-dir=…/T/puppeteer_…`, and §10.3 silently kills nothing. Snapshot and delta must use the same normalised prefix, or every existing profile reads as new.

```bash
# 1. Before the first chrome-devtools call (§2.1)
tmp="${TMPDIR:-/tmp}"; tmp="${tmp%/}"; PASS="<scope>-<HHMMSS>"
ls -d "$tmp"/puppeteer_dev_chrome_profile-* 2>/dev/null | sort > "$tmp/devkit-qa-chrome-before.$PASS"

# 2. immediately AFTER it — the delta is this pass's profile
tmp="${TMPDIR:-/tmp}"; tmp="${tmp%/}"; PASS="<same slug>"
ls -d "$tmp"/puppeteer_dev_chrome_profile-* 2>/dev/null | sort \
  | comm -13 "$tmp/devkit-qa-chrome-before.$PASS" -
```

Carry the printed path forward in the agent's own context and bake the literal into §10.3.

A concurrent session that launches Chrome between the two steps also lands in the delta. Keep the steps adjacent, and when the delta holds anything other than exactly one path, kill nothing (§10.5).

2.9. **Codex browser-client environment pin.** The external Codex Bridge binding controls the user's real browser and may
expose signed-in local, stage, and production tabs side by side; the in-app Browser is a distinct concrete binding. Treat
tab discovery as read-only. Listing tabs, reading their current URLs, and taking a read-only snapshot of the current page
are allowed solely to establish the pin, including on production; perform these checks before navigation or interaction:

1. Follow the installed Browser/Chrome skill's setup and documentation. List the available tabs without reading cookies,
   storage, passwords, or profile data.
2. Build an environment map from trusted project/user inputs: exact `scheme://host:port` origins for local, stage, and
   production. Never infer environment from tab order, active-tab status, favicon, or title alone.
3. First check: match the candidate tab's current URL to the intended exact origin and corroborate the project/environment
   with one independent signal (an in-app environment badge, expected tenant/project marker, or known route/content).
   Ambiguous or unmapped origins remain discovery-only and are blocked from navigation, interaction, and mutation.
4. Pin and record `{concrete binding, tab handle/ID, exact origin, environment, project/tenant, account/role}` for the lane.
   Record `not applicable` only when the application genuinely has no such identity dimension; an unknown required
   identity blocks mutation. Do not reuse that tab for another environment.
5. Pre-existing Bridge tabs are inspection-only by default: do not navigate, click, type, submit, resize, or otherwise
   change their page or browser state. Create and pin a new pass-owned tab for local/stage navigation or interaction; it
   shares the external browser's authenticated session. Use a pre-existing tab interactively only after the user explicitly
   authorises that named tab and exact origin, and still apply every pin and production rule here.
6. Second check: immediately before every potentially state-changing action — form submission, confirmation, toggle,
   upload, drag/reorder, create/update/delete, permission/state change, or a click whose effects are not proven read-only —
   revalidate the full pin: the same concrete binding and tab handle, exact origin, and every applicable project/tenant,
   account, and role signal, using trusted visible markers or a safe identity endpoint. Revalidate after navigation,
   redirect, login, popup/new-tab creation, tab replacement, or stale/missing-tab recovery before continuing. A mapped
   external auth origin may be traversed only as part of the expected login flow; no application mutation occurs until the
   tab returns to and revalidates the full app pin.
7. Any binding, tab, origin, project/tenant, account, or role mismatch aborts the action. Do not "correct" it by navigating
   a mismatched pre-existing tab; select or create the right tab, rebuild the pin, and repeat both checks. Apply the
   production gate in §9.5.

2.10. Check host resource usage before dispatch and between waves; include other active QA passes.

- Choose concurrency from independent ledger lanes and the operator's requested parallelism; run isolated lanes
  concurrently within the available harness slots.
- Report sustained memory pressure, paging, and desktop slowdown without automatically throttling the pass. Preserve
  requested parallelism and coverage unless the operator asks to reduce them; executor model cost does not predict
  local browser resource usage.
- Keep global MCP availability intact. For a dedicated worker, resolve inherited server names and suppress only
  unrelated local stdio servers for that invocation (`-c 'mcp_servers.<name>.enabled=false'` in Codex CLI). A browser-only
  lane does not need a local mobile MCP process. HTTP MCPs do not launch local server processes; retain their availability
  unless the lane explicitly restricts its tools. Tool discovery is not evidence of lazy process startup.
- Reuse the lane's owned browser for its sequential routes, viewports, and dependent cells. Close pass-created tabs
  after their evidence is captured when they are no longer needed; keep one owned browser for the connected lane. Revalidate the
  environment/account pin when changing role or route and clean the owned browser after the lane's final call (§10).
- Keep concurrently executing lanes on distinct profiles and dedicated MCP trees (§10.7). Do not attach independent
  workers to one browser to save memory; tabs alone do not isolate cookies or accounts.

## 3. Seed strategy

3.1. **Discover and prepare required local fixtures.** Before declaring a local fixture absent or seeding a new one,
query the local database, ORM/console, API, or admin list for any existing record matching the required tenant/brand,
role, and state. A 404 or empty response on one guessed or remote/production example ID proves only that that specific
ID is absent locally — never that the scenario has no fixture. Where project rules permit toggling temporary local
feature switches or brand profiles for QA, enable them, verify the scenario, and restore their original values
afterward. When a fixture query or setup command fails due to a recoverable local runtime error (such as a stale
autoloader or cache), repair that local runtime state and retry rather than silently aborting or blaming an unqueried
missing fixture.

A local QA request authorises and requires append-only test-data preparation
when existing records cannot exercise an assigned case; proceed with that authorised setup before dependent tests. Prefer existing
dev/test seeders and factories. If none covers the case, use the project's ORM/console, supported API or real UI to
create namespaced test users, related entities, files and required states. Inspect the relevant models and invariants
before creating records. Treat fixture preparation as QA setup and preserve application source.
Explicit user/project data restrictions and §9.5 still bind.

The QA lead owns fixture readiness before dispatching dependent test lanes. It may prepare fixtures directly or
delegate a dedicated fixture lane, but must verify its result before releasing the dependent tests. A worker's
read-only shell sandbox, missing seeder or empty DB
is not a reason to omit a local case. If a worker cannot create a fixture, return the exact missing state to the lead;
the lead prepares it through its available authorised tools or a dedicated fixture lane, then reruns the dependent
cells. Apply the QA worker permissions in §12.7; never mutate production to recover.

Map each data-dependent cell to concrete fixture IDs, role, state and required relationships. Verify the record is
reachable by that lane's account before counting the setup complete. An empty-page check proves only the empty state;
it cannot prove populated lists, uploads/downloads, transitions, permissions or other fixture-dependent cases. Seeding
is not applicable only when adequate existing fixtures are verified, the scope is genuinely data-independent, or an
explicit data-read-only restriction applies. For a remaining blocker, report attempted setup paths, exact denial/error
and affected cell IDs; keep those cells blocked/uncovered and the pass incomplete.

Verify eligibility through the same role, tenant, configuration and selection rules used by the runtime entry point;
an existing record with an enabled flag does not prove it is selectable or actionable. Inspect the downstream effects
of a planned mutation, including jobs, notifications and provider calls. A local origin or mocked first step does not
establish that later integrations are simulated. Use isolated test configuration where supported; keep unavailable
provider boundaries blocked. Record any test-only role restriction instead of crediting that path to an ordinary user.
Prepare rejected-input probes so their effects remain permitted even if validation fails. An expected rejection is
not a guard against a prohibited submission; select an allowed mode or keep that negative check blocked.

For a form-submission lane, inspect the client and server validation that the planned submit will exercise, including
conditional fields outside the feature under test. Verify its test account and related records satisfy those prerequisites
before dispatch; record the values or states checked. When the mutation policy permits an upload, stage a harmless test
file under the browser tool's configured input roots. If that root is available only after the executor starts, have it
check the path and exercise the real upload as its first substantive action after login, before lengthy unrelated checks.
Do not assume that `/tmp` and the runtime's temporary directory resolve to the same root. Keep the upload's resulting
application state in the ledger. Recover a failed setup check before repeating dependent cells; do not drop them.

3.2. Use **append-only** seeding or a **separate test DB** — record exact command(s). Creating new test users, registering through the UI, logging in as seeded users, and mutating clearly-marked test records is allowed when needed to exercise real flows.

3.3. **Forbidden** against the real DB: `migrate:fresh`, `migrate:refresh`, `migrate:reset`, `db:wipe`, `RefreshDatabase`, truncate, drop.

Apply [test-implementation.md](./test-implementation.md#data-ownership-and-cleanup) → **Data ownership and cleanup** before fixture provisioning. Pin the actual database connection independently of the browser origin; register exact run ownership and disposal scope. Production/unknown connections permit no automatic setup or cleanup; §9.5 remains in force.

3.4. For **existing/real accounts**, discover credentials from seeders or env examples — never invent or reset their secrets. For records you create **solely for testing**, you may set a known password (seed one, or register through the UI with a password you choose) so you can log in — mark them clearly as test-only and keep seeding append-only.

3.5. Prefer realistic fixtures over toy placeholders: enough roles, statuses, dates, permissions, files, and related entities to make the UI stateful and clickable.

3.6. **Test password.** Every account this pass creates gets the password `asdasdasd`. Use this fixed devkit test convention directly across projects. When the app's password policy rejects it, derive the shortest compliant variant (`Asdasdasd1!`) and carry the exact string forward. Report the identifier and password of every test-created account with the seed command, marked test-only.

3.7. **Login ladder.** Authenticate when redirected to a login page: walk the ladder before reporting a blocker. Rung 6 is the only legitimate stop. After two failed submits with the same credentials, move to the next rung. Stop at the first rung that authenticates, and record which rung was used.

1. **Discover (including target-environment runtime auth).** Read `AGENTS.md`, project operational docs (`docs/`, README), seeders, factories, `.env`, `.env.example`, `.env.testing`, and authorized QA credential files. When the project documents an environment-configured login mechanism (such as a master password or runtime auth secret in the target environment's container, `.env`, or config), retrieve it directly from the **target environment** through the project's documented access path (for example, resolving the serving container through the project's runtime helper over SSH on staging/production, or reading/setting a local-only value in `.env` on local checkouts when permitted). Keep retrieved secrets out of stdout, logs, transcripts, and chat by passing them directly in memory into the browser fill or HTTP login request. Never treat a stale QA file, another environment's password (for example staging credentials on production), or a swallowed remote-command error (`2>/dev/null` hiding an unresolved container name) as missing SSH or login access.
2. **Register.** When public registration exists, sign up through the UI as a new test-only user with the §3.6 password.
3. **Create.** Otherwise create a test-only user through the project's own path — factory, seeder, `tinker`, or a user-create console command — with the §3.6 password and the roles the scenario needs.
4. **Unblock.** Make that account loginable: set `email_verified_at`, clear lockout/throttle state, disable 2FA, set the `active`/`status` column to its enabled value. Apply only to accounts this pass created, or to accounts matching rung 5's pattern.
5. **Reset (gated last resort — prefer rung 3).** Creating a fresh test-only account *with the roles the scenario needs* (rung 3) always beats touching an existing account. Set the §3.6 password on an existing account **only** when its identifier unambiguously matches a test-only pattern (`qa-…`, `test…`, `demo…`, or a known seeder fixture) **and** it fails none of the §9.4 real-account tests. A reset is irreversible — the original hash is unrecoverable. The role you need lives only on a real account → do not reset it: create a test-only account with that role (rung 3), or stop and ask (§3.4, `clarification-protocol.md`). Never guess a found account's password (§3.4).
6. **Stop.** Only after exhausting every applicable rung — including rung 1's documented runtime/env login path on the exact target environment — stop via `plugins/core/conduct/clarification-protocol.md` and report the ladder rungs and exact errors tried.

3.8. **Light rungs for code-editing skills.** Skills that edit code (`devkit-coder`, `devkit-pixel-build`) walk rungs 1–2 only: discover credentials, or register a test-only user with the §3.6 password. Rungs 3–5 create, unblock, or reset accounts — safe only under the seed rules (§3.2–§3.3) those skills do not load. Both light rungs failing → stop via `plugins/core/conduct/clarification-protocol.md`: report that the route needs auth setup, and which rungs were tried. This is a legitimate stop; giving up before rung 1 is not (§3.7).

## 4. QA surface map

Discover everything below from the codebase before testing or planning.

4.1. **Routes/pages** in scope — protected and public/unauthenticated.

4.2. **Roles**, including unauthenticated visitor, and how to authenticate each.

4.3. **Entity types** exposed by the project (models/routes/forms). Per entity: full lifecycle (create → read → update → delete) plus state transitions.

4.4. **Forms, fields, validation rules** per entity.

4.5. **Permission matrix**: applicable actor × operation × resource/state, including ownership and tenant boundaries.
Map distinct read/write paths under `behavioral-completeness.md` → **Risk-driven case generation**; avoid a blanket
Cartesian product of unrelated combinations.

4.6. **Viewport breakpoints** — from project CSS/Tailwind config or `visual/config.json`; fall back to
`plugins/frontend/conduct/visual-implementation.md` defaults (mobile 390×844, tablet 768×1024, desktop 1440×1200).
An exhaustive pass assigns a representative mobile, tablet and desktop viewport to every scoped page and relevant
rendered state. A targeted pass includes tablet when requested or when the changed layout crosses its breakpoint; a
spot pass keeps the two-viewport rule in §1.6. Record any unavailable viewport as a missing dimension, not as a pass.

4.7. **Regression surface** — adjacent behaviour reachable from in-scope navigation; discover from routing, not from memory.

4.8. **Design-reference map** — when a reference is supplied, map every frame/screen to its route, UI state, intended
viewport, and responsive variants. Mark any reference with no resolvable live target before execution.

4.9. **State and implementation map** — identify the source of truth for each user-visible fact, the states before and
after important actions, reload/re-entry behaviour, and distinct rendered implementations of the same flow (for
example tenant themes or legacy/new variants). Exercise one representative per distinct implementation; record
unavailable variants instead of inferring coverage from a shared feature name.
Apply `behavioral-completeness.md` → **Risk-driven case generation** to derive applicable ownership, history,
reservation, pre-acceptance rejection, aggregate membership, round-trip invariant, operation-permission and analytics cases.

4.10. **Existing regression suites** — inspect supplied or repository browser suites for their real environment,
fixtures, assertions and side effects. Map their cases to ledger cells before running them; add browser cells for gaps.

4.11. **Expectation provenance** — reconcile supplied requirements and authorized amendments under `inputs-grounding-gate.md`.
Bind each case to its criterion/source, expected visible/persisted/side-effect result, actor, fixture state, implementation
variant and evidence method using `runtime-qa-evidence.md` §1; share matching pins by reference. Sources include the user's
request, dated requirement, project/business rule, design reference and canonical UI/layout oracle. Source inspection
can identify routes and implementation variants, but observed implementation alone does not establish a business expectation. If no source establishes the
expected outcome, mark the cell blocked with the missing contract named; do not invent an assertion or count it as passed.

4.12. **Challenge coverage before dispatch** — the planning owner compares the proposed ledger against original
requirements and applicable risks from §4.9, adds omitted cases, or records material coverage gaps. The coverage reviewer
checks for missing applicable scenarios as well as results for submitted rows; keep the existing reviewer, not another layer.
For targeted and exhaustive passes, map each in-scope acceptance criterion back to assigned case IDs or a named gap
with its prerequisite; case-to-source citations alone cannot reveal an entirely omitted criterion. Include inherited
requirements referenced by the feature specification. Reconcile this compact map before dispatch and at completion;
do not expand a targeted scope to unrelated criteria or replace the spot workflow with this map.
Preserve the scope selected in §1: targeted omissions stay explicit, and spot checks retain §1.6 without a ledger.
Load `qa-output-verification.md` only for generated files, exports, media, notifications or activity telemetry; load
`qa-touch-and-device.md` only for affected touch/mobile, engine-specific or native behavior. Assign relevant evidence to
the cases without expanding unrelated scope.

## 5. Scenario matrix

Exhaustive coverage requires all dimensions below; neither skill may skip a dimension to save time. A targeted pass executes the cells selected under §1.4–§1.5 and reports the remaining dimensions as untested.

5.1. **Unauthed protected routes** — `navigate_page`; assert the sourced route/API denial contract and no protected data.

5.2. **Unauthed public routes** — load anonymously; probe IDOR, exposed data, missing auth on actions/links, reflected input.

5.3. **Per role** — login via real form (`navigate_page` → `fill_form` → submit → `wait_for`). Login fails twice with the same credentials → move to the next §3.7 ladder rung.

5.4. **Per page × viewport** — `resize_page`/`emulate`; `take_snapshot`; run the §6.3 DOM/layout audit; check adaptive
layout. Run existing Playwright Test visual assertions when the project provides them. Capture pixels only under §6.6.
After changing emulation, verify the actual route, role and rendered state as well as viewport width. A tool-induced
reload may reset a form or wizard; restore the assigned state through real controls before labeling its layout evidence.

5.5. **Entity lifecycle** — create/read/update/delete + state transitions (`fill_form`, `click`, `handle_dialog`).
For each stateful core flow, verify the intermediate state, then reload or leave and return; resume from the same
persisted state without silently replaying, losing or changing an accepted action.
Exercise applicable relationship/history and invariant cases selected under §4.9 with their distinct fixture states.

5.6. **Field/validation** — invalid and boundary values; assert inline errors and blocked submits.

5.7. **Interaction depth** — varied value sets (empty, min, max, special chars, each enum/option, dependent-field
combinations); every toggle, filter, sort, pagination, search, modal, tab, drag/reorder and in-scope link. Click links
and verify the destination; for an external service outside scope, verify the target and navigation without claiming
its workflow passed.

5.8. **Cross-role access propagation** — grant then revoke access per controllable section/feature/instance; re-login as affected user; verify UI visibility and route-level block in both directions. Reuse a previously issued direct link
after revocation and test a fresh browser context when links or sessions carry access state.

5.9. **Permission matrix** — exercise the applicable actor × operation × resource/state cases from §4.5, including allowed
and denied paths, alternate write routes and ownership mismatch. Verify the sourced response and absence of disallowed
data or side effects on denial; correct denial alone does not prove an authorized actor can complete the operation.

5.10. **Regression** — re-test adjacent happy paths discovered in §4.7.

5.11. **Console/network** — `list_console_messages` + `list_network_requests` after substantive actions.

5.12. **Design-reference fidelity** (when Figma, approved screenshots, mockups, or other references are supplied) — test
every mapped reference × route/state × viewport from §4.8. For Figma, use `get_design_context` or `get_screenshot`.
Apply every check, in order, from `plugins/frontend/conduct/design-quality.md` **Reference fidelity**. Record the
whole-frame composition and element-inventory result before any element-level assertions; local matches cannot close the
cell without that evidence. Establish fidelity through design measurements plus rendered DOM/computed styles when available. Compare stable reference elements against live bounding boxes and alignment anchors, then
run the project's existing offline pixel diff, or a Playwright expected snapshot, only when reference and live captures
can be normalised to the same viewport, DPR, crop, and dimensions. Otherwise use measured geometry/inventory plus the
smallest matching reference/live crops. Report every unexplained delta and every untested reference state/viewport;
leave CSS fixes to an authorised coding workflow.

5.13. **Stateful checkpoints** — For each core transition, record the fixture and expected state before acting; derive
the expected HTTP status and payload from the active route/API contract rather than assuming `200`; perform the real
user action; check the immediate UI, relevant request status/body, and authoritative persisted state through a
read-only endpoint or supported project data path. Check the same fact after reload or a fresh session and in each
affected role's view (for example a student count against an admin count). A UI toast or control label alone cannot
prove server success. Verify that a changed selection actually persists; a server rejection with a success-looking UI
is a failure. Probe protected response data when the feature promises to hide information, not only the visible page.
If a signal is unavailable, mark that checkpoint unproven rather than passing it from another signal.

When a displayed form value and its submitted value disagree, verify the input method before attributing a product
binding or validation defect. An automation fill can change a DOM value without delivering the framework's input
event. Recheck with real keyboard editing and blur through the selected surface, verifying the selection/empty value
and actual request payload. Preserve both attempts; do not inject DOM events or edit framework state to force success.

5.14. **Timing and multiple sessions** — For operations involving polling, heartbeats, media, jobs, recording,
autosave, or delayed feedback, assert both pending and terminal states using an observed condition and a recorded
deadline; do not infer completion from a fixed sleep. Repeat the smallest vulnerable transition when a race or flaky
external service is plausible, and preserve every attempt's outcome. Where the flow permits it, open a second tab or
account, close a tab without the app's exit action, and reconcile UI, network and server presence after reconnection or
cleanup. Do not count a retry as proof that an earlier unexpected 4xx/5xx or disconnect did not happen.

5.15. **Narrow and dense variants** — Test a critical mobile action at 360 CSS px and, when supported or a 360 px
failure suggests a narrower boundary, at 320–375 px; 390 px alone does not prove narrow-mobile usability. Assert the
emulated `clientWidth`, the actionable control's full bounds and hit target, and the scroll path needed to reach it.
Measure scrollable children and clipped content even when the document has no horizontal overflow. Use populated and
long-label fixtures for lists/tables, then compare duplicate facts and user-facing terms across related pages and roles.
Apply `qa-touch-and-device.md` for actual touch actions and affected orientation/keyboard/overlay cases; geometry or a
programmatic click alone cannot establish touch usability. Route native behavior to project-configured runtime checks
through `devkit-verify`, carrying `runtime-qa-evidence.md` pins; preserve unavailable engine/device checks as coverage gaps.

## 6. Browser session

6.1. With chrome-devtools, use `list_pages` to identify the existing tab. In a verified pass-owned isolated browser,
when the only page is the `about:blank` startup tab, call `navigate_page` with its reported `pageId` and the target URL.
Reuse the pass-owned tab for subsequent navigation. Do not call `new_page` with `isolatedContext` for a single-tab pass
on an `--isolated` browser — the browser profile is already isolated, and `isolatedContext` leaves the default `about:blank`
tab open as an empty window after `close_page`. Use `new_page` only when there is no pass-owned tab to reuse or the
scenario needs another tab or concurrent session. Preserve existing tabs when ownership is unproven.

With browser-client, apply §2.9:
pre-existing external Bridge tabs are inspection-only by default, and navigation or interaction uses a new pass-owned tab
unless the user explicitly authorises a named existing tab and exact origin. Never navigate an unrelated or production
tab to local/stage.

6.2. Take the selected surface's accessibility/DOM snapshot before acting on each page.

6.3. Run the standard probe in `plugins/core/conduct/browser-layout-audit.md` after the page is stable at every tested
viewport, once per distinct page/state/viewport across the pass under §6.4. Return concise JSON, not page HTML. At
minimum inspect:

- document-level horizontal overflow (`scrollWidth > clientWidth`);
- visible elements escaping the viewport;
- elements whose content is clipped or scrollable on either axis, including computed `overflow-*`;
- visible actionable elements whose centre point is covered by another painted element;
- broken images/assets and visible loading/skeleton markers after readiness;
- each candidate's stable selector or accessible identity, bounding box, scroll/client dimensions, and relevant computed
  styles.

Treat the audit as a candidate generator, not an automatic verdict: carousels, menus, off-canvas panels, code blocks, and
intentional scroll regions can overflow by design. Classify candidates under `browser-layout-audit.md`: candidates
sharing a verified owning component, mechanism and tested state may share one disposition, with exceptions checked
separately. Confirm against interaction behaviour, the design reference, or project intent. A clean audit does not prove visual fidelity because paint, icons, imagery, shadows, and
pseudo-elements can differ without changing DOM geometry.

Then run the UI oracles in `plugins/core/conduct/browser-ui-oracles.md`: those its §2 selects for the change on a spot
or targeted pass, and every applicable §5 oracle — scripted keys and the manual §5.1 states and §5.9 language — across
an exhaustive pass. Assign each oracle and page/state/viewport combination to a named lane; a distinct visual lane may
own the deeper oracle checks while a functional lane supplies the real interaction and baseline snapshot/layout evidence.
Apply its §4 measurement rules to every colour, shadow and height you report, including ones measured by hand.

6.4. Reuse a `take_snapshot` result until navigation, submission, modal state, role, viewport, or another DOM-changing action invalidates it. Use the cached snapshot for consecutive read-only assertions on unchanged state.
Cells may reference the same snapshot, layout/oracle audit or console/network batch when its implementation,
origin/account/role, relevant data state and viewport apply. Record these pins and covered cell/dimension IDs once,
with action-specific results for each functional cell. Capture layout/control-state evidence once per distinct rendered
component state and viewport, shared across functional and visual lanes; remeasure when relevant geometry or styling
changes. Different enum values with equivalent rendering need their own action/result proof, not identical full-page
audits. Check layout-sensitive variants such as empty/error and shortest/longest content explicitly. An unrelated DOM
change invalidates a snapshot without automatically invalidating earlier layout proof for an unchanged component.
Before dispatching a visual lane, map its cells to the functional evidence already assigned or collected. Give it the
uncovered visual oracles, states and viewports plus disputed candidates; it may cite a matching pinned baseline audit
instead of repeating that audit. It still gathers its own evidence for every visual-specific assertion and rechecks any
baseline whose pins or rendered state differ. The QA lead keeps each required dimension open until evidence covers it.

6.5. Batch independent browser reads in one tool-call batch when the harness supports it. Prefer one structured DOM
evaluation for multiple read-only assertions; never replace a user interaction or server-side permission check with
synthetic DOM mutation.

Bound keyboard recovery by observed progress. Record the focused element after Tab; if focus returns to an already
visited element without a relevant state change, stop traversing that cycle. Inspect the target's visibility,
focusability and occlusion, then use a supported UI recovery or report the named check blocked/failed. Repeating
Tab and DOM reads through the same cycle is a stall, not additional coverage. A click with no request or state change
likewise needs diagnosis before another attempt; preserve the original outcome and any recovery as separate evidence.
For a focus-style assertion, a real click on a nearby control followed by Tab can reach the target without traversing
the whole page again. Keep a required keyboard-only journey separate; that shorter method does not prove it.

6.6. Capture pixels only for a supplied design-reference comparison, a local visual-regression baseline/diff, or evidence
for a confirmed visual finding. Pass `filePath` so chrome-devtools saves the image instead of attaching it to the model
response. `filePath` must resolve inside the MCP server's writable root, normally the project directory; a path outside
it is refused. A lane that must not write into the repository captures inline instead. Also capture the smallest
element crop needed to decide a candidate the DOM cannot settle: native control chrome, or a measurement the UI oracle
probe marks `indeterminate`. Keep passing captures as local artifacts and report their textual assertion or path. When interpretation is still required after snapshot, geometry, and
local diff evidence, inspect the smallest useful crop of the diff plus the matching reference crop; use a full-frame image
only for whole-frame composition.

6.7. Prefer Playwright Test for repeatable visual regression when the project already has it or dependency addition is
authorised. Configure deterministic fixtures, fonts, animations, viewport, colour scheme, locale, timezone, and device
scale; run baselines in one canonical environment. Use `toHaveScreenshot` for local comparison and retain trace/screenshots
on failure. The model reads the textual assertion and diff path first; it does not ingest passing images.

6.8. Use this evidence order: accessibility snapshot → batched DOM/layout audit → console/network → local Playwright
assertion/diff → cropped visual inspection. Escalate upward only when the cheaper layer cannot prove or explain the result.

## 7. Finding format

7.1. One finding per defect. Required fields: ID · route/page · environment/origin · browser surface · role · viewport ·
severity · reproduction steps (browser actions) · expected · actual · evidence. Evidence names the strongest applicable proof: snapshot identity, selector and
geometry/computed style, console/network entry, Playwright assertion/diff path, or saved screenshot crop. For design deltas,
also cite the design reference/frame and expected versus actual measurement or appearance.
Carry the case/run, source, method, revision and evidence references from `runtime-qa-evidence.md` §§1, 3 into findings
and the completion report. Report per-case `passed | failed | blocked` and skipped/missing coverage; distinguish fresh
execution from inherited or inspection-only evidence and retain individual suite outcomes.

7.2. Assign severity from demonstrated user impact, not agent count or confidence:

- `blocking` — the scoped feature cannot be accepted: a required core flow is unusable, or a reproduced defect exposes
  unauthorised data/actions, corrupts data or causes irreversible loss.
- `major` — a required operation fails for an assigned role/state, a file cannot be uploaded/accessed/downloaded as
  required, or unreadable/inaccessible controls or broken navigation prevent a user task.
- `minor` — a limited non-critical case, content/format inconsistency or usability defect; required flows remain usable.
- `cosmetic` — a confirmed visual/reference mismatch with no functional, readability or accessibility impact.

Missing prerequisites and unexercised cells are coverage blockers, not automatically product defects (§3.1).

7.3. Findings must be explicit enough for another session to fix with zero extra context.

7.4. **Confirm before filing.** Every retained finding must identify the violated expectation from the user's scope,
acceptance criteria, project/business rules, supplied design reference, or an applicable canonical UI/layout oracle.
Require a reproducible expected-versus-actual failure in the pinned environment, account, fixture state and viewport,
with §6 browser evidence. Verify the actual implementation variant from runtime/fixture evidence and check its
specific requirements and authorized overrides before applying an inherited shared rule. A shared component or
specification filename does not establish which variant's contract governs the finding.
Apply `browser-ui-oracles.md` §3.4 to every visual probe candidate. Styling preference,
speculation, source inspection alone and reviewer agreement are not browser proof. Keep uncertain candidates separate
from confirmed findings, retain them as unresolved, and request a named follow-up cell.

Give the reviewer the canonical §5–§7 rules plus the applicable UI/layout oracles and expectation sources. The invoking
agent applies the same gates when reconciling the report, rejects unsupported findings,
deduplicates one root defect and records unresolved cells. Report an in-scope pre-existing defect with that label;
being outside the changed diff does not waive its user impact during scoped browser QA.

7.5. **Classify failed checks.** Preserve the first failure and its UI, network, or trace evidence. When safe and
informative, repeat the smallest independent check with the same pinned build, role, fixture, and viewport; keep both
outcomes. Check session, data, network, and server signals before classifying the cause as product, test/setup, data,
environment, or unclear contract. Only a confirmed product failure becomes a defect under §7.4. Keep other causes
visible as failed or blocked coverage with the next prerequisite or evidence gap; a later PASS does not erase the first
failure. Do not force clicks, add fixed sleeps, or raise timeouts merely to turn a red check green.

## 8. Browser tools

**chrome-devtools:** `navigate_page`, `new_page`, `list_pages`, `select_page`, `click`, `fill`, `fill_form`, `hover`, `press_key`, `type_text`, `take_snapshot`, `take_screenshot`, `resize_page`, `emulate`, `evaluate_script`, `wait_for`, `handle_dialog`, `list_console_messages`, `list_network_requests`, `upload_file`, `drag`.

**Codex browser-client:** when the Codex Browser or Chrome skill is available and connected, follow that skill's
bootstrap, browser-selection, full documentation-read, and tab APIs. Record the selected concrete binding: in-app Browser
(`iab`) or external Chrome/extension. "Codex Bridge" in these rules means only the external Chrome/extension binding. Use
browser-client only under §2.1, §2.9, §6.1, §9.5, and §10.10, using its documented APIs. Recover a lost binding through
that binding's documented connection path or report it blocked.

**Figma** (when URLs supplied as design references): `get_design_context`, `get_screenshot`. Read each tool schema before first use.

## 9. Hard rules

9.1. Report QA findings and preserve application source; route separately authorised fixes through `devkit-coder`.

9.2. Project-agnostic — discover entity, role, route, and feature names from inputs only.

9.3. Resolve every execution prerequisite to a concrete value, or name the exact missing input and mark it blocked.

9.4. **Never alter a real account's credentials.** Do not reset, set, or overwrite the password of any account whose identifier does not unambiguously match a test-only pattern (`qa-…`, `test…`, `demo…`, seeder fixture). Any of these makes it a **real account**, off-limits regardless of the pattern: a personal or real-domain email address; the repo's git user email (`git config user.email`); an admin/owner/superuser role. Resets are irreversible — the original password hash is unrecoverable. Need a role that only a real account has → create a test-only account with that role (§3.7 rung 3), or stop via `clarification-protocol.md`. This rule outranks any pressure to get logged in: a blocked route is a finding, never a licence to touch a real account.

9.5. **Production is read-only by default.** A generic QA request never authorises production mutation, even when external
Codex Bridge exposes an already authenticated production tab. The discovery-only reads in §2.9 may establish the pin;
afterward, read-only navigation, snapshots, and observation are allowed. Before any production state change, stop via
`clarification-protocol.md` and obtain explicit user
confirmation naming the exact production origin and the exact action/data in scope. Confirmation for stage/local, or a
bare "test production", does not transfer. Never seed production, create test accounts/records there, change permissions,
submit destructive or business transactions, upload files, send messages, trigger jobs/webhooks, or reset credentials
under this skill. If a click's effects are uncertain, treat it as a mutation and do not click.

## 10. Cleanup

10.1. Stop only the server processes/sessions this pass started from a stopped state (§2.2), passing the recorded
runtime `generation` to `project_stop` when available so a replacement runtime started by another session is never
disturbed. Leave an already-running environment up; if this pass switched an already-running `dev` project to
`preview`, leave it in `preview` and report `mode switched dev -> preview` in the cleanup summary rather than blindly
restarting a heavy `dev` stack during cleanup.

10.2. Apply [test-implementation.md](./test-implementation.md#data-ownership-and-cleanup) → **Data ownership and cleanup** after every outcome. Dispose of exact run-owned dedicated non-production databases only through their authorised lifecycle; leave seeded append-only records in shared databases unless the project ships an explicit safe cleanup command scoped to the recorded IDs. Revalidate connection/environment immediately before teardown. Report retained IDs, failed cleanup and orphaned manifests; never sweep databases by prefix or age.

10.3. Close this pass's isolated chrome-devtools Chrome as the final action for that surface. chrome-devtools MCP has no browser-close tool (`close_page` refuses the last page) and the Chrome subprocess is reaped only when its MCP server exits, so a pass that skips this leaves a Chrome instance running for the rest of the session. Signal exactly one process: the Chrome **browser** process owning this pass's profile. Its helpers exit with it, and the MCP server is untouched.

The installed terminal lifecycle hook is a fallback for isolated `chrome-devtools-mcp` launchers (including multi-subagent
and wrapper launchers) in Claude Code, Grok Build, and single-session Codex CLI (`--no-daemon` / `exec`). It closes every
verified isolated Chrome process under the same terminal owner on turn end, interrupt, or session exit while leaving
shared, `--autoConnect`, and manually owned Chrome intact. Never stop at `close_page`: it refuses the last tab and leaves
an empty Chrome window open until the browser process is closed or the top-level turn ends. Run pass cleanup in all
harnesses, including in-process subagents and harnesses with no hook or a shared owner.

Substitute the literal path from §2.8 for `<profile>`. Run the steps in order and stop if any check fails.

```bash
profile='/absolute/path/from/2.8/puppeteer_dev_chrome_profile-XXXXXX'

# 1. resolve the browser process. Skip helpers (--type=), anything whose executable is not Chrome
#    (a shell or editor may carry the same path in its arguments), and any profile that merely
#    starts with $profile — ownership is exact-match, never prefix.
main=$(pgrep -f -- "--user-data-dir=$profile" | while read -r p; do
  cmd=$(ps -p "$p" -o command= 2>/dev/null)
  printf '%s' "$cmd" | grep -q -- ' --type=' && continue
  comm=$(ps -p "$p" -o comm= 2>/dev/null); comm="${comm##*/}"
  printf '%s' "$comm" | grep -qE '^(Google Chrome|Chromium|chrome|chromium|google-chrome|chrome-headless-shell)$' || continue
  owned=$(printf '%s\n' "$cmd" | tr ' ' '\n' | grep '^--user-data-dir=' | head -1 | cut -d= -f2-)
  [ "$owned" = "$profile" ] || continue
  printf '%s\n' "$p"
done)

# 2. fire only on exactly one process; anything else is ambiguous
[ "$(printf '%s\n' "$main" | grep -c .)" = "1" ] || { echo "abort: expected exactly 1 Chrome browser process"; exit 1; }

# 3. one SIGTERM to the browser process; Chrome reaps its own helpers
kill "$main"
sleep 2
ps -p "$main" >/dev/null 2>&1 && echo "still alive — report it, never escalate to a broader pattern"

tmp="${TMPDIR:-/tmp}"; tmp="${tmp%/}"; rm -f "$tmp/devkit-qa-chrome-before.$PASS"
```

Run it as one shell invocation so `exit 1` aborts the whole snippet. `return 1` would be a no-op outside a function and fall through to the `kill`.

Two portability traps, both verified: iterate with `while read`, not `for p in $pids` — zsh does not word-split unquoted parameters, so the `for` form collapses to one bogus PID and the guard aborts every time. And filter with `grep`, not `case … ;; esac` — bash rejects a one-line `case` inside `$( … )` with `syntax error near unexpected token ';;'`, while zsh accepts it.

Zero matches means the recorded path is wrong (usually a `//` from an unnormalised `$TMPDIR`, §2.8). Fix the path; never widen the pattern.

The kill is safe by construction: the pattern `--user-data-dir=<profile>` never matches the MCP server (its own flag is `--userDataDir`, and under `--isolated` it carries no profile path at all), so the server survives and the session's other MCP tools keep working.

After the kill, call no chrome-devtools tool: the server's `getContext()` relaunches Chrome on the next call under a fresh, unrecorded profile. If testing must continue, redo §2.8 for the new instance.

10.4. Never signal a shared/current-session MCP server, and never kill any MCP or browser by a pattern. The only MCP exception is the exact dedicated-executor cleanup in §10.8 after the executor's final browser call and ownership revalidation. Forbidden: `pkill -f chrome-devtools-mcp`, `pkill -f node`, `pkill -f puppeteer_dev_chrome_profile`, `pkill -f chrome`, `killall "Google Chrome"`, and every other glob or wrapper (`npx`, `npm exec`) match. Killing a chrome-devtools-mcp server tears down the whole MCP connection for that session — the failure this rule exists to prevent — and a glob over profiles or the Chrome binary destroys the browsers of concurrent sessions (extra terminals, worktrees, sibling repos), each of which owns its own isolated profile, along with the user's personal Chrome. Killing this pass's Chrome browser process leaves its MCP server healthy: the server relaunches Chrome on the next tool call.

10.5. When the initial §2.8 delta is not exactly one path, kill nothing. Empty can mean Chrome already exists in the same MCP server, or the project uses a shared non-isolated profile (`~/.cache/chrome-devtools-mcp/…`); two or more paths mean a concurrent session may have raced the snapshot. Report ambiguous ownership and leave those processes untouched. A previously verified dedicated executor may recover an automatic browser replacement under §11.6; this exception does not establish initial ownership or permit claiming a shared profile. For the shared-profile case, tell the user to regenerate the MCP config (`bin/devkit-install --claude --project=.`) to get `--isolated`.

10.6. Report the cleanup outcome in the QA summary: which servers were stopped, which Chrome profile was killed (or why not).

10.7. Allow multi-agent browser fan-out only after an ownership handshake. Start executors through their first chrome-devtools call one at a time so §2.8 yields exactly one profile per lane. Each executor records its literal profile path, exact Chrome browser PID, and dedicated MCP ancestor PID plus process start identity, then waits at that checkpoint. The lead independently verifies the recorded process ancestry belongs to that executor and every lane has distinct profile, Chrome and MCP identities. Release application navigation/login/actions only after this verification, using a pass-owned release record tied to the verified identities. An isolated tab/context in a pre-existing shared browser is not a dedicated executor. Unproved ownership blocks concurrent dispatch; any sequential fallback leaves shared processes untouched and retains the selected-surface rules.

Name separate, lane-unique ready and release JSON paths in the brief; neither is the final `-o` result. The ready record
contains `executor_pid`, `executor_start`, `chrome_pid`, `chrome_start`, `mcp_pid`, `mcp_start`, `profile` and `binding`. The executor waits
for the release file with polls no longer than 30 seconds. After independent verification, the lead atomically writes matching
executor/Chrome/MCP IDs and start identities, profile, and `ready_sha256` for the exact ready-file bytes. Compare each
start identity with the live process before release. A missing or mismatched release
keeps the gate closed; elapsed time does not authorize application actions.

10.8. Clean each completed executor tree immediately. After its last browser call, the executor closes the exact Chrome browser per §10.3, then revalidates the recorded dedicated MCP PID and process start identity and sends one SIGTERM to that exact MCP PID — never a name/pattern match. Verify that its telemetry watchdog and Chrome helpers exited; if a recorded child survives, signal only that exact revalidated child. Remove the literal profile directory only after no live process references it. Report the profile, MCP PID, and cleanup result before the executor returns. This dedicated-executor exception does not permit signaling a shared/current-session MCP (§10.4).

10.9. Pause by persisting the coverage ledger, evidence, ownership records, and repository snapshot, then clean completed executor trees with §10.8. Reap completed browser workers rather than pausing them with `SIGSTOP`, which retains memory and bypasses idle-timeout cleanup. Active lanes may be resumed only when their exact ownership remains valid; otherwise terminate their exact owned trees and restart those cells.

10.10. Browser-client tabs are not disposable MCP processes. Preserve every pre-existing tab under §2.9; never close,
navigate, sign out, clear site data, or otherwise alter it unless the user explicitly authorised that named tab and exact
origin for interaction. A tab created by this pass may be closed only when its recorded handle still resolves to the same
full pin and the selected binding's documentation provides an exact tab-close action; otherwise leave it open and report
it. For external Bridge, never close a browser window/profile or clear cookies, storage, history, downloads, passwords, or
sessions. Report the concrete binding, pre-existing tabs preserved, and pass-created tabs closed or left open.

## 11. Stuck browser

11.1. `The browser is already running for <dir>. Use --isolated to run multiple browser instances.` means a **live** MCP server from another session already owns that fixed profile. It is not a stale lock, and the browser is not yours. Kill nothing.

11.2. Recover by config, not by signals. Regenerate the project's MCP config so chrome-devtools runs with `--isolated` (`bin/devkit-install --claude --project=.`, plus `--cursor` when the project has `.cursor/mcp.json`), then restart the session's MCP connection. Until that lands, drive the browser that is already running (`list_pages` → `select_page`) instead of forcing a second one.

11.3. Never kill by profile name. Under a fixed profile the path sits in the MCP server's **own** arguments — `npm exec chrome-devtools-mcp@latest --userDataDir=<path>` — so `pkill -f <profile-name>` kills the server, every browser tool dies for the rest of the session, and only a manual `/mcp` reconnect restores them. Chrome's own flag is spelled `--user-data-dir=`; that spelling plus the §10.3 executable check is the only selector that cannot hit the server.

11.4. Never `kill -9` a browser. SIGTERM is sufficient (§10.3) and lets Chrome flush profile state; SIGKILL leaves `SingletonLock`, `SingletonSocket`, and `SingletonCookie` pointing at a dead PID. Chrome clears those on the next launch, so a stale lock is never the cause of §11.1 — do not delete lock files to "fix" it.

11.5. When the browser tools are already gone because a server was killed, stop browser execution, report the loss and
tell the user to reconnect via `/mcp`. Resume on the selected surface after reconnection under §2.6.

11.6. Recover a browser replacement within a previously verified dedicated executor before abandoning its remaining
cells. Revalidate the recorded MCP PID, start identity and executor ancestry from §10.7; a live tool connection alone
does not prove ownership. After a successful recovery call, inspect that exact tree for one Chrome browser process
(exclude helpers), its literal `--user-data-dir`, and process start identity. Require the isolated profile to differ
from every other active lane and reject fixed/shared profiles. Record the replacement and retire the old browser pin;
an empty global directory delta after an automatic relaunch is not, by itself, a blocker. If the dedicated tree cannot
prove a unique owner, keep execution blocked and signal nothing. Re-pin origin, role and persisted fixture state before
resuming only incomplete cells; do not replay an uncertain mutation. Apply §10.3/§10.8 to the newly verified identities.

## 12. Lane briefs

12.1. Create each brief from its own target and resolve its lane ID, account, project and expectations independently.
Carry `runtime-qa-evidence.md` §§1–3 case records, shared pins and reuse/invalidation reasons through the handoff.
Reuse canonical references while grounding every target-specific field afresh; inherited results without matching source,
method, revision, actor/fixture and scope evidence cannot close acceptance. Include the §4.12 coverage challenge and
only applicable output/device references. These evidence rules grant no additional mutation or browser authorization.

12.2. Before dispatch, verify three facts: the lane ID is unused by any existing brief, report or log; the account is
the one whose fixture owns the route (demo and QA-fixture accounts often use different credentials); and the fixture
holds the state the lane measures, not an empty list.

12.3. Scope a lane to at most five routes and three viewports, with the applicable oracles assigned to that lane. Name
every route and state explicitly; a lane left to choose tests something out of scope, or code that is still changing.
Derive the smallest useful set of cohesive lanes from the ledger, roles, data states and dependencies. Keep connected
form entry, uploads, state transitions and cross-role checks in one owned browser when they depend on the same record;
use realistic fixtures for independent states. Visual coverage is mandatory for every scoped page, relevant rendered
state and assigned viewport under §5.4 and §6.3. Assign every functional and visual cell to a lane. The executor of a
flow performs its visual checks in the same owned browser unless an independent visual lane can run on stable fixtures
or is needed for focused visual comparison. A separate visual lane adds or owns named visual cells; it never excuses
missing visual evidence. Apply the shared-evidence rule in §6.4 when lanes overlap.
Assign each page or connected flow to one executor, covering its applicable controls, hover/keyboard-focus states and
assigned viewports in the same lane; resize the owned browser between mobile, tablet and desktop rather than creating a
new lane for each size. Do not split a connected flow solely by viewport or oracle key. Parallelise across independent
roles and flows. An explicit spot scope or named follow-up under §1.7 can cover a single control.
For a follow-up, include §1.7, accepted evidence references and only the remaining actions/dimensions plus necessary
setup. Scope the follow-up to those remaining checks and retain accepted results from the original matrix.

Sequence pre-transition and negative checks before consuming their shared fixture, or provide separate fixtures for
the later checks. Track the state each case will inherit; initial readiness alone does not prove readiness after an
activation, deletion or other terminal transition.

12.4. Inline the probe bytes (`browser-ui-oracles.md` §3.1) only when an assigned check needs that probe. Cite applicable conduct sections by path when the executor can read
the toolkit; copy the applicable excerpt verbatim when it cannot, preserving the canonical rule.

12.5. State the acceptance question plainly and, where possible, as a count: "how many filled primary buttons are
visible at rest", not "check the hierarchy". A presence question cannot find the extra one.

12.6. A dispatched lane writes its result into a pass-owned temporary directory outside the repository, named in its
brief as an exception to the skill's no-report-file rule. The top-level pass ingests the result, reports in chat, and
deletes the directory unless the user asked to keep it.
Persist a compact evidence checkpoint after each core transition or confirmed failure, before unrelated checks or
browser cleanup. Include the assertion, actor/fixture, time with timezone, request/action identity and observation;
link to retained evidence rather than relying on tool IDs that disappear with the session. Keep partial subchecks
distinct under `runtime-qa-evidence.md` §3 so a restart can resume from the proven boundary.
Before cleanup, reconcile collected evidence against the assigned checks. Complete any still-available missing checks
in the same owned browser, including hover/focus and lazy-loaded panels reached through real scrolling and readiness
checks. Keep ownership through completion of the available assigned checks, then clean up. If a prerequisite prevents
completion, report the exact blocked check and attempted recovery under §1.7; cleanup still remains mandatory.

12.7. Intersect the caller's permissions with each Codex QA worker's least-privilege role, assigned origin,
pass-owned artifact paths, and dedicated browser MCP binding — never inherit an unrestricted environment override
or escalate beyond the caller's sandbox:

```bash
qa_sandbox="read-only"   # pin explicitly; set "workspace-write" only for an authorized setup/cleanup lane
case "$qa_sandbox" in
  read-only | workspace-write) ;;
  *) echo "invalid qa_sandbox: $qa_sandbox" >&2; exit 1 ;;
esac
: "${qa_mcp_name:?resolve a unique worker MCP binding}"
DEVKIT_FEEDBACK_WORKER=1 codex exec --sandbox "$qa_sandbox" -c 'approval_policy="on-request"' \
  -c "mcp_servers.${qa_mcp_name}.default_tools_approval_mode=\"approve\"" \
  <other-lane-arguments> < /dev/null
```

- **Browser observation and recheck lanes** pin `qa_sandbox="read-only"` explicitly (ignoring any inherited shell
  variable) and intersect with narrower caller limits; auto-approve only the scoped browser MCP tool allowlist on
  `qa_mcp_name`, never blanket shell/filesystem approval.
- **Handshake and checkpoint channel under `read-only`:** Because a `read-only` worker cannot write arbitrary files
  outside `-o "$lane_result"`, emit the §10.7 pre-navigation ancestry/ready JSON and §12.6 incremental checkpoints
  through the worker's structured output stream (or a restricted lead-owned artifact relay); the QA lead validates the
  ancestry handshake and writes the §10.7 release record before authorizing application actions.
- **Fixture preparation and cleanup** stay with the authorized QA lead or an explicitly scoped setup/cleanup owner
  carrying verified resource IDs and at most `--sandbox workspace-write` (intersected with caller bounds); neither
  authorizes application-source edits or production mutation (§9.5).
- **Missing isolation or capability** leaves the affected cells `blocked` with the exact missing prerequisite rather
  than silently escalating to unrestricted access or reusing a shared user browser tab.
- Keep the `DEVKIT_FEEDBACK_WORKER=1` prefix on every worker launch and resume so the Jev feedback hook skips lane briefs.
- Resolve per-tool overrides for the actual worker MCP binding before dispatch; replace the example server name when
  using a uniquely named entry, and bind only the origins and pass-owned temporary output directory required by the lane.
- Keep each attempt's log under its own name; shell redirection truncates the previous one.
- Supervise progress and process exit (§12.8) and let a progressing lane continue. Stop only at an explicit user deadline or after confirming a stalled process/provider; preserve evidence and rerun incomplete cells.
- Compare pixels only between captures from the same headless or headed mode with the device scale pinned.

12.8. Watch every terminal state: result written, process exited, provider error, explicit deadline or confirmed stall. Confirm each signal is
written to the file being watched; an exit line echoed by the wrapper never reaches the lane's own log.

12.9. On a provider error, probe the provider with a one-line request before re-dispatching, and stop after a second
consecutive failure instead of retrying.

12.10. Run lanes in parallel only when their browsers (§10.7), accounts, record namespaces and datastore writes are
isolated. Run lanes that share mutable state sequentially, and let isolated read-only lanes proceed concurrently
within available harness slots.
