#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HOOK="$ROOT/plugins/core/hooks/delivery-coord-gate.sh"
TMPDIR_TEST=$(mktemp -d)
trap 'rm -rf "$TMPDIR_TEST"' EXIT

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

run_hook() {
  local expected="$1"
  local label="$2"
  local agterm="$3"
  local ttl="$4"
  local payload="$5"
  local stderr_file="$TMPDIR_TEST/stderr.txt"
  local rc=0
  if [ "$agterm" = "on" ]; then
    TMPDIR="$TMPDIR_TEST" AGTERM_ENABLED=1 AGTERM_SOCKET="" DEVKIT_DELIVERY_GATE_TTL="$ttl" \
      sh "$HOOK" <<< "$payload" >/dev/null 2>"$stderr_file" || rc=$?
  else
    TMPDIR="$TMPDIR_TEST" env -u AGTERM_ENABLED -u AGTERM_SOCKET DEVKIT_DELIVERY_GATE_TTL="$ttl" \
      sh "$HOOK" <<< "$payload" >/dev/null 2>"$stderr_file" || rc=$?
  fi
  if [ "$rc" -ne "$expected" ]; then
    fail "$label: expected exit $expected, got $rc (stderr: $(cat "$stderr_file"))"
  fi
}

make_payload() {
  local sid="$1"
  local tool="$2"
  local key="$3"
  local cmd="$4"
  jq -n --arg sid "$sid" --arg tool "$tool" --arg key "$key" --arg cmd "$cmd" \
    '{session_id: $sid, tool_name: $tool, tool_input: {($key): $cmd}}'
}

# 1. Fail-open outside agterm.
run_hook 0 "outside agterm allows git push" off 300 \
  "$(make_payload s1 Bash command 'git push origin master')"
run_hook 0 "outside agterm allows gh workflow run" off 300 \
  "$(make_payload s1 Bash command 'gh workflow run deploy-prod.yml')"

# 2. Inside agterm without discovery: deny delivery actions across tool shapes.
run_hook 2 "blocks bare git push" on 300 \
  "$(make_payload s2 Bash command 'git push origin HEAD:master')"
run_hook 2 "blocks git -C push" on 300 \
  "$(make_payload s2 run_command CommandLine 'git -C /repo push origin master')"
run_hook 2 "blocks gh workflow run" on 300 \
  "$(make_payload s2 run_terminal_command command 'gh workflow run deploy-prod.yml --ref master')"
run_hook 2 "blocks gh run rerun" on 300 \
  "$(make_payload s2 exec_command cmd 'gh run rerun 48068127728 --failed')"
run_hook 2 "blocks gh run cancel" on 300 \
  "$(make_payload s2 exec_command cmd 'gh run cancel 48068127728')"
run_hook 2 "blocks nested bash -c git push" on 300 \
  "$(make_payload s2 Bash command 'bash -c "git push origin master"')"
run_hook 2 "blocks eval git push" on 300 \
  "$(make_payload s2 Bash command "eval 'git push origin master'")"
run_hook 2 "blocks eval default gh run watch" on 300 \
  "$(make_payload s2 Bash command "eval 'gh run watch 51079793231 --exit-status'")"
run_hook 2 "blocks backtick git push" on 300 \
  "$(make_payload s2 Bash command 'echo `git push origin master`')"
run_hook 2 "blocks backtick default gh run watch" on 300 \
  "$(make_payload s2 Bash command 'echo `gh run watch 51079793231 --exit-status`')"
run_hook 2 "blocks chained peers.py && git push in same call" on 300 \
  "$(make_payload s2 Bash command 'python3 /x/peers.py --repo /repo && git push origin master')"

# 3. Non-delivery commands, dry-runs, local paths, and quoted mentions are allowed.
run_hook 0 "allows git status" on 300 \
  "$(make_payload s3 Bash command 'git status -sb')"
run_hook 0 "allows git push --dry-run" on 300 \
  "$(make_payload s3 Bash command 'git push --dry-run origin master')"
run_hook 0 "allows git push to local path" on 300 \
  "$(make_payload s3 Bash command 'git push /tmp/bare.git HEAD')"
run_hook 0 "allows git push to file url" on 300 \
  "$(make_payload s3 Bash command 'git push file:///tmp/bare.git HEAD')"
