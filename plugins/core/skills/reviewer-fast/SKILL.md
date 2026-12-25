---
name: devkit-reviewer-fast
description: >-
  compatibility alias for local fast correctness/regression review (prefer devkit-review fast mode). Use only
  when explicitly invoked or when the user signals speed — "quick review", "fast pass", "быстро глянь".
disable-model-invocation: true
---

# Fast reviewer (local mode)

Routing policy: `plugins/core/conduct/review-routing.md`. Canonical workflow: `plugins/core/skills/review/SKILL.md` (fast mode).

Run a **genuinely local** regression and correctness pass in the current session — do not fan out subagents or launch a peer cross-check unless the user explicitly asks for one.

When the user named revmux as the review engine, revmux replaces this pass (`plugins/core/conduct/revmux-review.md`).

## Procedure

1. Resolve touched plugins and conduct indexes once (`bin/devkit-resolve --capabilities` or `.devkit/toolkit.json`) and open each touched plugin's `overview.md` fast-review checklist plus risk-matched conduct for the diff.
2. Inspect the diff and immediate cross-boundary callers/consumers locally for correctness bugs, regressions, security/auth/tenant/DB hazards, and broken contracts; check the visual-reference gate when a design reference is supplied, and run [risk-probe-gate.md](../../conduct/risk-probe-gate.md) as an internal final pass.
3. Report findings with severity, `file:line`, failure scenario, and what was checked per `plugins/core/conduct/review-findings-format.md`. Leave fixes to a separate authorized implementation request.
