# Move Current Task to Firebat

## Status

The [Mac action](../firebat-action.md) implements preview, verified Git
transfer and single-session Codex launch with a user-written handoff.
The local agent stays under user control. Native conversation resumption,
automatic pause, service preparation, and automatic local cleanup remain open.

### Background work

Inventory the selected pane before preview and revalidate before upload, launch
and retiring any local watcher. An unexpected change invalidates takeover. Legacy records without proof of
pane ownership block retirement. Persist the pending ID and session before
claiming success. Require a fresh acknowledgement from the remote thread
inside the exact checkout, including when no watchers are present. Track the
runner separately from the process that waits for it. Never replay arbitrary
shell commands, copy environment variables, or treat a PID as portable.

- Direct GitHub Actions watchers follow the existing repository and run ID.
  Bind wakeups to the new remote Codex thread. Require successful GitHub
  status access and a queued acknowledgement before retiring the matching
  local watcher. Do not cancel or dispatch the workflow.
- Unidentified jobs and unsupported runners block takeover. A compatible
  Lineika runner accepts a pause request only while scheduling is open.
  Check its nonce, wait for all in-flight work and cleanup, and verify the
  saved case count and process exit. Older processes must finish locally.
- Stopped Lineika runs can include a matching clean-commit manifest
  and completed cases by explicit selection. Resume missing cases only after
  checking the target runtime and original options. A running case has no
  checkpoint and may incur duplicate calls if interrupted.
- Report a copied checkpoint as paused. Automatic remote execution remains
  pending prerequisite checks, exclusive destination ownership, authorization
  for paid calls and proof of forward progress before the Mac may sleep. Keep the source available for recovery until then.

## Goal

Add an agterm action that moves an active development task from this Mac to
`dev-blaryx` (Firebat), opens the corresponding remote session, and leaves the
local task untouched until the remote handoff is verified. The workflow should
be fast enough to use while an agent is working and safe enough to close the
laptop immediately after a successful handoff.

## Scope

The first version covers Git projects managed by `devkit-projects`, agterm
remote sessions, and the supported agent providers for which a resume command
or handoff document can be produced.

The workflow copies the local state by default. Removing the local checkout is
an explicit follow-up action.

## Product flow

1. Invoke **Move task to Firebat** from the agterm action palette or a shortcut.
2. Identify the current pane, project, Git branch, agent, and dirty files.
3. Quiesce the source agent and capture a consistent snapshot.
4. Ask Firebat's `devkit-projects` manager to find or create the destination
   worktree.
5. Transfer commits, working-tree changes, and non-ignored untracked files.
6. Select the project profile and start its services.
7. Launch or resume the agent in the remote worktree.
8. Attach one remote agterm session in the current window.
9. Verify the remote state and show a success HUD.
10. Offer to stop the local agent and close the local session.

The command must not open both a remote mirror window and an attached remote
session for the same handoff.

## Capability discovery

Before implementing the transfer path, verify that Firebat's
`devkit-projects` MCP can target the host and expose worktree creation. The
integration should use the project manager as the source of truth for project
identity, worktree paths, profiles, and service lifecycle.

Expected operations are:

- `projects_status` to match the repository and inspect existing worktrees
- Worktree creation through the project manager
- `worktree_flags` to inspect destination state
- `project_select_profile` to select the destination environment
- `project_start` to start configured services
- `project_logs` to diagnose startup failures
- `worktree_remove` to clean up a failed or abandoned worktree

If remote worktree creation is unavailable through the MCP, add a small
Firebat-side bridge that invokes the local project manager and returns the
project and worktree IDs. Raw Git path guessing is a fallback only.

## Snapshot boundary

The source agent must be quiesced while the snapshot is captured. A provider
adapter should pause the agent where supported. Existing sessions without an
adapter use a two-pass capture and compare file metadata and Git status after
the transfer payload is built.

If files change during capture, retry while the agent is paused or abort with
the local session still running. The local session remains alive until remote
verification succeeds.

The snapshot manifest contains:

- Project identity and canonical Git origin
- Local path and current pane information
- Branch, `HEAD`, upstream, and default-branch information
- Staged and unstaged status
- Agent provider, command, and resume metadata
- Handoff summary and task context
- Included and excluded file lists
- A unique handoff ID

## Branch and worktree rules

Determine whether the branch is available remotely with a fetch or
`ls-remote`. A branch that was deleted remotely is treated as unpublished.

