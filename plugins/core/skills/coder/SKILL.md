---
name: devkit-coder
description: >-
  compatibility entry point for implementation, bugfixes, and refactoring. Routine edits follow the global
  devkit baseline directly; load explicitly when a workflow delegates to devkit-coder or needs the full
  stack-conduct checklist. Do not use for code review, ralphex plan review, or browser QA.
disable-model-invocation: true
---

# Coder (Compatibility Entry Point)

> Paths like `plugins/<plugin>/conduct/…` resolve under the devkit clone root (`~/.local/share/agentic-devkit`).

Routine edits do not require loading this skill first. Follow these invariants directly when invoked:

1. **Ground first.** Read the named target, sibling code, relevant tests, and active schema/contract before editing.
   Fetch current third-party library docs when uncertain (`plugins/core/conduct/library-docs.md`).
2. **Preserve boundaries.** Keep diffs surgical, cut over cleanly on renames/refactors without unrequested
   backward-compatibility fallbacks or legacy shims
   ([surgical-changes.md](../../conduct/surgical-changes.md#no-unrequested-backward-compatibility)), match surrounding
   conventions, never hardcode secrets, ask before adding dependencies, and check
   [parallel-sessions.md](../../conduct/parallel-sessions.md#continue-an-existing-branch) before branch edits. Follow
   project comment preferences (`code-comments.md`, avoiding change-narration comments).
   For non-trivial edits and repair rounds, freeze the short pre-edit sketch and run the divergence check in
   [surgical-changes.md](../../conduct/surgical-changes.md#upfront-sketch--divergence-check)
   (`"$DEVKIT_HOME/bin/devkit-diff-budget"`).
3. **Resolve stack conduct.** Run `bin/devkit-resolve --capabilities` (or read `.devkit/toolkit.json`) and open
   `overview.md` plus risk-matched conduct (`security.md`, `database-safety.md`, `typed-javascript.md`,
   `feature-design.md`, `stores.md`, or `css-expert` for actual web CSS work) for touched layers, including 1-line
   high-risk edits (auth/tenant filters, retries, migrations, IPC handlers, state ownership).
4. **Verify & clean up.** Apply [agent-test-restraint.md](../../conduct/agent-test-restraint.md) (separating
   permission, coverage sufficiency, execution, and RED timing). Apply
   [runtime-configuration.md](../../conduct/runtime-configuration.md#canonical-local-servers) before starting local
   servers. Activate `devkit-browser` before the first browser QA tool call, including intermediate and paired implementation checks. Clean up task-created worktrees/temporary clones per `parallel-sessions.md`.
5. **Explicit learning only.** Review pending learning proposals at completion only when the operator explicitly
   requested learning in this task (`plugins/core/skills/learn/SKILL.md`).
