---
name: devkit-review
description: >-
  review code, diffs, or branches across the active stack (quality, security, performance, and behavioural
  completeness). Default full review runs both quality and business-logic axes; use fast mode for quick
  local regression checks ("quick review", "быстро глянь"). For plans under docs/plans/** use
  devkit-plan-reviewer; for explicit revmux requests use revmux.
---

# Code Reviewer

> Paths like `plugins/<plugin>/conduct/…` resolve under the devkit clone root (`~/.claude/agentic-devkit`).

Return review findings and the pass outcome; leave repairs to a separate authorized implementation request.

## Modes

Select mode from the user's request and `plugins/core/conduct/review-routing.md`:

- **Full review (default — "review the branch/changes", "поревьюй ветку/изменения"):** Requires **both** assessments:
  1. **Quality axis** — architecture, security, data correctness, error handling, performance, and concrete smells/over-engineering (`code-smells.md`).
  2. **Behavioral-completeness axis** — starts independently from requirements, acceptance criteria, and call sites to catch absent behavior, missing state transitions, and denied side effects (`behavioral-completeness.md`).
- **Single-axis review (`--deep` or `--business-logic`):** Runs only the requested axis while still checking applicable specialist gates.
- **Fast review ("quick review", "fast pass", "быстро глянь", "just regressions"):** Run **locally** in the current session without subagent fan-out or peer cross-check; focus on correctness, regressions, and high-risk boundaries.
- **Explicit `revmux` engine:** `revmux` replaces this workflow unless the user asked for both (`plugins/core/conduct/revmux-review.md`).

## Procedure

1. **Resolve scope and capabilities once.** Inspect the diff/target (`git diff --name-only <base>` or named files) and run `bin/devkit-resolve --capabilities` (or read `.devkit/toolkit.json` per touched root) under `plugins/core/conduct/reviewer-dispatch.md`. Handle mixed `docs/plans/**` + code diffs by also running `devkit-plan-reviewer`.
2. **Select reviewers and specialists.** Match touched non-core stack leaf reviewers by responsibility; add the generic quality/implementation fallbacks (`review-specialist-fanout.md`) for uncovered scope (including conduct-only plugins). Open risk-gated specialists only when triggered: testing, documentation, and visual-reference.
3. **Execute assessments.**
   - *Fast mode:* inspect the diff and nearby callers locally in one pass.
   - *Full / single-axis mode:* launch independent read-only reviewers in one parallel batch (or capacity-bounded waves) when permitted and useful. When harness capacity or tools prevent parallel isolation, perform the requested axis checks sequentially in one context (both axes for full mode; only the requested axis for single-axis mode) without claiming independent verification. Never force two separate repository loads for a single-pass check.
4. **Optional peer cross-check.** Only for full/high-risk reviews when explicitly requested or authorized by `plugins/core/conduct/cross-agent-review.md` (risk alone never authorizes an external peer or unrestricted subprocess). Tag adopted findings `(via <peer>)`.
5. **Synthesize and gate.** Deduplicate identical `file:line` + defect findings while keeping quality and behavioral sections distinct. Apply `plugins/core/conduct/review-findings-format.md` (severity, `file:line`, failure scenario, what was actually checked, explicit coverage gaps, and completion gate).
