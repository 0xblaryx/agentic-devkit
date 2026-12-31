# Surgical Changes

Keep every diff line tied to the user's request. Touch adjacent code only when the requested change depends on it.

## The test

Evaluate both **mechanism necessity** (before editing and before handoff, even on small tasks below any size trigger)
and **line scope**:

- **Direct-path comparison (whole mechanism):** *Trace the real caller and sketch the direct path using data and
  behavior it already owns. What required case, invariant, or maintenance constraint would that path miss, and what
  evidence warrants the extra mechanism?* Compare whole responsibilities (including the tests they alone demand) rather
  than justifying each branch locally or deleting shared helpers that keep consumers consistent. Keeping the original is
  valid when the direct path misses a named requirement or invariant.
- **Line scope:** For each changed line, you must be able to answer: *which user request, plan task, or bug report does
  this line implement?* If the answer is "while I was here" or "cleanup", revert it.

## Allowed edits

- Lines that implement the requested change.
- Imports, types, or callers that *your* change made stale (orphans you created).
- Tests covering the new behaviour.

## Keep the diff focused

- Limit edits to requested behavior and the smallest dependent changes. Leave unrelated code and its style as-is.
- Preserve existing quote style, brace style, trailing commas, import ordering, indentation, and whitespace unless the linter flags them.
- Add type hints, docstrings, and comments only to code the requested change requires you to modify.
- Keep error messages, log lines, and variable names outside the changed region intact.
- Keep renames within the scope of the requested change.
- Surface pre-existing dead code, commented-out blocks, and unused helpers to the user for a separate decision.
- Reformat only the code required by the change.

## Match the existing style

Match the conventions of the file you are editing, even when they conflict with your personal preference or with a different file in the same repo.

- Same quote style, same brace placement, same import ordering as surrounding code.
- Same naming convention (snake_case vs camelCase) as the enclosing module.
- Same error-handling pattern (exceptions vs result types vs sentinel values) as the surrounding layer.
- Match the abstraction level of sibling code: keep free-function files functional and class-based files class-based.

If you believe the existing style is wrong, explain that in chat and keep it out of an unrelated diff.

## Orphans you created

When your edit removes the last call to a function, the last import of a symbol, or the last reference to a constant, delete the orphan in the same diff. This is cleanup *of your own change*, not drive-by refactoring.

Limit orphan cleanup to items created by your change. Flag pre-existing orphans to the user as out of scope.

## No unrequested backward compatibility

Default to a clean cutover. When renaming or replacing keys, config/env names, symbols, routes, schemas, or internal contracts you control, update every caller, config, test, and doc in the same change and delete all old names and paths.

- Do not add fallback reads, dual-key lookups, compatibility aliases, deprecated re-exports, legacy branches, or translation shims "just in case".
- When you update the deployment config and live target atomically (no concurrent old instances or uncoupled rollback reading the same config), replace the old names there too rather than carrying a fallback in code.
- Keep a backward-compatibility path only when the user explicitly requests it or when a concrete consumer cannot be migrated atomically (for example: external API clients, already-shipped mobile/desktop binaries, persisted in-flight jobs/events/data, or a rolling, staged, blue-green, or uncoupled-rollback deployment).
- For every compatibility path kept without an explicit user request, state the non-atomic consumer, the concrete failure without the shim, and the removal condition in your summary or plan. Never retain legacy code silently or by default.

## How to surface findings without acting on them

When you notice unrelated issues during a task — dead code, bad names, missing tests, subtle bugs — list them in the chat summary and let the user decide whether to open a follow-up task.

## Upfront sketch & divergence check

Apply [The test](#the-test) (direct-path comparison) first, then before a non-trivial implementation freeze a short
inline sketch (not a standalone plan file):

- **Contract & exclusions:** the observable promise and explicit non-goals.
- **Caller & direct path:** the real caller, the existing state owner, the direct path using data/behavior already
  owned, and the likely touched files.
- **Size & structure expectation:** broad **main** and **test** addition ranges anchored to 1–2 comparable feature or fix
  commits (never a raw last-N median skewed by releases or docs; when no comparable commit exists, anchor to a sibling
  path or the direct sketch), plus whether any new lock, queue/channel, state owner, or production test hook is expected.

At handoff and after each repair batch, check cumulative additions and deletions from the fixed base with explicit
estimates preserved across repairs (passing task paths in dirty worktrees):

```bash
"$DEVKIT_HOME/bin/devkit-diff-budget" --base <fixed-sha> --est-main <N> --est-test <M> [--prev-main <P> --prev-test <Q>] [-- <paths...>]
```

Keep **main** and **test** counts separate (if the CLI is unavailable, include tracked `git diff --numstat` plus
non-ignored untracked task files), exclude generated/vendor/lockfiles and unrelated work, never penalize net deletions,
and distinguish **unchecked** (no estimates/priors passed) from **passed**. Note that `--prev-main`/`--prev-test`
compares against the prior round's counts rather than persisting multi-round state; the writer tracks whether two
consecutive repair rounds are expanding.

Treat these **pilot heuristics** as investigation triggers — never as hard LOC caps:

- Main additions exceed ~2× the upper estimate with meaningful absolute excess (e.g., >100 lines).
- Test additions independently exceed ~2× the test upper estimate or disproportionately dwarf main additions.
- A repair batch expands the diff significantly over the prior round (`--prev-main`/`--prev-test`, e.g., >1.5×), or the
  writer records a second consecutive expanding repair round.
- Advisory syntax hints flag an unbudgeted lock, queue/channel, or production test hook; treat hits as hints only (never
  require a reset solely for a token) — the reviewer/adjudicator decides whether state ownership actually changed.

When a trigger fires, run a **Design Reset** instead of golfing lines, weakening tests, or splitting overlapping PRs:

1. Name which added obligation caused the excess.
2. State what concrete user failure returns if the added mechanism disappears.
3. Ask: *knowing the root cause now, what is the simplest ownership sketch from the original base?* Remove, separate, or
   explicitly justify the mechanism before continuing.

## Why this matters

Bundled "improvements" hide the intentional change inside noise, defeat code review, and break `git blame`. A surgical diff is reviewable in seconds; a 200-line cleanup PR labelled "fix bug" is not.
