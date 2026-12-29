---
name: devkit-learn
description: >-
  capture approved project knowledge from sessions or history, honoring placement guidance defined at project or user scope.
  Use for "learn", "save knowledge", "update agents.md/claude.md", or "capture learnings". Mining alone never writes memory.
disable-model-invocation: true
---

# Learn

> Adapted from `umputun/cc-thingz` (MIT).
> Incremental history collection adapts Cursor's `continual-learning` workflow (MIT); see [attribution](references/continual-learning-LICENSE).

> Paths like `plugins/<plugin>/conduct/…` resolve under the devkit clone root (`~/.local/share/agentic-devkit` — this skill's symlink target), not the project root.

Review the session and capture strategic, reusable project knowledge into the current harness's native project
instruction file. This writes **team-shared project memory** committed to the repo. It is separate from harness-provided
personal auto-memory and global cross-repository instructions, which are not the target here.

The skill has three entry paths:

- **Explicit** — the user asks to learn or update project memory.
- **Terminal** — the top-level agent invokes it after candidates pass the terminal learning-capture gate in `plugins/core/conduct/learning-capture-gate.md`.
- **History** — the user asks to learn from prior sessions, or the parent authorizes scoped history collection after the full task is complete. Follow [incremental collection](references/history.md), then return to the qualification and approval workflow below.

Terminal invocation is a candidate review, not permission to write. Keep the confirmation step below.

## Task continuity

- Preserve the active implementation or goal. A completed turn, peer review, tool notification, or status answer is not a completed task.
- Collect and queue candidates when learning is requested during unfinished work; resume that work after collection. Defer proposal questions and memory edits until completion unless the user explicitly asks to review memory now.
- Keep collection read-only in a subagent. The parent alone records processing state and owns qualification, destination selection, approval, and instruction-file edits.
- Keep pending history proposals in private local state until reviewed. An indexed transcript is processed evidence, not an approved memory update.
- Leave unrelated work moving when learning is unavailable. Report an explicit collection failure briefly; terminal collection failures stay local for retry.
- Use explicit collection or a genuine task-completion boundary. Install no periodic learning loop or `stop` hook, and emit no housekeeping follow-up prompt.

## What qualifies

Capture a discovery only when it gives a fresh agent or developer forward-looking project guidance before a different
future task. Good candidates are:

- stable architecture boundaries, ownership, and module layout — never an inventory of which files are live or dead.
  A call chain qualifies when it is the module's durable entry contract, not when this session enumerated it while
  chasing a defect or a dead sibling.
- intentional project conventions or invariants established across the codebase or confirmed by the team
- required integration, testing, build, deployment, or operational workflows not obvious from their canonical files,
  and made binding by the project's own configuration or a team decision rather than by one failed run
- non-obvious project-specific constraints that materially change how contributors should approach a class of work

Do not turn the completed task's debugging residue into project instructions. Reject:

- the bug cause, fix, failed approach, or defensive check from the task just completed, even when it affected several files
  or could recur
- framework, language, library, ORM, or serialization behaviour and other transferable technical gotchas
- implementation-level query, matching, parsing, payload, or comparison idioms better expressed by code, a helper, a type,
  or a focused regression test
- temporary state, workarounds, TODOs, historical narrative, speculative conclusions, and facts already documented at
  their canonical source
- actionable repository findings — dead or unreferenced code, stale configuration, cleanup, defects left unfixed

When a candidate matches both an accept and a reject bullet, reject it. Labelling a tooling failure a "workflow" does
not make it one.

Split each candidate to a single claim and test it against conditions 1–5 and 7 of the candidate gate in
`plugins/core/conduct/learning-capture-gate.md`; the terminal path has already applied them. Deduplication below
replaces condition 6. If any condition fails, do not propose the candidate. Recurrence prevention alone is insufficient.

## Destinations

- **Native project instruction file** (committed, team-shared) — use the file loaded by the active harness for
  architecture, conventions, integration, and operational knowledge. Project placement guidance and established files
  take precedence. When the project has no established file, use `AGENTS.md` for Codex or Cursor Agent and `CLAUDE.md`
  for Claude Code. Cursor also reads root `CLAUDE.md`; follow an existing project convention before creating `AGENTS.md`.
- **Established local instruction file** (gitignored, personal) — use only when **both** hold: (1) the active harness
  already loads that file in this project, and (2) the discovery is genuinely per-developer or per-checkout state, not a
  team convention that merely mentions a personal path. `CLAUDE.local.md` is one example, not a universal filename.
- **Not project memory** — an actionable repository finding goes to a fix, or to user-approved deferral via
  `Skill(devkit-core--backlog)` (Codex/Cursor: `devkit-backlog`), which applies
  `plugins/core/conduct/deferred-work-backlog.md` and its default-branch gate. A startup command,
  environment-variable relationship, or
  troubleshooting step belongs in the project's development documentation, or in automation that removes the failure.

**Default only a qualified candidate's destination ambiguity to the active harness's team-shared project instruction
file.** Never use this default to rescue a candidate that failed qualification. Never create or update
another harness's file merely because the skill named it as an example. Leaking personal config into a committed file is
a loud error reviewers catch; hiding project knowledge in a gitignored file rots silently.

This project-memory skill never writes global instructions or personal auto-memory. If the user asks to save a
cross-repository preference, identify the active harness's native global instruction mechanism and explain that it is
outside this skill's scope. Never write memory for the active harness into another harness's global file.

Route personal candidates from history to that native personal/global mechanism. Keep them separate from project
proposals; recurrence alone does not make a personal preference a team convention. Identify the separate mechanism and
owner for an approved save instead of editing it through this skill. Resolve the queued item only after
the appropriate owner saves it with approval or the user dismisses it.

## Workflow

1. **Identify the active harness and enumerate placement guidance.** Inspect every project- and user-level instruction or
   rule file that the active harness loads; do not assume one root file contains the whole policy. For Claude Code this
   includes project `CLAUDE.md`, applicable `.claude/rules/*.md`, user `~/.claude/CLAUDE.md`, and applicable
   `~/.claude/rules/*.md`. For Codex, inspect every applicable `AGENTS.md` already loaded for the current project and user
   scopes. For Cursor Agent, inspect project `AGENTS.md` or `CLAUDE.md`, applicable `.cursor/rules/*.mdc`, and user
   `~/.cursor/rules/*.mdc`. If those files define a placement decision tree or specific destination, follow it instead
   of the defaults.
2. **Read existing active-harness memory content** in those locations to avoid duplication. Do not scan or edit another
   harness's files unless the project explicitly declares them canonical for all agents.
   For history proposals, load the private pending queue and revalidate each claim against current project evidence and
   instruction content. Superseded preferences, stale evidence, and already-documented claims do not become new memory.
3. **Return without proposals** — if no new strategic knowledge was found, return control to the owning task without
   asking the user. For explicit invocation, report "no new strategic knowledge to capture"; for terminal invocation,
   finish silently. Resume any unfinished authorized work after an explicit learning side request.
4. **Route actionable repository findings** per `plugins/core/conduct/learning-capture-gate.md` → "Terminal action".
   That branch owns the offer and its bounds. Never write one as memory, and never file one on your own initiative.
5. **Classify each discovery** to its destination per the rules above.
6. **Limit and consolidate** — keep at most three high-value discoveries. Prefer merging or replacing an existing entry over appending overlapping text.
7. **Present** the discoveries, each tagged with its inferred destination:
   ```markdown
   ## [Section] → project AGENTS.md
   - Discovery 1
   ```
8. **Confirm with the user** — use the environment's structured question tool when available; otherwise ask a concise
   confirmation question and wait. Offer granular selection: first option "All", last "None", and middle options for the
   2–3 most significant items, each labelled with its destination. Save only the selected items. A free-form response may
   select items, but never redirects their destinations.
9. **Apply and verify selected edits** in the approved destinations. Preserve unrelated sections; merge overlapping entries
   instead of growing a separate learned-memory list. Keep at most three proposals per review and leave the remainder
   pending. For history, mark an item `saved` only after verifying its approved edit; mark it `dismissed` only after the
   user rejects it. Leave failed or unanswered writes pending. Neither the collector nor state helper writes instructions.

## Guidelines

- Capture only genuinely new discoveries; don't duplicate existing memory.
- Focus on patterns observed, not specific code written.
- Keep entries concise and actionable.
- Never treat terminal invocation as permission to write; confirmation is mandatory.
- Defer to any project/user memory-placement guidance found in step 1.
