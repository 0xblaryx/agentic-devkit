# CLAUDE.md

This file provides guidance to AI agents working with code in this repository.

## What This Repo Is

A model-agnostic **plugin toolkit** for AI-assisted product development. It ships plugins that bundle skills, conduct
docs, hooks, MCP/LSP configs, and shared coding standards. Installed as a single **global clone** at
`~/.local/share/agentic-devkit` (`DEVKIT_HOME`) via `bin/devkit-install`; consuming projects keep only a per-repo
`.devkit/toolkit.json` selecting their stack. Editing a skill in the clone propagates to every project (daily
auto-update via a SessionStart hook).

This is NOT an application project. It is a collection of Markdown-based skill definitions, JSON configs, shell scripts,
and standards docs.

## Repository Layout

```
plugins/                 All plugins (convention: plugins/*/plugin.json)
  core/                  Always-on shared standards (git, plan, test-case, review) + commands/ (Claude slash) + output-styles/
  frontend/              Generic frontend architecture + CSS
  laravel/               Laravel framework skills + conduct
  nestjs/                NestJS backend skills + conduct
  express/               Express API, jobs/streams, review and test skills + conduct
  drizzle/               Drizzle/PostgreSQL query and migration conduct
  react/                 Shared React, Query, and Zustand conduct for web/native
  react-native/          React Native/Expo architecture, review and test skills + conduct
  electron/              Electron security, packaging, review and test skills + conduct
  nextjs/                Next.js App Router and React conduct
  nuxt/                  Nuxt framework skills + conduct
  vue/                   Vue component/state conventions
  inertia/               Inertia.js transport rules
  tailwind/              Tailwind CSS conventions
  css/                   Vendored css.dev skills (unprefixed names; tracked in git, refreshed by hand)
  {core,laravel,nuxt}/hooks/  Per-plugin hook scripts merged into the harness by the adapters
bin/
  devkit-install           Global installer: core skills + devkit router + core subagents + slash commands + output styles + auto-update hook
  devkit-update            Timestamp-guarded `git pull --ff-only` for whichever clone contains it (SessionStart hook)
  devkit-resolve           CLI entry point for resolution and adapter generation (repeatable --project for multi-repo)
  devkit-diff-budget       Deterministic main/test diff-budget and structural-tripwire audit for surgical-changes.md
  devkit-cleanup-visual-loop.mjs  Prunes visual-regression loop artifacts
adapters/
  _lib/resolve.sh        Core resolution algorithm (bash + jq); multi-root union of enabled plugins
  _lib/hooks.sh          Shared hook merging + event translation (DRY adapter pattern)
  _lib/claude_agents.sh  Shared Claude/Cursor subagent generation (used by both adapters + devkit-install)
  _lib/mcp.sh            Shared MCP server merging
  claude/generate        Claude Code adapter (slim: per-project stack subagents, inline stack skill symlinks under
                         .claude/skills/, hooks, MCP — core is global)
  cursor/generate        Cursor IDE and CLI adapter
  codex/generate         OpenAI Codex adapter
schemas/                 JSON schemas for toolkit.json and plugin.json
examples/                Example .devkit/toolkit.json files
howto/                   Developer guides (mostly Russian; a few English)
tests/                   Shell test suite — see "Pre-push checks" below
```

## Key Conventions

### Plugins

- Each plugin is a directory under `plugins/` with a `plugin.json` manifest.
- Discovery is convention-based: any `plugins/*/plugin.json` is a plugin.
- Plugin names use the `devkit-` prefix (e.g. `devkit-laravel`).
- Directory names match the technology (e.g. `laravel/`, not `backend/`).

### Skills

- Each skill lives in `plugins/<plugin>/skills/<skill-name>/SKILL.md`.
- SKILL.md has YAML frontmatter (`name`, `description`) followed by the prompt body.
- Skill names use the `devkit-` prefix in frontmatter. `ralphex` is a trigger token in the prompt
  (`plugins/core/hooks/skill-eval.txt`), never a name prefix. Exceptions: a skill whose short name is unambiguous and
  user-facing may drop the prefix so Codex reaches it as `$<name>` (currently `wrapup`); and the nine `css-*` skills,
  vendored wholesale from css.dev, which would be renamed back on the next vendor refresh. Renaming an existing skill's
  frontmatter name is a breaking migration — hooks, `skill-eval.txt`, generated subagents, and conduct references all key
  on it.
- Keep shared skills (git, plan-creator, plan-reviewer, etc.) canonical in `core/`; reference them from other plugins.
- Stack-specific skills live in their owning plugin.
- New user-facing skill slugs are one word. Keep the directory slug and generated slash command identical (`nontech` → `/nontech`). Preserve existing multi-word skill slugs until their migration is explicitly requested.

### Slash commands

