#!/usr/bin/env bash
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPTS=(
  agy-adapter.sh
  babysit-skill.sh
  browser-oracles.sh
  browser-policy.sh
  claude-adapter.sh
  cleanup-visual-loop.sh
  coder-gate.sh
  codex-adapter.sh
  comment-gate.sh
  context-efficiency.sh
  css-routing.sh
  delivery-coord.sh
  delivery-coord-gate.sh
  delivery-peers.sh
  cursor-adapter.sh
  demo-skill.sh
  grok-adapter.sh
  dev-server-gate.sh
  devkit-update.sh
  diff-budget.sh
  doc-canaries.sh
  estimate-skill.sh
  install-doctor.sh
  jev-skill.sh
  jev-feedback.sh
  learn-skill.sh
  mcp-parity.sh
  no-clobber.sh
  nontech.sh
  output-style.sh
  plan-format.sh
  pair-prompt-gate.sh
  mailbox-chat.sh
  peer-chat.sh
  peer-cli-gate.sh
  project-manager.sh
  qwen-adapter.sh
  resolve.sh
  review-qa.sh
  shellcheck.sh
  session-recovery.sh
  skill-catalog.sh
  skill-eval.sh
  stack-plugins.sh
  timesheet-skill.sh
)

usage() {
  echo "Usage: $(basename "$0") [-j N | --jobs N]" >&2
  exit 2
}

jobs="${DEVKIT_TEST_JOBS:-1}"
while [ "$#" -gt 0 ]; do
  case "$1" in
    -j|--jobs)
      [ "$#" -ge 2 ] || usage
      jobs="$2"
      shift 2
      ;;
    -j*)
      jobs="${1#-j}"
      shift
      ;;
    --jobs=*)
      jobs="${1#--jobs=}"
      shift
      ;;
    -h|--help)
      usage
      ;;
    *)
      usage
      ;;
  esac
done

case "$jobs" in
  ''|0*|*[!0-9]*)
    echo "Invalid job count: $jobs (expected integer 1..64)" >&2
    exit 2
    ;;
esac
if [ "${#jobs}" -gt 2 ] || [ "$jobs" -gt 64 ]; then
  echo "Invalid job count: $jobs (expected integer 1..64)" >&2
  exit 2
fi

if [ -n "${TMPDIR:-}" ] && { [ ! -d "$TMPDIR" ] || [ ! -w "$TMPDIR" ] || [ ! -x "$TMPDIR" ]; }; then
  echo "ERROR: invalid TMPDIR: $TMPDIR" >&2
  exit 1
fi

export PYTHONDONTWRITEBYTECODE=1
unset CODEX_HOME CURSOR_HOME AGY_HOME AGY_CONFIG_HOME GROK_HOME QWEN_HOME

# One preflight for the whole suite. Individual scripts used to handle interpreter
# dependencies inconsistently — some fell back with a message, some imported blind —
# so a missing one surfaced as an unrelated assertion failure or, worse, as a check
# that silently searched nothing.
missing=()
for bin in jq git python3; do
  command -v "$bin" >/dev/null 2>&1 || missing+=("$bin")
done
if command -v python3 >/dev/null 2>&1; then
  python3 -c 'import tomllib' 2>/dev/null || missing+=("python3 tomllib (needs Python 3.11+)")
  # PyYAML specifically, not "PyYAML or ruby": context-efficiency.sh measures the
  # catalog metadata budget with it and has no ruby path, so ruby-only would pass
  # the preflight and then skip the budget silently.
  python3 -c 'import yaml' 2>/dev/null || missing+=("python3 PyYAML (YAML frontmatter parsing)")
fi
if [ "${#missing[@]}" -gt 0 ]; then
  printf 'MISSING DEPENDENCY: %s\n' "${missing[@]}" >&2
  exit 1
fi
command -v rg >/dev/null 2>&1 || echo "NOTE: ripgrep not found — conduct-loading checks fall back to grep"