run_hook 0 "allows quoted git push in commit msg" on 300 \
  "$(make_payload s3 Bash command 'git commit -m "fix git push gate"')"
run_hook 0 "allows heredoc mentioning gh workflow run" on 300 \
  "$(make_payload s3 Bash command $'cat <<EOF\ngh workflow run deploy-prod.yml\nEOF')"

# 4. Followup commands alone cannot bypass initial peers.py --repo discovery.
run_hook 0 "agtermctl session text allowed" on 300 \
  "$(make_payload s4 Bash command 'agtermctl session text --window W --target S --pane-id P --lines 40')"
run_hook 2 "agtermctl session text alone does not unlock push" on 300 \
  "$(make_payload s4 Bash command 'git push origin master')"

# 5. Raw peers.py and peer-chat.py do NOT unlock mutations (no legacy session-wide marker).
run_hook 0 "peers.py discovery succeeds" on 300 \
  "$(make_payload s5 Bash command 'python3 /path/plugins/core/skills/git/scripts/peers.py --repo /repo')"
run_hook 2 "raw peers.py does not unlock git push" on 300 \
  "$(make_payload s5 Bash command 'git push origin HEAD:master')"
run_hook 2 "raw peers.py does not unlock gh workflow run" on 300 \
  "$(make_payload s5 Bash command 'gh workflow run deploy-prod.yml --ref master')"
run_hook 2 "raw peers.py does not unlock gh run rerun" on 300 \
  "$(make_payload s5 Bash command 'gh run rerun 48068127728 --failed')"
run_hook 2 "raw peers.py does not unlock gh run cancel" on 300 \
  "$(make_payload s5 Bash command 'gh run cancel 48068127728')"
run_hook 0 "peer-chat --coordination itself runs" on 300 \
  "$(make_payload s5 Bash command 'python3 /x/peer-chat.py --coordination --to grok')"
run_hook 2 "peer-chat --coordination does not unlock git push" on 300 \
  "$(make_payload s5 Bash command 'git push origin master')"

# 6. gh run watch requires an explicit --interval / -i >= 20s (even outside agterm and under wrappers).
run_hook 2 "blocks default 3s gh run watch inside agterm" on 300 \
  "$(make_payload s7 Bash command 'gh run watch 51079793231 --exit-status')"
run_hook 2 "blocks default 3s gh run watch outside agterm" off 300 \
  "$(make_payload s7 Bash command 'gh run watch 51079793231 --exit-status')"
run_hook 2 "blocks gh run watch with interval < 20" on 300 \
  "$(make_payload s7 Bash command 'gh run watch 51079793231 --interval 10 --exit-status')"
run_hook 2 "blocks gh run watch with -i < 20" on 300 \
  "$(make_payload s7 Bash command 'gh run watch 51079793231 -i 5')"
run_hook 2 "blocks gh run watch with --interval nan" on 300 \
  "$(make_payload s7 Bash command 'gh run watch 51079793231 --interval nan')"
run_hook 2 "blocks gh run watch with --interval inf" on 300 \
  "$(make_payload s7 Bash command 'gh run watch 51079793231 --interval inf')"
run_hook 2 "blocks gh run watch with negative --interval" on 300 \
  "$(make_payload s7 Bash command 'gh run watch 51079793231 --interval -30')"
run_hook 2 "blocks codex-notify-on-exit wrapped default gh run watch" on 300 \
  "$(make_payload s7 exec_command cmd "codex-notify-on-exit --label 'build' --log /tmp/b.log -- gh run watch 51079793231 --exit-status")"
run_hook 2 "blocks codex-notify-on-exit without -- separator on gh run watch" on 300 \
  "$(make_payload s7 exec_command cmd "codex-notify-on-exit --label 'build' gh run watch 51079793231 --exit-status")"
run_hook 2 "blocks codex-notify-on-exit without -- separator on git push" on 300 \
  "$(make_payload s7 exec_command cmd "codex-notify-on-exit git push origin master")"
run_hook 2 "blocks codex-notify-on-exit wrapped git push without discovery" on 300 \
  "$(make_payload s7 exec_command cmd "codex-notify-on-exit --label 'push' -- git push origin master")"
run_hook 0 "allows gh run watch with --interval 30" on 300 \
  "$(make_payload s7 Bash command 'gh run watch 51079793231 --interval 30 --exit-status')"
