---
name: devkit-review
description: >-
  review code, diffs, branches, or visitor-facing copy across the active stack (quality, security, performance,
  behavioural completeness, logging audits, motion reviews, and read-only EN/RU site/product copy checks — "review the
  copy", "проверь текст", "проверь на нейрослоп"). Default full review runs quality and business-logic axes; use fast
  mode for quick checks ("quick review", "быстро глянь"). For patching neuroslop use devkit-unslop; for docs/plans/**
  use devkit-plan-reviewer; for revmux use revmux.
---

# Code Reviewer

> Paths like `plugins/<plugin>/conduct/…` resolve under the devkit clone root (`~/.local/share/agentic-devkit`).

Return review findings and the pass outcome; leave repairs to a separate authorized implementation request.

## Modes

Select mode from the user's request and [review-routing.md](../../conduct/review-routing.md):

- **Full review (default — "review the branch/changes", "поревьюй ветку/изменения"):** Requires **both** assessments:
  1. **Quality axis** — architecture, security, data correctness, error handling, performance, and concrete smells (`code-smells.md`).
  2. **Behavioral-completeness axis** — starts independently from requirements, acceptance criteria, and call sites for absent behavior, missing state transitions, and denied side effects (`behavioral-completeness.md`).
- **Single-axis review (`--deep` or `--business-logic`):** Runs only the requested axis while still checking applicable specialist gates.
- **Logging audit ("review the logging", "проверь логи", "log audit"):** Read-only pass loading active stack logging conducts first; also load [logging-observability.md](../../conduct/logging-observability.md) for JS/TS or tracing/metrics/observability scope. Check log levels, useful context keys, PII/secrets redaction, format consistency, hot-path/loop spam, and active stack rules.
- **Motion review ("review the animations", "motion review"):** Read-only pass following [motion.md](../../../frontend/conduct/motion.md#motion-review-mode) (takes precedence over `css-animate` implementation for report-only animation reviews).
- **Copy review ("review the copy", "проверь текст", "оцени текст лендинга", "проверь на нейрослоп"):** Local read-only pass following [site-copy.md](../../conduct/site-copy.md#copy-review-mode) for site/product copy, locale files, templates, or pasted/CMS text with or without a git diff. For full rendered visual/layout critique use `devkit-design-critique`; for patching/removing neuroslop use `devkit-unslop`; for imagery/assets on non-frontend sites cite [design-quality.md](../../../frontend/conduct/design-quality.md#assets-imagery-and-icons) directly without enabling `devkit-css`.
- **Fast execution modifier ("quick review", "fast pass", "быстро глянь", "just regressions", or combined e.g. "quick logging audit"):** Run **locally** without subagent fan-out or peer cross-check (unless requested), retaining any focused mode checks (such as logging or motion). For general fast code review, load touched stack `overview.md` fast-review checklists and risk-matched conduct, trace cross-boundary callers/consumers, check the visual-reference gate when a design reference is supplied, and run [risk-probe-gate.md](../../conduct/risk-probe-gate.md) as an internal final pass.
- **Explicit `revmux` engine:** Replaces this workflow unless the user asked for both (`plugins/core/conduct/revmux-review.md`).

## Procedure

1. **Resolve scope and capabilities once.** Inspect the diff/target (or pasted text/CMS strings for no-diff copy review) and run `bin/devkit-resolve --capabilities` (or read `.devkit/toolkit.json` per touched root) under [reviewer-dispatch.md](../../conduct/reviewer-dispatch.md) when reviewing repository code. Handle mixed `docs/plans/**` + code diffs by also running `devkit-plan-reviewer` only when the requested review covers the branch/code change as a whole (not focused logging-only, motion-only, or copy-only audits).
2. **Select reviewers and specialists.** For full/single-axis reviews, match touched non-core stack leaf reviewers and add generic quality/implementation fallbacks (`review-specialist-fanout.md`) for uncovered scope (including conduct-only plugins), plus risk-gated specialists only when triggered (testing, documentation, visual-reference). Focused logging/motion/copy audits stay scoped to their checklists without full-stack fallback fan-out.
3. **Execute assessments.**
   - *Fast / logging / motion / copy mode:* inspect the target (diff, locale/template files, or pasted strings), call sites when present, and active checklists locally in one read-only pass (`inputs-grounding-gate.md`; apply `risk-probe-gate.md` on fast passes).
   - *Full / single-axis mode:* launch independent read-only reviewers in one parallel batch (or capacity-bounded waves) when permitted. When tools/capacity prevent parallel isolation, run requested axis checks sequentially in one context without claiming independent verification.
4. **Peer cross-check gate.** For non-fast full, single-axis, and logging reviews, apply [cross-agent-review.md](../../conduct/cross-agent-review.md) — mandatory when its gate holds; state the gate outcome explicitly and never silently substitute a peer or run unrestricted. Tag adopted findings `(via <peer>)`. Fast-mode, motion-only, and copy-only reviews skip peer cross-check unless requested.
5. **Synthesize and gate.** Deduplicate identical `file:line` + defect findings while keeping quality and behavioral sections distinct. Apply [review-findings-format.md](../../conduct/review-findings-format.md).
