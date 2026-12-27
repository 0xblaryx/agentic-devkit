# Review Findings Format

Shared output format for any skill that produces review findings (reviewers, auditors, plan checks, security spot-checks, PR triage).

## When this applies

Apply whenever a skill emits a list of issues, defects, mismatches, or gaps the user is expected to act on.

## Per-finding template

```
[DEFECT TYPE] <short title>
Finding: <what is wrong or missing>
Evidence: <file:line, plan section, conduct rule, or external source>
Suggested fix: <concrete change, ready to apply>
```

Every finding must cite evidence. A finding without evidence is a guess and must be reframed as a question via the clarification protocol.

## Defect types

`MISSING` | `VAGUE` | `INCONSISTENT` | `STALE` | `FORBIDDEN` | `STACK MISMATCH` | `SECURITY` | `REGRESSION` | `DUPLICATION` | `PERFORMANCE`

Use these shared types as written. Skill-specific taxonomies (for example `RALPHEX FORMAT` in plan-reviewer, `IDEMPOTENCY RISK` in business-logic reviewers) may extend this list.

## Severity buckets

Group findings under these headers, in this order:

1. **Blocking** — the reviewed change is not ready for handoff as written.
2. **Significant** — meaningful non-blocking risk or rework.
3. **Minor** — polish, consistency, or clarity.

Empty buckets may be omitted. If all buckets are empty, state that explicitly plus any residual risks.

## Review completion gate

Single source of truth for static code-review adjudication, anti-inflation, materiality, and multi-pass convergence.
Apply this gate to static code review; it does not replace terminal conditions owned by browser QA or interactive git
review.

Evaluate the outcome only after every requested reviewer and mandatory cross-agent check has finished. For a full code
review, combine deep and business-logic findings before deciding. Never promote Significant or Minor findings merely to
keep the loop running.

Keep **severity** distinct from **release readiness** and **validity** distinct from **materiality**. A finding that is
factually wrong is **rejected**; a finding that is accurate yet not worth acting on is **immaterial** (excluded from
action buckets; a completed pass still counts toward the pass cap even when every finding is `immaterial`). A rare but
reachable auth, data-loss, security, or required-contract breach can still block release readiness irrespective of its
initial severity label.

### Adversarial anti-inflation

Apply these rules before assigning a severity (adapted from `umputun/revmux`):

- **State the trigger in one sentence.** If the trigger requires a precondition this codebase does not produce, or a
  contrived multi-step interleaving unlikely in real usage, do not label it `Blocking` / `Critical`.
- **Reserve `Critical` / `Blocking` for ordinary or realistic high-impact paths.** Do not use `Critical` to mean "the
  worst thing found in this pass."
- **Title the demonstrated mechanism, not a constructed disaster.** Put the observed asymmetry in the title, the
  consequence in the body, and mark plainly which part is observed versus inferred.
- **Group shared root causes.** Combine multiple symptoms of one state-ownership or design mistake into a single
  finding instead of emitting separate Blocking mandates. When more than 5 Blocking candidates appear on one change,
  collapse shared causes and re-check Materiality before emitting (never hiding distinct real regressions).

### Materiality test

Apply this test to every confirmed finding (including `Critical` / `Blocking` candidates), checking **assigned
findings only** during adjudication without opening a fresh hunt:

1. **Can it happen?** Name the realistic input, caller, or runtime state that triggers it. Unreachable paths, upstream
   guards, or type-excluded states are **immaterial**.
2. **Does it matter when it happens?** Name the observable user, security, data, or maintainer consequence. Outcomes
   nobody would notice are **immaterial**.
3. **Is the fix worth its cost?** Compare the consequence against the fix's blast radius and ongoing maintenance cost
   (new locks, queues, state ownership, signature churn, or production test hooks). A restructuring larger than the
   problem it removes is **immaterial**, though reach alone never decides: a proportionate fix for a real user-visible
   defect stays confirmed.

**Safety boundary:** when a proposed fix is disproportionate *but* an introduced auth, data-loss, security, or
required-contract breach remains, do not mark the defect immaterial — reject the bloated remedy and shrink/revert the
offending scope, or block handoff.

On Pass 1 broad quality review, also apply `code-smells.md#pass-1-alternative-comparison` (never on Pass 2+ targeted
rechecks).

### Project blast-radius calibration

When a repository declares its blast radius, real failure modes, reporting bar, or deliberate conventions (in
`CLAUDE.md`, `AGENTS.md`, or `.revmux/profile.md`), calibrate materiality against that profile instead of applying
uniform high-ceremony paranoia.