run_hook 0 "allows gh run watch with -i 20" off 300 \
  "$(make_payload s7 Bash command 'gh run watch 51079793231 -i 20')"
run_hook 0 "allows gh run watch with --interval=30" on 300 \
  "$(make_payload s7 Bash command 'gh run watch 51079793231 --interval=30 --exit-status')"
run_hook 0 "allows codex-notify-on-exit wrapped gh run watch with --interval 30" on 300 \
  "$(make_payload s7 exec_command cmd "codex-notify-on-exit --label 'build' --log /tmp/b.log -- gh run watch 51079793231 --interval 30 --exit-status")"
run_hook 0 "allows gh run watch --help" on 300 \
  "$(make_payload s7 Bash command 'gh run watch --help')"
run_hook 0 "allows codex-notify-on-exit --watch-pid without --" on 300 \
  "$(make_payload s7 exec_command cmd "codex-notify-on-exit --watch-pid 12345 --label 'wait'")"

# 7. Scoped SQLite decisions from delivery-coord.py unlock only the matching operation/target/generation and are single-use.
LEDGER_DIR="$TMPDIR_TEST/ledger"
COORD="$ROOT/plugins/core/skills/git/scripts/delivery-coord.py"
REPO_A="$TMPDIR_TEST/repo-a"
REPO_B="$TMPDIR_TEST/repo-b"
git init -q "$REPO_A"
git -C "$REPO_A" remote add origin https://github.com/org/repo.git
git -C "$REPO_A" checkout -q -b master
git init -q "$REPO_B"
git -C "$REPO_B" remote add origin https://github.com/org/other.git
git -C "$REPO_B" checkout -q -b master

run_scoped_hook() {
  local expected="$1"
  local label="$2"
  local agterm_sid="$3"
  local agterm_pane="$4"
  local cwd="$5"
  local payload="$6"
  local stderr_file="$TMPDIR_TEST/stderr.txt"
  local rc=0
  local payload_with_cwd
  payload_with_cwd=$(printf '%s' "$payload" | jq --arg cwd "$cwd" '. + {cwd: $cwd}')
  TMPDIR="$TMPDIR_TEST" DEVKIT_DELIVERY_STATE_DIR="$LEDGER_DIR" AGTERM_ENABLED=1 AGTERM_SOCKET="" \
    AGTERM_SESSION_ID="$agterm_sid" AGTERM_PANE_ID="$agterm_pane" DEVKIT_DELIVERY_GATE_TTL=300 \
    sh "$HOOK" <<< "$payload_with_cwd" >/dev/null 2>"$stderr_file" || rc=$?
  if [ "$rc" -ne "$expected" ]; then
    fail "$label: expected exit $expected, got $rc (stderr: $(cat "$stderr_file"))"
  fi
}

# 7a. guard-rerun unlocks only matching run_id + repo + pane, matches AGTERM_SESSION_ID when payload.session_id differs, and is single-use.
AGTERM_SESSION_ID="agterm-s1" AGTERM_PANE_ID="pane-s1" DEVKIT_DELIVERY_STATE_DIR="$LEDGER_DIR" python3 "$COORD" guard-rerun \
  --remote github.com/org/repo --branch master --run-id 777 \
  --gh-run-json '{"databaseId":777,"workflowName":"Build","headBranch":"master","headSha":"sha777","status":"completed","conclusion":"failure"}' \
  --gh-runs-json '[{"databaseId":777,"headSha":"sha777","status":"completed","conclusion":"failure"}]' \
  --remote-tip sha777 --session agterm-s1 --pane-id pane-s1 >/dev/null

run_scoped_hook 2 "guard-rerun rejects sibling pane in same session" "agterm-s1" "pane-sibling" "$REPO_A" \
  "$(make_payload claude-conv-1 Bash command 'gh run rerun 777 --failed')"
run_scoped_hook 2 "guard-rerun rejects unrelated run_id 888" "agterm-s1" "pane-s1" "$REPO_A" \
  "$(make_payload claude-conv-1 Bash command 'gh run rerun 888 --failed')"
run_scoped_hook 2 "guard-rerun rejects different repo" "agterm-s1" "pane-s1" "$REPO_B" \
  "$(make_payload claude-conv-1 Bash command 'gh run rerun 777 --failed')"
