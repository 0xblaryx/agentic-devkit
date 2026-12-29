# agentic-devkit

A model-agnostic toolkit for AI-assisted product development. One **global clone** supplies skills, coding rules,
hooks, and stack-specific agents to Claude Code, Cursor, Codex, Grok, and Antigravity (`agy`). Each project selects the plugins it needs.
The same clone also provides a local development project manager with a CLI, dashboard, and optional MCP server.

## Quick Start

Install the toolkit once per machine. `devkit-install` uses `~/.local/share/agentic-devkit` as the shared clone location;
the path does not require running Claude Code. It installs the universal core skills and native subagents into Cursor,
Claude Code, and Codex where supported. Cursor receives `~/.cursor/skills/`, `~/.cursor/agents/`, an always-on
skill-selection rule, and native hooks for session updates, edit gates, and prompt feedback. In Cursor Agent, invoke a
skill by its frontmatter name (for example, `/devkit-coder`). Claude keeps its short slash commands and `Senior`
output style; Codex invokes skills by frontmatter name (for example, `$devkit-coder`).

```bash
git clone https://github.com/0xblaryx/agentic-devkit.git ~/.local/share/agentic-devkit
~/.local/share/agentic-devkit/bin/devkit-install
```

Per project, declare the stack in `.devkit/toolkit.json` and generate the adapters for the agents you use:

```bash
cd my-project
~/.local/share/agentic-devkit/bin/devkit-resolve --init          # write .devkit/toolkit.json
~/.local/share/agentic-devkit/bin/devkit-resolve --preset=laravel-only   # same, no prompts

~/.local/share/agentic-devkit/bin/devkit-install --cursor         # .cursor/ rules + skills + agents + hooks + MCP
~/.local/share/agentic-devkit/bin/devkit-install --codex          # .codex/ resolved skills + AGENTS.md
~/.local/share/agentic-devkit/bin/devkit-install --claude         # .claude/ stack subagents, hooks, .mcp.json
~/.local/share/agentic-devkit/bin/devkit-install --grok           # Grok native gates + Claude-compatible project stack
~/.local/share/agentic-devkit/bin/devkit-install --agy            # .agents/ rules + skills + hooks + MCP
```

Cursor uses the same core skill bodies as the other agents. Its project adapter links only the selected stack skills,
emits stack subagents, and writes project rules, MCP configuration, and hooks. Re-run it when `.devkit/toolkit.json` or
plugin infrastructure changes; skill edits flow through the links. For Claude Code, the core skills + `devkit` router are already global after `devkit-install`; the per-project
`--claude` run is only needed when a stack ships subagents, hooks, or MCP servers. Use `/nontech` to rewrite
technical findings for managers or other non-technical readers without exposing codebase internals.

Core workflows cover implementation, code and business-logic review, browser QA, verification, estimation, and
commit/push wrapup. Stack plugins add framework-specific conventions without putting every stack's rules into an
agent's context. See [Available Plugins](#available-plugins) and [How It Works](#how-it-works).

Ask to learn from the current session or prior project sessions to use the [learning workflow](plugins/core/skills/learn/SKILL.md).
History collection uses a read-only miner, indexes only successfully processed transcript changes, and keeps proposals
in private local state. The parent qualifies proposals, separates personal preferences from project guidance, and asks
for approval before saving instructions. Collection during unfinished work returns to that task; learning installs no
automatic stop hook. See the [history workflow](plugins/core/skills/learn/references/history.md) for source selection and retry commands.

Use `/quota` in Claude Code or `$devkit-quota` in Codex to choose when to use a manual Codex reset. The
[quota workflow](plugins/core/skills/quota/SKILL.md) refreshes account limits, credits, up to 180 days of public reset
history and recent usage patterns. It compares changing reset frequency with long-term baselines, then gives probability
scenarios and a dated recommendation without redeeming anything.

Use `/demo` in Claude Code or `$devkit-demo` in Codex to present completed work as a portable HTML gallery
of real screenshots. The [demo workflow](plugins/core/skills/demo/SKILL.md) opens the report in a sibling
agterm panel in the same session, keeping the conversation visible; outside agterm it uses a browser.

Use `/lunaqa <scope>` in Claude Code or `$devkit-lunaqa <scope>` in Codex for exhaustive local browser QA with many
executor lanes on the newest available Luna, functional and visual coverage, and Luna rechecks. Each pass resolves
the model from Codex's catalog for all workers; the invoking agent keeps its current model and owns planning and
the final verdict. Releases need no skill edits. Explicit pass mode and environment
override the defaults. The [Luna preset](plugins/core/skills/lunaqa/SKILL.md) reuses
[devkit-browser](plugins/core/skills/browser/SKILL.md); ordinary browser QA retains its existing routing.

