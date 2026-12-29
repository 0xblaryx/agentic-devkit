# Runtime Model Routing

- **Preserve the CLI's configured default when no model family is requested.** If the user or workflow selected a CLI without naming a model family (for example `"ask codex"`, `"review with codex"`, `"crosscheck with codex"`), **omit `-m` / `--model` and effort overrides** so the worker uses the user's configured default (such as `~/.codex/config.toml`). Never resolve or substitute `luna` or any other family unless the user or invoking workflow explicitly requested that family.
- Only when the user or workflow explicitly specifies a model family (for example `devkit-lunaqa` requesting `luna`, `revmux` requesting `sol`, or the user naming `astra`/`sol`/`terra`/`luna`), resolve its newest currently available model identifier before dispatch and record the actual model ID in the report. Use the caller's requested reasoning effort; when omitted, inherit the worker runtime's configured default without an effort override.
- Model family names (`astra`, `sol`, `terra`, `luna`) are model identifiers, not CLI executables or subagent-name aliases. Pass the resolved model ID explicitly via the CLI's `-m`/`--model` flag or the harness's model parameter; never look for a `<family>` executable or assume naming a worker (for example `sol_reviewer`) selects that family.
- For Terra and Sol only, instruct the model to use concise aviation-style phrasing in the selected language.
- For native subagents, use the harness's current selectable-model catalog. Compare numeric version components,
  not lexicographic order. Confirm availability in the catalog and keep the requested family unchanged.
- For Codex CLI workers with an **explicitly requested** `<family>` (`astra`, `sol`, `terra`, or `luna`), query its account/provider catalog with the bundled resolver:

```bash
executor_model=$(python3 "$DEVKIT_HOME/bin/devkit-model" "<family>" < /dev/null) || exit 1
```

- Resolve `DEVKIT_HOME` from the loaded devkit skill's canonical clone when the environment variable is absent.
- Pass the explicitly requested family for `<family>` — never copy a hardcoded family into a default-model call. When effort is explicitly requested, append
  `--effort "$executor_effort"` and pass that same effort to the worker. The resolver uses
  [`model/list`](https://developers.openai.com/codex/app-server#list-models-modellist), includes all result pages,
  selects the newest visible numbered release and validates an explicitly requested effort. It creates no thread or browser.
- Record the effective effort from the worker's startup metadata. Keep model and effective effort consistent within
  one pass, including rechecks; resolve again for the next pass.
- Use Claude's unversioned family aliases (`opus`, `sonnet`, `haiku`) for Claude CLI workers.
- A missing family, unsupported effort or failed catalog lookup blocks that dispatch. Report the prerequisite and resume after it is resolved; use catalog-confirmed releases rather than remembered releases or an invented `latest` alias.
