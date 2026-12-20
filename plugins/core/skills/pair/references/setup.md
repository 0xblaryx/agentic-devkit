# Pair setup — mailbox chat

Pair vendors the mailbox transport from [`umputun/agterm`](https://github.com/umputun/agterm/tree/40adbca7deb15b7477ba024c98a70693b7240bd0/cookbook/two-agent-mailbox-chat), MIT.
The implementation is `scripts/mailbox-chat.py`. Keep its upstream protocol and tests aligned when updating it.

## Requirements

| Need | Why |
|---|---|
| agterm **0.40.0+** | Provides the per-pane message bus |
| Python **3.10+** | Script runtime |
| Both agents already installed and running, one per pane | Pair never starts an agent |
| Receiver hooks configured | Mailbox messages need a harness hand-off |

The documented mailbox recipe supports Claude Code, Codex, agy, and Copilot. Cursor and Grok have no mailbox
receiver in pair. Do not silently type into an unsupported composer.

## Install the command

Both sides call the bare `mailbox-chat.py` command. Put the vendored script on `PATH`:

```bash
ln -sf "$DEVKIT_HOME/plugins/core/skills/pair/scripts/mailbox-chat.py" ~/.local/bin/mailbox-chat.py
```

Keep the executable bit. Do not install Umputun's separate `mailbox-chat` skill alongside pair with overlapping
triggers. Pair owns the policy and this vendored script owns the transport.

## Receiver setup

Follow the upstream recipe for the selected harness hooks. The important lifecycle requirements are:

- Claude Code needs the async mailbox hook on `SessionStart`, `UserPromptSubmit`, and `Stop`.
- Codex needs a `SessionStart` registration hook and agterm's message hook. Start it with `--no-daemon` and give it
  a neutral first prompt such as `READY`.
- agy needs its mailbox hooks and registration launch command.
- Copilot needs its `agentStop` and `userPromptSubmitted` hooks. It can receive replies after it starts the chat.

After Codex `/clear`, give the new conversation a prompt before using mail again. Never put a chat topic on an agent's
launch command because companion duplication can start an unsolicited chat.

## Codex command permissions

Codex writes a message to a pane-specific file and sends that file with one literal command. Add a narrow rule for the
vendored path, following the upstream permission contract:

```text
host_executable(name="mailbox-chat.py", paths=["/full/path/to/mailbox-chat.py"])
prefix_rule(pattern=["mailbox-chat.py", "say", "--file"], decision="allow")
```

Do not broaden this to every invocation of the script. The message file must be a regular UTF-8 file under the 64 KiB
limit and must not be passed through a shell wrapper.

## Sending and status

Check the peer before sending:

```bash
mailbox-chat.py status
```

Claude Code and agy use stdin:

```bash
mailbox-chat.py say --stdin <<'CHAT'
the message as one paragraph
CHAT
```

Codex uses a pane-specific file:

```bash
mailbox-chat.py say --file /tmp/mailbox-chat-<pane>.txt
```

The script adds the `[peer chat]` label and reply instruction. A `sent` result confirms mailbox acceptance only.
`receiver: none` means the message may wait without waking anyone. `agy.doorbell: rang` confirms a wake request,
not a completed turn. Inspect the receiving pane and hook logs before retrying an ambiguous hand-over.

Mail is in memory and disappears when agterm quits or the receiving pane restarts. The state directory and hook logs
must remain outside agent-writable sandbox roots, as required by the upstream recipe.

## Relationship to other devkit transports

The older `peer-chat.py` remains for delivery coordination and babysit supervision, which require its explicit target
and supervisor modes. Pair conversation itself uses `mailbox-chat.py` exclusively.
