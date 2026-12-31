# Cross-Agent Peer Protocol

Two distinct protocols live here:

- **Review cross-check** — complete the native review, then run the same review through the selected independent peer and merge verified findings. Mandatory when its gate holds; defined in [When this applies](#when-this-applies) and [Procedure](#procedure).
- **[Peer CLI invocation](#peer-cli-invocation)** — shared selection, permission and result rules for a non-interactive peer. `devkit-crosscheck` defines its own manual trigger; `devkit-pair` steers an existing session instead of launching a subprocess.

Run the review cross-check whenever its gate holds. A small change or a clean native review does not waive it.

## When this applies

Apply in full or specialist review skills (`devkit-review` full/single-axis, deep, business-logic, logging, plan) after producing native findings. Local fast reviews (`devkit-review` fast mode / `devkit-reviewer-fast`) skip peer cross-check unless the user explicitly asks for a peer pass. The cross-check runs whenever **all** of these hold:

1. You are the **top-level review invocation** — the skill the user (or a non-review caller) invoked directly. A dispatched reviewer or subprocess worker returns findings to its owner without another peer pass. `DEVKIT_FEEDBACK_WORKER=1` marks a subprocess worker.
2. An independent peer is selected under [Peer selection](#peer-selection), its executable is available, and its review write boundary is established. The caller and peer must use separate conversations; when both share the same effective model family (or run the same CLI without evidence of distinct families), tag `same-family` in the outcome line.
3. The selected peer did not already contribute to these findings in a completed, non-degraded revmux pass. Check `sources.agents` against the selected executor; a configured roster entry, degraded source or different peer does not satisfy the check. See [revmux-review.md](./revmux-review.md).

Check the selected executable with `command -v`; do not infer availability from its name. If selection is missing or ambiguous, ask which peer to use while completing the native review. For CLI or subagent peer invocations, when an in-session subagent or helper launch fails due to a local runtime or tooling error (such as a stale helper binary after a CLI upgrade), diagnose the failure and fall back to a fresh read-only subprocess of the selected CLI ([peer-cli.md](./peer-cli.md)) before reporting `Peer cross-check: skipped — <reason>`. Preserve an explicitly selected existing session instead of replacing it with a subprocess: retry its permitted transport and report it unavailable if recovery fails. Never treat a recoverable wrapper or subagent launch error as peer unavailability, and never silently substitute another agent. A worker never reopens this gate, including a Codex worker launched by Codex.

## Procedure

1. **Run the native review first.** Complete your own findings before invoking the selected peer.
2. **Invoke the peer on the same scope, read-only.** Follow [Peer CLI invocation](#peer-cli-invocation). Supply the exact change set, explicit scope/non-goals, relevant review rules (including flagging over-engineering and unnecessary abstractions), and output format. Resolve skill names from the peer's catalog when using a skill; otherwise provide a self-contained review brief. Require a direct answer with no edits or further delegation. A failed, timed-out or empty pass leaves the native findings intact and the cross-check incomplete.
3. **Verify findings against primary evidence and materiality.** Judge each claim by primary evidence, not confidence; apply [review-findings-format.md#review-completion-gate](./review-findings-format.md#review-completion-gate) for validity, materiality, and safety exceptions (keeping a real defect when rejecting an oversized remedy):
   - **Corroborate** findings that match yours (same `file:line` + same defect) — deduplicate as agreement rather than counting them as rejected.
   - **Reject** findings that are out of scope, unevidenced/speculative, or contradicted by the cited code.
   - **Mark `immaterial`** findings that are accurate yet fail [review-findings-format.md#materiality-test](./review-findings-format.md#materiality-test) or demand complexity disproportionate to the risk ([surgical-changes.md#the-test](./surgical-changes.md#the-test)).
   - **Adopt** findings that are valid, evidenced, in scope, material, and absent from your own list. When a separate repair workflow fixes a confirmed defect, fix the underlying mechanism and sweep for the same construct rather than patching one illustrative example per round.
4. **Merge verified findings into your report.** Preserve severity buckets and stack sections; tag additions `(via <peer>)`.
5. **State the outcome** in one line with the peer identity (tagging `same-family` if applicable) and corroborated/merged/rejected/immaterial counts.

## Peer CLI invocation

Apply these mechanics from any caller to the selected peer, including another session of the same harness. Follow [shell-invocation.md](./shell-invocation.md). QA worker permissions are defined separately in [browser-qa-rules.md §12.7](./browser-qa-rules.md#12-lane-briefs).

### Peer selection

1. Use the peer explicitly requested for this task; otherwise use the consuming project's documented preference, then the user's global preference (including any explicit or configured same-family choice). A task-specific choice overrides an earlier default.
2. When the user delegates peer choice across authorized CLIs (or when recommending a peer while asking under item 5), prefer an authenticated CLI whose effective model family (or native default family when unconfigured) differs from the caller's. Keep the existing configured model default per item 3; tag `same-family` in the provenance line whenever both runs share the same effective model family or use the same CLI without evidence of distinct families.
3. Record both caller and peer effective/default model families when known alongside the peer's identity, transport, executable or session/thread ID, working directory, output channel and write boundary. The CLI name and the model name are separate choices: selecting a CLI without naming a model (for example `"ask codex"`) keeps that CLI's configured default — do not resolve or pass another family from `model-routing.md`.
4. Use `devkit-pair` when the user selected an already-running session. Do not replace that session with a subprocess. A CLI workflow requires an explicitly selected CLI or permission to start an independent peer conversation.
5. Ask for the missing selection when neither a preference nor delegated permission exists (recommending a cross-family peer per item 2) or when several sessions match; continue independent native work while waiting. The mere presence of `claude`, `cursor-agent`, `grok`, `gemini`, `agy` or `codex` is not a preference.
6. Keep one peer conversation per task. Another session of the same harness is a valid fallback peer when needed; never resume the caller's own thread or select a different session merely because its checkout matches.

Open the selected CLI's entry in [Peer CLI commands](./peer-cli.md). The reference supplies the launch, result and resume commands for Codex, Claude Code, Cursor, Grok Build and Antigravity. Resolve version differences with the installed CLI's `--version`, `--help` and bundled docs. For an unlisted CLI, use these local sources to establish its non-interactive input, final-answer channel and write boundary before launching. If any of those are unresolved, report the peer stage blocked.

### Write boundary and invocation

- Establish an enforced repository write restriction for review and analysis: a documented sandbox or tool policy that blocks both edit tools and shell writes. A prompt saying "read-only" is not an enforcement mechanism. If the selected CLI cannot provide that boundary, use an existing restricted session or report the peer stage blocked; do not launch it unrestricted.
- Prefix every subprocess launch and resume with `DEVKIT_FEEDBACK_WORKER=1` and prohibit further delegation in the prompt.
- Redirect stdin from `/dev/null` when the prompt is an argument. An intentional prompt pipe/heredoc may own stdin instead; never inherit the calling harness's open input stream.
- Register additional peer executable basenames through `DEVKIT_PEER_COMMANDS` (comma-separated names, no shell syntax) when using the stdin guard with a custom CLI. This extends detection; it does not establish permission or read-only enforcement.
- Run from the exact repository or use the selected CLI's documented workspace option. Keep scratch output outside the checkout.

### Result channels

- Capture stdout and stderr in separate scratchpad files. Judge findings and clean markers only
  on the final answer, never on stderr or a merged transcript. Extract the final answer using the selected CLI's
  [command reference](./peer-cli.md). Codex echoes prompts on stderr, including severity definitions that are not findings.
  Keep stderr for failure diagnosis.
- Use fresh output paths for each pass and wait for completion before classifying the answer. An empty answer remains
  a failed review even when stderr has progress chatter or severity words; a timed-out/interrupted pass is incomplete.
- Read diagnostic files directly rather than through buffered `tail`/`head` pipelines. A blocked peer shows near-zero CPU
  (`ps -o time=`) against minutes of elapsed time.

These channel rules are adapted from [cc-thingz planning](https://github.com/umputun/cc-thingz/tree/master/plugins/planning) (MIT).

### Persistent subprocess peer sessions

Applies only to **subprocess** peers this session starts. It does not apply to
`devkit-pair`, which talks to an interactive session the operator already has open and forbids these commands entirely.

A one-shot subprocess starts from an empty context unless an explicit thread is supplied. When a workflow drives the same
subprocess peer across several rounds, open its session once and resume it — the peer keeps what it already learned,
and each round costs only the new prompt. The "Prompt requirements" below describe the first round; a resumed round
carries the earlier context and need not restate it.

Use the resume form from the selected [CLI entry](./peer-cli.md). Pin the session ID to the completed first pass and
reapply the same write boundary on each round. If the CLI cannot resume with that boundary, start a fresh peer with a
self-contained brief and the required restrictions — except in bounded-rebuttal workflows (below), where safe same-ID
resume is required.

### Bounded rebuttal on unresolved material disputes

When a workflow (such as `devkit-crosscheck`) authorizes a rebuttal round and primary-evidence verification leaves one
or more unresolved material contradictions:

- Batch the remaining disputed points into **one** same-ID, same-boundary `resume` challenge with your counter-evidence,
  asking the peer to defend or concede. Run that single challenge whenever safe same-ID resume is available.
- If safe resume or `peer_id` is unavailable, or if a bounded rebuttal still fails after at most one transient
  infrastructure retry, do not start a fresh peer for this workflow: preserve all verified Round 1 findings, report the
  unresolved points and deciding evidence, and stop.

**Exit status is not a success signal.** A resumed Codex round that answered correctly was observed
exiting 1. Judge every round by whether its text answers the prompt; treat empty output as a failed round.

### Prompt requirements

- Self-contained: the peer starts with an empty context. State the task, the repo path, the exact scope (files, diff, question), and the required output shape.
- Read-only intent: say "do not modify code / answer only".
- **No further delegation.** The prompt must instruct the peer to answer directly and never invoke another CLI, peer pass, or cross-check skill. Naming a skill slug is safe only where that skill's own gate blocks recursion (as the review gate does); otherwise name the task, not the skill.
- Budget: a peer run costs a full independent context. Run one peer pass per task, not one per sub-question — except where a workflow (such as `devkit-crosscheck`) explicitly authorizes one bounded rebuttal round on an unresolved material contradiction.
