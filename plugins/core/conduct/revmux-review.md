# revmux Review Delegation

`revmux` is an external supervised multi-agent review engine with a Go binary and upstream agent skills. Devkit routes
to the upstream skill so the workflow follows its installed version.

## Trigger — manual only

- Load only when the user names revmux as the **engine** to review with: "revmux this branch", "run revmux",
  "review it with revmux", "прогони ревмакс по ветке".
- **A review whose subject is revmux is not a trigger.** "review the revmux integration" routes by
  [review-routing.md](./review-routing.md) like any other target. Do not treat phrases that already mean something else
  here — "subagent review", "parallel review" — as revmux requests.
- **Never self-invoke.** No devkit reviewer, orchestrator, or specialist may reach for revmux on its own judgement — not
  for a large diff, not for a risky one, not as a pre-merge gate. One run spawns four or more model subprocesses and
  takes 3–15 minutes.
- Activate the upstream skill and follow its `SKILL.md`. Use `Skill(revmux:revmux)` on Claude Code or the `revmux` skill
  from the installed RevMux plugin on Codex. Use upstream preflight, task-round, launch, and presentation mechanics.

## Install

| piece | command |
|---|---|
| binary | `brew install --cask umputun/apps/revmux` |
| Claude Code skill | `claude plugin marketplace add umputun/revmux` then `claude plugin install revmux@revmux` |
| Codex skill | `codex plugin marketplace add umputun/revmux` then `codex plugin add revmux@revmux` |
| Antigravity skill (when using RevMux from `agy`) | `agy plugin install https://github.com/umputun/revmux` |

Use one skill installation per harness. On upgrade, check the installed binary and each selected harness's effective
plugin copy. Run the installed skill's preflight with the intended profile.

The profile decides which model CLIs must exist: `comprehensive`, `focused`, `final`, `grill-me`, `triage`, `expert` and
`codex-led` need both `claude` and `codex`; `claude-only` and `codex-only` need one. The upstream skill's own preflight
step checks this — pass it the profile that will actually run.

## Profile selection

Default to `codex-led` when the operator wants codex to carry the review volume and claude to adjudicate it. Resolve Sol
under [runtime model routing](./model-routing.md) and regenerate the profile below before each run. Set it in
`~/.config/revmux/config` with `profile = codex-led`; per-run, pass `--profile=codex-led`.

| agent | lenses | executor |
|---|---|---|
| `claude-bugs+impl` | bugs, impl | `claude/opus:high` |
| `codex-arch+quality` | architecture, quality | `codex/<resolved Sol>:high` |
| `codex-docs+tests` | docs, tests, comments | `codex/<resolved Sol>:high` |
| `codex-adversarial` | adversarial | `codex/<resolved Sol>:high` |
| synthesis, verify | — | `claude/opus:high` |

- Keep both stages on claude. Verify is the only stage that opens the cited code and can return `rejected` or
  `immaterial`; synthesis is forbidden from judging truth, so a codex-heavy roster is safe only while verify is claude.
- Declare `stages:` explicitly. Both stages otherwise inherit the profile's top-level `model:`, which silently moves
  adjudication to codex and inverts the design.
- Keep one claude roster agent on `bugs`+`impl`. Verify cannot raise a finding no roster agent made, so a defect every
  codex agent misses is lost without it.
- Assign complementary lenses across the two executors. Corroboration already crosses those lenses; reserve full
  duplication for the paid `expert` and `grill-me` profiles.
- Expect roughly half the claude spend of `comprehensive`, not three quarters: synthesis and verify stay on claude and
  verify fans out to `--verify-groups` (6 by default).

Recreate the profile on another machine — generate the body, never paste it, so it matches the installed revmux:

```bash
sol_model=$(python3 "$DEVKIT_HOME/bin/devkit-model" sol --effort high < /dev/null) || exit 1
revmux --dump-defaults=/tmp/revmux-defaults
mkdir -p ~/.config/revmux/prompts/profiles
{ printf '%s\n' '---' \
    'description: codex carries architecture+quality, docs+tests and adversarial; claude keeps bugs+impl and owns synthesis and verify' \
    "model: codex/$sol_model:high" \
    'agents:' \
    '  - {name: claude-bugs+impl,   lenses: [bugs, impl],            model: claude/opus:high, color: cyan}' \
    '  - {name: codex-arch+quality, lenses: [architecture, quality],                          color: magenta}' \
    '  - {name: codex-docs+tests,   lenses: [docs, tests, comments],                          color: green}' \
    '  - {name: codex-adversarial,  lenses: [adversarial],                                    color: yellow}' \
    'stages:' \
    '  synthesis: claude/opus:high' \
    '  verify: claude/opus:high' \
    '---'
  awk 'f{print} /^---$/{c++; if (c==2) f=1}' /tmp/revmux-defaults/prompts/profiles/comprehensive.md
} > ~/.config/revmux/prompts/profiles/codex-led.md
revmux config --task <any-task>   # confirm the roster and both stage executors resolved
```