exec python3 -c '
import os
import shutil
import signal
import site
import subprocess
import sys
import tempfile
import time


def _write_bytes(data: bytes) -> None:
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()


def _pgid_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _signal_pgid(pgid: int, sig: int) -> None:
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def _terminate_groups(active: dict, extra_pgids: set, grace: float = 2.0, mask_signals: bool = False) -> list:
    if mask_signals:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)

    pgids = set(extra_pgids) | set(active.keys())
    for pgid in pgids:
        _signal_pgid(pgid, signal.SIGTERM)

    deadline = time.monotonic() + grace
    while time.monotonic() < deadline:
        for pid, entry in list(active.items()):
            if entry["proc"].poll() is not None:
                del active[pid]
        if not active and not any(_pgid_alive(pgid) for pgid in pgids):
            break
        time.sleep(0.02)

    for pgid in pgids:
        if _pgid_alive(pgid):
            _signal_pgid(pgid, signal.SIGKILL)

    still_unreaped = set()
    for pid, entry in list(active.items()):
        try:
            entry["proc"].wait(timeout=2.0)
            del active[pid]
        except subprocess.TimeoutExpired:
            still_unreaped.add(pid)

    kill_deadline = time.monotonic() + 2.0
    while time.monotonic() < kill_deadline:
        for pid, entry in list(active.items()):
            if entry["proc"].poll() is not None:
                del active[pid]
                still_unreaped.discard(pid)
        if not active and not any(_pgid_alive(pgid) for pgid in pgids):
            break
        time.sleep(0.02)

    unresolved = sorted(still_unreaped | set(active.keys()) | {pgid for pgid in pgids if _pgid_alive(pgid)})
    for pgid in pgids:
        if pgid not in unresolved:
            extra_pgids.discard(pgid)
    return unresolved


def _emit_result(script: str, log_path: str, rc: int) -> None:
    _write_bytes(f"=== {script} ===\n".encode())
    try:
        with open(log_path, "rb") as fh:
            shutil.copyfileobj(fh, sys.stdout.buffer)
            sys.stdout.buffer.flush()
    except OSError as exc:
        _write_bytes(f"ERROR: failed to read log {log_path}: {exc}\n".encode())
    status = "PASS" if rc == 0 else "FAIL"
    _write_bytes(f"{status}: {script}\n\n".encode())


