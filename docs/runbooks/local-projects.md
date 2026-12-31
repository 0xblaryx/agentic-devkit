# Local projects

`bin/devkit-projects` runs configured development services and exposes the same actions through a local dashboard and an optional MCP server. It uses Python 3.9+ and the standard library. Keep one canonical machine registry at `~/.config/agentic-devkit/projects.json` (or `$XDG_CONFIG_HOME/agentic-devkit/projects.json`) so the dashboard, MCP workers, worktrees, and dev-server gates always read the same file regardless of which clone launched them. Copy `examples/projects.example.json` there to start. Resolution order is `--config` / `DEVKIT_PROJECTS_CONFIG` > `~/.config/agentic-devkit/projects.json` > clone-root `projects.json` (Git-ignored). Run `bin/devkit-install --doctor` to verify there is no `projects.json` split-brain or cross-agent skill drift. Only the generic example belongs in Git.

The dashboard and MCP server reread `projects.json` and discover Git worktrees on each request. Refreshing the dashboard shows new worktrees without restarting it.

On a Mac explicitly using this manager as the canonical local setup, add top-level `"canonical_dev_servers": true` to the ignored config. `bin/devkit-install` registers a PreToolUse guard for Claude, Codex and Cursor; the Cursor project adapter also installs it. The installer pins `DEVKIT_PROJECTS_CONFIG` when provided, otherwise `~/.config/agentic-devkit/projects.json` when present, otherwise clone-root `projects.json`, resolving symlinks to one shared file. Valid explicit opt-in adds `--require-config`. When that registry is missing, corrupt or invalid, global install preserves the prior Claude gate's requirement; the project Cursor adapter preserves its current project Cursor gate's requirement. A different registry never inherits it. Without remembered opt-in, config errors allow normal project commands. Valid `false` or an absent setting disables the guard and clears the remembered requirement on reinstall. Rerun the installer after changing `canonical_dev_servers`, both enabling and disabling. Without opt-in, other machines are unaffected. Do not copy competing registries between clones: keep one canonical `~/.config/agentic-devkit/projects.json` and point each CLI/MCP/hook at it.

