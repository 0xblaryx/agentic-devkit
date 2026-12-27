# Agent Test Restraint

Separate four orthogonal decisions on every task: **permission** (owned by the project), **coverage sufficiency** (whether a new or updated test adds distinct regression value), **execution** (running affected checks when permitted), and **RED timing** (test-first only when a test is both warranted and permitted). Risk never overrides a project's `on-request` / `never` / `forbidden` gate or an explicit user request for tests.

## Coverage sufficiency (value vs. CI cost)

For a changed contract, identify a plausible wrong outcome. If an existing check would catch it, run that check when permitted and leave it unchanged unless requirements changed. Extend the closest compatible case only for an uncovered risk. A one-line change gets the same risk assessment as a feature.

- **Always cover uncovered behavioral risk** (when project permissions allow):
  - Auth, permissions, role/tenant isolation, and security boundaries (including denial and no-side-effect checks).
  - Money, billing, pricing, discounts, taxes, refunds, entitlements, and quotas.
  - Meaningful business or persisted state transitions, and migrations/backfills with data transformations or conditional logic.
  - Concurrency, locks, idempotency, retries, webhooks, deploy/routing safety, redirects, and external/public API contracts.
  - Non-trivial business rules and real edge risks in parsers or date/timezone/DST math.
  - Escaped, subtle, or recurring defects — add one focused regression case.
  - High-risk contracts override line count and "obviousness": a one-line null guard can grant access, bypass payment, or swallow a retry; a config or route-alias edit can break deploy safety, redirects, or public contracts.
- **Do not add a new test by default when no uncovered risk exists:**
  - An existing check you ran (or static lint/typecheck/build) already catches the plausible wrong outcome.
  - The change is genuinely non-functional: non-contract copy/labels/translations, CSS tokens/colors/shadows/spacing/icons, layout-only tweaks, decorative effects, or temporary design showcases. Keep programmatic text (API/webhook/legal/payment), accessibility attributes, keyboard/focus behavior, hidden/conditional controls, and live links in scope when their behavior changes.
  - Straight-line schema drops, dependency removals, dead-config cleanup, or tombstones asserting removed code stays absent.
  - Pure pass-throughs, trivial getters/DTOs, framework defaults, or mock assertions that only echo implementation call counts.
- **Keep CI fast without arbitrary quotas:**
  - Prefer extending the closest compatible existing test file over creating a new standalone file when fixtures and mocks match, while preserving independent failure diagnostics. Per-file runner startup and collection often dominate CI wall time.
  - Each parameterized row (`DataProvider` / `it.each`) still pays per-case setup/boot cost — parameterize distinct failure modes, not redundant permutations.
  - Use the cheapest layer that can expose the failure (pure unit before lightweight app/DOM before full DB/HTTP integration before E2E), minimal fixtures, and injected clocks/fakes instead of `sleep()`, avoidable process isolation, or child shells. Never break a shared transactional test DB connection with implicit-commit DDL unless isolated on a dedicated connection.
  - **Review questions vs. permanent suites:** a reviewer identifies missing evidence and may request a temporary probe
    or reproduction to settle a claim; do not prescribe permanent barrier-test suites or production synchronization
    hooks for contrived interleavings unless they guard a concrete, user-facing contract.
- **Keep existing tests accurate without churn:** when requirements or contracts change, search affected suites for stale expectations and update them without weakening assertions; do not churn unrelated tests.

## Test-first defaults

When project policy permits authoring and execution **and** a new or updated test is warranted under the sufficiency rules above, use test-first development for reproducible defects and clear behavioral contracts. Resolve project permissions before creating test artifacts or running commands; test-first timing grants no additional permission. Apply [test-implementation.md](./test-implementation.md#test-value-and-suite-maintenance) when adding, reviewing, or pruning coverage.

Choose the sequence from the change:

- **Bug fix (warranted coverage):** for an uncovered behavioral defect, write or update one focused regression test and observe it fail for the reported defect before changing production behavior. Make the smallest fix, observe the test pass, then refactor while preserving that behavior. If an existing test already covers the contract or no new test is warranted, run the affected checks and verify the fix with before/after reproduction evidence.
- **Clear business behavior:** derive expected outcomes from requirements, write one focused behavior test for each uncovered risk, observe the expected failure, implement the behavior, and refactor. Repeat in small units for permissions, calculations, validation, state transitions, and retry semantics.
- **Refactoring:** run existing behavior tests before and after changing structure. Do not require new characterization tests for every refactor; add one only when an uncovered high-risk contract is being restructured.
- **UI exploration, prototypes, or infrastructure:** allow implementation first while the contract or automated testing surface is unsettled; do not expand exploratory UI into tests by default. Add permitted tests only for concrete, uncovered behavioral contracts once settled.
- **Test-only work:** implement the approved cases against the existing or planned public contract. Report expected preimplementation failures to the coder; preserve production source.

An expected RED result must reach the intended behavior assertion or expected-error check. Missing imports, syntax/type errors, or broken fixtures do not establish RED. For a new interface, `devkit-coder` adds only the minimal public wiring needed to reach that check before implementing behavior. Test-only agents report a missing production seam to the coder and rerun their focused test after it exists; they do not add that wiring themselves.

Treat planned assertion-level RED as stage evidence within an already-authorized implementation task. The coder may continue with that authorized behavior; RED grants no permission to change unrelated production code. Apply project failure handling to unexpected failures, and honor any project rule that explicitly requires stopping or handing off even on expected RED. Test-only agents return RED to the coder without implementing the behavior.

Never silently omit requested or required checks. Only when skipping an otherwise relevant check (for example, because automated testing is impractical or project rules block it) record a short reason and the concrete alternative before/after verification — do not write skip paperwork for genuinely non-functional edits. Do not claim an unexecuted test demonstrated RED or GREEN. Do not weaken assertions to fit the implementation.

Run the smallest complete set of affected checks during each cycle and honor project runtime limits. Complete the applicable lint, type, build, focused-test, and security checks before handoff; they are not prerequisites for the initial RED run.

## Where the policy lives

Each project declares its own test rules in its root agent-memory files:

- `CLAUDE.md` — for Claude Code
- `AGENTS.md` — for OpenAI Codex / Cursor (when applicable)

If neither file exists, or neither contains a `## Tests` (or equivalent) section, the **default fallback** is: *run test suites and create test files only when the user explicitly asks*.

A copy-pasteable template that projects can adopt lives at [`howto/project-test-rules.md`](../../../howto/project-test-rules.md).

## What the project file is expected to answer

Before running any test command or generating any test artifact, the agent must read the project's `CLAUDE.md` / `AGENTS.md` and resolve:

1. **When to run tests** — always, only on explicit request, never automatically, etc.
2. **What command to run** — the exact invocation (e.g. `php artisan test`, `pnpm test`, `make test`).
3. **What to do on failure** — fix, report, hand off to the user.
4. **Whether new test files may be created** — and under what conditions.

If the project file is silent on any of these, apply the conservative default: ask the user before running tests or creating test files.

## What is NEVER deferred (always expected without being asked)

Even when test execution is gated by project policy, agents must still verify their own work through other means on every change:

- **Lint** — check for linter violations introduced by the change.
- **Type check** — run static analysis when the stack supports it.
- **Manual review** — read back the written code, trace logic paths, check edge cases.
- **Smoke-check** — verify routes parse, migrations are valid, configs load, etc.
- **Security spot-check** — scan changes for obvious vulnerabilities (exposed secrets, raw SQL, missing auth).

The point of this rule is to prevent agents from producing unwanted test artifacts and consuming time on test suites the user did not ask for — not to excuse agents from verifying their code works.