def main() -> int:
    root = sys.argv[1]
    raw_jobs = sys.argv[2]
    scripts = sys.argv[3:]

    if not raw_jobs.isdigit() or len(raw_jobs) > 2:
        sys.stderr.write(f"Invalid job count: {raw_jobs} (expected integer 1..64)\n")
        return 2
    jobs = int(raw_jobs)
    if not (1 <= jobs <= 64):
        sys.stderr.write(f"Invalid job count: {raw_jobs} (expected integer 1..64)\n")
        return 2

    base_env = os.environ.copy()
    base_env["PYTHONDONTWRITEBYTECODE"] = "1"
    for var in ("CODEX_HOME", "CURSOR_HOME", "AGY_HOME", "AGY_CONFIG_HOME", "GROK_HOME", "QWEN_HOME"):
        base_env.pop(var, None)
    if not base_env.get("PYTHONUSERBASE"):
        try:
            user_base = site.getuserbase()
            if user_base:
                base_env["PYTHONUSERBASE"] = user_base
        except Exception:
            pass

    raw_tmp = base_env.get("TMPDIR", "")
    if raw_tmp:
        base_tmp = raw_tmp.rstrip("/") or "/"
        if not os.path.isdir(base_tmp) or not os.access(base_tmp, os.W_OK | os.X_OK):
            sys.stderr.write(f"ERROR: invalid TMPDIR: {raw_tmp}\n")
            return 1
    else:
        base_tmp = tempfile.gettempdir()

    try:
        run_tmp = tempfile.mkdtemp(prefix="devkit-run-all-", dir=base_tmp)
    except OSError as exc:
        sys.stderr.write(f"ERROR: failed to create temp directory in {base_tmp}: {exc}\n")
        return 1

    pending_signal = None

    def _on_signal(signum: int, _frame) -> None:
        nonlocal pending_signal
        if pending_signal is None:
            pending_signal = signum

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    active = {}
    tracked_pgids = set()
    failed_indices = set()
    exit_code = 0

    try:
        next_idx = 0
        total = len(scripts)
        while pending_signal is None and (next_idx < total or active):
            while pending_signal is None and len(active) < jobs and next_idx < total:
                script = scripts[next_idx]
                slug = script[:-3] if script.endswith(".sh") else script
                script_dir = os.path.join(run_tmp, f"{next_idx}-{slug}")
                for sub in ("home", "tmp", "xdg-config", "xdg-data", "xdg-cache", "xdg-state"):
                    os.makedirs(os.path.join(script_dir, sub), exist_ok=True)
                log_path = os.path.join(script_dir, "output.log")
                env = base_env.copy()
                env["HOME"] = os.path.join(script_dir, "home")
                env["TMPDIR"] = os.path.join(script_dir, "tmp")
                env["XDG_CONFIG_HOME"] = os.path.join(script_dir, "xdg-config")
                env["XDG_DATA_HOME"] = os.path.join(script_dir, "xdg-data")
                env["XDG_CACHE_HOME"] = os.path.join(script_dir, "xdg-cache")
                env["XDG_STATE_HOME"] = os.path.join(script_dir, "xdg-state")
                log_fh = open(log_path, "wb")
                try:
                    proc = subprocess.Popen(
                        ["bash", os.path.join(root, "tests", script)],
                        stdin=subprocess.DEVNULL,
                        stdout=log_fh,
                        stderr=subprocess.STDOUT,
                        env=env,
                        start_new_session=True,
                    )
                    tracked_pgids.add(proc.pid)
                    active[proc.pid] = {
                        "idx": next_idx,
                        "script": script,
                        "log_path": log_path,
                        "proc": proc,
                    }
                finally:
                    log_fh.close()
                next_idx += 1

            if pending_signal is not None:
                break

            progressed = False
            for pid, entry in list(active.items()):
                if pending_signal is not None:
                    break
                rc = entry["proc"].poll()
                if rc is not None:
                    del active[pid]
                    if _pgid_alive(pid):
                        unresolved_one = _terminate_groups({}, {pid}, grace=0.5, mask_signals=False)
                        if not unresolved_one:
                            tracked_pgids.discard(pid)
                    else:
                        tracked_pgids.discard(pid)
                    _emit_result(entry["script"], entry["log_path"], rc)
                    if rc != 0:
                        failed_indices.add(entry["idx"])
                    progressed = True
            if pending_signal is not None:
                break
            if not progressed and active:
                time.sleep(0.02)

        if pending_signal is not None:
            exit_code = 128 + pending_signal
        else:
            failures = [scripts[i] for i in range(total) if i in failed_indices]
            if failures:
                joined = " ".join(failures)
                _write_bytes(f"FAILED: {joined}\n".encode())
                exit_code = 1
            else:
                _write_bytes(b"All tests passed.\n")
                exit_code = 0
    except OSError as exc:
        sys.stderr.write(f"ERROR: test runner failure: {exc}\n")
        exit_code = 1
    finally:
        unresolved = []
        if active or tracked_pgids:
            unresolved = _terminate_groups(active, tracked_pgids, grace=2.0, mask_signals=True)
        if unresolved:
            sys.stderr.write(
                f"ERROR: unresolved process group(s) remained alive after SIGKILL: {unresolved}; "
                f"retaining temp dir {run_tmp}\n"
            )
            if exit_code == 0:
                exit_code = 1
        elif os.path.isdir(run_tmp):
            shutil.rmtree(run_tmp, ignore_errors=False)

    return exit_code


sys.exit(main())
' "$ROOT" "$jobs" "${SCRIPTS[@]}"
