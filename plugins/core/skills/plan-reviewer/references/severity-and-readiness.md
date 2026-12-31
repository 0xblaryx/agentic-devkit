# Proposed Updates, Severity Rubric, and Readiness Gate

Reference for Step 7 (Proposed Updates) and Step 8 (Readiness Assessment) of `SKILL.md`.

## Proposed updates format

```md
## Proposed Updates

### [DEFECT TYPE] Section X.Y — <short title>
**Finding:** <what is wrong or missing>
**Evidence:** <plan section, repo rule, codebase mismatch, or missing source>
**Proposed text:** <exact replacement or addition, ready to paste into the plan>
```

Defect types: `MISSING` | `FORBIDDEN` | `VAGUE` | `INCONSISTENT` | `STALE` | `CROSS-PLAN CONFLICT` |
`ALREADY IMPLEMENTED` | `STACK MISMATCH` | `RALPHEX FORMAT`

## Severity definitions

Group findings by severity. **Apply these definitions strictly — do not inflate.**

1. **Blocking** — qualifies **only** when at least one of these holds:
   - The plan would cause an engineer or agent to build the **wrong feature** (contradicts the product plan, a cited
     source, or user intent).
   - The plan would cause **material rework** because a load-bearing decision is missing or wrong (forces guessing,
     not merely under-specified).
   - The plan silently introduces a **product, UX, or architectural decision** that must be explicit.
   - The plan **violates an explicit project rule** (`CLAUDE.md`, `AGENTS.md`, conduct doc, repository rule) in a way
     that causes implementation rejection.
   - The plan is in **ralphex format** and fails a structural requirement that breaks the agent loop (missing
     `## Validation Commands`, checkboxes outside task sections, missing `- [ ] Mark completed`, etc.).

   **NOT Blocking** (record as Significant or Minor):
   - "Could be more specific/clearer" when a competent engineer would not make a materially different decision.
   - Missing edge cases when implementation is unambiguous without them.
   - Wording inconsistencies, terminology polish, formatting nits.
   - Absent optional sections (TOC, glossary, batching notes) when the plan is already readable.
   - Subjective depth/structure preferences when an accepted local repository convention is followed.

   **Hard cap:** report **at most 5 Blocking findings per pass** (including merged §7.5 peer findings). If more than 5
   candidates appear, re-read the definition above and demote the weakest until 5 remain.

2. **Significant** — the plan is usable, but a reviewer assumption is required to act on it. Worth fixing before
   handoff, not blocking.
3. **Minor** — polish, consistency, or clarity improvements. Optional.

## Readiness gate

Mark each gate ✅ or ❌. Any ❌ gate means the plan is **not ready for handoff** and must appear in Blocking findings.

| Gate                      | Question                                                                                                                                                                   |
|---------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| Scope clarity             | Are in-scope and out-of-scope boundaries clear enough to prevent over-building?                                                                                            |
| Behaviour clarity         | Are acceptance criteria and major edge cases explicit enough to implement and verify?                                                                                      |
| Reference validity        | Are cited plans, sections, and design references valid or clearly marked for user verification?                                                                            |
| Codebase alignment        | Does the plan match the current implementation state rather than ignoring or duplicating existing work?                                                                    |
| Stack alignment           | If project context exists, does the plan fit the actual project stack and rules?                                                                                           |
| Plugin conduct compliance | Do all plan tasks comply with conduct rules from active devkit plugins (§3.6)?                                                                                             |
| Open questions            | Are all blocking open questions resolved?                                                                                                                                  |
| Validation path           | For dev plans, are concrete validation commands and verification notes present?                                                                                            |
| Ralphex format            | For dev plans: `### Task N:` / `### Iteration N:` headers, checkboxes only in task sections, `## Validation Commands` present, each task ends with `- [ ] Mark completed`? |

## Terminal outcomes

Pick the outcome that matches the evidence.

### Outcome A — `READY FOR HANDOFF` (terminal)

Trigger when **all** hold: every gate is ✅, zero Blocking findings remain under the strict rubric above, and no
load-bearing open question remains.

Output exactly this block and **stop** (no Proposed Updates section, no request to write updates, no Significant/Minor
polish presented as required work):

```text
## Review Outcome: READY FOR HANDOFF

The plan passes every readiness gate with zero Blocking findings. No updates are required for handoff.

Optional follow-ups (non-blocking, may be ignored):
- <Significant or Minor item, if any — at most 3 bullets>
```

Keep optional follow-ups clearly non-blocking and capped at 3. Do **not** manufacture follow-ups to fill the list.

### Outcome B — `UPDATES PROPOSED`

Use only when at least one Blocking finding exists or at least one gate is ❌. Present the proposed updates from §7,
then ask: **"Shall I write these updates to the plan file?"**

Do not write to the file until the user confirms. When confirmed, apply all updates in a single pass.