- A currently resolvable remote branch becomes the worktree base.
- An unpublished branch starts from the remote repository's `origin/HEAD`.
- If `origin/HEAD` is unavailable, use `main`, then `master`.
- Local commits on an unpublished branch are preserved with a Git bundle.
- Apply the dirty working-tree state after the commits are present.
- Refuse a destination worktree that is dirty or attached to another session
  unless the user explicitly selects an overwrite or reuse action.
- Use a unique worktree path and handoff branch when the original name is
  already occupied.

The project manager returns the canonical project ID, worktree ID, path, and
profile. The transfer tool does not derive those values from naming
conventions.

## Transfer payload

Transfer through a staging directory associated with the handoff ID. The
payload contains:

- A Git bundle for local commits that are absent remotely
- Tracked staged and unstaged changes
- Deleted and renamed path metadata
- Non-ignored untracked files
- The handoff manifest
- Provider-specific resume data

The transfer must preserve executable bits, symlinks, binary files, and paths
containing spaces. Use a persistent SSH connection and stream only changed
content rather than copying the complete repository.

Ignored files, `.env` files, credentials, SSH material, and large files are
excluded by default. The confirmation view lists them and allows explicit
inclusion. The payload records all excluded paths.

## Agent handoff

Each supported agent provider gets an adapter with these responsibilities:

- Detect the running agent command
- Pause and resume or stop the local process safely
- Capture a resume token or resume command
- Launch the remote agent in the new worktree
- Produce a concise task summary

When a provider cannot resume the conversation, generate `HANDOFF.md` with the
task summary, current plan, relevant terminal context, and captured metadata.
The tool must report exactly which state transferred and whether conversation
memory was preserved.

## Remote startup order

1. Create or select the worktree through `devkit-projects`.
2. Transfer and verify the Git and file state.
3. Select the project profile.
4. Start configured services.
5. Read project logs if startup fails.
6. Launch or resume the agent.
7. Attach the remote agterm session.

The agent may be launched before services become ready when the project manager
supports that mode. Service readiness must still be reported separately.

## Reliability and rollback

Every operation is keyed by the handoff ID. Retries reuse the same staging
directory and manifest and must not duplicate worktrees or files.

Commit the handoff only after all of these checks pass:

- The destination worktree exists
- Git status matches the captured source state
- Transferred files pass checksum verification
- The agent starts successfully
- The remote agterm session is attached

On failure, remove the staging directory and any newly created worktree when
safe. Leave the local agent and files untouched. If the remote worktree was
pre-existing, never remove it as part of rollback.

## agterm integration

Implement the first UI as a custom agterm command with an action-palette entry
and keyboard shortcut. Use the current pane context, including
`$AGT_SESSION_PWD` and `$AGT_PANE_ID`.

The command should display progress and failure details through agterm HUDs.
The first version should attach one remote session in the current window. A
separate remote mirror window remains an explicit user action.

## Implementation phases

### Phase 1. Discovery and dry run

- Confirm Firebat MCP capabilities
- Match local repositories to Firebat projects
- Capture branch, status, and agent metadata
- Show the proposed worktree, transfer set, excluded files, and risks

### Phase 2. Worktree and transfer engine

- Create the destination through `devkit-projects`
- Transfer Git bundles and dirty state
- Support binary files, deletes, renames, symlinks, and untracked files
- Verify status and checksums
- Add idempotent retries and rollback

### Phase 3. Agent and agterm handoff

- Implement the first provider adapter
- Generate `HANDOFF.md` fallback
- Launch the remote agent
- Attach the remote agterm session
- Add pause, success, and failure HUDs

### Phase 4. Hardening

- Add ignored-file selection and size limits
- Add existing-worktree conflict choices
- Add service startup readiness and log reporting
- Add optional local-session cleanup
- Add additional provider adapters

## Acceptance tests

- Pushed branch
- Unpublished branch with local commits
- Deleted remote branch
- Missing `origin/HEAD` with `main` or `master` fallback
- Staged and unstaged edits
- Deletions and renames
- Binary files and symlinks
- Non-ignored untracked files
- Concurrent writes during capture
- Ignored and secret files
- Large files
- Existing clean, dirty, and attached worktrees
- Branch collisions
- Network interruption and retry
- Service startup failure with useful logs
- Agent resume support
- `HANDOFF.md` fallback
- Safe rollback
- Single-window remote agterm attachment
