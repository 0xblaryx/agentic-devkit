---
name: devkit-task
description: >-
  take supplied specs to a pushed branch: peer-CLI implementation, adversarial review/fix, runtime QA, wrapup.
  Manual trigger ONLY when operator names the pipeline: "прогони по процессу", "ship this spec", "work it with
  codex end to end", "/task", or "full pipeline". Bare requests use devkit-core--coder. No deploy/PR.
disable-model-invocation: true
---

# Task Pipeline

> Paths like `plugins/<plugin>/conduct/…` resolve under the devkit clone root (`~/.local/share/agentic-devkit` — this
> skill's symlink target), not the project root.

A whole specification, carried from text to a pushed branch by two agents with fixed roles. The operator pays for a
peer CLI's independent analysis, its review, and its QA — the value comes from those passes being genuinely
independent, so the ordering rules below are not decoration.

## Gate

1. The operator triggered this skill in the current turn and supplied a specification (pasted text, a file, an issue).
2. You are the top-level invocation, not a dispatched subagent, in any supported harness.
3. Resolve the independent peer through `plugins/core/conduct/cross-agent-review.md` → "Peer selection". Any CLI,
   including another session of the caller's harness, may own the peer stages when it has their required tools and
   permission boundaries. Ask for a missing or ambiguous peer while freezing the spec and writing native analysis.
   If the selected peer is unavailable, say `Pipeline: degraded — <peer and reason>`, then run the native stages alone
   and explicitly skip peer analysis, peer review and runtime QA. Never silently replace the selected peer.

Do not self-invoke, and do not load this for a one-file change, a question, or a review-only request.

**The trigger authorizes every stage the operator's hand-off named — run them without asking between
them.** Naming revmux and wrapup in the hand-off is the approval for both; pausing at each stage
boundary to confirm buys nothing and costs the operator a turn. Stop only for a decision the pipeline
genuinely cannot make: an ambiguity in the spec that changes what gets built, a destructive action, or
a stage the hand-off never mentioned.

## Stage owners — fixed, not inferred

The single most expensive failure mode is reading a stage's owner out of the operator's prose. "browser qa with codex"
means the peer performs QA; it does not mean you perform QA and then consult the peer. Whatever the phrasing, this
table decides:

| # | Stage | Owner | Gate to leave it |
|---|---|---|---|
| 1 | Freeze the spec | you | `TASK.md` written, both agents will read the same bytes |
| 2 | Analysis | **both, in parallel** | your design is written before the peer's lands in your context |
| 3 | Implementation + tests | you | project lint/typecheck/build/test green where configured or required |
| 4 | Code review | **revmux** when authorized, else peer review/fix loop | zero adjudicated Blocking findings and no unresolved material dispute; dispositions recorded in `process-log.md` |
| 5 | Runtime QA | **peer**, from your written brief | evidenced `passed / failed / blocked` per item; skipped/missing coverage explicit |
| 6 | wrapup | you | branch pushed, SHAs reported |

When a stage's owner is the peer, you do not also do it yourself. Doing the peer's stage natively is a protocol
violation even when it finds real bugs.

## Workspace

Everything shared with the peer lives in the session scratchpad, because the peer reads files but not your context:

| File | Purpose |
|---|---|
| `TASK.md` | the frozen spec, verbatim — the only spec both agents see |
| `process-log.md` | design decisions with rationale, peer deltas adopted, deliberate non-fixes |
| `backend.diff`, `frontend.diff` | `git diff <base>` per repo, exported before each peer stage |
| `new-*/` | files the diff does not contain (untracked new files) |
| `QA-BRIEF.md` | the peer's runtime QA hand-off; use `references/qa-brief-template.md` for browser flows |

`process-log.md` is not a courtesy. It is where a deferred defect gets its reason, and where the operator later reads
what you chose not to build.

## Stage 1 — Freeze the spec

Copy the specification into `TASK.md` without paraphrase, translation, or reordering. Attachments (mockups, designs)
are referenced by path and marked as reference-only unless the operator said to follow them literally. Where the spec
and a mockup disagree, the spec wins and the disagreement goes in `process-log.md`.

Split the spec into numbered acceptance items now. Stages 4–7 all check against this list.

## Stage 2 — Parallel analysis

The invariant: **your own design exists in writing before the peer's analysis enters your context.** Capture peer output
outside the calling transcript, launch it in the background, write your design while it runs, and read its output only
afterwards. If the calling tool cannot isolate that output, write the native design before launching the peer.
Invocation mechanics and failure modes: `plugins/core/conduct/cross-agent-review.md` → "Peer CLI invocation".

Give the peer the same `TASK.md` and ask for a design, not an implementation. When its analysis arrives, adopt only
concrete deltas you can verify in the code, and record each adopted delta in `process-log.md` with its source. Matching
conclusions are a confidence signal, not a finding.

Before entering Stage 3, pin the fixed base SHA per checkout and freeze the upfront sketch (`plugins/core/conduct/surgical-changes.md#the-test` and `#upfront-sketch--divergence-check`) in `process-log.md`, preserving original estimates and prior-round counts across repairs.

## Stage 3 — Implementation

Follow `devkit-core--coder`. Two rules bite hardest in a multi-repo feature:

- A field added to a moderation/revision/DTO chain must be threaded through **every** link. Grep the chain for a
  sibling field and match its hit list exactly; a field declared in four places and missing in the fifth silently never
  reaches the model.
- Apply `plugins/core/conduct/agent-test-restraint.md`: run affected checks when permitted, add or extend tests only for uncovered behavioral risk (preferring test-first when warranted and permitted for reproducible bugs and clear behavioral contracts), and preserve project permissions, runtime limits, and documented exceptions.
- Before Stage 4 handoff, run `"$DEVKIT_HOME/bin/devkit-diff-budget"` against the Stage 2 base and frozen estimates per
  `plugins/core/conduct/surgical-changes.md#upfront-sketch--divergence-check`.

## Stage 4 — Code review

Export the diffs and untracked new files first — a peer cannot see your working tree.

**Pick the engine once, by authorization, not by taste:**

| Situation | Engine |
|---|---|
| Operator named revmux in the process hand-off | revmux, against the **final** diff — the primary gate |
| Operator did not name revmux | selected peer's adversarial review/fix loop; say the revmux stage was skipped and why |
| Implementation still churning, revmux authorized for later | one peer loop now, revmux once against the final diff |

The one thing that never changes: `plugins/core/conduct/revmux-review.md` forbids any devkit skill from reaching for
revmux on its own judgement, and being inside this pipeline is not an exemption. If the operator did not name it, do
not run it — use the selected peer loop.

Never run both engines against the same finished diff.

### Peer review/fix loop

Read `references/codex-review.md` and follow it exactly. This contract applies to every selected peer. The selected peer
reviews read-only; you are the sole adjudicator and enforce `plugins/core/conduct/review-findings-format.md#review-completion-gate`
(including materiality, wire-tag adjudication, pass-2+ targeted convergence, Design Reset via
`plugins/core/conduct/surgical-changes.md#upfront-sketch--divergence-check`, and the 5-pass cap).

Record every finding's disposition and code evidence (fixed Blocking, recorded non-blocking Significant/Minor,
`immaterial`, discarded, or deferred) in `process-log.md`. Repair only confirmed Blocking defects this task caused,
worsened, exposed, or must solve (defer pre-existing untouched/unworsened issues; never silently defer an introduced
security, data-loss, or required-contract breach — shrink/revert the offending scope or block). Do not make mandatory
Minor edits unless explicitly requested, and never advance to Stage 5 QA or Stage 6 wrapup when `REVIEW BLOCKED` or a
peer pass failed.

