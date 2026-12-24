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

# 5. peers.py --repo unlocks delivery actions within TTL.
run_hook 0 "peers.py discovery succeeds" on 300 \
  "$(make_payload s5 Bash command 'python3 /path/plugins/core/skills/git/scripts/peers.py --repo /repo')"
run_hook 0 "git push allowed after discovery" on 300 \
  "$(make_payload s5 Bash command 'git push origin HEAD:master')"
run_hook 0 "gh workflow run allowed after discovery" on 300 \
  "$(make_payload s5 Bash command 'gh workflow run deploy-prod.yml')"
run_hook 0 "gh run rerun allowed after discovery" on 300 \
  "$(make_payload s5 Bash command 'gh run rerun 48068127728 --failed')"

# 6. Stale marker (older than TTL) blocks again until fresh discovery.
printf '1000\n' > "$TMPDIR_TEST/devkit-delivery-peers-s5"
run_hook 2 "stale marker blocks push after build wait" on 300 \
  "$(make_payload s5 Bash command 'git push origin master')"
run_hook 0 "followup does not resurrect expired marker" on 300 \
  "$(make_payload s5 Bash command 'python3 /x/peer-chat.py --coordination --to grok')"
run_hook 2 "still blocked until fresh peers.py" on 300 \
  "$(make_payload s5 Bash command 'gh run rerun 48068127728 --failed')"

# 7. Fresh marker is refreshed by peer-chat.py --coordination.
run_hook 0 "fresh discovery" on 300 \
  "$(make_payload s6 Bash command 'python3 /x/peers.py --repo=/repo')"
now_minus_200=$(( $(date +%s) - 200 ))
printf '%s\n' "$now_minus_200" > "$TMPDIR_TEST/devkit-delivery-peers-s6"
run_hook 0 "peer-chat --coordination refreshes fresh marker" on 300 \
  "$(make_payload s6 Bash command 'python3 /x/peer-chat.py --coordination --to grok')"
run_hook 0 "push allowed under tighter TTL after refresh" on 30 \
  "$(make_payload s6 Bash command 'git push origin master')"

# 8. gh run watch requires an explicit --interval / -i >= 20s (even outside agterm and under wrappers).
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

# 9. Scoped SQLite decisions from delivery-coord.py unlock only the matching operation/run_id.
LEDGER_DIR="$TMPDIR_TEST/ledger"
COORD="$ROOT/plugins/core/skills/git/scripts/delivery-coord.py"
DEVKIT_DELIVERY_STATE_DIR="$LEDGER_DIR" python3 "$COORD" guard-rerun \
  --remote github.com/org/repo --branch master --run-id 777 \
  --gh-run-json '{"databaseId":777,"workflowName":"Build","headBranch":"master","headSha":"sha777","status":"completed","conclusion":"failure"}' \
  --gh-runs-json '[{"databaseId":777,"headSha":"sha777","status":"completed","conclusion":"failure"}]' \
  --remote-tip sha777 --session s_scoped >/dev/null
rc=0
TMPDIR="$TMPDIR_TEST" DEVKIT_DELIVERY_STATE_DIR="$LEDGER_DIR" AGTERM_ENABLED=1 AGTERM_SOCKET="" DEVKIT_DELIVERY_GATE_TTL=300 \
  sh "$HOOK" <<< "$(make_payload s_scoped Bash command 'gh run rerun 777 --failed')" >/dev/null 2>&1 || rc=$?
[ "$rc" -eq 0 ] || fail "scoped guard-rerun decision must allow matching run_id 777 (got $rc)"
rc=0
TMPDIR="$TMPDIR_TEST" DEVKIT_DELIVERY_STATE_DIR="$LEDGER_DIR" AGTERM_ENABLED=1 AGTERM_SOCKET="" DEVKIT_DELIVERY_GATE_TTL=300 \
  sh "$HOOK" <<< "$(make_payload s_scoped Bash command 'gh run rerun 888 --failed')" >/dev/null 2>&1 || rc=$?
[ "$rc" -eq 2 ] || fail "scoped guard-rerun decision for 777 must block unrelated run_id 888 (got $rc)"
rc=0
TMPDIR="$TMPDIR_TEST" DEVKIT_DELIVERY_STATE_DIR="$LEDGER_DIR" AGTERM_ENABLED=1 AGTERM_SOCKET="" DEVKIT_DELIVERY_GATE_TTL=300 \
  sh "$HOOK" <<< "$(make_payload s_scoped Bash command 'gh workflow run deploy-prod.yml')" >/dev/null 2>&1 || rc=$?
[ "$rc" -eq 2 ] || fail "scoped guard-rerun decision must not unlock gh workflow run (got $rc)"

echo "delivery-coord-gate: all checks passed"