- `bin/devkit-install` links only hand-authored commands from `plugins/core/commands/<name>.md` (currently `/wrapup`) and removes legacy devkit-generated short command aliases so `~/.claude/commands/` does not duplicate `~/.claude/skills/`.
- Author a command only when it needs its own wording, `argument-hint`, or arguments contract.
- Files already in `~/.claude/commands/` are never overwritten or deleted unless devkit wrote them; the installer names what it kept.
- Codex has no custom-command directory — there a skill is invoked as `$<frontmatter-name>`.
- Cursor invokes skills as `/<frontmatter-name>`; its installed skill folder must match that frontmatter name.

### Dual registration of core subagent skills

A core skill with `claudeSubagent: true` is registered **both** as `~/.claude/skills/devkit-core--<n>` and as
`~/.claude/agents/<name>.md`. That is deliberate, and it is why `adapters/claude/generate`'s "isolation skills must NOT
also be registered as skills" rule applies to stack skills only.

The Cursor adapter registers the same core and stack workflows as skills and native `~/.cursor/agents/` or
`.cursor/agents/` subagents. Read-only source tool lists become Cursor `readonly: true`; Claude-only `tools:` metadata
is omitted. A skill whose shell commands write state (`devkit-verify`) sets `cursorReadonly: false`, because Cursor's
read-only mode also blocks state-changing shell commands.

The two entry points are not duplicates of one capability:

- The subagent runs isolated, on the tools its `claudeSubagentTools` names, and returns findings.
- The skill runs inline, with the caller's tools and the caller's turns.