### Adjudication across all severities

A review source's severity label (`Critical`, `Major`, `Blocking`, `Significant`) is evidence for adjudication, not the
decision itself. Map wire tags before deciding: `CRITICAL` → Blocking candidate (subject to Materiality test);
`MAJOR` → **Blocking or Significant** by impact and Materiality adjudication (never auto-blocking on a contrived edge
case); `MINOR` → Minor. One adjudicator owns the pass outcome and verifies every retained finding against the code and
the Materiality test above before accepting a blocker:

- Confirm **Blocking** only when the finding passes the Materiality test and threatens a required acceptance criterion
  or user flow, security, permissions, data integrity, irreversible state, or a real regression caused, worsened, or
  exposed by this change.
- Promote a **Significant** finding (or a related cluster by combined impact, not count alone) to Blocking only when it
  meets that same bar.
- Keep a finding **Significant** when the change remains safe and usable, impact is limited to a non-critical edge case,
  or likelihood does not justify blocking handoff.
- Mark an accurate but disproportionate finding **immaterial** (out of the blocking buckets), preserving its one-line
  reason; keep **Minor** non-blocking.

Only the adjudicator emits the final gate line (workers returning tagged findings omit this verdict line and human
template): `Adjudication gate: pass — <reason>` or
`Adjudication gate: fail — <blocking finding/cluster> because <reason>`.

### Review-only mode — default

Reviewers are read-only. A plain review request runs one complete pass, returns findings and the outcome, and stops.
Require an explicit request to fix or repair findings before editing files. Phrases such as "review until satisfied" or
"review until clean" describe review scope and leave the reviewer read-only.

Return issues and the review outcome from a review execution. Keep the reviewer read-only; edit files or start a repair
loop only in a separate workflow after an explicit repair request.

### Explicit repair/recheck mode

Only an explicit request to fix, repair, or implement review findings authorizes a separate repair workflow. The reviewer
itself remains read-only; that workflow applies core coding conduct (`$DEVKIT_HOME/plugins/core/skills/coder/SKILL.md`
when needed), repairs the authorized severity set, verifies, and then starts a follow-up check.

Unless the user defines a different threshold:

- **Pass 1 is broad; passes 2+ are targeted.** Run the full requested review set on pass 1. On follow-up passes, deliver
  the pass scope (recent edits, resolved blockers, disputed items, and affected neighboring contracts) and preserve
  prior dispositions on materially unchanged code unless new evidence or a governing rule changed (mirroring
  `plugins/core/skills/plan-reviewer/references/subsequent-pass.md`).
- **Count passes continuously** across session resumptions, writer switches, and tool changes. Run at most **5 passes**
  total (1 broad pass + up to 4 targeted rechecks). Every completed pass counts, including passes whose findings are all
  `immaterial` or rejected.
- **Ordered pass decision** (evaluate strictly in order after adjudication):
  1. **Failed or incomplete review** (tool error, timeout, degraded source, missing answer) → cannot pass; recover or
     stop as failed.
  2. **Zero adjudicated Blocking findings and no unresolved material dispute** → **REVIEW PASSED**. Record non-blocking
     Significant/Minor follow-ups and evidence-backed dispositions, and stop immediately. Do not demand rebuttal for
     accepted non-blocking dispositions, and do not make mandatory Minor edits unless explicitly requested.
  3. **Zero code edits made, with an unresolved material dispute** → run at most one bounded clarification/rebuttal on
     the disputed item(s) only (counted within the 5-pass cap) or stop as **REVIEW BLOCKED** for operator adjudication.
     Never restart a broad whole-diff hunt.
  4. **Confirmed Blocking findings remain** → check stop conditions before repairing: stop as **REVIEW BLOCKED** when
     pass 5 still has Blocking findings, the same Blocking finding survives two consecutive passes without material
     progress, or an ambiguity/external dependency prevents a safe fix (report remaining blockers; never auto-approve).
     Otherwise return **FIX REQUIRED**; before repairing on a second consecutive expanding repair round (tracked by the
     writer alongside `bin/devkit-diff-budget`), run a Design Reset (`surgical-changes.md#the-test` and
     `surgical-changes.md#upfront-sketch--divergence-check`).

An explicit user threshold such as "fix Significant too" overrides only the severity threshold, not the 5-pass safety
cap unless the user also explicitly changes the cap.