run_scoped_hook 2 "guard-rerun does not unlock gh workflow run" "agterm-s1" "pane-s1" "$REPO_A" \
  "$(make_payload claude-conv-1 Bash command 'gh workflow run deploy-prod.yml --ref master')"
run_scoped_hook 0 "guard-rerun allows matching run_id via AGTERM_SESSION_ID+pane" "agterm-s1" "pane-s1" "$REPO_A" \
  "$(make_payload claude-conv-1 Bash command 'gh run rerun 777 --failed')"
run_scoped_hook 2 "guard-rerun decision is single-use" "agterm-s1" "pane-s1" "$REPO_A" \
  "$(make_payload claude-conv-1 Bash command 'gh run rerun 777 --failed')"

# 7b. git_ref submit unlocks ONLY git push on matching remote+branch+pane (handles redirections, subshells, --branches, --no-dry-run, --repo).
AGTERM_SESSION_ID="agterm-owner" AGTERM_PANE_ID="pane-owner" DEVKIT_DELIVERY_STATE_DIR="$LEDGER_DIR" python3 "$COORD" submit \
  --remote github.com/org/repo --branch master --required-sha sha111 \
  --session agterm-owner --pane-id pane-owner --batch-window 0 >/dev/null

run_scoped_hook 2 "git_ref submit rejects sibling pane" "agterm-owner" "pane-other" "$REPO_A" \
  "$(make_payload conv-owner Bash command 'git push origin HEAD:master')"
run_scoped_hook 2 "git_ref submit does not unlock gh workflow run" "agterm-owner" "pane-owner" "$REPO_A" \
  "$(make_payload conv-owner Bash command 'gh workflow run deploy-prod.yml --ref master -f branch=master -f expected_sha=sha111')"
run_scoped_hook 2 "submit push decision rejects wrong branch" "agterm-owner" "pane-owner" "$REPO_A" \
  "$(make_payload conv-owner Bash command 'git push origin HEAD:staging')"
run_scoped_hook 2 "submit push decision rejects wrong repo" "agterm-owner" "pane-owner" "$REPO_B" \
  "$(make_payload conv-owner Bash command 'git push origin HEAD:master')"
run_scoped_hook 2 "submit push decision rejects --repo override to other repo" "agterm-owner" "pane-owner" "$REPO_A" \
  "$(make_payload conv-owner Bash command 'git push --repo=https://github.com/org/other.git')"
run_scoped_hook 2 "submit push decision rejects multi-branch push" "agterm-owner" "pane-owner" "$REPO_A" \
  "$(make_payload conv-owner Bash command 'git push origin master staging')"
run_scoped_hook 2 "submit push decision rejects --all push" "agterm-owner" "pane-owner" "$REPO_A" \
  "$(make_payload conv-owner Bash command 'git push --all origin')"
run_scoped_hook 2 "submit push decision rejects --branches push" "agterm-owner" "pane-owner" "$REPO_A" \
  "$(make_payload conv-owner Bash command 'git push --branches origin')"
run_scoped_hook 2 "submit push decision catches --dry-run negated by --no-dry-run" "agterm-owner" "pane-owner" "$REPO_B" \
  "$(make_payload conv-owner Bash command 'git push --dry-run --no-dry-run origin master')"
run_scoped_hook 2 "submit push decision rejects branch deletion :master" "agterm-owner" "pane-owner" "$REPO_A" \
  "$(make_payload conv-owner Bash command 'git push origin :master')"
run_scoped_hook 2 "submit push decision rejects --delete master" "agterm-owner" "pane-owner" "$REPO_A" \
  "$(make_payload conv-owner Bash command 'git push --delete origin master')"
run_scoped_hook 2 "conditional || cd fails closed" "agterm-owner" "pane-owner" "$REPO_B" \
  "$(make_payload conv-owner Bash command "false || cd $REPO_A; git push origin master")"
run_scoped_hook 2 "conditional && cd fails closed after semicolon" "agterm-owner" "pane-owner" "$REPO_B" \
  "$(make_payload conv-owner Bash command "false && cd $REPO_A; git push origin master")"
run_scoped_hook 0 "subshell cd does not leak and redirection is not a refspec" "agterm-owner" "pane-owner" "$REPO_A" \
  "$(make_payload conv-owner Bash command "(cd $REPO_B && true); git push origin HEAD:refs/heads/master >/dev/null 2>&1")"