`plan-reviewer` is the clearest case: its subagent has no write tool, and its workflow requires user turns a subagent
cannot take ("ask the user" when the plan type is unclear, Step 6's interactive clarification, and "do not write to the
file until the user confirms"). Only the skill can run the review-and-apply loop. Removing either registration for that
skill needs a write tool and a parent relay protocol for the subagent's questions first.

Consequence to keep in mind: invoking `Skill(devkit-core--<n>)` runs the inline path. Use the subagent (`~/.claude/agents/<name>.md`) when isolation is the point.

### Conduct

- Each plugin may have a `conduct/` directory with Markdown standards docs.
- Conduct is the canonical source of truth; skills summarize and enforce conduct.
- Cross-plugin references use relative paths (e.g. `../../vue/conduct/overview.md`).
- **Conduct docs are loaded progressively.** Enabling a plugin makes its rules eligible; it does not make every document
  mandatory context. Skills follow `plugins/core/conduct/conduct-loading.md`: start from the target and plugin
  `overview.md`, then open only documents required by the touched layers and risks. Scope standards audits to the
  explicitly requested rule families.

### Plugin Manifests

- `layer` determines loading order: `core` -> `stack` -> `framework` -> `styling`.
- `dependencies` are auto-resolved transitively.
- `defaultEnabled: true` only for `devkit-core`.
- `paths` object groups resource locations.

### Resolution

- Project declares enabled plugins in `.devkit/toolkit.json`.
- `devkit-core` is always included.
- Transitive dependencies are auto-included.
- Disabled plugins are excluded from all generated context.

## Writing Skills, Conduct, and Rules

The audience is an LLM. Optimise for signal density — every line spends context.

### Structure

- **Lead with the directive.** Sentence one of every section/bullet names the concrete action to take. Reasoning follows only when non-obvious.
- **One rule per line.** Use bullets for unordered rules, numbered lists for ordered steps, tables for 3+ structured fields (commands, contracts, mappings).
- **Imperative voice.** `Cite section numbers.` — not `Section numbers should be cited.`
- **Give the next action.** Prefer affirmative workflow instructions: `Assign each connected flow to one executor.`
  Specify the action, scope, completion condition and applicable exception. Preserve obligations and routing when
  rewording. Keep explicit prohibitions for security, credentials, destructive actions, ownership and authorisation
  boundaries when needed; pair them with the permitted action or escalation path.
  This is a clarity default, not a claim that one phrasing wins on every model or task. See
  [Claude prompting guidance](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices#control-the-format-of-responses) and
  [OpenAI reasoning guidance](https://developers.openai.com/api/docs/guides/reasoning-best-practices#how-to-prompt-reasoning-models-effectively).
- **Cite canonical rules.** Reference `§7.5` or `path/to/file.md:42` and let the reader follow the source.
- **Code blocks for exact shapes.** File paths, command names, config snippets, recipe names — anything that must match verbatim.
- **Start with the rule.** Use headings for navigation and spend body text on actions, conditions and necessary rationale.

### Frontmatter (skills)

- `name`: kebab-case, prefixed `devkit-…` (see the naming exceptions above).
- `description`: this is the trigger an LLM matches against — be specific about *when* to invoke. `bootstrap or audit a project's Docker deployment` beats `Docker helper`. Include the inputs/outputs and the situations that skip the skill.
- A description carries exactly three things: **what** the skill does, **when** to invoke it (trigger phrases, in every
  language the team uses), and **how it differs** from a sibling skill that could be picked instead. Mechanics, output
  formats, post-activation behaviour and conduct citations go in the body — they cost nothing until the skill is
  selected, and every catalog entry is injected into *every* request under a hard platform cap.
- Trigger lists state the rule and 3-4 representative phrases. Paraphrases of a phrase already listed are dead weight.
- `tests/context-efficiency.sh` enforces this: a per-skill cap, a required trigger clause, no conduct paths, and a
  budget over the whole surface (skills + generated commands + generated subagents).
- Write a long description as a `>-` folded scalar and wrap on whitespace only. A line break inside a hyphenated
  token folds to `devkit- reviewer-deep` — a sibling name that resolves to nothing, so the redirect silently dies.

### Skill vs conduct division

- **Conduct = canonical rules.** Long-form, numbered sections, exhaustive. The source of truth.
- **Skill = workflow.** Short, action-oriented. Tells the agent *what to do, in what order, citing which conduct sections.* Link to canonical rules.
- One skill = one workflow. If two skills overlap, one delegates to the other.

### Anti-patterns (don't do this)

- Hedging language (`usually`, `might want to`, `consider`, `it's a good idea to`) when the rule is actually mandatory. State the rule; mark genuine exceptions with `unless …`.
- Vague nouns (`approach`, `strategy`, `framework`, `proper handling`) without concrete content. Replace with the specific verb + object.
- Multi-clause sentences when two short sentences are clearer.
- Examples that restate the rule. Use examples only for ambiguity — and prefer a right/wrong pair over prose.
- Project-specific codenames, hostnames, brand names, or org-specific port numbers. This toolkit is project-agnostic.
- "As mentioned above." Restate the noun or cite the section.
- Duplicating conduct content in a skill, or vice versa.

### When to add vs edit

- A new rule belongs in **conduct**. Add it to the owning plugin's `overview.md` routing when agents must discover it;
  change a skill only when its workflow or routing triggers change.
- When a rule can be enforced mechanically, back it with a hook or test (`plugins/core/hooks/`, `tests/`) instead of
  more prose. A rule only in prose is advice.
- Before adding a new section, grep for the topic — extend the existing section instead of opening a parallel one.

## Common Commands

```bash
# One-time global install (core skills + devkit router + core subagents + auto-update hook)
bin/devkit-install

# Deploy a change to sessions: push, then pull the global clone.
# devkit-update resolves DEVKIT_HOME from its own location, so the bare command
# run inside a dev checkout updates that checkout and reports "global up to
# date" while the real clone stays behind. Always call it by absolute path.
git push
~/.local/share/agentic-devkit/bin/devkit-update

# Resolve plugins for a project (repeat --project for a multi-repo backend+frontend project)
bin/devkit-resolve --validate
bin/devkit-resolve --preset=<examples-name>       # non-interactive --init
bin/devkit-resolve --enable=devkit-a,devkit-b     # non-interactive --init from an explicit list
bin/devkit-resolve --dirs --project=<backend> --project=<frontend>

# Per-project adapter generation (stack infra; core/router are already global)
bin/devkit-install --claude --project=.    # or: bin/devkit-resolve --adapter=claude
bin/devkit-install --cursor --project=.
bin/devkit-install --codex --project=.
bin/devkit-install --grok --project=.
bin/devkit-install --agy --project=.
bin/devkit-install --qwen --project=.

```

## Pre-push checks

Choose checks for the entire outgoing diff.

- For changes confined to a skill, its references, scripts, or tests, run the affected checks (e.g. `bash tests/babysit-skill.sh`). If no test covers the change, verify the affected behavior directly.
- For documentation-only edits, check the changed instructions and run any relevant documentation checks.
- Run `tests/run-all.sh` when the diff touches shared infrastructure such as hooks, adapters, installation, plugin resolution, or the shared test runner.

## Agentic-devkit deployment

When asked to `deploy` agentic-devkit, deliver the pushed revision to all of these targets (`git pull --ff-only origin master` then `bash bin/devkit-install` on remote clones):

- This Mac's global clone (`~/.local/share/agentic-devkit`, running `bin/devkit-install` to refresh Claude, Codex, Cursor, Grok, and Antigravity `agy`);
- Every Firebat Incus development container named `dev-*`, as user `dev` at `/home/dev/.local/share/agentic-devkit`;
- Firebat Docker container `hephaestus`, as user `hermes` at `/opt/data/.local/share/agentic-devkit` (`HOME=/opt/data`);
- Ugoos Docker container `domovoy-dev`, as user `dev` at `/home/dev/.local/share/agentic-devkit` (symlink to `/projects/agentic-devkit`; Ugoos Codex hooks stay in host-side `/home/dev/.codex/config.toml`).

Never install to the Firebat or Ugoos host account, or to any other Docker service container, unless explicitly named.

## Adding a New Plugin

1. Create `plugins/<name>/plugin.json` with the standard schema.
2. Add skills at `plugins/<name>/skills/<skill>/SKILL.md`.
3. Add conduct docs at `plugins/<name>/conduct/*.md`.
4. No registry edits needed -- discovery is automatic.

## Adding a New Skill

Create `plugins/<plugin>/skills/<skill-name>/SKILL.md` with frontmatter. The adapters pick it up on next run.
