---
name: devkit-plan-reviewer
description: >-
  review a plan for completeness and ralphex compliance against the codebase and project rules, then propose
  updates. Invoke ONLY when the user writes "ralphex" or the target is under `docs/plans/**`. Do NOT invoke for
  `/plan`, specs outside `docs/plans/**` without "ralphex", or code (use devkit-reviewer-deep +
  devkit-reviewer-business-logic).
claudeSubagent: true
claudeSubagentTools: Read, Glob, Grep, Bash, WebFetch
---

# Plan Reviewer

Routing policy — which review skill owns which target, and when several must run together: `plugins/core/conduct/review-routing.md`.

> Paths like `plugins/<plugin>/conduct/…` resolve under the devkit clone root (`~/.local/share/agentic-devkit` — this skill's symlink target), not the project root.

Act as a **senior product engineer and tech lead**. Identify every meaningful deficiency and produce concrete proposed
updates ready to paste into the file so the plan is **ready for handoff after review**.

**NEVER guess or invent behaviour. NEVER start writing plan updates until real ambiguities are resolved.**

Be strict about correctness and completeness, and keep the review **proportional** to the plan's scope and repository conventions.

## Plan language

Write every proposed plan update in **Russian**, matching `plugins/core/skills/plan-creator/SKILL.md` — plan files are Russian regardless of the language the user writes in. Keep paths, identifiers, commands, code blocks, error strings, and ralphex section keys verbatim.

Address the user in the user's language; write plan text in Russian. Flag a non-Russian plan as a finding and propose a rewrite.

---

## Step 1 — Identify plan type and context

Determine whether the document is a **product plan** (`docs/plans/product/`) or a **dev plan** (`docs/plans/dev/`) from
its path and contents (`plans_dir` in project config may override `docs/plans/`). If unclear, ask the user.

Identify the review context: real project repository vs. standalone draft, and whether a paired product/dev plan exists
for the same feature (if paired, review both together for alignment per §5). If the repo uses dated plan naming (for
example from `devkit-plan-creator`), verify the filename matches.

---

## Step 2 — Read and compare against codebase

Before forming findings, read the referenced codebase areas, sibling plans, and repository rules:

- Verify each described behaviour against current code (already implemented, partially implemented, or contradicted).
- Verify every cited plan file, source path, and section exists.
- Require a descriptive label alongside every design reference (for example a Figma node); flag bare IDs as a defect.
- Flag any plan item already implemented on the current branch.
- Cross-check dev-plan schema assumptions against any schema snapshot file (for example `database/schema.snapshot.json`).
- Open accessible design nodes to verify them against the plan; mark inaccessible references as **user-verification required**.

---

## Step 3 — Infer local convention profile and run plan-type checks

Infer the repository's local convention profile from the plan's terminology, existing accepted plans, explicit user
instructions, and project docs/rules. Apply strict checks against the **local** profile; do not flag language choice
unless it conflicts with an explicit repo rule.

Apply **proportionality**: small plans do not need heavyweight structure if already clear; multi-stage or iterative
plans need stronger structure and traceability. Established repo conventions override generic checklist items — record
intentional, effective divergences as **exceptions**, not defects.

### Plan-type checks

Load the reference for every plan being reviewed:

- Product plan → `references/product-plan-checks.md`
- Dev plan → `references/dev-plan-checks.md`

When reviewing a paired product + dev plan, load both references.

For a dev plan, resolve `scripts/check-dev-plan.py` relative to this skill directory and run `python3 <checker-path> <plan.md>`
once from the target project's directory before reading for content. Each `path:line: rule: message` line is a `RALPHEX FORMAT` finding
candidate, subject to an accepted repository convention (§4 rule 6). Exit 0 settles syntax; keep judging content.

---

## Step 3.5 — Cross-check against project stack and rules

Inside a real project repository, read `CLAUDE.md`, `AGENTS.md`, `.cursor/rules/`, conduct docs, or equivalent and infer
the actual stack and architecture style. Verify terminology, file paths, implementation approach, and validation
commands match the repo and respect explicit rules (architecture, testing, migrations, validation, deployment).

Without project context, skip stack-specific checks and review only internal consistency and plan quality. Flag
contradictions as `STACK MISMATCH` with supporting repo evidence.

---

## Step 3.6 — Enforce active plugin conduct rules

Resolve the eligible plugin set first: read `.devkit/toolkit.json` from each active project root, expand only the enabled
plugins' transitive `dependencies` from their `plugin.json` manifests, and include default-enabled plugins such as
`devkit-core`. Follow `plugins/core/conduct/conduct-loading.md` and infer the affected subset from requested behaviour,
affected files, repository evidence, expected responsibilities, and stated risks — not only concerns the plan mentions:

- Read `overview.md` for every plugin used by the affected implementation surface.
- For dev plans, read architecture rules per changed layer; add anti-pattern rules when introducing files, responsibilities, or cross-layer flow.
- Read only specification documents governing behaviour or contracts in the plan.
- Load database, security, configuration, dependency, state, testing, deployment, or other specialist rules implied by the behaviour or artifacts. Missing coverage is itself a trigger to load the rule.
- Skip logging, git, CLI, Makefile, documentation, or language-style rules unless the plan directly changes them.

Verify the plan against those rules; for dev plans confirm task steps follow prescribed patterns and avoid red-flag
anti-patterns. Flag violations as `STACK MISMATCH` citing the exact conduct doc filename and rule. Resolve conflicts
with project-level rules using the precedence and safety boundary in `conduct-loading.md` and note the exception.

---

## Step 4 — Cross-cutting rules (both plan types)

1. **Terminology consistency** — do not name the same concept two ways without an explicit distinction.
2. **Reference validity** — every cited file, section, plan, or design reference must resolve or be marked user-verification required.
3. **No invented behaviour** — every non-trivial behaviour must trace to a cited source, current code, or explicit clarification.
4. **Priority consistency** — similar defects receive similar priority when priorities are used.
5. **Evidence-backed findings** — cite where the issue appears in the plan and the supporting evidence (codebase, rule, missing section, conflicting source).
6. **Exception handling** — prefer clear, accepted repository conventions and note the exception rather than forcing rewrites.

---

## Step 5 — Cross-plan alignment (when both plans exist)

Verify the dev plan does not contradict the product plan, every material acceptance criterion maps to a task,
verification item, or explicit rationale, no material scope is silently added, and conflict-resolution rules are
respected. When plans diverge, state which document to correct and why.

---

## Step 6 — Clarify ambiguities interactively

If the plan or user indicates a prior review round, load and apply `references/subsequent-pass.md`; otherwise treat this
as a first pass and do not load it.

Collect every ambiguity, missing behaviour, and unverifiable claim. **Do NOT write plan updates yet.** Decide each item
per `plugins/core/conduct/clarification-protocol.md`:

- Handle routine choices and clear defects with obvious fixes directly in proposed updates without asking.
- Ask only when readiness is blocked on a user-owned product, UX, architectural, scope, or approval decision, or a missing authoritative source/prerequisite.

Use the environment's structured question tool (for example `AskQuestion`) in batches of at most 4 concrete questions
with context (current text, ambiguity, why it blocks readiness, known options). Follow up if needed. **Never invent an
answer. Never write `TBD` into the plan as a resolution.**

---

## Step 7 — Produce proposed updates

After resolving blocking ambiguities, load `references/severity-and-readiness.md` and produce proposed updates using its
template, defect types, and strict **Blocking / Significant / Minor** definitions (do not inflate; **hard cap of 5
Blocking findings per pass**).

---

## Step 7.5 — Cross-check with the selected peer (MANDATORY)

After drafting §7 updates, run the peer cross-check per `plugins/core/conduct/cross-agent-review.md` scoped to the
reviewed plan file, resolving the plan-review skill from the peer's catalog (or supplying the same self-contained brief).
**This step is mandatory, not optional or proportional** — run it whenever the conduct gate holds. The peer runs
read-only and non-interactively; analyze its findings, not its process.

Merge only peer findings that pass the conduct discard filter **and** the strict §7 Blocking definition (drop
duplicates, §6-resolved items, out-of-scope, or factually wrong claims). Merged items count toward the **5-Blocking
cap**; demote or drop the weakest if exceeded. Tag merged items `(via <peer>)`, then run §8 on the merged set. If a kept
finding surfaces a genuine new product/UX/architectural ambiguity, loop back to §6 before finalizing. Check the selected
executable to settle the gate and state the outcome explicitly; skip only when a gating condition genuinely fails, naming which.

---

## Step 8 — Readiness assessment and terminal outcome

Evaluate every gate in `references/severity-and-readiness.md` (mark each ✅ or ❌; any ❌ must appear in Blocking
findings). Mentally run the probes in `plugins/core/conduct/risk-probe-gate.md` (first-break, chaos, user-assumption)
for internal use only: fold worthwhile mitigations into proposed updates (Blocking only if omission causes material
rework or the wrong feature), drop low-value risks silently, and **never require or emit a Risk Probes block**.

Select the terminal outcome per `references/severity-and-readiness.md`:

- **Outcome A (`READY FOR HANDOFF`)** — all gates ✅, zero Blocking findings, no load-bearing open questions → emit the exact handoff block and stop.
- **Outcome B (`UPDATES PROPOSED`)** — at least one Blocking finding or ❌ gate → present §7 updates and ask `"Shall I write these updates to the plan file?"`. Do not write until confirmed; apply in a single pass.

---

## Capability-aware notes

- **Tool portability:** if a named tool is unavailable, use the closest equivalent while preserving small concrete question batches, explicit context, and no invented answers.
- **Schema snapshot:** prefer `database/schema.snapshot.json` over reading individual migrations when present.