run_scoped_hook 2 "submit push decision is single-use" "agterm-owner" "pane-owner" "$REPO_A" \
  "$(make_payload conv-owner Bash command 'git push origin HEAD:master')"

# Release git_ref lease, then verify tool_input.workdir is honored when payload.cwd is absent.
AGTERM_SESSION_ID="agterm-owner" AGTERM_PANE_ID="pane-owner" DEVKIT_DELIVERY_STATE_DIR="$LEDGER_DIR" python3 "$COORD" release \
  --resource "git_ref:github.com/org/repo:master" --session agterm-owner --pane-id pane-owner --delivered-sha sha111 --no-notify >/dev/null
AGTERM_SESSION_ID="agterm-wd" AGTERM_PANE_ID="pane-wd" DEVKIT_DELIVERY_STATE_DIR="$LEDGER_DIR" python3 "$COORD" submit \
  --remote github.com/org/repo --branch master --required-sha sha112 \
  --session agterm-wd --pane-id pane-wd --batch-window 0 >/dev/null
# Verify tool_input.workdir takes precedence over payload.cwd.
rc=0
TMPDIR="$TMPDIR_TEST" DEVKIT_DELIVERY_STATE_DIR="$LEDGER_DIR" AGTERM_ENABLED=1 AGTERM_SOCKET="" \
  AGTERM_SESSION_ID="agterm-wd" AGTERM_PANE_ID="pane-wd" DEVKIT_DELIVERY_GATE_TTL=300 \
  sh "$HOOK" <<< "$(jq -n --arg cwd "$REPO_B" --arg wd "$REPO_A" '{session_id:"conv-wd",cwd:$cwd,tool_name:"exec_command",tool_input:{cmd:"git push origin master",workdir:$wd}}')" >/dev/null 2>&1 || rc=$?
[ "$rc" -eq 0 ] || fail "tool_input.workdir must take precedence over payload.cwd (got $rc)"

# 7c. deploy_dest submit does NOT unlock dispatch before guard-dispatch; guard-dispatch enforces workflow+branch+expected_sha+build_run_id+repo+pane+live lease.
AGTERM_SESSION_ID="agterm-owner" AGTERM_PANE_ID="pane-owner" DEVKIT_DELIVERY_STATE_DIR="$LEDGER_DIR" python3 "$COORD" submit \
  --remote github.com/org/repo --branch master --destination prod --required-sha sha111 \
  --session agterm-owner --pane-id pane-owner --batch-window 0 >/dev/null

run_scoped_hook 2 "deploy_dest submit does not unlock gh workflow run before guard-dispatch" "agterm-owner" "pane-owner" "$REPO_A" \
  "$(make_payload conv-owner Bash command 'gh workflow run deploy-prod.yml --ref master -f branch=master -f expected_sha=sha111 -f build_run_id=501')"

OP1=$(AGTERM_SESSION_ID="agterm-owner" AGTERM_PANE_ID="pane-owner" DEVKIT_DELIVERY_STATE_DIR="$LEDGER_DIR" python3 "$COORD" guard-dispatch \
  --remote github.com/org/repo --destination prod --workflow deploy-prod.yml \
  --branch master --expected-sha sha111 --build-run-id 501 --artifact-scope platforma \
  --gh-runs-json '[]' --session agterm-owner --pane-id pane-owner | jq -r '.operation_id')
[ -n "$OP1" ] && [ "$OP1" != "null" ] || fail "guard-dispatch did not return operation_id"

run_scoped_hook 2 "guard-dispatch rejects brand_all=true on single-brand token" "agterm-owner" "pane-owner" "$REPO_A" \
  "$(make_payload conv-owner Bash command 'gh workflow run deploy-prod.yml --ref master -f branch=master -f expected_sha=sha111 -f build_run_id=501 -f brand_all=true')"
run_scoped_hook 2 "guard-dispatch rejects inline GH_REPO override" "agterm-owner" "pane-owner" "$REPO_A" \
  "$(make_payload conv-owner Bash command 'GH_REPO=org/other gh workflow run deploy-prod.yml --ref master -f branch=master -f expected_sha=sha111 -f build_run_id=501 -f brands=platforma')"
run_scoped_hook 2 "guard-dispatch rejects missing expected_sha and build_run_id" "agterm-owner" "pane-owner" "$REPO_A" \
  "$(make_payload conv-owner Bash command 'gh workflow run deploy-prod.yml --ref master -f branch=master')"
