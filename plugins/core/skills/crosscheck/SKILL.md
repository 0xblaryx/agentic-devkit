---
name: devkit-crosscheck
description: >-
  run one task natively and in a selected independent peer CLI, then verify and merge both answers. Manual
  trigger ONLY: "crosscheck", "кросс-чек", "ask <agent> too", "second opinion", or "run it in both".
  Not existing-session pair chat or an automatic review cross-check.
disable-model-invocation: true
---

# Cross-Check

> Shared conduct and CLI commands resolve under the devkit clone root (`~/.local/share/agentic-devkit`, the skill's
> symlink target), not the project root.

Two independent runs of the same task, merged after verification. Costs roughly double a single run — the user pays for
that deliberately by triggering it.

## Gate

1. The user explicitly triggered this skill in the current turn. Never self-invoke, never chain it from another skill.
2. You are the top-level invocation, not a dispatched subagent.
3. Resolve the requested or configured peer through `plugins/core/conduct/cross-agent-review.md` → "Peer selection".
   Open the selected entry in [`peer-cli.md`](../../conduct/peer-cli.md) and check its executable and enforced
   read-only mode. Any CLI can be the peer, including another Codex conversation;
   never select Claude or Codex solely because of the caller's identity. Ask for a missing or ambiguous selection
   while continuing the native pass.

An explicit trigger outranks every "not worth it" heuristic in this file. If the user asked, run it.

The peer run can fail after the gate passes — missing binary, `Not logged in`, refused sandbox escalation, timeout,
empty output. On an **initial Round 1** failure: retry at most once, then state `Cross-check: skipped — <reason>` in
one line, deliver your native answer in full, and stop. On a **Round 2 rebuttal** failure, follow
`plugins/core/conduct/cross-agent-review.md#bounded-rebuttal-on-unresolved-material-disputes` (preserve Round 1
findings; never widen permissions).

## Procedure

### 1. Freeze the task statement

Write one self-contained peer prompt before doing any work, per `plugins/core/conduct/cross-agent-review.md` →
"Prompt requirements". Both runs get the same task. Do not narrow the peer's scope to "the part you are unsure about" —
that pre-loads your conclusion and destroys the independence the second run is paying for.

### 2. Run both passes independently

The invariant: **your own answer is complete before the peer's answer enters your context.** Capture the peer's final
answer and diagnostics in separate scratchpad files. Launch it in the background only when the calling tool can keep
that output out of your context; otherwise finish your own answer first, then launch it. The decision follows output
isolation, not the caller or peer's brand.

Use the local CLI entry's resumable launch form (`peer-cli.md`, e.g. `--json` for Codex or `--session-id` for Claude)
and capture `peer_id` on Round 1 so any remaining material dispute can run a same-thread rebuttal. Ground your own pass
in real evidence before reading the peer's work.

### 3. Verify both sides against primary evidence

Neither answer is authoritative; judge every retained claim from **both** sides (including native-only claims and any
new rebuttal evidence) by primary evidence, materiality, and proportionality under
`plugins/core/conduct/cross-agent-review.md` §3 and `plugins/core/conduct/review-findings-format.md#materiality-test`
(keeping a real defect when rejecting an oversized remedy).

### 4. Merge (with bounded rebuttal on material contradictions)

| Relation | Action |
|---|---|
| Both agree, evidence checks out | Highest confidence (corroborated). State it plainly. |
| Peer found something you missed, verified and material | Adopt. Tag `(via <peer>)`. |
| You found something the peer missed, verified and material | Keep as-is. |
| Material contradiction remaining after verification | Run the single same-ID, same-boundary challenge per `cross-agent-review.md#bounded-rebuttal-on-unresolved-material-disputes`. Resolve by evidence, not by vote; if still genuinely ambiguous or safe resume is unavailable, present both readings and name what would settle it. |
| Claim from either side fails verification or materiality | Reject or mark `immaterial` with a one-line reason; never silently expand scope to satisfy an unevidenced or disproportionate suggestion. |

The deliverable is one merged answer, not two reports side by side.

### 5. Implement — only when the task was a change

The peer never edits. When the merged answer changes code, implement it in this session under `devkit-coder`, fixing
the root mechanism rather than stacking per-example patches, then run the verification the change warrants per
`plugins/core/conduct/verification-loop.md`. A solution altered by the merge is unverified until it is re-run; adopting
a peer's proposal is not evidence that it works.

### 6. Report

Answer first. Then one line of provenance: peer identity (tagging `same-family` when applicable), what the peer added,
what was rejected/immaterial, and any rebuttal outcome or unresolved contradiction — e.g.
`Cross-check (codex): 1 point merged, 1 rejected, 1 immaterial; 1 rebuttal converged (no contradictions).`

## Hard rules

- **No recursion.** The peer prompt never names this skill and never asks for a cross-check. A peer that delegates back
  forks infinitely and burns the budget.
- **At most one initial blind pass plus one bounded rebuttal.** Never run a peer pass per sub-question or per fix
  iteration; run the single same-ID rebuttal per `cross-agent-review.md#bounded-rebuttal-on-unresolved-material-disputes`
  only when Round 1 leaves an unresolved material contradiction.
- **The peer never writes to the repo.** Preserve its enforced write boundary on every launch and resume under
  `plugins/core/conduct/cross-agent-review.md` → "Write boundary and invocation". Tool policies and OS sandboxes are
  different mechanisms; name the one actually used. Read-only prompt wording alone is insufficient.
- **Blind own pass.** Finish your evidence-based pass before reading the peer's work; this preserves an independent comparison.

## When not to use

- Code, branch, or plan review whose top-level workflow already ran the selected peer on this scope under
  `plugins/core/conduct/cross-agent-review.md` — reuse that pass instead of paying for it twice. An explicit request
  for a different peer or a fresh independent pass still applies.
- Arguing both sides of a single claim inside one harness — that is `devkit-dialectic`, no second CLI involved.
- Trivial or already-verified work. Say so if asked; run it anyway when the user insists.
