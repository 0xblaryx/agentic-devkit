# Verification Loop

Defines the standard verification cycle to run after implementation changes. Stack-specific commands come from active plugin conduct docs.

## The loop

After completing an implementation task (or a coherent subset), resolve these checks in order:

1. **Lint** — no new linter warnings or errors introduced by the change.
2. **Type check** — static type analysis passes (when applicable to the stack).
3. **Build** — production compilation and workspace exports pass when the project defines a build command or active stack conduct requires one.
4. **Test** — run the focused tests required by project policy and the changed behavior; new tests pass if written.
5. **Security** — no obvious security regressions (exposed secrets, raw SQL, missing auth).

A running dev server can surface compile and bundle errors during implementation, but it does not replace a required production build.

Run independent checks concurrently when they do not share mutable fixtures or generated outputs; preserve build-before-test and other actual dependencies. A failure blocks dependent checks and completion; retain results from independent checks already running. During development, run project-permitted focused RED/GREEN checks under [agent-test-restraint.md](./agent-test-restraint.md) before production implementation or full lint/type/build checks when the test-first sequence calls for them.

## Reproduce before fixing

For a reproducible defect where new or updated automated coverage is warranted and project-permitted under [agent-test-restraint.md](./agent-test-restraint.md), write or update one focused regression test before changing production behavior. Observe it fail for the reported defect, then make the smallest fix and observe it pass. Record the expected and observed behavior.

- Apply [agent-test-restraint.md](./agent-test-restraint.md) for coverage sufficiency, meaningful RED, project permissions, and documented exceptions. When an existing test already covers the contract, run it before and after; when automated reproduction is unwarranted, impractical, or not permitted, verify with an authorized runtime probe or manual before/after reproduction (record a short reason + alternative only when skipping an otherwise relevant check or blocked).
- If a warranted regression test was added after the fix under an exception, demonstrate its failure on a safely isolated pre-fix version when practical. Preserve current work; do not revert the working tree to demonstrate failure.
- Report any missing RED/GREEN observation explicitly. Do not claim that a test proved the regression without observing its failure on the original defect.
- Complete the fix only when the original reproduction no longer exhibits the defect and the eligible focused checks pass. A test that passes on both versions does not establish regression coverage.

## Selective mutation testing

Use [test-implementation.md](./test-implementation.md#selective-mutation-testing) when the task or project policy calls for checking assertion strength in changed high-risk logic. Keep this optional unless the project requires it.

## Reassess repeated failures

- When the user rejects the approach, or two fixes based on the same assumption fail the same check, pause production edits and restate the actual problem and failed assumption.
- Compare the failures with contrary evidence from the actual inputs, state ownership, call path, and environment. Distinguish a product defect from a failing fixture, tool, or setup before choosing another explanation.
- Choose an explanation supported by new evidence and a check that distinguishes it from the failed assumption. Use `devkit-root-cause` when the cause remains unknown; compare alternatives only when they represent materially different choices. Resume the authorised implementation without a separate approval for routine corrections.

The repeated-failure trigger is informed by [ub-mode](https://github.com/unclebob/ub-mode/blob/57a8bdd28e45ed41900ace0bafa2ff76dd9ed70f/SKILL.md#attack-the-premise); no license is declared at that revision. The guidance here is independently worded.

## When to run

- After completing each task in a dev plan.
- Before marking a task as done.
- Before committing — the commit should represent verified, working code.
- After resolving merge conflicts.

## When NOT to run the full loop

- During exploratory/research phases where code is not yet meant to work.
- When the user explicitly asks to skip verification.
- For documentation-only or config-only changes where build/test are irrelevant.

## Expensive verification

- Before a model-backed benchmark or other costly acceptance run, state the question, target revision, smallest relevant cases, expected request count or runtime, and stop condition. Honor project permissions and user budgets; apply [runtime-qa-evidence.md](./runtime-qa-evidence.md) §2 before repeating completed cases.
- Reuse the project's benchmark harness and recorded comparison baseline when their workload, configuration and hardware remain comparable. Remeasure a baseline only to resolve a named comparability gap or an explicit requirement; report differences instead of building another harness.
- During fix iterations, pause broad model-backed runs on a revision already known to need behavioral changes. Preserve results, fix the confirmed defect, and run focused checks before final acceptance. Continue independent diagnostic cases only when their results inform a named remaining decision or project policy explicitly requires them.

## Failure handling

- If any step fails, fix the issue before proceeding to the next task.
- A completed diagnostic run or targeted retry that confirms reproducible in-scope failures is not a stopping point — continue localizing and fixing the confirmed failures within authorized scope unless blocked on user input or an explicit approval gate.
- Resolve failures before moving to the next task so each task leaves the codebase in a passing state.
- Record pre-existing failures unrelated to the current change explicitly before continuing.
- Fix what a failing check reports; never weaken the check to pass it. Disabling a rule, lowering a threshold, widening an exclusion or adding a suppression directive that hides an unresolved defect is not a fix.
- Scope a justified exception to one path and one rule, state the reason, and follow the project's approval rules. Give a suppression that hides a security or risk finding a review date.

## Stack-specific commands

This document defines the loop structure. Concrete commands (`pnpm run lint`, `php artisan test`, `cargo check`, etc.) are defined in each stack plugin's conduct docs or in the dev plan's `## Validation Commands` section. The implementer must use the correct commands for the active stack.

Every one of those commands runs through a shell. [shell-invocation.md](./shell-invocation.md) governs how to invoke one so it cannot block the session.