The guard rejects exact package script names `dev`, `start`, `serve` and `preview`, direct Next/Nuxt/Vite servers (including Vite's optional root), PHP `-S`, and Artisan `serve`, `octane:start` and `reverb:start`, directing agents to manager startup. Custom script names such as `dev:types` or `start:worker` are outside detection. Codex's canonical `Bash` event carries `tool_input.command`, including nested shell calls inside code mode. It is a command check, not an OS sandbox: manual terminals and arbitrary custom scripts are not comprehensively intercepted. Follow [Canonical local servers](../../plugins/core/conduct/runtime-configuration.md#canonical-local-servers) for exact checkout/API identity, device bridges and temporary runtime ownership. A managed worktree server still needs a task owner and verified stop at task end, or an explicit retention decision.

In Codex, review and trust the new hook with `/hooks`; [untrusted hooks are skipped](https://learn.chatgpt.com/docs/hooks). Reload existing clients if they have not picked up the configuration change.

```bash
~/.local/share/agentic-devkit/bin/devkit-projects status
~/.local/share/agentic-devkit/bin/devkit-projects start my-app
~/.local/share/agentic-devkit/bin/devkit-projects logs my-app web
~/.local/share/agentic-devkit/bin/devkit-projects stop my-app
~/.local/share/agentic-devkit/bin/devkit-projects ui
```

The dashboard binds to `127.0.0.1:41790`. Open `http://127.0.0.1:41790` on the same machine. Do not forward it to a public address. Firebat agents can use the CLI or MCP without running the dashboard; installation and container-specific project config are separate steps.

On macOS with Herd, `herd proxy agentic-devkit http://127.0.0.1:41790` gives the dashboard `http://agentic-devkit.test` without editing `/etc/hosts`. Start the dashboard with `bin/devkit-projects ui --origin http://agentic-devkit.test` so its host and origin checks accept that address. Herd's proxy does not start the dashboard; a user LaunchAgent can run that command at login if desired. Set a stable Node path in that agent's `PATH` when project commands use `pnpm` or `fnm`; launchd does not inherit the shell's `PATH`. The dashboard still listens only on loopback. Remove the proxy with `herd unproxy agentic-devkit`.

Each `projects` entry has an `id`, `name`, checkout `root`, and one or more `services`. A service has an `id`, an argument array `argv`, optional relative `cwd`, optional environment overrides `env`, reserved `ports`, and readiness `checks`. Command arrays (`argv`, `profile_hooks`, and worktree `setup`) expand `{devkit_root}` to the active toolkit directory so helper paths such as `{devkit_root}/bin/devkit-firebat-site` or `{devkit_root}/bin/devkit-herd-site` never break when the clone moves. Checks support `{"type":"tcp","host":"127.0.0.1","port":3000}` and `{"type":"http","url":"http://example.test"}`; an optional `id` names the status chip. HTTP checks accept 2xx and 3xx responses by default. For an application that deliberately returns another status at the checked URL, add `"allow_statuses":[404]` to that check. `external` uses the same check shape for services supplied by Herd or another manager. `links` maps button labels to URLs. Commands run directly from argument arrays without a shell. Store secrets in each application's existing `.env`, not in this config.

Commands inherit the dashboard or MCP process's runtime environment. A version file such as `.nvmrc` does not select Node by itself for background launches. On a machine with fnm, use an `argv` such as `["fnm", "exec", "--", "corepack", "pnpm", "dev"]` to follow the project's version file.

Starting a project launches its configured service group and waits up to 60 seconds for both managed and external checks. If an external check stays unavailable, the error names the failed check and leaves the managed services available for debugging. The dashboard shows an indeterminate progress indicator during the wait. The tool records process identity in `~/.local/state/agentic-devkit/projects` and stops only matching processes it launched. For a port conflict, the dashboard uses `lsof` to show the listening process. After confirmation, it can send `SIGTERM` to a same-user process outside devkit, rechecking its PID, start time, and port first. It never force-kills the process; when `lsof` cannot identify an eligible owner, stop it through its original terminal or manager. Logs redact common credential patterns before display; applications should still avoid printing secrets.

To manage Git worktrees, add a `worktrees` template to the parent project in the ignored `projects.json`. For a project spanning multiple Git repositories, use a list of templates with unique `id` values, display `name` values, and `root` paths; each source needs its own port range and service command. A source without `root` uses the parent project's root. Individual worktrees need no config entry. Discovery uses `git worktree list` in each source repository, so registered worktrees under `~/www`, `<project>/.claude/worktrees`, and other paths appear in one expandable list, labelled by source. The Worktrees button appears only when at least one additional worktree exists, including for projects with multiple source repositories. Each row can start, stop, open, inspect logs, or remove its checkout from the correct repository. The row shows an approximate creation date from the oldest local HEAD reflog entry or the worktree's `.git` file birth time; it omits the date when neither is available. Git does not store an authoritative worktree creation date, and copied or pruned metadata can affect the estimate. `status <project>` and MCP `projects_status` with a project ID show the worktree IDs for CLI and agent actions.

```json
"worktrees": {
  "port_base": 3200,
  "slot_size": 1,
  "slots": 10,
  "services": [{
    "id": "web",
    "argv": ["pnpm", "dev", "--port", "{port0}"],
    "ports": ["{port0}"],
    "checks": [{"type": "tcp", "host": "127.0.0.1", "port": "{port0}"}]
  }],
  "links": {"Фронт": "http://my-app.test:{port0}"}
}
```

For multiple repositories, wrap templates in a list. A frontend source can use `id: web`, `name: Фронт`, and `root: ~/www/my-app`; an API source can use `id: api`, `name: API`, and `root: ~/www/my-app-api`. Give each entry its own `port_base`, `slot_size`, `services`, and `links` as in the template above.

`port_base` begins a project-specific range. A slot has `slot_size` ports, addressed as `{port0}`, `{port1}`, and so on in commands, environment values, checks, and links. By default the range has room for up to ten ports: ten one-port slots or five two-port slots. All discovered worktrees appear in the list even when there are more worktrees than slots; stopped worktrees give up their slot when another needs it. Slots are assigned on first start, kept across restarts, and recycled from stopped worktrees when needed. Configure distinct ranges for projects and keep them clear of base project ports. Worktrees run in their own checkout and use that checkout's dependencies and `.env`; prepare those files before starting. Use commands that accept a port override rather than a script that hardcodes the base project's port.

Use `links` for browser-facing origins. Keep loopback hosts in service bind arguments and readiness checks. Node worktrees can expose a port on a `.test` host. For Laravel on a Mac, use a linked Herd site with its own hostname.

### Laravel worktrees on macOS

Configure the machine-local worktree template with the absolute path to `bin/devkit-herd-site`. The following fields assume a two-port slot, with the existing Vite service on `{port0}`. Keep Vite in the services list and set its `APP_URL` to the site URL. The Laravel entry reserves `{port1}` as the unique site suffix. Herd handles HTTP on the normal port.

```json
{
  "env_source": ".env",
  "shared_paths": ["node_modules"],
  "setup": [["/path/to/bin/devkit-herd-site", "prepare", "8.4"]],
  "services": [
    {
      "id": "laravel",
      "argv": ["/path/to/bin/devkit-herd-site", "serve", "8.4", "example-wt{port1}"],
      "ports": ["{port1}"],
      "checks": [{"type": "http", "url": "http://example-wt{port1}.test/up"}]
    }
  ],
  "links": {"Site": "http://example-wt{port1}.test"}
}
```

On startup, Devkit prepares a private worktree `.env`. The helper installs missing Composer dependencies with Herd PHP, clears any cached Laravel configuration and updates the worktree's `APP_URL` and `SESSION_DOMAIN`. The link uses Herd's default PHP. For a site with an existing isolated wildcard route, use a name like `wt{port0}.api.example` and the version of that route. A mismatched PHP version blocks startup. Use `--tenants` with a separate base domain to set `BASE_DOMAIN`, `CENTRAL_DOMAIN`, and an `app.` prefix. Set tenant profile links and the health endpoint accordingly.

Use `project_start` and `project_stop` as usual. A managed helper owns the link in Herd's Sites directory and removes it on normal stop. It refuses to replace existing sites. After a forced termination, check the link target before removing a stale link. Domain settings persist in the private worktree environment. The main checkout and DBngin configuration stay unchanged.

### Matching a checkout and creating a destination

On the source machine, call MCP `project_match` with an absolute directory in a registered checkout. On the destination, call it again with the returned `origin`. The manager compares the complete repository host and path, normalizing common SSH and HTTPS spellings and stripping URL credentials. It refuses ambiguous matches. The returned origin identifies the repository. Git uses only the destination's configured `origin` for network access.

The CLI equivalents for a Lineika checkout are

```sh
devkit-projects match --path .
devkit-projects match --origin https://github.com/zharovnya/hr-lineika
devkit-projects worktree-create lineika feature/example --handoff-id task-123 --origin https://github.com/zharovnya/hr-lineika
```

Run the last two commands on the destination. Check `can_create` first. A parent without a worktree template can still match. Configure the template before creating a checkout. For a project with several repositories, pass the matched source ID with `--source`.

The corresponding MCP `worktree_create` arguments are

```json
{
  "project": "lineika",
  "origin": "https://github.com/zharovnya/hr-lineika",
  "branch": "feature/example",
  "handoff_id": "task-123"
}
```

Use a fresh handoff ID per task. Include `source` when the match returns a source ID. Passing `origin` guards against creating in a different repository. The manager checks the live branch on origin, falling back to the remote default branch, then `main` and `master`. An unreachable remote stops creation. If a local branch already occupies the name, the new checkout gets a separate branch. Existing branches and checkouts stay intact.

The result includes the worktree `id`, absolute `root`, actual `branch`, `base_branch`, commit `head`, selected `profile` if present, and `created`. Use the returned ID with `projects_status`, `worktree_flags`, and the normal lifecycle commands. Creation leaves the checkout stopped under the manager's private state directory. It does not copy local commits or files, launch agents, select an environment, or reserve service ports.

Retry with the same ID and inputs to recover the original clean, stopped checkout. Changed, running, or missing destinations require inspection. Use `worktree_remove` for cleanup and a new ID after removal. Keep the manager state directory while any managed checkout exists.

The row icons mark modified tracked files (✎), untracked files (＋), and a HEAD commit not found in any locally known remote branch (↑). Hover or focus an icon for its meaning. The manager reads remote-tracking refs without fetching, so fetch the repository to update this indicator after a push elsewhere. Git status is fetched when the list is expanded. The start/stop button also shows each worktree's state. Delete removes a stopped worktree and its local files while leaving its branch in Git. Select worktrees with their checkboxes, or use **Select available**, then **Delete selected** to remove several checkouts in one confirmed operation. The confirmation lists every selected path and warns about modified, untracked, or ignored files such as `.env` that will be lost. Each deletion runs through the same safeguards as the row's trash button; if one fails, the others continue and the failed row shows its error. MCP callers must pass the worktree branch name as confirmation when any of those files exist. The manager uses one `git worktree remove --force` for modified or untracked files, so locked worktrees remain protected. A detached worktree whose HEAD is absent from locally known remote branches cannot be deleted from the dashboard. The manager does not delete branches.

For applications with selectable variants, add `profile_env_file`, `profiles`, and optional `profile_hooks`:

```json
{
  "profile_env_file": ".env",
  "profile_hooks": [["php", "artisan", "config:clear"]],
  "profiles": {
    "Default": {"set": {"APP_NAME": "Shared", "TENANCY_ENABLED": "true", "DEVKIT_PROFILE": "Default"}},
    "Studio": {
      "set": {"APP_NAME": "Shared", "TENANCY_ENABLED": "true", "DEVKIT_PROFILE": "Studio"},
      "links": {"Open": "http://studio.my-app.test", "Admin": "http://studio.my-app.test/admin"}
    }
  }
}
```

Profiles that share application settings can use a distinct environment value such as `DEVKIT_PROFILE` to persist the selection. A profile's
`links` replaces the project links returned by the dashboard, CLI and MCP while that profile is selected. Use local origins already
routed by the application. In worktree templates, profile links can use `{portN}` for the assigned port.

Worktree templates inherit the parent project's `profile_env_file`, `profiles`, and
`profile_hooks`. When a checkout relies on ignored local files, the template can
prepare them on first start. `env_source` copies a source environment file from
the registered repository into the worktree, `env_overrides` updates specific
slot-dependent keys (supporting `{port0}`, `{port1}`, ...) in that private
worktree `.env` on every start (keeping secrets intact), and `shared_paths` creates symlinks
for reusable dependency directories such as `node_modules`. Composer `vendor`
should be installed per checkout because its generated autoload metadata contains
absolute source paths. The manager removes a stale worktree `vendor` symlink to the
source checkout and never creates a shared `vendor` symlink for a Composer project.
`setup` runs configured idempotent argument arrays (supporting `{devkit_root}` and
`{portN}`) in the worktree before its services start, which is useful for dependency
installation that must rebuild checkout-specific metadata.

```json
"worktrees": {
  "env_source": ".env",
  "env_overrides": {"APP_URL": "http://my-app-wt{port0}.test"},
  "shared_paths": ["node_modules"],
  "setup": [["{devkit_root}/bin/devkit-firebat-site", "prepare"]],
  "services": []
}
```

These paths are opt-in and relative to the worktree source repository. Existing
worktree files are preserved.

`profile <project> <name>` edits only the listed keys in the checkout's local environment file, runs the hooks, and restarts managed services if they were running. The choice persists in that file. Profiles do not import data or change databases. The dashboard shows an unmatched profile as unselected, so manual `.env` edits remain visible.

To opt an agent into MCP, register a **stdio** server whose command is the absolute path to `bin/devkit-projects` and whose argument is `mcp`. For Codex and Claude Code:

```bash
codex mcp add devkit-projects -- /absolute/path/to/agentic-devkit/bin/devkit-projects mcp
claude mcp add --scope user devkit-projects -- /absolute/path/to/agentic-devkit/bin/devkit-projects mcp
```

For Cursor, merge the server into the user-level `~/.cursor/mcp.json` so it is available in every workspace without adding a project file to Git:

```json
{
  "mcpServers": {
    "devkit-projects": {
      "command": "/absolute/path/to/agentic-devkit/bin/devkit-projects",
      "args": ["mcp"]
    }
  }
}
```

Adjust the path to that machine's devkit clone, preserving any other entries already in `mcpServers`. Restart Cursor after editing the file, then check `cursor-agent mcp list-tools devkit-projects`. The MCP server offers `project_match`, `worktree_create`, `project_resources`, `projects_status`, `project_start`, `project_keep_alive`, `project_stop`, `project_logs`, `worktree_flags`, `worktree_remove`, and `project_select_profile`. The project start, stop, and log tools accept discovered worktree IDs. `worktree_remove` keeps the branch and applies the same safeguards as the dashboard. The server never accepts a shell command from the model; project IDs and commands come from the local config.

MCP registration makes the tools available but does not force agents to use them. Put a preference in each agent's global instructions to check `projects_status`, start a stopped configured project, and open only its returned `links` before local browser QA. Service check URLs and loopback bind addresses are internal manager details. The CLI offers the same flow when MCP is unavailable.


### Shared Linux development hosts

On a systemd host with a user bus and cgroup v2 mounted at the container root, opt in through the machine's top-level registry settings. Leave this field absent on the Mac.

```json
"resource_guard": {"unit": "devbot.service", "budget_mib": 10240, "reserve_mib": 1024}
```

Set `startup_mib` on each service to its estimated memory demand after opening a page (default 256 MiB), and optional `memory_max_mib` (`>= 64`) to apply a per-service `MemoryMax` cgroup limit on its transient scope. New services and bounded builds run in named scopes under `devkit-serve.slice` with `OOMPolicy=stop` so one service hitting its cap terminates cleanly without affecting sibling projects or interactive terminals. Build steps also set a systemd `RuntimeMaxSec` backstop. Existing servers keep running and enter scopes on their next managed restart.

### Serving modes (`dev` vs `preview`)

Projects with heavy JS dev bundlers can add an optional `"modes": {"preview": { ... }}` block (on the project and/or its `worktrees` template) alongside base `dev` services without changing `profiles`:

```json
"modes": {
  "preview": {
    "build_startup_mib": 2560,
    "build": [
      {"id": "web", "cwd": "apps/web", "argv": ["pnpm", "run", "preview:build"], "memory_max_mib": 4096, "timeout_seconds": 300}
    ],
    "outputs": ["apps/web/.next-preview/BUILD_ID"],
    "services": [
      {"id": "web", "cwd": "apps/web", "argv": ["pnpm", "run", "preview"], "ports": [3010], "startup_mib": 384, "memory_max_mib": 1024, "checks": [{"type": "tcp", "host": "127.0.0.1", "port": 3010}]}
    ]
  }
}
```

- `devkit-projects start <project> --mode preview [--rebuild]` (or MCP `project_start` with `mode="preview"`) stops any running `dev` services first to free RAM, runs serialized bounded `build` steps when the Git/env/command fingerprint or `outputs` changed, and starts the lightweight `preview` services.
- Omitting `mode` on `start` preserves an already-running mode (defaulting to `dev` only when stopped). `status` reports `modes`, active `mode`, and `generation`; pass `generation` to `stop` (or `expected_generation` to `start`) to prevent clobbering a replacement runtime.
- Over MCP, a cold `preview` build launches asynchronously and returns `state: "building"` immediately so `projects_status` and `project_logs <project> build` remain responsive.

Use MCP `project_resources` before starting multiple projects. The report samples the configured unit and container memory, then estimates capacity for each project individually (including `preview_cached` and `preview_cold` when configured). The ceiling is the lowest of the configured budget and the cgroup soft and hard limits. The estimate credits 75% of clean inactive file cache. For each guarded service the manager reserves the difference between its startup estimate and current anonymous memory when positive.

Starts serialize through readiness and recheck capacity. New launches defer if the unit is inactive, its probe takes 1.5 seconds or more, memory pressure reaches 5% over ten seconds, high events increase during sampling, or estimated capacity is insufficient. Reuse and stops remain available. Retry after pressure subsides, switch to `mode="preview"` when hinted, or explicitly stop an unused project through `project_stop`. The guard never evicts a project to make room for another.

### Idle shutdown on Linux

Add `"idle_minutes": 120` to each project that may stop automatically. Omit the key to keep a project running. The minimum is 30 minutes. The timer needs `ss` from iproute2 and the standard devkit clone path. For a persistent user systemd manager, install with

```sh
mkdir -p ~/.config/systemd/user
cp examples/systemd/devkit-idle.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now devkit-idle.timer
```

If your clone lives at a custom `DEVKIT_HOME_DIR` without `~/.local/share/agentic-devkit` linked to it, update `ExecStart` in `~/.config/systemd/user/devkit-idle.service` to that clone path before reloading systemd.

The timer runs `devkit-projects idle-sweep` every minute. A project gets ten extra minutes after the timeout. A managed start, an established connection from outside the project on a service port, or service log writes reset inactivity. Monitoring gaps over three minutes, changed process identities and failed activity checks restart the clock. Short requests between observations can go unseen. An open hot-reload connection can keep a project running indefinitely.

For a long unattended task call MCP `project_keep_alive` with the project ID after `project_start`. This protects the current processes for eight hours. Renew before expiry if needed. The timer cannot infer that a silent agent still needs a server. Manual stops remain available. Use `journalctl --user -u devkit-idle.service` to inspect grace and stop decisions. Disable automatic stops with `systemctl --user disable --now devkit-idle.timer`.
