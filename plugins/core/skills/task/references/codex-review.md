# Peer review/fix loop

Adapted from the external-review phase in
[`umputun/cc-thingz`](https://github.com/umputun/cc-thingz/tree/master/plugins/planning/skills/exec) (MIT).

## Review contract

Invoke the selected independent peer with the read-only mechanics in `plugins/core/conduct/cross-agent-review.md` → "Peer CLI invocation".
Point it at `TASK.md`, `process-log.md`, the base branch, the exported diff files, and every exported untracked file.
Resolve the effective review base to a commit before the first pass, using the merge base for a branch comparison. Record it in `process-log.md` and use it for every cumulative diff in this cycle. Record the target commit for each committed pass and include fresh exports for uncommitted changes. On a rebase or scope change, record the new base and review the new range before closing the gate.
Write the complete resolved prompt to a scratchpad file with the environment's file-write tool, set `prompt_file` to
that path, then pass it as `"$(cat "$prompt_file")"`. Never paste the prompt inline or create it with `echo` or an
unquoted heredoc: backticks and `$` in review instructions must reach the peer literally, not execute in the launcher shell.
Set `review_answer`, `review_stdout`, and `review_stderr` to distinct, fresh scratchpad paths for this pass. Use the
selected CLI's documented invocation and final-answer channel. When the selected peer is Codex, launch:

```bash
DEVKIT_FEEDBACK_WORKER=1 codex exec --sandbox read-only --skip-git-repo-check \
  -o "$review_answer" "$(cat "$prompt_file")" < /dev/null > "$review_stdout" 2> "$review_stderr"
```

For Claude Code, Cursor, Grok Build or Antigravity, use the selected entry in
[`peer-cli.md`](../../../conduct/peer-cli.md) and save its extracted final answer to `review_answer`.
Preserve the enforced write boundary on every pass and resume.
Read `review_answer` only after completion; keep transcript and diagnostics separate from findings.
Apply the channel and completion rules from "Peer CLI invocation" above. Require this final-answer output:

```text
CRITICAL: file:line — defect and impact
MAJOR: file:line — defect and impact
MINOR: file:line — defect and impact
```

Require `NO ISSUES FOUND` when no material issue exists. The prompt must ask the peer to:

- read the task, process log, and any project blast-radius/reporting profile before judging intent;
- inspect the actual source around each finding;
- review adversarially for correctness, security, data loss, races, partial failure, error handling, contract drift, and
  defensive complexity (`plugins/core/conduct/code-smells.md` → **Over-engineering**);
- apply the anti-inflation and Materiality rules in `plugins/core/conduct/review-findings-format.md` (state each trigger
  in one sentence; reserve `CRITICAL` for ordinary high-impact paths; title the demonstrated mechanism, not a constructed
  disaster);
- on pass 1, inspect the full change set; on passes 2+, focus on recent fixes, disputed items, and affected neighboring
  contracts, preserving prior dispositions on materially unchanged code unless new evidence or a governing rule changed;
- report material, evidenced findings only;
- answer directly without editing files or invoking another agent.

Treat a missing/empty answer file, an answer with neither a severity tag nor `NO ISSUES FOUND`, a non-zero exit,
or a run without repository access as reviewer failure, never as a clean review. A timeout or interruption invalidates
partial output. Report the failure and stop the pipeline; do not advance to QA or wrapup. Scan the complete final answer
for every severity tag before evaluating the clean marker. `NO ISSUES FOUND` counts as clean only when no severity tag appears;
findings win when a reviewer emits both.

## Iteration

1. Export fresh diffs and untracked files before every peer pass.
2. Save the complete final answer and separate diagnostic files in the scratchpad; do not summarize the answer before triage.
3. Adjudicate every finding against the cited code using `plugins/core/conduct/review-findings-format.md` (Materiality
   test across all severities: `CRITICAL` → Blocking candidate; `MAJOR` → Blocking or Significant by impact; collapse
   shared root causes instead of multiplying symptoms). Fix confirmed Blocking defects this task caused, worsened,
   exposed, or must solve; keep non-blocking Significant findings as recorded follow-ups; discard factually wrong
   findings; mark accurate-but-disproportionate findings `immaterial` (keeping the safety boundary for introduced
   auth/data-loss/required-contract breaches); defer only issues allowed by the Stage 4 triage table in `../SKILL.md`.
4. Record confirmed fixes, non-blocking Significant follow-ups, discarded findings (with cited code evidence),
   `immaterial` dispositions, and deferred findings with reasons in `process-log.md`.
5. Run the task's validation commands and `"$DEVKIT_HOME/bin/devkit-diff-budget"` (with fixed `--base`, original
   estimates, and `--prev-main`/`--prev-test`) after every fix batch. A failed validation keeps the review iteration
   open. On a second expanding repair round, run a Design Reset (`plugins/core/conduct/surgical-changes.md`) before
   adding more patches.
6. Scan the complete final answer for `CRITICAL`, `MAJOR`, and `MINOR` before checking `NO ISSUES FOUND`.
7. Stop on `NO ISSUES FOUND` only when no severity tag appears.
8. If no finding adjudicates to Blocking (only Minor, non-blocking Significant, `immaterial`, or rejected/deferred items
   remain), fix confirmed Minor findings, record Significant follow-ups and evidence-backed dispositions in
   `process-log.md`, and stop without another peer pass.
9. When you applied edits for confirmed Blocking findings, refresh the exports and run a targeted follow-up pass
   covering the edits and affected neighboring contracts. When every reported `CRITICAL` or `MAJOR` finding was
   rejected, marked `immaterial`, or kept non-blocking Significant with cited code evidence in `process-log.md` and zero
   edits were made, do not restart a broad whole-diff hunt: either send one bounded rebuttal on the disputed item(s)
   only, or stop as `REVIEW BLOCKED` for operator adjudication if a material disagreement remains unresolved. Never
   auto-approve an unresolved material blocker.

Never let the review peer write. Never silently drop a reported `CRITICAL` or `MAJOR` finding without recorded code evidence.
