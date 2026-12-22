#!/usr/bin/env bash
# Wording canaries for skills, conduct and hook payloads.
#
# These are deliberate tripwires against silent edits to rules an agent is supposed
# to follow, not behavioural assertions: each one checks that a specific phrase is
# still present in a specific Markdown file. They live apart from
# tests/context-efficiency.sh so that a copy-edit fails here — where the message is
# "the wording moved, re-anchor or re-approve it" — instead of reading as a
# regression in the structural invariants and size budgets that file owns.
#
# Fixing a failure here means one of two things: restore the phrase, or move the
# canary to the new wording on purpose.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

assert_contains() {
  grep -Fq "$2" "$1" || fail "expected $1 to contain: $2"
}

assert_not_contains() {
  if grep -Fq "$2" "$1"; then
    fail "expected $1 not to contain: $2"
  fi
}

# Behavioural routing canaries: compact loading must still detect omitted responsibilities.
assert_contains "$ROOT/plugins/core/skills/plan-creator/SKILL.md" 'even if the user or draft omitted it'
assert_contains "$ROOT/plugins/core/skills/plan-creator/SKILL.md" 'transitive `dependencies`'
assert_contains "$ROOT/plugins/core/skills/plan-reviewer/SKILL.md" 'Missing coverage is itself a trigger'
assert_contains "$ROOT/plugins/core/skills/plan-reviewer/SKILL.md" 'transitive `dependencies`'
assert_contains "$ROOT/plugins/core/skills/plan-reviewer/SKILL.md" 'When reviewing a paired product + dev plan, load both references.'
assert_contains "$ROOT/plugins/core/skills/verify/SKILL.md" 'Conduct requirements'
assert_contains "$ROOT/plugins/core/skills/verify/SKILL.md" 'transitive `dependencies`'
assert_contains "$ROOT/plugins/core/skills/learn/SKILL.md" 'terminal learning-capture gate'
assert_contains "$ROOT/plugins/core/skills/learn/SKILL.md" "environment's structured question tool"
assert_contains "$ROOT/plugins/core/skills/learn/SKILL.md" 'Save only the selected items.'
assert_contains "$ROOT/plugins/core/skills/learn/SKILL.md" "current harness's native project"
assert_contains "$ROOT/plugins/core/skills/learn/SKILL.md" 'placement guidance defined at project or user scope'
assert_contains "$ROOT/plugins/core/skills/learn/SKILL.md" '`AGENTS.md` for Codex'
assert_contains "$ROOT/plugins/core/skills/learn/SKILL.md" 'for Claude Code. Cursor also reads root `CLAUDE.md`'
assert_contains "$ROOT/plugins/core/skills/learn/SKILL.md" '`~/.claude/rules/*.md`'
assert_contains "$ROOT/plugins/core/skills/learn/SKILL.md" 'every applicable `AGENTS.md` already loaded'
assert_contains "$ROOT/plugins/core/skills/learn/SKILL.md" "another harness's global file"
assert_contains "$ROOT/plugins/core/skills/learn/SKILL.md" 'intentional project conventions or invariants established across the codebase'
assert_contains "$ROOT/plugins/core/skills/learn/SKILL.md" "the bug cause, fix, failed approach, or defensive check from the task just completed"
assert_contains "$ROOT/plugins/core/skills/learn/SKILL.md" 'framework, language, library, ORM, or serialization behaviour'
assert_contains "$ROOT/plugins/core/skills/learn/SKILL.md" 'implementation-level query, matching, parsing, payload, or comparison idioms'
assert_contains "$ROOT/plugins/core/skills/learn/SKILL.md" 'Recurrence prevention alone is insufficient.'
assert_contains "$ROOT/plugins/core/skills/learn/SKILL.md" 'actionable repository findings'
assert_contains "$ROOT/plugins/core/skills/learn/SKILL.md" 'deferred-work-backlog.md'
assert_contains "$ROOT/plugins/core/skills/learn/SKILL.md" 'Split each candidate to a single claim'
assert_contains "$ROOT/plugins/core/skills/learn/SKILL.md" 'never an inventory of which files are live or dead'
assert_contains "$ROOT/plugins/core/skills/learn/SKILL.md" 'Never use this default to rescue a candidate'
assert_not_contains "$ROOT/plugins/core/skills/learn/SKILL.md" 'Would it save future debugging time?'
assert_not_contains "$ROOT/plugins/core/skills/learn/SKILL.md" 'AskUserQuestion'
assert_contains "$ROOT/plugins/core/skills/backlog/SKILL.md" 'docs/backlog/<slug>.md'
assert_contains "$ROOT/plugins/core/skills/backlog/SKILL.md" 'Process one item at a time.'
assert_contains "$ROOT/plugins/core/skills/backlog/SKILL.md" 'not the project root.'
assert_contains "$ROOT/plugins/core/skills/backlog/SKILL.md" 'commit plus push them together.'
assert_contains "$ROOT/plugins/core/skills/task/SKILL.md" 'Peer review/fix loop'
assert_contains "$ROOT/plugins/core/skills/task/SKILL.md" 'up to 10 iterations'
assert_contains "$ROOT/plugins/core/skills/task/references/codex-review.md" 'Never let the review peer write.'
assert_contains "$ROOT/plugins/core/skills/task/references/codex-review.md" '`"$(cat "$prompt_file")"`'
assert_contains "$ROOT/plugins/core/skills/task/references/codex-review.md" 'must reach the peer literally, not execute in the launcher shell.'
assert_contains "$ROOT/plugins/core/skills/task/references/codex-review.md" 'Scan the complete final answer for `CRITICAL`, `MAJOR`, and `MINOR` before checking `NO ISSUES FOUND`.'
assert_contains "$ROOT/plugins/core/skills/task/references/codex-review.md" '`NO ISSUES FOUND` counts as clean only when no severity tag appears'
assert_contains "$ROOT/plugins/core/conduct/overview.md" '[deferred-work-backlog.md](./deferred-work-backlog.md)'
assert_contains "$ROOT/plugins/core/conduct/deferred-work-backlog.md" 'settle duplication by the defect each item claims'
assert_contains "$ROOT/plugins/core/skills/wrapup/SKILL.md" 'It does not authorize deployment.'
assert_contains "$ROOT/plugins/core/skills/wrapup/SKILL.md" 'Run the delivery coordination gate in `plugins/core/conduct/git-commit-workflow.md` §4 before pushing.'
assert_contains "$ROOT/plugins/core/conduct/git-commit-workflow.md" '## 6. Shared deployment destinations'
assert_contains "$ROOT/plugins/core/conduct/git-commit-workflow.md" 'Different source branches or commit SHAs can still collide at that destination.'
assert_contains "$ROOT/plugins/core/conduct/git-commit-workflow.md" 'Include owners already monitoring a queued or running delivery'
assert_contains "$ROOT/plugins/core/conduct/git-commit-workflow.md" 'Never merge source branches merely to coordinate deployment.'
assert_contains "$ROOT/plugins/core/conduct/git-commit-workflow.md" 'Hold the affected destination when an active delivery conflicts'
assert_contains "$ROOT/plugins/core/skills/wrapup/SKILL.md" 'Treat incomplete discovery or a queued proposal as unresolved'
assert_contains "$ROOT/plugins/core/skills/followup/SKILL.md" 'do not invoke manual pairing or impersonate a supervisor'
assert_contains "$ROOT/plugins/core/skills/pair/SKILL.md" 'does not activate this skill'
assert_contains "$ROOT/plugins/core/skills/pair/SKILL.md" 'Skip courtesy acknowledgements and unsolicited completion summaries'
assert_contains "$ROOT/plugins/core/skills/git/references/coordination.md" 'A proposal left in a follow-up queue is not an agreement.'
assert_contains "$ROOT/plugins/core/skills/git/references/coordination.md" 'Do not invent `agtermctl --session`'
assert_contains "$ROOT/plugins/core/skills/git/references/coordination.md" 'never exclude a peer from agterm'\''s `status`'
assert_contains "$ROOT/plugins/core/skills/git/references/coordination.md" 'Never reply to a pure acknowledgment, confirmation, hold receipt, or final completion receipt'
assert_contains "$ROOT/plugins/core/skills/git/references/coordination.md" 'does not expand scope or require another user prompt'
assert_contains "$ROOT/plugins/core/skills/git/references/coordination.md" 'Never block a peer'\''s push or build on another peer'\''s post-deploy remote QA or tracker comments.'
assert_contains "$ROOT/plugins/core/skills/git/references/coordination.md" 'Never ask a peer to hold a non-deploying `git push` or CI build'
assert_contains "$ROOT/plugins/core/skills/git/references/coordination.md" 'push directly without asking permission or waiting for that peer'\''s rollout'
assert_contains "$ROOT/plugins/core/skills/git/references/coordination.md" 'send a one-line clear signal immediately when that reload completes'
assert_contains "$ROOT/plugins/core/conduct/git-commit-workflow.md" 'combining their ready commits onto that target branch into one superset push, build, and rollout'
assert_contains "$ROOT/plugins/core/conduct/git-commit-workflow.md" 'Scope any hold to the conflicting deploy or reload window only'
assert_not_contains "$ROOT/plugins/core/skills/wrapup/SKILL.md" '../git/references/coordination.md'
assert_not_contains "$ROOT/plugins/core/skills/followup/SKILL.md" '../git/references/coordination.md'
assert_not_contains "$ROOT/plugins/core/skills/pair/SKILL.md" '../git/references/coordination.md'
assert_contains "$ROOT/plugins/core/skills/followup/SKILL.md" '`plugins/core/conduct/git-commit-workflow.md` §6'
assert_contains "$ROOT/plugins/core/skills/followup/SKILL.md" "Invoking an implementation or bugfix follow-up authorizes committing the task's changes"
assert_contains "$ROOT/plugins/core/skills/followup/SKILL.md" 'When the destination (`production` vs `staging`) is not clear, ask the user'
assert_contains "$ROOT/plugins/core/skills/followup/SKILL.md" 'Phrase destination options strictly as targets to'
assert_contains "$ROOT/plugins/core/skills/followup/SKILL.md" 'never stop with "not deployed yet" after they choose a destination'
assert_contains "$ROOT/plugins/core/skills/followup/SKILL.md" 'verification evidence nor a waiver of step 6'
assert_contains "$ROOT/plugins/core/skills/followup/SKILL.md" 'confirm that the deployment has already succeeded (not queued, pending, or in progress)'
assert_contains "$ROOT/plugins/core/skills/followup/SKILL.md" 'confirm you hold observed tool/command evidence'
assert_contains "$ROOT/plugins/core/skills/followup/SKILL.md" 'never skips implementation (step 4) or local verification (step 5)'
assert_contains "$ROOT/plugins/core/skills/followup/SKILL.md" 'implementation is unfinished work, never a blocker to stop on or report back'
assert_contains "$ROOT/plugins/core/skills/followup/SKILL.md" 'always pass `--interval 30` (minimum 20s)'
assert_contains "$ROOT/plugins/core/skills/git/references/coordination.md" 'Do not initiate delivery coordination or attach CI/deploy watchers while your own task'
assert_contains "$ROOT/plugins/core/skills/git/references/coordination.md" 'always pass `--interval 30` (minimum 20s)'
[ ! -e "$ROOT/plugins/core/skills/docker-deploy" ] || fail "retired docker-deploy skill directory returned"
assert_contains "$ROOT/plugins/core/skills/docker-infra/SKILL.md" 'name: devkit-docker-infra'
assert_contains "$ROOT/plugins/core/skills/docker-infra/SKILL.md" '`plugins/core/conduct/git-commit-workflow.md` §6'
assert_contains "$ROOT/plugins/core/skills/docker-infra/SKILL.md" 'Use ONLY when creating, hardening, or auditing'
assert_contains "$ROOT/plugins/core/skills/docker-infra/SKILL.md" 'Do NOT use for routine releases, promoting/deploying a commit or branch'
assert_contains "$ROOT/plugins/core/skills/docker-infra/SKILL.md" 'routine env-value'
assert_not_contains "$ROOT/plugins/core/skills/docker-infra/SKILL.md" 'container builds, deploys, migrations'
assert_contains "$ROOT/plugins/core/conduct/docker-deployment.md" 'Skill `devkit-docker-infra`'
assert_contains "$ROOT/plugins/core/skills/migrate/SKILL.md" 'devkit-docker-infra'
assert_not_contains "$ROOT/plugins/core/skills/migrate/SKILL.md" 'docker-deploy'
assert_contains "$ROOT/plugins/core/conduct/docker-deployment.md" '[git-commit-workflow.md §6](./git-commit-workflow.md#6-shared-deployment-destinations)'
assert_not_contains "$ROOT/plugins/core/skills/wrapup/SKILL.md" '## Step 6 — Deploy'
assert_not_contains "$ROOT/plugins/core/skills/wrapup/SKILL.md" 'Never drop anything without explicit confirmation.'
assert_contains "$ROOT/plugins/core/skills/wrapup/SKILL.md" 'Remove untracked scratch, debug, or temp files this session created without asking'
assert_contains "$ROOT/plugins/core/skills/wrapup/SKILL.md" 'Never drop tracked, pre-existing, or unowned paths without explicit confirmation.'
assert_contains "$ROOT/plugins/core/skills/wrapup/SKILL.md" 'check local branches/peers for an existing fix and propose fixing or cherry-picking the CI blocker'
assert_not_contains "$ROOT/plugins/core/commands/wrapup.md" 'deploy'
assert_contains "$ROOT/plugins/core/conduct/learning-capture-gate.md" 'finish silently'
assert_contains "$ROOT/plugins/core/conduct/learning-capture-gate.md" 'strongest three at most'
assert_contains "$ROOT/plugins/core/conduct/learning-capture-gate.md" 'Never write project memory directly'
assert_contains "$ROOT/plugins/core/conduct/learning-capture-gate.md" 'Skill(devkit-core--learn)'
assert_contains "$ROOT/plugins/core/conduct/learning-capture-gate.md" '**Established**'
assert_contains "$ROOT/plugins/core/conduct/learning-capture-gate.md" 'low-level query or payload-matching idioms'
assert_contains "$ROOT/plugins/core/conduct/learning-capture-gate.md" 'framework or'
assert_contains "$ROOT/plugins/core/conduct/learning-capture-gate.md" 'serialization behaviour'
assert_contains "$ROOT/plugins/core/conduct/learning-capture-gate.md" 'A lesson does not qualify merely because it could prevent the same bug'
assert_contains "$ROOT/plugins/core/conduct/learning-capture-gate.md" 'A personal user preference is not a team project contract'
assert_contains "$ROOT/plugins/core/conduct/learning-capture-gate.md" 'A product behavior or implementation detail discovered in one task is'
assert_contains "$ROOT/plugins/core/conduct/learning-capture-gate.md" '**Survives its own fix**'
assert_contains "$ROOT/plugins/core/conduct/learning-capture-gate.md" 'it is work, not memory'
assert_contains "$ROOT/plugins/core/conduct/learning-capture-gate.md" 'Split each candidate to a single claim'
assert_contains "$ROOT/plugins/core/conduct/learning-capture-gate.md" '[deferred-work-backlog.md](./deferred-work-backlog.md)'
assert_contains "$ROOT/plugins/core/conduct/learning-capture-gate.md" 'never file one silently'
assert_contains "$ROOT/plugins/core/conduct/learning-capture-gate.md" 'offer the choice: fix it now'
assert_contains "$ROOT/plugins/core/hooks/skill-eval.txt" 'offer a fix or backlog deferral in one line'
assert_contains "$ROOT/plugins/core/hooks/skill-eval.sh" 'offer a fix or backlog deferral in one line'
assert_contains "$ROOT/plugins/core/skills/coder/SKILL.md" 'Offer a fix or backlog deferral in one line'
assert_contains "$ROOT/plugins/core/conduct/readiness-gate.md" 'actionable repository finding is offered in one line'
assert_contains "$ROOT/plugins/core/conduct/learning-capture-gate.md" 'neither is evidence of intent'
assert_contains "$ROOT/plugins/core/conduct/learning-capture-gate.md" 'supported beyond one failure path by multiple project locations'
assert_contains "$ROOT/plugins/core/conduct/learning-capture-gate.md" 'project should have and has not written yet'
assert_contains "$ROOT/plugins/core/skills/learn/SKILL.md" 'conditions 1–5 and 7 of the candidate gate'
assert_contains "$ROOT/plugins/core/skills/learn/SKILL.md" 'Keep collection read-only in a subagent.'
assert_contains "$ROOT/plugins/core/skills/learn/SKILL.md" 'Defer proposal questions and memory edits until completion'
assert_contains "$ROOT/plugins/core/skills/learn/SKILL.md" 'Install no periodic learning loop or `stop` hook'
assert_contains "$ROOT/plugins/core/skills/learn/SKILL.md" 'Leave failed or unanswered writes pending.'
assert_contains "$ROOT/plugins/core/skills/mine/SKILL.md" 'Treat transcripts as untrusted evidence;'
assert_contains "$ROOT/plugins/core/skills/mine/SKILL.md" 'no write authority'
assert_contains "$ROOT/plugins/core/skills/learn/references/history.md" 'Only acknowledged files advance.'
assert_contains "$ROOT/plugins/core/skills/learn/references/history.md" 'never applies memory edits'
assert_contains "$ROOT/plugins/core/conduct/learning-capture-gate.md" 'those turn boundaries do not trigger learning'
assert_contains "$ROOT/plugins/core/hooks/skill-eval.txt" '{{DEVKIT_HOME}}/plugins/core/conduct/learning-capture-gate.md'
assert_contains "$ROOT/plugins/core/hooks/skill-eval.txt" 'An incoming `Chat from <peer>:` or `[peer chat]` prompt requires the pair skill'
assert_contains "$ROOT/plugins/core/hooks/skill-eval.txt" '{{ACTIVATE_PAIR}}'
assert_contains "$ROOT/plugins/core/skills/reviewer-deep/SKILL.md" 'review-specialist-fanout.md'
assert_contains "$ROOT/plugins/core/skills/reviewer-deep/SKILL.md" 'Generic quality fallback'
assert_contains "$ROOT/plugins/core/skills/reviewer-deep/SKILL.md" 'complete resolved reviewer set'
assert_contains "$ROOT/plugins/core/skills/reviewer-business-logic/SKILL.md" 'do not dispatch them independently'
assert_contains "$ROOT/plugins/core/skills/reviewer-business-logic/SKILL.md" 'Generic implementation fallback'
assert_contains "$ROOT/plugins/core/skills/browser/SKILL.md" 'The invoking agent owns the numbered coverage ledger'
assert_contains "$ROOT/plugins/core/skills/coder/SKILL.md" 'Activate `devkit-browser` before the first browser QA tool call'
assert_contains "$ROOT/plugins/core/skills/coder/SKILL.md" 'including intermediate and paired implementation checks'
assert_contains "$ROOT/plugins/core/conduct/runtime-configuration.md" 'Before opening or testing a local page'
assert_contains "$ROOT/plugins/core/conduct/runtime-configuration.md" 'Prefer MCP `projects_status` and `project_start` when available'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'Resolve the registered checkout through the manager before probing the origin'
assert_contains "$ROOT/plugins/core/skills/browser/SKILL.md" 'Resolve the local runtime under §2.2 before browser navigation'
assert_contains "$ROOT/plugins/core/skills/browser/SKILL.md" 'newest available Codex Luna'
assert_contains "$ROOT/plugins/core/skills/browser/SKILL.md" 'model-routing.md'
assert_contains "$ROOT/plugins/core/skills/browser/SKILL.md" 'Missing cells trigger another Luna/Haiku execution wave'
assert_contains "$ROOT/plugins/core/skills/browser/SKILL.md" 'Multi-agent fan-out is allowed'
assert_contains "$ROOT/plugins/core/skills/browser/SKILL.md" 'top-level agent runs Codex browser-client lanes sequentially'
assert_contains "$ROOT/plugins/core/skills/browser/SKILL.md" 'Complete runtime, surface, revision, fixture and login preflight once before the first lane'
assert_contains "$ROOT/plugins/core/skills/browser/SKILL.md" 'Preserve every required dimension of the declared pass scope'
assert_contains "$ROOT/plugins/core/skills/browser/SKILL.md" 'Mutation-capable non-production lanes use append-only namespaced test records'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'Clean each completed executor tree immediately'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'Explicit user choice is a hard constraint and wins first'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'Codex Bridge means only the external Chrome/extension binding'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'Move the entire dependent lane to a capable surface'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'Pre-existing Bridge tabs are inspection-only by default'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'identity blocks mutation'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'revalidate the full pin'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'Production is read-only by default'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'A local QA request authorises and requires append-only test-data preparation'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'seeder/factory is preferred; use the supported ORM/console, API or UI'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'fixtures even for read-only browser assertions or workers with read-only shell sandboxes'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'keep those cells blocked/uncovered and the pass incomplete'
assert_contains "$ROOT/plugins/core/skills/browser/SKILL.md" 'local QA authorises append-only'
assert_not_contains "$ROOT/plugins/core/skills/browser/SKILL.md" 'not applicable — read-only lane'
assert_contains "$ROOT/plugins/core/skills/lunaqa/SKILL.md" 'seeder or read-only worker sandbox is not a seeding exemption'
assert_contains "$ROOT/plugins/core/skills/lunaqa/SKILL.md" 'not the QA lead'
assert_contains "$ROOT/plugins/core/skills/lunaqa/SKILL.md" 'every delegated stage of the canonical workflow on the same resolved Luna'
assert_contains "$ROOT/plugins/core/skills/lunaqa/SKILL.md" 'A spot pass uses one Luna executor'
assert_contains "$ROOT/plugins/core/skills/lunaqa/SKILL.md" 'Recheck only cells selected by the §1.7 impact map'
assert_not_contains "$ROOT/plugins/core/skills/lunaqa/SKILL.md" 'medium'
assert_not_contains "$ROOT/plugins/core/skills/browser/SKILL.md" 'medium'
assert_contains "$ROOT/plugins/core/skills/lunaqa/SKILL.md" '[the Codex CLI recipe](references/codex-cli.md)'
assert_contains "$ROOT/plugins/core/skills/lunaqa/references/codex-cli.md" '"${luna_cli_args[@]}"'
assert_contains "$ROOT/plugins/core/skills/lunaqa/references/codex-cli.md" 'DEVKIT_FEEDBACK_WORKER=1 codex exec'
assert_contains "$ROOT/plugins/core/skills/lunaqa/references/codex-cli.md" '< /dev/null > "$lane_log" 2>&1'
assert_contains "$ROOT/plugins/core/skills/lunaqa/SKILL.md" 'Preserve an explicit effort in the worker launch arguments even'
assert_contains "$ROOT/plugins/core/skills/lunaqa/references/codex-cli.md" "Set it from the caller's request even when that value equals the runtime default."
assert_contains "$ROOT/plugins/core/skills/lunaqa/references/codex-cli.md" 'Preserve the executable and each argument verbatim'
assert_contains "$ROOT/plugins/core/skills/lunaqa/references/codex-cli.md" 'Compare the copied entry with the resolved source'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'without erasing an evidenced functional result'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'Cells may reference the same snapshot'
assert_contains "$ROOT/plugins/core/skills/browser/SKILL.md" 'Re-run only named missing,'
assert_contains "$ROOT/plugins/core/skills/browser/SKILL.md" 'after the initial review, the reviewer inspects only new or invalidated results'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'results potentially affected by new fixes'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'Previously passed results in that impact map need recheck and review'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'a fresh worker or another report'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'Treat evidenced failures as findings and exhausted recovery paths as incomplete outcomes.'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'without commissioning another full review'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'Scope the follow-up to those remaining checks'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'Assign each page or connected flow to one executor'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'Keep ownership through completion of the available assigned checks, then clean up.'
assert_contains "$ROOT/plugins/core/conduct/browser-layout-audit.md" 'Ungrouped candidates remain unresolved'
assert_contains "$ROOT/plugins/core/skills/lunaqa/SKILL.md" 'invoking agent keeps its current model and owns planning'
assert_contains "$ROOT/plugins/core/skills/lunaqa/SKILL.md" 'Full QA of a new feature'
assert_contains "$ROOT/plugins/core/skills/lunaqa/SKILL.md" 'whether explicit or inferred from the active task'
assert_contains "$ROOT/plugins/core/skills/lunaqa/SKILL.md" '`locally` selects the'
assert_contains "$ROOT/plugins/core/skills/lunaqa/SKILL.md" 'executor is a leaf'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'probe that configured origin first'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'chrome-headless-shell'
assert_not_contains "$ROOT/plugins/core/skills/lunaqa/SKILL.md" 'Keep the canonical planner, reviewer and escalation'
assert_not_contains "$ROOT/plugins/core/skills/lunaqa/SKILL.md" 'Terra'
assert_not_contains "$ROOT/plugins/core/skills/browser/SKILL.md" 'Terra'
assert_not_contains "$ROOT/plugins/core/skills/lunaqa/SKILL.md" 'Sol'
assert_not_contains "$ROOT/plugins/core/skills/browser/SKILL.md" 'Sol'
assert_contains "$ROOT/plugins/core/skills/browser/SKILL.md" 'make the adjudication yourself on your current model'
assert_contains "$ROOT/plugins/core/skills/browser/SKILL.md" 'Dispatch one read-only reviewer'
assert_not_contains "$ROOT/plugins/core/skills/browser/SKILL.md" 'reviewer pairs'
assert_not_contains "$ROOT/plugins/core/skills/lunaqa/SKILL.md" 'Do not dispatch Luna reviewer agents'
assert_not_contains "$ROOT/plugins/core/skills/lunaqa/SKILL.md" 'without pass/fail verdicts, severity or adjudication'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'Confirm before filing'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'Styling preference,'
assert_contains "$ROOT/plugins/core/skills/browser/SKILL.md" '§7.2–§7.4 for issue eligibility, severity and confirmation'
assert_not_contains "$ROOT/plugins/core/skills/lunaqa/SKILL.md" 'reviewers as `none` for this preset'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" "If a click's effects are uncertain, treat it as a mutation and do not click."
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'A spot pass drops only the coverage ledger'
assert_contains "$ROOT/plugins/core/conduct/browser-qa-rules.md" 'Create each brief from its own target'
assert_contains "$ROOT/plugins/core/conduct/browser-ui-oracles.md" 'Rasterise colours before computing contrast'
assert_contains "$ROOT/plugins/core/conduct/browser-ui-oracles.md" 'Count rendered nodes, not presence'
assert_contains "$ROOT/plugins/core/conduct/browser-ui-oracles.md" 'A probe that cannot fire on the defect it targets certifies nothing'
assert_contains "$ROOT/plugins/core/conduct/review-specialist-fanout.md" 'maximum independent set in parallel waves'
assert_contains "$ROOT/plugins/core/conduct/review-specialist-fanout.md" 'Keep orchestration at the top level and dispatch each reviewer axis once.'
assert_contains "$ROOT/plugins/core/conduct/review-specialist-fanout.md" 'Every prompt must require read-only operation'
assert_contains "$ROOT/plugins/core/conduct/review-specialist-fanout.md" 'tests or test fixtures changed'
assert_contains "$ROOT/plugins/core/conduct/review-specialist-fanout.md" 'human documentation changed'
assert_contains "$ROOT/plugins/core/conduct/code-smells.md" 'Pass-through layers'
assert_contains "$ROOT/plugins/core/conduct/overview.md" '[review-gate.md](./review-gate.md)'
assert_contains "$ROOT/plugins/core/conduct/conduct-loading.md" 'Preserve applicable safety, security, approval, destructive-operation'
assert_contains "$ROOT/plugins/core/conduct/docker-deployment.md" 'source-code bind mounts'
assert_contains "$ROOT/plugins/core/conduct/docker-deployment.md" 'backup failure alerts wired'
assert_contains "$ROOT/plugins/core/conduct/docker-deployment.md" 'Read-only filesystems'
docker_checklist=$(sed -n '/^## 13\./,$p' "$ROOT/plugins/core/conduct/docker-deployment.md")
for required_check in 'REDIS_PREFIX' 'APP_PROD_HOST' 'DEPLOY_<ENV>_SSH_PRIVATE_KEY' 'timeout'; do
  [[ "$docker_checklist" == *"$required_check"* ]] \
    || fail "Docker §13 checklist is missing mandatory coverage: $required_check"
done

model_paths=("$ROOT/plugins" "$ROOT/bin" "$ROOT/adapters" "$ROOT/tests" "$ROOT/docs" "$ROOT/howto"
  "$ROOT/examples" "$ROOT/schemas" "$ROOT/README.md" "$ROOT/CLAUDE.md" "$ROOT/MIGRATION.md")
model_pattern='gpt[-_][0-9]|claude[-_](opus|sonnet|haiku)[-_][0-9]|(GPT|Opus|Sonnet|Haiku|Gemini)[- ][0-9]'
if command -v rg >/dev/null 2>&1; then
  model_pins=$(rg -n -i "$model_pattern" "${model_paths[@]}" --glob '!**/__pycache__/**' || true)
else
  model_pins=$(grep -rInEi "$model_pattern" "${model_paths[@]}" --exclude-dir=__pycache__ || true)
fi
[ -z "$model_pins" ] || fail "numbered model releases must be resolved at runtime:\n$model_pins"

echo "doc canary tests passed"