run_scoped_hook 2 "guard-dispatch rejects tampered expected_sha" "agterm-owner" "pane-owner" "$REPO_A" \
  "$(make_payload conv-owner Bash command 'gh workflow run deploy-prod.yml --ref master -f branch=master -f expected_sha=evil -f build_run_id=501')"
run_scoped_hook 2 "guard-dispatch rejects -r short flag branch mismatch" "agterm-owner" "pane-owner" "$REPO_A" \
  "$(make_payload conv-owner Bash command 'gh workflow run deploy-prod.yml -r staging -f expected_sha=sha111 -f build_run_id=501')"
run_scoped_hook 2 "guard-dispatch rejects wrong workflow" "agterm-owner" "pane-owner" "$REPO_A" \
  "$(make_payload conv-owner Bash command 'gh workflow run other.yml --ref master -f branch=master -f expected_sha=sha111 -f build_run_id=501')"
run_scoped_hook 2 "guard-dispatch rejects wrong repo" "agterm-owner" "pane-owner" "$REPO_B" \
  "$(make_payload conv-owner Bash command 'gh workflow run deploy-prod.yml --ref master -f branch=master -f expected_sha=sha111 -f build_run_id=501')"

# Expire lease; even BEFORE takeover, expired lease must invalidate unused decision!
DEST_KEY="dest:prod"
python3 -c 'import sqlite3, sys; c = sqlite3.connect(sys.argv[1]); c.execute("UPDATE resources SET lease_expires_at = 1 WHERE resource_key = ?", (sys.argv[2],)); c.commit(); c.close()' "$LEDGER_DIR/ledger.db" "$DEST_KEY"
run_scoped_hook 2 "expired lease invalidates unused dispatch decision before takeover" "agterm-owner" "pane-owner" "$REPO_A" \
  "$(make_payload conv-owner Bash command 'gh workflow run deploy-prod.yml --ref master -f branch=master -f expected_sha=sha111 -f build_run_id=501')"

AGTERM_SESSION_ID="agterm-new" AGTERM_PANE_ID="pane-new" DEVKIT_DELIVERY_STATE_DIR="$LEDGER_DIR" python3 "$COORD" claim \
  --resource "$DEST_KEY" --session agterm-new --pane-id pane-new >/dev/null
run_scoped_hook 2 "stale generation dispatch decision is rejected after takeover" "agterm-owner" "pane-owner" "$REPO_A" \
  "$(make_payload conv-owner Bash command 'gh workflow run deploy-prod.yml --ref master -f branch=master -f expected_sha=sha111 -f build_run_id=501')"

# New owner must reconcile prior reserved operation before getting a fresh dispatch decision on the new generation.
reconcile_reason=$(AGTERM_SESSION_ID="agterm-new" AGTERM_PANE_ID="pane-new" DEVKIT_DELIVERY_STATE_DIR="$LEDGER_DIR" python3 "$COORD" guard-dispatch \
  --remote github.com/org/repo --destination prod --workflow deploy-prod.yml \
  --branch master --expected-sha sha111 --build-run-id 501 \
  --gh-runs-json '[]' --session agterm-new --pane-id pane-new | jq -r '.reason')
[ "$reconcile_reason" = "pending_operation_requires_reconciliation" ] || fail "expected pending_operation_requires_reconciliation after takeover with pending op, got $reconcile_reason"
AGTERM_SESSION_ID="agterm-new" AGTERM_PANE_ID="pane-new" DEVKIT_DELIVERY_STATE_DIR="$LEDGER_DIR" python3 "$COORD" guard-dispatch \
  --remote github.com/org/repo --destination prod --workflow deploy-prod.yml \
  --branch master --expected-sha sha111 --build-run-id 501 \
  --gh-runs-json '[]' --reconcile-op "$OP1" --session agterm-new --pane-id pane-new >/dev/null
run_scoped_hook 0 "new owner guard-dispatch allows matching pinned dispatch" "agterm-new" "pane-new" "$REPO_A" \
  "$(make_payload conv-new Bash command 'gh workflow run deploy-prod.yml --ref master -f branch=master -f expected_sha=sha111 -f build_run_id=501')"