A narrow invariant that reproduces the reported scenario beats a broad one that also constrains untouched paths. Before
widening a guard, ask which unrelated flow it now fails.

## Stage 5 — Runtime QA, delegated

Classify the finished change before writing `QA-BRIEF.md`. Use `plugins/core/conduct/runtime-qa-evidence.md` §§1–3 for every
runtime surface: case/source and run/method records, relevant component/configuration revisions, role/fixture pins,
evidence, cleanup and `passed | failed | blocked` outcomes with skipped/missing coverage explicit. Reuse stage 3 or other
prior evidence only when those pins, scope and dependencies still match; missing provenance cannot close acceptance.

For a browser flow, use `references/qa-brief-template.md` with the stand URL, auth recipe, reusable evidence and exact
expected strings. For an API-only or worker-only change, brief the peer on the test environment, safe fixture setup, the exact integration/E2E
command or endpoint/worker probe, expected response and persisted/side effects, failure and authorization cases, and
cleanup. For a mixed change, include both surfaces and share matching evidence references. Check component identity
before/after connected execution, between waves and before acceptance; partition drift and invalidate affected checks
under the shared contract. Preserve unknown boundaries and unresolved required coverage in the handoff.

The peer uses its own browser profile or API session and cannot inherit yours. Give it the authorized login/test-data path. Do not require browser QA for a backend-only change.

## Stage 6 — Wrapup

Invoke `wrapup`. Before it, re-run the full suites once — the last green run predates the review fixes. Report the
acceptance list from stage 1 with the outcome of each item, plus everything deferred.

## Hard rules

- Never run a stage the table assigns to the peer.
- Never let the peer's analysis reach your context before your own design is written.
- One review engine per finished diff: revmux when authorized, the selected peer review/fix loop otherwise, never both.
- Never widen a guard past the scenario that motivated it without naming the flows it now blocks.
- Never commit unrelated untracked paths that the pipeline's diff export happened to surface; `wrapup` Step 2 triages
  them.
- Deferred defects are reported to the operator, not silently dropped.
- Never pause at a stage boundary to ask permission for a stage the hand-off already named.
