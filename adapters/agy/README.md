# Antigravity (agy) Adapter

The Antigravity adapter translates the resolved devkit plugin set into native Google Antigravity (AGY) configuration.

## Output (in PROJECT_ROOT)

| Path | Description |
|------|-------------|
| `.agents/skills/<skill-name>/` | Symlinks to resolved stack (non-core) skills, discovered natively by Antigravity |
| `.agents/rules/devkit-<plugin>.md` | Compact conduct-index rules per resolved plugin (`trigger: always_on`) |
| `.agents/mcp_config.json` | Project MCP servers with per-project isolation |
| `.agents/hooks.json` | Merged lifecycle hooks translated to Antigravity format (gates + feedback) |

`bin/devkit-install` links core skills under `~/.agents/skills/` and writes the global skill-selection rule to
`~/.gemini/config/rules/devkit-skill-policy.md` with `trigger: always_on`. It removes the legacy devkit-managed
policy from `~/.agents/rules/` and preserves user-authored policies and symlinks. [Antigravity rules](https://antigravity.google/docs/rules/)

## Usage

```bash
# From the project root
~/.local/share/agentic-devkit/bin/devkit-resolve --adapter=agy

# Or via devkit-install
~/.local/share/agentic-devkit/bin/devkit-install --agy
```
