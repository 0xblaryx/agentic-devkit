# Peer CLI commands

Use the entry for the peer selected under the [peer protocol](./cross-agent-review.md#peer-cli-invocation).
These recipes are for read-only analysis and review. Runtime QA uses its [own permissions](./browser-qa-rules.md#12-lane-briefs).

- Check `command -v` and run from the exact target checkout. Use the CLI's existing authenticated account.
- Set `prompt_file` to an absolute scratchpad path containing the complete prompt. Set `peer_stdout`, `peer_stderr`,
  and, for Codex, `peer_answer` to fresh absolute paths outside the checkout. Use new paths on each round.
- Wait for completion before extracting the answer. Apply the calling workflow's success criteria and inspect stderr
  for startup and permission failures. A valid answer must demonstrate access to the required evidence.
- For an installed version that rejects a flag, check its local `--version` and the `--help` command in the relevant
  entry. Preserve the selected peer and its write boundary on retry.

## Codex

```bash
DEVKIT_FEEDBACK_WORKER=1 codex exec --sandbox read-only --skip-git-repo-check \
  -o "$peer_answer" "$(cat "$prompt_file")" < /dev/null > "$peer_stdout" 2> "$peer_stderr"
```

Read `peer_answer` for the final reply. `--sandbox read-only` is the OS write boundary. For a caller-owned thread to
resume later, add `--json` to the first launch and extract the `.thread_id` from the `thread.started` event in
`peer_stdout`. For later rounds use that exact ID as `peer_id`.

```bash
DEVKIT_FEEDBACK_WORKER=1 codex exec resume "$peer_id" --skip-git-repo-check \
  -c sandbox_mode='"read-only"' -o "$peer_answer" "$(cat "$prompt_file")" \
  < /dev/null > "$peer_stdout" 2> "$peer_stderr"
```

Set `-c sandbox_mode='"read-only"'` on every resume. The `resume` subcommand takes its sandbox mode from config.
Omit `-m` and effort overrides by default so Codex inherits the user's configured `~/.codex/config.toml` default;
pass `-m <model>` (resolved via `bin/devkit-model <family>`) only when the user or workflow explicitly requested a
specific model or family. Local help is `codex exec --help` and `codex exec resume --help`.

## Claude Code

```bash
DEVKIT_FEEDBACK_WORKER=1 claude -p --permission-mode plan --output-format text \
  --tools Read,Grep,Glob --mcp-config '{"mcpServers":{}}' --strict-mcp-config \
  -- "$(cat "$prompt_file")" < /dev/null > "$peer_stdout" 2> "$peer_stderr"
```

Read stdout for the final reply. The built-in tool allowlist excludes shell and edits, and the empty strict MCP
configuration prevents inheriting server tools. For a resumable pass, generate `peer_id` with `uuidgen | tr 'A-Z' 'a-z'`,
add `--session-id "$peer_id"` before `--` on the first launch, and use `--resume "$peer_id"` there on each
follow-up. Keep plan mode and both tool restrictions on all rounds. Use `--model <id>` when pinned.
Local help is `claude --help`.

## Cursor

```bash
DEVKIT_FEEDBACK_WORKER=1 cursor-agent -p --trust --mode ask --sandbox enabled --output-format json \
  "$(cat "$prompt_file")" < /dev/null > "$peer_stdout" 2> "$peer_stderr"
```

Extract `.result` from the completed JSON when `is_error` is false. Ask mode gates edits and selects a read-only
terminal sandbox when supported. Plan mode can edit Markdown files. Check the effective CLI settings before launch
(`~/.cursor/cli-config.json`, workspace `.cursor/cli.json`, and team policy). `approvalMode: "unrestricted"` can bypass
the terminal sandbox even with `--sandbox enabled`. To isolate an unrestricted user config, set `CURSOR_CONFIG_DIR`
to a scratch directory with `{"approvalMode":"allowlist"}` in `cli-config.json`. Use existing authorized credentials.
If effective approval is still unrestricted or the sandbox is unavailable, require another enforced write boundary
or report the peer blocked. Use `--trust` for a trusted checkout, keep `--force` off, and use `--workspace <path>`
when the shell cannot set the working directory.
For follow-ups, take the session ID (`.session_id`) from the completed JSON and add `--resume "$peer_id"`
before the prompt. Prefer `cursor-agent`. The `agent` alias is valid when it resolves to the same executable.
Use `cursor-agent status` for authentication, `cursor-agent --list-models` for `--model <id>`, and
`cursor-agent --help` for flags.

## Grok Build

```bash
DEVKIT_FEEDBACK_WORKER=1 grok -p="$(cat "$prompt_file")" --permission-mode plan \
  --sandbox read-only --tools read_file,grep,list_dir --deny 'MCPTool(*)' --no-subagents \
  --output-format json < /dev/null > "$peer_stdout" 2> "$peer_stderr"
```

- `-p` (`--single`) starts a headless turn. `--prompt-file "$prompt_file"` also works, with stdin closed.
  Use `--cwd <path>` when the shell cannot set the checkout. A checkout with project instructions or settings
  needs an existing trust grant. If trust is missing, inspect its configuration and hooks before using `--trust`.
- `--permission-mode plan` holds plan mode for a headless turn. `--sandbox read-only` requests the OS boundary,
  which still allows writes to Grok state and temp directories. Use a checkout outside those writable paths.
  The explicit tool allowlist excludes shell and edit tools, and the MCP deny rule blocks server tools.
  Grok can continue if the built-in sandbox fails to apply. Treat a sandbox enforcement warning, an unrecognized
  tool filter, or a weaker effective sandbox as a failed pass. Keep the tool restrictions on every attempt.
- Extract `.result` from a completed JSON object with `type == "result"`, `is_error == false`, and a completed
  `stopReason` such as `end_turn`. A `max_tokens` stop or a hook error is incomplete. Take `.session_id` from
  that object and add `--resume "$peer_id"` with the same flags for a follow-up. Grok pins the sandbox profile
  to the session.
- Use `grok models` for `--model <id>`. Local sources are `grok --help` and
  `${GROK_HOME:-$HOME/.grok}/docs/user-guide/14-headless-mode.md`, `18-sandbox.md`, `19-plan-mode.md`, and
  `22-permissions-and-safety.md`.

## Antigravity

```bash
DEVKIT_FEEDBACK_WORKER=1 agy -p="$(cat "$prompt_file")" --mode plan --sandbox --output-format json \
  --settings '{"permissions":{"deny":["write_file(*)","command(*)","mcp(*)"]}}' \
  < /dev/null > "$peer_stdout" 2> "$peer_stderr"
```

Attach the prompt to `-p` (`--print`) so the CLI cannot consume the next option as prompt text. Plan mode supplies
planning instructions, and the terminal sandbox allows writes inside its workspace. The per-run `permissions.deny`
rules enforce the peer boundary for edits, shell commands and MCP tools. Keep those rules on every round and leave
`--dangerously-skip-permissions` off.
[Antigravity permissions](https://antigravity.google/docs/permissions#cli-fine-grained-permissions) ·
[Execution modes](https://antigravity.google/docs/cli/modes) · [Terminal sandbox](https://antigravity.google/docs/sandbox)

Read `.response` from stdout JSON when `.status == "SUCCESS"`. Take `.conversation_id` as `peer_id` and add
`--conversation "$peer_id"` for follow-ups. Use `agy models` for `--model <id>` and `agy --help`
for print-mode flags. [Headless output](https://antigravity.google/docs/cli/headless#json)