## Catalog maintenance and session recovery

Use `devkit-skill-creator` for an explicitly requested catalog audit or cleanup. Its
[catalog audit](plugins/core/skills/skill-creator/references/catalog-audit.md) reads a saved discovery snapshot,
reports provenance and metadata problems, and keeps usage assumptions separate from retirement decisions.

Use `bin/devkit-session` to recover bounded evidence from a selected Claude, Codex, Cursor or Grok session:

```bash
~/.local/share/agentic-devkit/bin/devkit-session codex list --project=/path/to/project
~/.local/share/agentic-devkit/bin/devkit-session cursor show <session-id> --project=/path/to/project
```

The helper never executes or resumes historical commands. Follow the [recovery workflow](howto/session-recovery.md)
to reconcile its handoff with the current checkout and authorization before continuing. Existing babysit supervision
uses [finite monitoring budgets](plugins/core/conduct/agterm.md#observe-workers-and-collect-decisions), deterministic
checks where possible, and model inspection for signals that need judgment.

## Local Projects

`bin/devkit-projects` starts configured services, waits for readiness, and gives agents a known URL to open. Put
machine-specific definitions in this repository's **Git-ignored** `projects.json`; copy
[`examples/projects.example.json`](examples/projects.example.json) to begin. Application secrets stay in each
project's `.env`.

```bash
~/.local/share/agentic-devkit/bin/devkit-projects status
~/.local/share/agentic-devkit/bin/devkit-projects start my-app
~/.local/share/agentic-devkit/bin/devkit-projects ui
```

The dashboard runs on `http://127.0.0.1:41790`. It shows service checks and logs, starts and stops projects,
switches configured `.env` profiles, and identifies port conflicts. After confirmation it can stop an eligible
same-user process occupying a configured port. A project's Git worktrees appear under its card automatically; the
manager assigns reusable port slots and lets you start, stop, open, inspect, or remove eligible worktrees. Project
variants and worktree service templates are configured once per parent project, not once per checkout.

Register the optional stdio MCP server to give Claude Code, Codex, or Cursor project status, start/stop, logs,
profile selection, and worktree actions. The CLI offers the same serving flow when MCP is unavailable. See
[Local projects](docs/runbooks/local-projects.md) for configuration, MCP registration, local-domain setup, and
process/worktree safeguards.

Use the returned project `links` as browser origins. Loopback addresses in service checks are manager health probes;
they are not browser URLs. For Herd worktrees, configure links and application origins with the project's `.test`
host and assigned port so browser cookies and CORS stay on the managed origin.

## Resolver CLI

- List resolved plugin names.

```bash
~/.local/share/agentic-devkit/bin/devkit-resolve
```

- Create `.devkit/toolkit.json` interactively.

```bash
~/.local/share/agentic-devkit/bin/devkit-resolve --init
```

- Check every `toolkit.json` and `plugin.json` against `schemas/`, then show the resolved set. Targeted validation over the draft-07 subset those schemas use, not full JSON Schema conformance.

```bash
~/.local/share/agentic-devkit/bin/devkit-resolve --validate
```

- List resolved plugin directories.

```bash
~/.local/share/agentic-devkit/bin/devkit-resolve --dirs
```

- Generate tool-specific config.

```bash
~/.local/share/agentic-devkit/bin/devkit-resolve --adapter=...
```

Supported adapters: `claude`, `cursor`, `codex`, `grok`, `agy`.

## Available Plugins

| Plugin            | Layer     | Description                                                                             | Dependencies        |
|-------------------|-----------|-----------------------------------------------------------------------------------------|---------------------|
| `devkit-core`     | core      | Cross-stack shared standards: workflow, git, spec/test-case process, review conventions | *(always enabled)*  |
| `devkit-frontend` | stack     | Tool-agnostic frontend architecture and generic CSS standards                           | core                |
| `devkit-laravel`  | framework | Laravel conventions: architecture, PHP, security, Inertia integration                   | core                |
| `devkit-nestjs`  | framework | NestJS architecture, security, data, jobs, testing, and review workflows               | core                |
| `devkit-express` | framework | Express APIs, authorization, queues, streams, and review workflows                     | core                |
| `devkit-drizzle` | stack     | Drizzle ORM, PostgreSQL transactions, schema, and migration safety                     | core                |
| `devkit-react`   | stack     | Shared React hooks, TanStack Query, and Zustand state                                   | core                |
| `devkit-react-native` | framework | React Native/Expo lifecycle, routing, security, builds, and review workflows       | core, react, frontend |
| `devkit-electron` | framework | Electron privileges, desktop lifecycle, packaging, updates, and review workflows     | core, frontend      |
| `devkit-nextjs`  | framework | Next.js App Router and React server/client boundaries                                  | core, frontend, react |
| `devkit-nuxt`     | framework | Nuxt conventions: SSR, data-fetching, TypeScript, BEM/SCSS workflows                    | core, frontend, vue |
| `devkit-vue`      | framework | Vue component, composable, and state organization conventions                           | core, frontend      |
| `devkit-inertia`  | framework | Inertia.js transport, page props contracts, and form/navigation behavior                | core                |
| `devkit-tailwind` | styling   | Tailwind CSS utility conventions and tokenization rules                                 | core                |
| `devkit-css`      | styling   | Modern CSS intelligence layer from css.dev                                              | core                |

## Example Stacks

### NestJS + Next.js + Tailwind

```json
{
  "version": 1,
  "enabled": ["devkit-nestjs", "devkit-nextjs", "devkit-tailwind"]
}
```

Resolves: `core, frontend, react, nestjs, nextjs, tailwind`.

### Express + Drizzle + Next.js + Expo + Electron

Use [examples/express-native-desktop.json](./examples/express-native-desktop.json) for a pnpm workspace with API, web/admin, mobile, and desktop apps:

```bash
bin/devkit-resolve --preset=express-native-desktop --project=/path/to/project
bin/devkit-install --claude --cursor --codex --grok --agy --project=/path/to/project
```

Express, React Native, and Electron mirror the architect, fast/deep/business-logic reviewer, and tester workflows. React and Drizzle provide shared conduct loaded by the owning layer. UI plugins reuse the shared design, reference-build, visual-guard, and motion workflows, resolving verification mechanics from the active runtime's conduct. Each plugin links upstream sources and requires the consuming project's installed versions and commands. See the [Laravel/Frontend coverage map](./howto/stack-coverage.md) for baseline obligations and their canonical owners.

### Laravel + Vue + Tailwind

```json
{
  "version": 1,
  "enabled": [
    "devkit-laravel",
    "devkit-vue",
    "devkit-inertia",
    "devkit-tailwind"
  ]
}
```

Resolves: `core, frontend, inertia, laravel, vue, tailwind` — plugins are ordered by layer, then alphabetically
within a layer, so a dependency is not necessarily listed before its dependent.

### Nuxt

```json
{
  "version": 1,
  "enabled": [
    "devkit-nuxt"
  ]
}
```

Resolves: `core, frontend, nuxt, vue`

### Laravel API only

```json
{
  "version": 1,
  "enabled": [
    "devkit-laravel"
  ]
}
```

Resolves: `core -> laravel`

## How It Works

1. Configure enabled plugins in `.devkit/toolkit.json` (or run `~/.local/share/agentic-devkit/bin/devkit-resolve --init`).
2. Resolver auto-includes `devkit-core` and transitive dependencies, validates the graph, and sorts by layer.
3. Adapter generation emits tool-specific files for the resolved set only.

| Adapter  | Generated files                                                                                                        |
|----------|------------------------------------------------------------------------------------------------------------------------|
| `claude` | `.claude/settings.json` (hooks), `.claude/agents/*.md` (stack subagents), `.claude/skills/devkit-*--*` symlinks (inline stack skills), `.mcp.json` — core skills + router are global |
| `cursor` | `.cursor/skills/<frontmatter-name>/`, `.cursor/agents/*.md`, compact conduct-index rules, MCP config, and hooks |
| `codex`  | `.codex/skills/devkit-*--*/` for non-core plugins and compact conduct indexes in `AGENTS.md`                     |
| `agy`    | `.agents/skills/<frontmatter-name>/`, `.agents/rules/devkit-*.md`, `.agents/mcp_config.json`, `.agents/hooks.json` |

Generated text (conduct paths in `.mdc` / `AGENTS.md`) references the global clone at `~/.local/share/agentic-devkit`, so
output is identical regardless of where the project lives on disk. Disabled plugins do not enter generated AI context.

`devkit-install` keeps only `devkit-core` skills globally for Codex, Cursor, and Antigravity (`agy`) and removes stale global non-core links.
Cursor skill links use each `SKILL.md` frontmatter `name`, because Cursor requires that name to match the folder.
Their project adapters link only resolved non-core skills, including transitive dependencies. `devkit-frontend` brings `devkit-css` into frontend projects; backend-only projects omit CSS unless explicitly enabled.
`css-expert` is the single registered CSS skill and loads only the task-matched specialist reference (`css-layout`,
`css-responsive`, `css-theme`, `css-animate`, `css-debug`, `css-audit`, `css-a11y`, or `css-refactor`) and catalog
references on demand. Behavior-only frontend work does not load CSS skills.
Generated `AGENTS.md` / `.mdc` rules point to one conduct index per
plugin and require scope-driven loading instead of listing the full conduct corpus. `bin/devkit-update` only pulls git
changes; whenever a toolkit upgrade adds, renames, or consolidates skills or generated agents (for example,
`docx`/`xlsx`/`pdf` → `devkit-office-docs`, `reviewer-logging` → `devkit-review`, `css-*` → `css-expert/references/`,
`pixel-guard` → `devkit-pixel-build`, `reviewer-motion` → `plugins/frontend/conduct/motion.md`, or stack `reviewer-fast`
→ stack `conduct/overview.md`), run `bin/devkit-install` again with the same `--profile`, re-run each consuming
project's adapter to prune retired symlinks and refresh copied agents (such as Claude/Grok `.claude/agents/*.md`), and
start a new agent session so every harness refreshes its skill catalog.

The global install also merges native Codex `PreToolUse` coder and comment gates into `~/.codex/config.toml`. Any
legacy `~/.codex/hooks.json` entries are migrated into that same file so Codex loads a single hook representation for
the global layer. On the first `apply_patch` edit in a session the coder gate blocks once and instructs Codex to load
`devkit-coder`, which pulls in the core and active-stack conduct before the edit is retried. Review and trust the hooks
with `/hooks` after installation or changes.

A read-only bind-mounted `config.toml` is accepted when its generated configuration is already current. If it is stale,
installation fails: update its `devkit-hooks` block from the owning host, then rerun `devkit-install`.

## Claude Code Setup

Core skills and the `devkit` stack-router are installed globally by `devkit-install` (symlinked into `~/.claude/skills/`),
so Claude Code auto-discovers them in every project. Core skills auto-match natively; the
`devkit` router reads `.devkit/toolkit.json` and loads the matching stack skill + conduct on demand from the global clone.

Run the per-project Claude adapter only when a stack ships subagents, hooks, or MCP servers:

```bash
~/.local/share/agentic-devkit/bin/devkit-install --claude --project=.
```

This emits `.claude/agents/*.md` (stack subagents), `.claude/settings.json` (plugin hooks), and `.mcp.json` — all
referencing the global clone. Re-run only when the enabled-plugin set or infra files change; skill/conduct edits
propagate live through the clone (kept current by the daily auto-update hook).

## Repository Layout

```text
plugins/              Convention-based plugin discovery (plugins/*/plugin.json)
  core/               skills/, conduct/, commands/ (authored Claude slash commands), hooks/, output-styles/
  frontend/
  laravel/
  nestjs/
  nextjs/
  nuxt/
  vue/
  inertia/
  tailwind/
  css/
bin/
  devkit-install      Global installer: core skills + router + subagents + slash commands + auto-update hook
  devkit-update       Timestamp-guarded `git pull --ff-only` for the global clone
  devkit-resolve      CLI: init/resolve/validate/adapter generation
  devkit-projects     Local project manager: status/start/stop/logs/profile/UI/MCP
project_manager/      Process, dashboard, and MCP implementation
adapters/
  _lib/resolve.sh     Shared resolution logic
  _lib/hooks.sh       Shared hook merge/translation helpers
  claude/generate
  cursor/generate
  codex/generate
schemas/              JSON schemas for toolkit and plugin manifests
examples/             Starter .devkit/toolkit.json presets
  projects.example.json  Generic local-project configuration
docs/runbooks/        Operational setup guides, including local projects
tests/                Shell test suite (`tests/run-all.sh`)
howto/                Developer guides (Russian)
```

## Extending the Toolkit

### Add a plugin

1. Create `plugins/<name>/plugin.json`.
2. Add skills at `plugins/<name>/skills/<skill>/SKILL.md`.
3. Add conduct docs at `plugins/<name>/conduct/*.md` (if applicable).
4. Verify in a consuming project with `~/.local/share/agentic-devkit/bin/devkit-resolve --validate`.

### Add a skill

Add `SKILL.md` under `plugins/<plugin>/skills/<skill-name>/`. Adapters pick it up on next generation.

### Add an adapter

See [adapters/README.md](adapters/README.md).

## Requirements

- `jq`
- `python3` (3.9+ for the local project manager)
- `bash` 3.2+
- Optional: `lsof` to identify and stop external processes occupying project ports from the dashboard