run_scoped_hook 2 "new owner guard-dispatch is single-use" "agterm-new" "pane-new" "$REPO_A" \
  "$(make_payload conv-new Bash command 'gh workflow run deploy-prod.yml --ref master -f branch=master -f expected_sha=sha111 -f build_run_id=501')"

# 7d. queue_push issues a pane+branch-scoped single-use push decision while owner monitors a non-cancelling build,
# and invalidates if the owner releases the lease before push runs.
REPO_Q="$TMPDIR_TEST/repo-queue"
git init -q -b master "$REPO_Q"
git -C "$REPO_Q" config user.email "test@example.com"
git -C "$REPO_Q" config user.name "Test"
git -C "$REPO_Q" remote add origin https://github.com/org/queue-repo.git
mkdir -p "$REPO_Q/.github/workflows"
cat <<'EOF' > "$REPO_Q/.github/workflows/build.yml"
name: Build
on:
  push:
    branches: [master]
concurrency:
  group: build-master
  cancel-in-progress: false
EOF
echo "one" > "$REPO_Q/a.txt"
git -C "$REPO_Q" add .
git -C "$REPO_Q" commit -q -m "one"
SHA1=$(git -C "$REPO_Q" rev-parse HEAD)
echo "two" > "$REPO_Q/b.txt"
git -C "$REPO_Q" add .
git -C "$REPO_Q" commit -q -m "two"
SHA2=$(git -C "$REPO_Q" rev-parse HEAD)

AGTERM_SESSION_ID="agterm-q1" AGTERM_PANE_ID="pane-q1" DEVKIT_DELIVERY_STATE_DIR="$LEDGER_DIR" python3 "$COORD" submit \
  --repo "$REPO_Q" --branch master --required-sha "$SHA1" --active-run-id 555 --active-head-sha "$SHA1" \
  --session agterm-q1 --pane-id pane-q1 --batch-window 0 >/dev/null
Q_DEC=$(AGTERM_SESSION_ID="agterm-q2" AGTERM_PANE_ID="pane-q2" DEVKIT_DELIVERY_STATE_DIR="$LEDGER_DIR" python3 "$COORD" submit \
  --repo "$REPO_Q" --branch master --required-sha "$SHA2" \
  --session agterm-q2 --pane-id pane-q2 --batch-window 0 | jq -r '.decision')
[ "$Q_DEC" = "queue_push" ] || fail "expected queue_push decision, got $Q_DEC"

run_scoped_hook 2 "queue_push rejects sibling pane" "agterm-q2" "pane-other" "$REPO_Q" \
  "$(make_payload conv-q2 Bash command 'git push origin master')"
run_scoped_hook 2 "queue_push rejects wrong branch" "agterm-q2" "pane-q2" "$REPO_Q" \
  "$(make_payload conv-q2 Bash command 'git push origin HEAD:dev')"
run_scoped_hook 0 "queue_push allows matching fast-forward push while owner monitors" "agterm-q2" "pane-q2" "$REPO_Q" \
  "$(make_payload conv-q2 Bash command 'git push origin master')"
run_scoped_hook 2 "queue_push decision is single-use" "agterm-q2" "pane-q2" "$REPO_Q" \
  "$(make_payload conv-q2 Bash command 'git push origin master')"

# Issue a second queue_push, then release owner's lease -> unused queue_push decision must become invalid!
AGTERM_SESSION_ID="agterm-q3" AGTERM_PANE_ID="pane-q3" DEVKIT_DELIVERY_STATE_DIR="$LEDGER_DIR" python3 "$COORD" submit \
  --repo "$REPO_Q" --branch master --required-sha "$SHA2" \
  --session agterm-q3 --pane-id pane-q3 --batch-window 0 >/dev/null
AGTERM_SESSION_ID="agterm-q1" AGTERM_PANE_ID="pane-q1" DEVKIT_DELIVERY_STATE_DIR="$LEDGER_DIR" python3 "$COORD" release \
  --resource "git_ref:github.com/org/queue-repo:master" --session agterm-q1 --pane-id pane-q1 --delivered-sha "$SHA1" --no-notify >/dev/null
run_scoped_hook 2 "released owner lease invalidates unused queue_push decision" "agterm-q3" "pane-q3" "$REPO_Q" \
  "$(make_payload conv-q3 Bash command 'git push origin master')"

echo "delivery-coord-gate: all checks passed"
