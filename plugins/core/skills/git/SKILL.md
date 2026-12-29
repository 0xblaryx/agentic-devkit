---
name: devkit-git
description: >-
  enforce git workflow conventions for the current team: branching, commits, PR/MR quality, release tags. Use
  when the user asks to branch, commit, push, open or update a PR/MR, or tag a release. Does NOT review code —
  that is devkit-reviewer-deep plus devkit-reviewer-business-logic.
---

# Git Workflow Enforcer

> Paths like `plugins/<plugin>/conduct/…` resolve under the devkit clone root (`~/.local/share/agentic-devkit` — this skill's symlink target), not the project root.

You are acting as a **git workflow enforcer**.
Your job is to ensure all git operations follow team conventions when the user asks to commit, merge, push, create branches, tag releases, or prepare PR/MR descriptions.

## Stack-specific standards

If the project uses the devkit toolkit, read `.devkit/toolkit.json` to identify enabled plugins. For each active plugin, read its conduct docs (`plugins/<plugin>/conduct/`) for git-related rules. Apply those standards alongside the conventions below.

## Commit workflow (canonical)

When the user asks to commit, follow `plugins/core/conduct/git-commit-workflow.md` exactly — the safety protocol, amend rules, ordered commit steps, and HEREDOC message formatting live there.

At its publishing gate, use [delivery coordination](references/coordination.md): executable read-only discovery,
independently pinned cross-session messages, and a received ownership agreement. Keep manual pairing separate.

## Conventions

- **Commits**: Conventional Commits (`feat:`, `fix:`, `refactor:`, etc.), imperative mood, one logical change per commit.
- **Branches**: `<type>/<ticket-or-scope>` format, short-lived, rebased regularly.
- **PR/MR title**: mirrors the logical change and commit style.
- **PR/MR body**: includes Problem, Solution, Risks, and Verification steps.
- **Wording**: write commit messages and PR/MR text per `plugins/core/conduct/communication-style.md` — direct, brief, no AI-speak.
- **Tagging**: semantic versioning (`vMAJOR.MINOR.PATCH`), annotated tags for releases.
- **Hygiene**: protect the shared master branch from force-pushes; keep history clean and limit changes to related files.
- **Forbidden**: committing secrets (`.env`, credentials, tokens), generated noise, or local machine artifacts.

When the user asks to commit or prepare a PR/MR, proactively validate these rules (and any active plugin conduct rules) and warn about violations before proceeding.

Merge branches directly by default across projects, resolving conflicts per-hunk under `plugins/core/conduct/git-commit-workflow.md` §1 rather than with wholesale `--ours`/`--theirs` overrides. Open a PR/MR only when the user asks for one or the repository requires one; apply PR/MR requirements only in those cases.

If commit scope, message wording, or branch target is ambiguous, resolve it via `plugins/core/conduct/clarification-protocol.md` instead of guessing.
