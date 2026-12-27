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

Require `NO ISSUES FOUND` when no material issue exists. Because each fresh peer starts with no prior memory, the
launcher prompt must supply the actual pass number, reviewed base/head commits, fresh worktree exports, changed items
since the prior pass, and any disputed evidence, and instruct the peer to:

- read `TASK.md`, `process-log.md`, and any project blast-radius/reporting profile before judging intent;
- inspect the actual source around each finding;
- review adversarially for correctness, security, data loss, races, partial failure, error handling, contract drift, and
  over-engineering (`plugins/core/conduct/code-smells.md` → **Over-engineering**, plus
  `code-smells.md#pass-1-alternative-comparison` on pass 1 only);
- apply the anti-inflation and Materiality rules in `plugins/core/conduct/review-findings-format.md#review-completion-gate`
  (return tagged findings only — omit human-facing verdict lines);
- on pass 1, inspect the full change set; on passes 2+, inspect only the supplied pass scope (recent fixes, disputed
  items, and affected neighboring contracts), preserving prior dispositions in `process-log.md` unless new evidence or a
  governing rule changed;
- report material, evidenced findings only;
- answer directly without editing files or invoking another agent.

This workflow keeps a stricter failure contract than general resumed peers (`cross-agent-review.md` tolerates a resumed
Codex exit 1; this loop rejects any non-zero exit). Treat a missing/empty answer file, an answer with neither a
severity tag nor `NO ISSUES FOUND`, a non-zero exit, or a run without repository access as reviewer failure, never as a
clean review. A timeout or interruption invalidates partial output. Report the failure and stop the pipeline; do not advance to QA or wrapup. Scan the complete final answer for every severity tag before evaluating the clean marker.
`NO ISSUES FOUND` counts as clean only when no severity tag appears; findings win when a reviewer emits both.

## Iteration

1. Export fresh diffs and untracked files before every peer pass.
2. Save the complete final answer and separate diagnostic files in the scratchpad; do not summarize the answer before
   triage. Scan the complete final answer for `CRITICAL`, `MAJOR`, and `MINOR` before checking `NO ISSUES FOUND`. Stop
   on `NO ISSUES FOUND` only when no severity tag appears.
3. Adjudicate every finding and decide the next action strictly by
   `plugins/core/conduct/review-findings-format.md#review-completion-gate` → **Explicit repair/recheck mode** (ordered
   pass decision, 5-pass cap across resumptions, Design Reset on expansion). Record every disposition and code evidence
   in `process-log.md`.
4. After any confirmed Blocking repair batch, run the task's validation commands and
   `"$DEVKIT_HOME/bin/devkit-diff-budget"` (preserving fixed `--base`, original estimates, and `--prev-main`/`--prev-test`
   per `plugins/core/conduct/surgical-changes.md#upfront-sketch--divergence-check`), refresh the exports, and send a
   targeted follow-up pass. A failed validation keeps the pass open.

Never let the review peer write. Never silently drop a reported `CRITICAL` or `MAJOR` finding without recorded code evidence.
