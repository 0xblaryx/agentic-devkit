# Review & Test Routing

Picks the right skill(s) when the user asks to **review**, **test**, **QA**, or **check** a change. The verb alone is ambiguous — route by intent **and by what the change actually touches**. For repository diffs, inspect the diff first.

## Inspect before choosing

For repository diffs, run `git diff --name-only <base>` (or scope to the named files/branch) and classify the changed paths. When the user supplies pasted visitor-facing website/product text, CMS copy, or standalone UI strings with no repository diff, classify the target as **site/product copy** directly instead of requiring `git diff`:

- **plan docs** — any file under `docs/plans/**`. Classify by path, never by inferred format.
- **other spec/PRD markdown** — `*plan*.md` elsewhere, PRDs, spec markdown. No dedicated reviewer.
- **site/product copy** — pasted visitor-facing marketing/UI copy, locale files, templates, or copy-only diffs when the request targets wording, claims, or neuroslop.
- **code** — anything the app runs (PHP, JS/TS, Vue, configs, migrations, tests).

## Decision table

| Request intent | What changed | Run |
|---|---|---|
| "review", "поревьюй", "посмотри изменения" | only files under `docs/plans/**` | `devkit-plan-reviewer` |
| "review" + the word `ralphex` written explicitly | any plan/spec doc | `devkit-plan-reviewer` |
| "review", "поревьюй" | other spec/PRD markdown, `ralphex` not written | no skill — review directly |
| "review the branch/code", "поревьюй ветку/изменения целиком" | code | `devkit-review` (full mode: both quality and business-logic axes; compatibility aliases: `devkit-reviewer-deep` + `devkit-reviewer-business-logic`) |
| "quick/fast review", "быстро глянь" | code | `devkit-review` (local fast mode; alias: `devkit-reviewer-fast`) |
| "review the logging", "проверь логи", "log audit" | code | `devkit-review` (logging audit mode: stack logging conducts, plus [logging-observability.md](./logging-observability.md) for JS/TS or tracing/metrics/observability) |
| "review the animations", "motion review" | frontend / UI animation code | `devkit-review` (motion review mode: [motion.md](../../frontend/conduct/motion.md#motion-review-mode); takes precedence over `css-animate` for report-only reviews) |
| "review the copy", "проверь текст", "оцени текст лендинга", "нейрослоп" | site/product copy, locale files, templates, or pasted/CMS text (with or without diff) | `devkit-review` (copy review mode: [site-copy.md](./site-copy.md#copy-review-mode); use `devkit-design-critique` when full rendered visual/layout critique is requested) |
| "test", "протестируй", "QA", "smoke-test", "прокликай" | running UI or browser flow | `devkit-browser` |
| "test", "QA", "smoke-test" | API, worker, or backend integration behavior | `devkit-verify` with the project's focused integration/E2E command or runtime probe |
| "write/add tests" | test implementation | apply core coding conduct (`plugins/core/skills/coder/SKILL.md` if needed), then resolve the active plugin's tester by its declared skill scope; follow project testcase/test policy |
| "test", "QA", "smoke-test" | non-browser runtime or packaged-host behavior | `devkit-verify` with the active platform's configured runtime/device/package checks; browser QA covers only browser behavior |
| `revmux` named as the review **engine** — "revmux this branch", "run revmux", "review it with revmux" | any target | upstream `revmux` skill — [revmux-review.md](./revmux-review.md) |

## Rules

- **Inspect the diff before deciding (for repository diffs)** — classify changed paths and route by request intent and scope; skip `git diff` for pasted visitor-facing copy with no repository diff.
- **Plan skills are keyword-gated.** `devkit-plan-creator` and `devkit-plan-reviewer` load only when the prompt literally
  writes `ralphex`. The reviewer may also load when the review target is a file under `docs/plans/**`. Route Claude Code's
  built-in `/plan` mode to its native planning workflow; reserve `devkit-plan-creator` for literal `ralphex` requests.
- **Full branch / code review = both axes.** Run `devkit-review` in full mode so both Quality (architecture, security, data correctness, performance) and Behavioral Completeness (behavioural completeness, business-rule correctness, denied side effects) are assessed for "review the whole branch / the changes". Compatibility aliases `devkit-reviewer-deep` and `devkit-reviewer-business-logic` remain callable.
- **Pull-only upgrade fallback.** If `devkit-review` is absent from the active skill catalog (for example after a pull-only `bin/devkit-update` before reinstalling), load `$DEVKIT_HOME/plugins/core/skills/review/SKILL.md` directly, or fall back to `devkit-reviewer-deep` + `devkit-reviewer-business-logic` for full review and `devkit-reviewer-fast` for local fast review.
- **Flatten full-review fan-out.** From the top-level session, resolve the applicable deep and business-logic variants,
  generic fallbacks, and risk-gated specialists from `review-specialist-fanout.md` exactly once. Launch one parallel batch
  when capacity permits, or the minimum capacity-bounded waves otherwise. Keep dispatch at the top-level session and use
  one shared change set unless the user explicitly requests independent scopes.
- **revmux is keyword-gated.** Run it only when the user names revmux as the engine to review with; it then replaces the
  devkit reviewer fan-out for that pass rather than adding to it, unless the user asked for both. Route based on the
  named engine, not diff size, risk, or a pre-merge gate. Mechanics: `revmux-review.md`.
- **revmux as a subject is not a trigger.** "review the revmux integration", "поревьюй ревмакс-конфиг" and any other
  request whose *target* happens to be revmux route by the rows above like any other code or plan review. Naming a
  review engine and naming a review target are different asks; when the sentence reads both ways, ask.
- **Mixed diff (`docs/plans/**` AND code):** for full/branch code reviews, run the code reviewers **and** `devkit-plan-reviewer`; focused logging-only, motion-only, or copy-only audits stay scoped to their checklists.
- **Copy review works without a diff or `devkit-frontend`:** pasted/CMS strings and Blade-only or static sites run `devkit-review` copy mode locally under [site-copy.md](./site-copy.md#copy-review-mode) (skipping peer cross-check unless requested) and may cite `plugins/frontend/conduct/design-quality.md#assets-imagery-and-icons` directly for imagery/assets without enabling `devkit-css`.
- **Fast vs full:** only use `devkit-review` local fast mode (compatibility alias: `devkit-reviewer-fast`) when the user signals speed ("quick", "fast", "just regressions"). Fast mode stays local without peer cross-check; default code review runs full mode (both quality and business-logic axes).
- **Test ≠ review:** classify the target before routing. Use `devkit-browser` for browser behavior and `devkit-verify` for API/worker execution; neither is a static reviewer. Test implementation follows core coding conduct and uses the active stack tester when available.
- **Reviewers report; repair workflows edit:** return findings after one complete pass for a plain review. Start a separate
  repair workflow (applying core coding conduct, or `$DEVKIT_HOME/plugins/core/skills/coder/SKILL.md` when needed) only after an explicit fix/repair request.
- **Repair/recheck loops are finite and convergent:** apply `review-findings-format.md`'s adjudication and materiality
  gates across all severities. Pass 1 is broad; follow-up passes target recent edits and affected neighboring contracts
  while preserving unchanged dispositions. A second expanding repair pass triggers a Design Reset instead of stacking
  more patches, and explicit repair loops stop after at most 5 passes without auto-approving unresolved material
  blockers.