Prompt-tree resolution is per file: `./.revmux/`, then `~/.config/revmux/`, then revmux's embedded defaults. devkit's
clone is not on that path, so a profile devkit recommends still has to be written into `~/.config/revmux/`.

- Regenerate `codex-led` before every run to refresh the model and revmux prompt body. Its body is a frozen copy of that release's `comprehensive.md`;
  built-in profiles pick up a changed panel prompt on upgrade and a user profile does not.
- Expect `~/.config/revmux/config` to stop tracking upstream once a line in it is uncommented — `--init` replaces a
  comment-only file and leaves a customized one alone, so knobs added later never appear there.

## Relationship to the devkit reviewers

- revmux **replaces** the devkit reviewer fan-out for that pass. It is not an extra axis stacked onto
  `devkit-reviewer-deep`. Run one or the other for a given scope unless the user asks for both.
- **Skip the `cross-agent-review.md` peer cross-check only when the report shows the selected peer actually ran.**
  Match `sources.agents` to that executor with `degraded: false`: it already contributed to synthesis and verification.
  A different executor, a configured roster entry or a degraded source does not close the gate. Otherwise run the
  selected peer cross-check when its gate holds and tag merged findings `(via <peer>)`.
- Without the trigger token, code review stays with `devkit-reviewer-deep` + `devkit-reviewer-business-logic` and plan
  review with `devkit-plan-reviewer` — see [review-routing.md](./review-routing.md).
- revmux reviews any subject its round points at, a plan or design document included. That does not make it the plan
  route: `docs/plans/**` still goes to `devkit-plan-reviewer` unless the user wrote `revmux`.

## Reading and presenting the report

- The upstream skill's `references/present.md` owns the shape of the turn. Follow it.
- When the user asks for the devkit format, or the report feeds a devkit completion gate, map severities into
  [review-findings-format.md](./review-findings-format.md): `critical` → Blocking, `major` → Blocking or Significant by
  its impact adjudication, `minor` → Minor. Keep `immaterial`, `pre_existing` and `open_questions` out of the buckets
  and out of the count.
- Exit `1` means findings were reported — a normal outcome, never a failure. `0` none, `2` tool error.
- `sources.degraded` non-empty means the pass is partial: it cannot satisfy a review completion gate. Lead with that and
  re-run the missing source before deciding anything else.
- Reviewers never repair. A revmux report authorizes edits only on an explicit fix request, and the repair workflow
  activates the coder skill exactly as `review-findings-format.md` requires.

## Project calibration and trust

- `./.revmux/profile.md` is the repository's review standard — what the software is, what a real failure looks like,
  the reporting bar. Write it only with the user's explicit yes, never on a tree that is not theirs.
- `.revmux/` is executable configuration: a checked-in lens becomes instructions a headless agent with a shell runs.
  Read it before reviewing a tree you do not own, or run from outside it with explicit `--workdir`, `--tasks-dir` and
  `--config-dir`.
- Carry explicit `--tasks-dir` and `--config-dir` flags through every command and helper that accepts them, including
  preflight, round preparation, launch, stats and cleanup. Resolve `paths.tasks_dir` from `revmux config` under those flags.
- Before reviewing in a task-created linked worktree, resolve the archive's physical path and check whether it lies
  inside that worktree. Run from the owning checkout with `--workdir <worktree>` when its archive should survive
  worktree cleanup. Untracked `.revmux/` overrides are not copied into a linked worktree; verify the resolved configuration.
  If a completed run's archive is inside a worktree due for removal, explain the conflict and agree how to preserve it
  before cleanup; do not silently delete the archive or copy it outside the authorized tree.
- Rounds stack under one task. A re-review after fixes opens a new round on the same task; revmux injects the prior
  rounds itself, so never paste earlier findings into the new scope.
