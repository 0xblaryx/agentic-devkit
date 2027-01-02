#!/usr/bin/env python3
"""Unit and incident-replay tests for delivery-coord.py."""

from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "plugins/core/skills/git/scripts/delivery-coord.py"


def load_module():
    spec = importlib.util.spec_from_file_location("delivery_coord", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["delivery_coord"] = mod
    spec.loader.exec_module(mod)
    return mod


class DeliveryCoordTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = os.environ.copy()
        self.env["DEVKIT_DELIVERY_STATE_DIR"] = os.path.join(self.tmp.name, "state")

    def run_cli(self, *args: str, expect_ok: bool = True) -> dict:
        res = subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            capture_output=True,
            text=True,
            env=self.env,
            check=False,
        )
        if expect_ok:
            self.assertEqual(res.returncode, 0, f"stderr={res.stderr} stdout={res.stdout}")
        return json.loads(res.stdout)

    def test_atomic_single_owner_and_destination_submit_does_not_issue_dispatch_decision(self) -> None:
        first = self.run_cli(
            "submit", "--remote", "github.com/org/repo", "--branch", "master",
            "--destination", "grow-place:prod", "--required-sha", "aaa111",
            "--session", "sess-owner", "--pane-id", "pane-owner",
        )
        self.assertEqual(first["decision"], "owner")
        self.assertNotIn("decision_id", first)

        push_only = self.run_cli(
            "submit", "--remote", "github.com/org/repo", "--branch", "master",
            "--required-sha", "aaa111", "--session", "sess-owner", "--pane-id", "pane-owner",
        )
        self.assertEqual(push_only["decision"], "owner")
        self.assertTrue(push_only["decision_id"].startswith("dec-"))

        second = self.run_cli(
            "submit", "--remote", "github.com/org/repo", "--branch", "master",
            "--destination", "grow-place:prod", "--required-sha", "bbb222",
            "--session", "sess-pass", "--pane-id", "pane-pass",
        )
        self.assertEqual(second["decision"], "passenger")
        resumed = self.run_cli("resume", "--intent", second["intent_id"])
        self.assertEqual(resumed["next_action"], "wait_passenger")

    def test_coalescing_retry_does_not_extend_own_wait(self) -> None:
        waited = self.run_cli(
            "submit", "--remote", "github.com/org/repo", "--branch", "dev",
            "--required-sha", "ccc333", "--session", "sess-a", "--pane-id", "p-a",
            "--runner-busy", "--batch-window", "45", "--max-wait", "90",
        )
        self.assertEqual(waited["decision"], "coalesce_wait")
        retry_same = self.run_cli(
            "submit", "--remote", "github.com/org/repo", "--branch", "dev",
            "--required-sha", "ccc333", "--session", "sess-a", "--pane-id", "p-a",
            "--intent-id", waited["intent_id"], "--runner-busy", "--batch-window", "45", "--max-wait", "90",
        )
        self.assertEqual(retry_same["decision"], "coalesce_wait")
        self.assertEqual(retry_same["intent_id"], waited["intent_id"])
        self.assertLessEqual(retry_same["batch_window_until"], waited["batch_window_until"])

        db = sqlite3.connect(os.path.join(self.env["DEVKIT_DELIVERY_STATE_DIR"], "ledger.db"))
        db.execute("UPDATE resources SET batch_window_until = 1 WHERE resource_key = ?", (waited["resource_key"],))
        db.commit()
        db.close()

        after = self.run_cli(
            "submit", "--remote", "github.com/org/repo", "--branch", "dev",
            "--required-sha", "ccc333", "--session", "sess-a", "--pane-id", "p-a",
            "--intent-id", waited["intent_id"], "--runner-busy", "--batch-window", "45", "--max-wait", "90",
        )
        self.assertEqual(after["decision"], "owner")

    def test_guard_dispatch_blocks_same_owner_retry_and_reserved_fields(self) -> None:
        empty_runs = json.dumps([])
        bad = self.run_cli(
            "guard-dispatch", "--remote", "github.com/org/repo", "--workflow", "deploy-prod.yml",
            "--branch", "master", "--destination", "grow-place:prod", "--expected-sha", "sha1",
            "--session", "sess-1", "--pane-id", "pane-1", "--field", "expected_sha=evil",
            "--gh-runs-json", empty_runs, expect_ok=False,
        )
        self.assertIn("coordinator-owned key", bad["error"])

        first = self.run_cli(
            "guard-dispatch", "--remote", "github.com/org/repo", "--workflow", "deploy-prod.yml",
            "--branch", "master", "--destination", "grow-place:prod", "--expected-sha", "sha1",
            "--session", "sess-1", "--pane-id", "pane-1", "--gh-runs-json", empty_runs,
        )
        self.assertEqual(first["decision"], "allow_dispatch")

        dup_same = self.run_cli(
            "guard-dispatch", "--remote", "github.com/org/repo", "--workflow", "deploy-prod.yml",
            "--branch", "master", "--destination", "grow-place:prod", "--expected-sha", "sha1",
            "--session", "sess-1", "--pane-id", "pane-1", "--gh-runs-json", empty_runs,
        )
        self.assertEqual(dup_same["decision"], "blocked")
        self.assertEqual(dup_same["reason"], "pending_operation_requires_reconciliation")

        reconciled = self.run_cli(
            "guard-dispatch", "--remote", "github.com/org/repo", "--workflow", "deploy-prod.yml",
            "--branch", "master", "--destination", "grow-place:prod", "--expected-sha", "sha1",
            "--session", "sess-1", "--pane-id", "pane-1", "--reconcile-op", first["operation_id"],
            "--gh-runs-json", empty_runs,
        )
        self.assertEqual(reconciled["decision"], "allow_dispatch")

    def test_monitor_generation_takeover_scope_and_lease_release(self) -> None:
        owner = self.run_cli(
            "submit", "--remote", "github.com/org/repo", "--branch", "master",
            "--destination", "grow-place:prod", "--required-sha", "sha-a",
            "--artifact-scope", "platforma", "--session", "sess-1", "--pane-id", "p1",
            "--lease-ttl", "1",
        )
        pass_covered = self.run_cli(
            "submit", "--remote", "github.com/org/repo", "--branch", "master",
            "--destination", "grow-place:prod", "--required-sha", "sha-b",
            "--artifact-scope", "platforma", "--session", "sess-2", "--pane-id", "p2",
        )
        pass_uncovered = self.run_cli(
            "submit", "--remote", "github.com/org/repo", "--branch", "master",
            "--destination", "grow-place:prod", "--required-sha", "sha-c",
            "--artifact-scope", "popovichfit", "--session", "sess-3", "--pane-id", "p3",
        )
        res_key = owner["resource_key"]

        # Simulate lease expiry + takeover by sess-2
        db = sqlite3.connect(os.path.join(self.env["DEVKIT_DELIVERY_STATE_DIR"], "ledger.db"))
        db.execute("UPDATE resources SET lease_expires_at = 1 WHERE resource_key = ?", (res_key,))
        db.commit()
        db.close()

        taken = self.run_cli(
            "claim", "--resource", res_key, "--session", "sess-2", "--pane-id", "p2", "--expected-generation", "1",
        )
        self.assertTrue(taken["claimed"])
        self.assertEqual(taken["generation"], 2)

        # Former owner must NOT get own_rollout from resume
        old_resume = self.run_cli("resume", "--intent", owner["intent_id"])
        self.assertFalse(old_resume["is_live_owner"])
        self.assertEqual(old_resume["next_action"], "wait_passenger")

        # Stale generation 1 monitor must exit without overwriting generation 2
        stale_mon = self.run_cli(
            "monitor", "--resource", res_key, "--remote", "github.com/org/repo", "--branch", "master",
            "--workflow", "Deploy: Prod", "--run-id", "600", "--generation", "1", "--session", "sess-1", "--pane-id", "p1",
            "--once", "--no-notify",
            "--gh-runs-json", json.dumps([{"databaseId": 600, "workflowName": "Deploy: Prod", "headSha": "sha-final", "status": "completed", "conclusion": "success"}]),
        )
        self.assertEqual(stale_mon["status"], "superseded_generation")

        # Non-owner passing explicit --generation 2 must be rejected.
        non_owner_mon = self.run_cli(
            "monitor", "--resource", res_key, "--remote", "github.com/org/repo", "--branch", "master",
            "--workflow", "Deploy: Prod", "--run-id", "600", "--generation", "2", "--session", "sess-1", "--pane-id", "p1",
            "--once", "--no-notify",
            "--gh-runs-json", json.dumps([{"databaseId": 600, "workflowName": "Deploy: Prod", "headSha": "sha-final", "status": "completed", "conclusion": "success"}]),
        )
        self.assertEqual(non_owner_mon["status"], "not_owner")

        # Generation 2 monitor with platforma-only scope marks platforma intents delivered, requeues popovichfit with a lease_released wakeup, and releases lease
        ok_mon = self.run_cli(
            "monitor", "--resource", res_key, "--remote", "github.com/org/repo", "--branch", "master",
            "--workflow", "Deploy: Prod", "--run-id", "600", "--generation", "2", "--session", "sess-2", "--pane-id", "p2",
            "--deployed-sha", "sha-final", "--deployed-scope", "platforma",
            "--once", "--no-notify", "--assume-descendants",
            "--gh-runs-json", json.dumps([{"databaseId": 600, "workflowName": "Deploy: Prod", "headSha": "sha-final", "status": "completed", "conclusion": "success"}]),
        )
        self.assertEqual(ok_mon["status"], "success")
        self.assertEqual(len(ok_mon["notifications"]), 3)
        self.assertEqual(self.run_cli("resume", "--intent", pass_covered["intent_id"])["next_action"], "verify_live")
        uncov_resume = self.run_cli("resume", "--intent", pass_uncovered["intent_id"])
        self.assertEqual(uncov_resume["next_action"], "takeover_eligible")
        self.assertEqual(uncov_resume["intent"]["status"], "ready")
        self.assertEqual(len(uncov_resume["notifications"]), 1)
        self.assertEqual(json.loads(uncov_resume["notifications"][0]["payload_json"])["type"], "lease_released")

    def test_guard_rerun_strict_required_sha_and_cancel_required_job(self) -> None:
        failed_run = json.dumps({"databaseId": 100, "workflowName": "Build", "headBranch": "master", "headSha": "oldsha", "status": "completed", "conclusion": "failure"})
        runs = json.dumps([{"databaseId": 101, "headSha": "oldsha", "status": "completed", "conclusion": "success"}])
        # Distinct required_sha not covered by run_sha must be BLOCKED (not allowed to rerun stale SHA).
        blocked = self.run_cli(
            "guard-rerun", "--remote", "github.com/org/repo", "--branch", "master",
            "--run-id", "100", "--required-sha", "newer-required",
            "--gh-run-json", failed_run, "--gh-runs-json", runs, "--remote-tip", "oldsha",
        )
        self.assertEqual(blocked["decision"], "blocked")
        self.assertEqual(blocked["reason"], "run_does_not_cover_required_sha")

        # Cancel requires explicit --required-job and matching failure on current attempt.
        run_wrong_job = json.dumps({
            "databaseId": 300, "headBranch": "dev", "headSha": "s1", "status": "in_progress", "attempt": 2,
            "jobs": [{"name": "Optional lint", "conclusion": "failure", "attempt": 2}],
        })
        no_req = self.run_cli(
            "guard-cancel", "--remote", "github.com/org/repo", "--run-id", "300",
            "--reason", "failed_gate", "--gh-run-json", run_wrong_job,
        )
        self.assertEqual(no_req["decision"], "refuse")

        refused = self.run_cli(
            "guard-cancel", "--remote", "github.com/org/repo", "--run-id", "300",
            "--reason", "failed_gate", "--required-job", "PHPUnit", "--gh-run-json", run_wrong_job,
        )
        self.assertEqual(refused["decision"], "refuse")

        run_right_job = json.dumps({
            "databaseId": 300, "headBranch": "dev", "headSha": "s1", "status": "in_progress", "attempt": 2,
            "jobs": [{"name": "Test suite / PHPUnit", "conclusion": "failure", "attempt": 2}],
        })
        allowed = self.run_cli(
            "guard-cancel", "--remote", "github.com/org/repo", "--run-id", "300",
            "--reason", "failed_gate", "--required-job", "PHPUnit", "--gh-run-json", run_right_job,
        )
        self.assertEqual(allowed["decision"], "allow_cancel")

    def test_fallback_approve_scope_dedup_release_and_monitor_pin_safety(self) -> None:
        # fallback-approve must reject missing target fields.
        fb_err = self.run_cli("fallback-approve", "--operation", "dispatch", "--remote", "github.com/org/repo", expect_ok=False)
        self.assertIn("requires", fb_err["error"])

        # Same pane + same SHA with distinct artifact scopes must create distinct intent IDs.
        i1 = self.run_cli(
            "submit", "--remote", "github.com/org/repo", "--branch", "master",
            "--destination", "grow-place:prod", "--required-sha", "sha-same",
            "--artifact-scope", "platforma", "--session", "s-dup", "--pane-id", "p-dup",
        )
        i2 = self.run_cli(
            "submit", "--remote", "github.com/org/repo", "--branch", "master",
            "--destination", "grow-place:prod", "--required-sha", "sha-same",
            "--artifact-scope", "medvediva", "--session", "s-dup", "--pane-id", "p-dup",
        )
        self.assertNotEqual(i1["intent_id"], i2["intent_id"])

        # Sibling pane cannot release owner's lease.
        bad_rel = self.run_cli("release", "--resource", i1["resource_key"], "--session", "s-dup", "--pane-id", "p-sibling")
        self.assertFalse(bad_rel["released"])
        self.assertEqual(bad_rel["reason"], "not_owner")

        # guard-dispatch sets pinned_sha; active monitor poll with different headSha must not overwrite pinned_sha,
        # and terminal success without explicit --deployed-scope must NOT certify intents on deploy_dest.
        disp = self.run_cli(
            "guard-dispatch", "--remote", "github.com/org/repo", "--workflow", "deploy-prod.yml",
            "--branch", "master", "--destination", "grow-place:prod", "--expected-sha", "sha-pinned",
            "--session", "s-dup", "--pane-id", "p-dup", "--gh-runs-json", "[]",
        )
        self.assertEqual(disp["decision"], "allow_dispatch")
        # Pending op blocks bare release until reconciled.
        blocked_rel = self.run_cli("release", "--resource", i1["resource_key"], "--session", "s-dup", "--pane-id", "p-dup")
        self.assertFalse(blocked_rel["released"])
        self.assertEqual(blocked_rel["reason"], "pending_operation_requires_reconciliation")

        # Active poll with different headSha must preserve pinned_sha and NOT certify mismatch on completion.
        self.run_cli(
            "monitor", "--resource", i1["resource_key"], "--remote", "github.com/org/repo", "--branch", "master",
            "--workflow", "deploy-prod.yml", "--run-id", "700", "--generation", str(disp["generation"]),
            "--session", "s-dup", "--pane-id", "p-dup", "--once", "--no-notify",
            "--gh-runs-json", json.dumps([{"databaseId": 700, "workflowName": "deploy-prod.yml", "headSha": "sha-wrong", "status": "in_progress"}]),
        )
        self.run_cli(
            "monitor", "--resource", i1["resource_key"], "--remote", "github.com/org/repo", "--branch", "master",
            "--workflow", "deploy-prod.yml", "--run-id", "700", "--generation", str(disp["generation"]),
            "--session", "s-dup", "--pane-id", "p-dup", "--once", "--no-notify",
            "--gh-runs-json", json.dumps([{"databaseId": 700, "workflowName": "deploy-prod.yml", "headSha": "sha-wrong", "status": "completed", "conclusion": "success"}]),
        )
        self.assertNotEqual(self.run_cli("resume", "--intent", i1["intent_id"])["next_action"], "verify_live")

    def test_deliver_notification_does_not_mark_unregistered_agy_doorbell_delivered(self) -> None:
        mod = load_module()
        notif = {
            "event_id": "evt-1",
            "intent_id": "int-1",
            "session_id": "sid-1",
            "pane_id": "pane-1",
            "window_id": "",
            "pane": "left",
            "harness": "agy",
            "command": "agy",
            "payload_json": json.dumps({"summary": "done", "sha": "abc", "run_id": "1"}),
        }
        fake_res = subprocess.CompletedProcess([], 0, json.dumps({"receiver": "agy", "agy": {"doorbell": "unregistered"}}), "")
        with mock.patch.object(mod, "run_cmd", return_value=fake_res):
            transport, status, err = mod.deliver_notification(notif)
        self.assertEqual(transport, "mailbox_queued")
        self.assertEqual(status, "delivered_unwoken")
        self.assertIn("unregistered", err)

    def _init_git_repo_with_commits(self, workflow_yaml: str | None = None) -> tuple[str, str, str, str]:
        repo = os.path.join(self.tmp.name, f"repo-{len(os.listdir(self.tmp.name))}")
        os.makedirs(repo, exist_ok=True)
        git = lambda *a: subprocess.run(["git", "-C", repo, *a], check=True, capture_output=True, text=True)
        git("init", "-q", "-b", "master")
        git("config", "user.email", "test@example.com")
        git("config", "user.name", "Test")
        git("remote", "add", "origin", "https://github.com/org/repo.git")
        if workflow_yaml is not None:
            wf_dir = Path(repo) / ".github" / "workflows"
            wf_dir.mkdir(parents=True, exist_ok=True)
            (wf_dir / "auto-build-prod.yml").write_text(workflow_yaml, encoding="utf-8")
        (Path(repo) / "a.txt").write_text("base\n", encoding="utf-8")
        git("add", ".")
        git("commit", "-q", "-m", "base")
        sha1 = git("rev-parse", "HEAD").stdout.strip()
        (Path(repo) / "b.txt").write_text("descendant\n", encoding="utf-8")
        git("add", ".")
        git("commit", "-q", "-m", "descendant")
        sha2 = git("rev-parse", "HEAD").stdout.strip()
        git("checkout", "-q", "-b", "diverged", sha1)
        (Path(repo) / "c.txt").write_text("diverged\n", encoding="utf-8")
        git("add", ".")
        git("commit", "-q", "-m", "diverged")
        sha_div = git("rev-parse", "HEAD").stdout.strip()
        git("checkout", "-q", "master")
        return repo, sha1, sha2, sha_div

    def test_queue_push_for_fast_forward_descendant_behind_non_cancelling_monitor(self) -> None:
        non_cancelling_wf = (
            "name: Build Prod\n"
            "on:\n"
            "  push:\n"
            "    branches: [master]\n"
            "concurrency:\n"
            "  group: auto-build-prod\n"
            "  cancel-in-progress: false\n"
            "  queue: single\n"
        )
        repo, sha1, sha2, sha_div = self._init_git_repo_with_commits(non_cancelling_wf)

        # Owner claims branch (state='claimed', no active_run_id yet): second session must wait as passenger.
        owner = self.run_cli(
            "submit", "--repo", repo, "--branch", "master", "--required-sha", sha1,
            "--session", "s-owner", "--pane-id", "p-owner",
        )
        self.assertEqual(owner["decision"], "owner")
        while_claimed = self.run_cli(
            "submit", "--repo", repo, "--branch", "master", "--required-sha", sha2,
            "--session", "s-second", "--pane-id", "p-second",
        )
        self.assertEqual(while_claimed["decision"], "passenger")
        self.assertNotIn("decision_id", while_claimed)

        # Owner starts monitor -> transitions resource to state='building' with active_run_id.
        res_key = owner["resource_key"]
        mon_active = self.run_cli(
            "monitor", "--resource", res_key, "--repo", repo, "--branch", "master",
            "--workflow", "Build Prod", "--run-id", "901", "--generation", str(owner["generation"]),
            "--session", "s-owner", "--pane-id", "p-owner", "--once", "--no-notify",
            "--gh-runs-json", json.dumps([{"databaseId": 901, "workflowName": "Build Prod", "headSha": sha1, "status": "in_progress"}]),
        )
        self.assertEqual(mon_active["status"], "in_progress")

        # Same SHA (already covered by active run) stays passenger without duplicate push token.
        covered_pass = self.run_cli(
            "submit", "--repo", repo, "--branch", "master", "--required-sha", sha1,
            "--session", "s-covered", "--pane-id", "p-covered",
        )
        self.assertEqual(covered_pass["decision"], "passenger")
        self.assertNotIn("decision_id", covered_pass)

        # Clean fast-forward descendant gets queue_push with a scoped push decision token and leaves owner's generation intact.
        queued = self.run_cli(
            "submit", "--repo", repo, "--branch", "master", "--required-sha", sha2,
            "--intent-id", while_claimed["intent_id"], "--session", "s-second", "--pane-id", "p-second",
        )
        self.assertEqual(queued["decision"], "queue_push")
        self.assertTrue(queued["decision_id"].startswith("dec-"))
        self.assertEqual(queued["generation"], owner["generation"])

        # Another session with a diverged commit that is NOT a descendant of sha2 still can push if it descends from sha1,
        # whereas a commit whose parent is NOT sha1 (unrelated root) stays passenger.
        # Verify owner's monitor still succeeds without superseded_generation and wakes s-second via lease_released!
        mon_done = self.run_cli(
            "monitor", "--resource", res_key, "--repo", repo, "--branch", "master",
            "--workflow", "Build Prod", "--run-id", "901", "--generation", str(owner["generation"]),
            "--session", "s-owner", "--pane-id", "p-owner", "--once", "--no-notify",
            "--gh-runs-json", json.dumps([{"databaseId": 901, "workflowName": "Build Prod", "headSha": sha1, "status": "completed", "conclusion": "success"}]),
        )
        self.assertEqual(mon_done["status"], "success")
        # Owner + s-covered get delivery_completed; s-second (uncovered sha2) gets lease_released!
        self.assertEqual(self.run_cli("resume", "--intent", owner["intent_id"])["next_action"], "verify_live")
        self.assertEqual(self.run_cli("resume", "--intent", covered_pass["intent_id"])["next_action"], "verify_live")
        sec_resume = self.run_cli("resume", "--intent", queued["intent_id"])
        self.assertEqual(sec_resume["next_action"], "takeover_eligible")
        self.assertEqual(sec_resume["intent"]["status"], "ready")
        self.assertEqual(len(sec_resume["notifications"]), 1)
        self.assertEqual(json.loads(sec_resume["notifications"][0]["payload_json"])["type"], "lease_released")

    def test_queue_push_refused_when_workflow_cancels_in_progress(self) -> None:
        cancelling_wf = (
            "name: Build Prod\n"
            "on:\n"
            "  push:\n"
            "    branches:\n"
            "      - master\n"
            "concurrency:\n"
            "  group: auto-build-prod\n"
            "  cancel-in-progress: true\n"
        )
        repo, sha1, sha2, _ = self._init_git_repo_with_commits(cancelling_wf)
        owner = self.run_cli(
            "submit", "--repo", repo, "--branch", "master", "--required-sha", sha1,
            "--session", "s-owner", "--pane-id", "p-owner",
            "--active-run-id", "902", "--active-head-sha", sha1,
        )
        self.assertEqual(owner["decision"], "owner")
        blocked_pass = self.run_cli(
            "submit", "--repo", repo, "--branch", "master", "--required-sha", sha2,
            "--session", "s-second", "--pane-id", "p-second",
        )
        self.assertEqual(blocked_pass["decision"], "passenger")
        self.assertNotIn("decision_id", blocked_pass)

    def test_monitor_failure_and_release_wake_waiting_passengers_without_spamming_stale_ready(self) -> None:
        repo, sha1, sha2, _ = self._init_git_repo_with_commits(None)
        owner = self.run_cli(
            "submit", "--repo", repo, "--branch", "master", "--required-sha", sha1,
            "--session", "s-owner", "--pane-id", "p-owner",
            "--active-run-id", "903", "--active-head-sha", sha1,
        )
        res_key = owner["resource_key"]
        waiting = self.run_cli(
            "submit", "--repo", repo, "--branch", "master", "--required-sha", sha2,
            "--session", "s-wait", "--pane-id", "p-wait",
        )
        # Insert an old abandoned intent already in status='ready' — it must NOT be spammed on failure.
        db = sqlite3.connect(os.path.join(self.env["DEVKIT_DELIVERY_STATE_DIR"], "ledger.db"))
        db.execute(
            """
            INSERT INTO intents(
                intent_id, resource_key, repo_root, repo_remote, branch, destination,
                required_sha, artifact_scope, session_id, pane_id, window_id, pane,
                harness, command, role, status, delivered_sha, delivered_run_id, created_at, updated_at
            ) VALUES ('int-stale-ready', ?, ?, 'github.com/org/repo', 'master', '', 'deadbeef', 'all', 's-old', 'p-old', '', 'left', 'agy', 'agy', 'owner', 'ready', '', '', 1, 1)
            """,
            (res_key, repo),
        )
        db.commit()
        db.close()

        mon_fail = self.run_cli(
            "monitor", "--resource", res_key, "--repo", repo, "--branch", "master",
            "--workflow", "Build Prod", "--run-id", "903", "--generation", str(owner["generation"]),
            "--session", "s-owner", "--pane-id", "p-owner", "--once", "--no-notify",
            "--gh-runs-json", json.dumps([{"databaseId": 903, "workflowName": "Build Prod", "headSha": sha1, "status": "completed", "conclusion": "failure"}]),
        )
        self.assertEqual(mon_fail["status"], "failure")
        notified_ids = {n["intent_id"] for n in mon_fail["notifications"]}
        self.assertEqual(notified_ids, {owner["intent_id"], waiting["intent_id"]})
        self.assertNotIn("int-stale-ready", notified_ids)
        wait_resume = self.run_cli("resume", "--intent", waiting["intent_id"])
        self.assertEqual(wait_resume["next_action"], "takeover_eligible")
        self.assertEqual(json.loads(wait_resume["notifications"][0]["payload_json"])["type"], "lease_released")

        # Also test ack --intent (push-only closeout) and release waking waiting passengers.
        owner2 = self.run_cli(
            "submit", "--repo", repo, "--branch", "master", "--required-sha", sha1,
            "--session", "s-owner2", "--pane-id", "p-owner2",
            "--active-run-id", "904", "--active-head-sha", sha1,
        )
        push_only = self.run_cli(
            "submit", "--repo", repo, "--branch", "master", "--required-sha", sha2,
            "--session", "s-pushonly", "--pane-id", "p-pushonly",
        )
        self.assertEqual(push_only["decision"], "queue_push")
        # Another session cannot ack push_only's intent.
        bad_ack = self.run_cli("ack", "--intent", push_only["intent_id"], "--session", "s-other", "--pane-id", "p-other")
        self.assertFalse(bad_ack["acked"])
        self.assertEqual(bad_ack["reason"], "not_intent_owner")
        # Owner of push_only intent acks it -> marked delivered, won't be woken on release.
        good_ack = self.run_cli(
            "ack", "--intent", push_only["intent_id"], "--delivered-sha", sha2,
            "--session", "s-pushonly", "--pane-id", "p-pushonly",
        )
        self.assertTrue(good_ack["acked"])

        # A third waiting passenger stays batched -> release without delivered_sha must enqueue lease_released for it.
        pass3 = self.run_cli(
            "submit", "--repo", repo, "--branch", "master", "--required-sha", sha2,
            "--session", "s-pass3", "--pane-id", "p-pass3",
        )
        rel = self.run_cli(
            "release", "--resource", res_key, "--session", "s-owner2", "--pane-id", "p-owner2", "--no-notify",
        )
        self.assertTrue(rel["released"])
        p3_resume = self.run_cli("resume", "--intent", pass3["intent_id"])
        self.assertEqual(len(p3_resume["notifications"]), 1)
        self.assertEqual(json.loads(p3_resume["notifications"][0]["payload_json"])["type"], "lease_released")
        self.assertEqual(len(self.run_cli("resume", "--intent", push_only["intent_id"])["notifications"]), 0)
        # Release must never self-notify the caller.
        self.assertEqual(len(self.run_cli("resume", "--intent", owner2["intent_id"])["notifications"]), 0)

    def test_submit_supersedes_older_sha_and_caps_notifications_one_per_pane_and_no_release_self_notify(self) -> None:
        repo, sha1, sha2, _ = self._init_git_repo_with_commits(None)
        first = self.run_cli(
            "submit", "--repo", repo, "--branch", "master", "--required-sha", sha1,
            "--session", "s-dup-pane", "--pane-id", "p-dup-pane",
            "--active-run-id", "910", "--active-head-sha", sha1,
        )
        second = self.run_cli(
            "submit", "--repo", repo, "--branch", "master", "--required-sha", sha2,
            "--session", "s-dup-pane", "--pane-id", "p-dup-pane",
            "--active-run-id", "910", "--active-head-sha", sha2,
        )
        self.assertNotEqual(first["intent_id"], second["intent_id"])
        first_resumed = self.run_cli("resume", "--intent", first["intent_id"])
        self.assertEqual(first_resumed["intent"]["status"], "superseded")
        self.assertEqual(first_resumed["next_action"], "superseded")

        # Failed run emits exactly 1 notification for the pane (never 2).
        mon_fail = self.run_cli(
            "monitor", "--resource", first["resource_key"], "--repo", repo, "--branch", "master",
            "--workflow", "Build", "--run-id", "910", "--generation", str(second["generation"]),
            "--session", "s-dup-pane", "--pane-id", "p-dup-pane", "--once", "--no-notify",
            "--gh-runs-json", json.dumps([{"databaseId": 910, "workflowName": "Build", "headSha": sha2, "status": "completed", "conclusion": "cancelled"}]),
        )
        self.assertEqual(len(mon_fail["notifications"]), 1)
        self.assertEqual(mon_fail["notifications"][0]["intent_id"], second["intent_id"])

        # Same pane with 2 distinct artifact scopes on deploy_dest still gets at most 1 notification on success,
        # while BOTH intents transition to delivered.
        d1 = self.run_cli(
            "submit", "--remote", "github.com/org/repo", "--branch", "master", "--destination", "prod",
            "--required-sha", sha2, "--artifact-scope", "platforma",
            "--session", "s-multi-scope", "--pane-id", "p-multi-scope",
        )
        d2 = self.run_cli(
            "submit", "--remote", "github.com/org/repo", "--branch", "master", "--destination", "prod",
            "--required-sha", sha2, "--artifact-scope", "medvediva",
            "--session", "s-multi-scope", "--pane-id", "p-multi-scope",
        )
        self.assertNotEqual(d1["intent_id"], d2["intent_id"])
        mon_ok = self.run_cli(
            "monitor", "--resource", d1["resource_key"], "--remote", "github.com/org/repo", "--branch", "master",
            "--workflow", "Deploy: Prod", "--run-id", "911", "--generation", str(d2["generation"]),
            "--session", "s-multi-scope", "--pane-id", "p-multi-scope",
            "--deployed-sha", sha2, "--deployed-scope", "all", "--once", "--no-notify",
            "--gh-runs-json", json.dumps([{"databaseId": 911, "workflowName": "Deploy: Prod", "headSha": sha2, "status": "completed", "conclusion": "success"}]),
        )
        self.assertEqual(len(mon_ok["notifications"]), 1)
        self.assertEqual(self.run_cli("resume", "--intent", d1["intent_id"])["next_action"], "verify_live")
        self.assertEqual(self.run_cli("resume", "--intent", d2["intent_id"])["next_action"], "verify_live")

        # Push-only release with --delivered-sha marks caller delivered without self-notifying, while waking other peer.
        rel_owner = self.run_cli(
            "submit", "--repo", repo, "--branch", "master", "--required-sha", sha2,
            "--session", "s-rel-owner", "--pane-id", "p-rel-owner",
        )
        rel_peer = self.run_cli(
            "submit", "--repo", repo, "--branch", "master", "--required-sha", sha1,
            "--session", "s-rel-peer", "--pane-id", "p-rel-peer",
        )
        rel_out = self.run_cli(
            "release", "--resource", rel_owner["resource_key"], "--repo", repo,
            "--session", "s-rel-owner", "--pane-id", "p-rel-owner",
            "--delivered-sha", sha2, "--no-notify",
        )
        self.assertTrue(rel_out["released"])
        self.assertEqual(rel_out["delivered_intents"], 2)
        self.assertEqual(len(self.run_cli("resume", "--intent", rel_owner["intent_id"])["notifications"]), 0)
        self.assertEqual(len(self.run_cli("resume", "--intent", rel_peer["intent_id"])["notifications"]), 1)

    def test_delivery_indicator_lifecycle_heartbeat_and_coexistence(self) -> None:
        import importlib.util
        import signal
        import time

        ind_path = SCRIPT.parent / "delivery_indicator.py"
        spec = importlib.util.spec_from_file_location("test_delivery_indicator", str(ind_path))
        assert spec and spec.loader
        ind_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ind_mod)

        tmp_root = Path(self.tmp.name)
        ind_dir = tmp_root / "indicator-reg"
        codex_dir = tmp_root / "codex-reg"
        log_file = tmp_root / "fake-agtermctl.log"
        fake_ctl = tmp_root / "fake-agtermctl"
        fake_ctl.write_text(
            f"#!/bin/sh\nprintf '%s\\n' \"$*\" >> '{log_file}'\nexit 0\n",
            encoding="utf-8",
        )
        fake_ctl.chmod(0o755)

        def read_calls() -> list[str]:
            if not log_file.is_file():
                return []
            return [line for line in log_file.read_text(encoding="utf-8").splitlines() if line.strip()]

        base_env = {
            **self.env,
            "DEVKIT_DELIVERY_INDICATOR_DIR": str(ind_dir),
            "DEVKIT_CODEX_ACTIVE_DIR": str(codex_dir),
            "AGTERM_ENABLED": "1",
            "AGTERM_SESSION_ID": "sess-ind-1",
            "AGTERM_PANE_ID": "pane-ind-1",
            "AGTERM_WINDOW_ID": "win-ind-1",
            "AGTERM_SOCKET": "/tmp/fake.sock",
            "AGTERMCTL": str(fake_ctl),
        }

        # 1. --once and missing AGTERM_ENABLED never touch agtermctl.
        repo, sha1, _, _ = self._init_git_repo_with_commits(None)
        sub = self.run_cli(
            "submit", "--repo", repo, "--branch", "master", "--destination", "prod-ind",
            "--required-sha", sha1, "--session", "sess-ind-1", "--pane-id", "pane-ind-1",
        )
        res_once = subprocess.run(
            [
                sys.executable, str(SCRIPT), "monitor",
                "--resource", sub["resource_key"], "--repo", repo, "--branch", "master",
                "--workflow", "CI", "--run-id", "777", "--generation", str(sub["generation"]),
                "--session", "sess-ind-1", "--pane-id", "pane-ind-1", "--once", "--no-notify",
                "--gh-runs-json", json.dumps([{"databaseId": 777, "workflowName": "CI", "headSha": sha1, "status": "in_progress"}]),
            ],
            env=base_env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(json.loads(res_once.stdout)["status"], "in_progress")
        self.assertEqual(read_calls(), [])

        # 2. Rejected ownership (not_owner / superseded_generation) never touches agtermctl.
        res_rej = subprocess.run(
            [
                sys.executable, str(SCRIPT), "monitor",
                "--resource", sub["resource_key"], "--repo", repo, "--branch", "master",
                "--workflow", "CI", "--run-id", "777", "--generation", str(sub["generation"] + 99),
                "--session", "sess-ind-1", "--pane-id", "pane-ind-1", "--no-notify",
            ],
            env=base_env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(json.loads(res_rej.stdout)["status"], "superseded_generation")
        self.assertEqual(read_calls(), [])

        # 3. Direct DeliveryIndicator heartbeat, animation kick, run update, multi-monitor aggregation & SIGKILL reap.
        old_env = os.environ.copy()
        try:
            os.environ.update(base_env)
            with ind_mod.DeliveryIndicator(
                enabled=True,
                requested_session="sess-ind-1",
                resource="dest:prod-ind",
                generation=1,
                run_id="777",
                branch="master",
                workflow="CI",
                pane_id="pane-ind-1",
                heartbeat_interval=0.08,
            ) as ind1:
                self.assertTrue(ind_mod.has_delivery_monitors("sess-ind-1"))
                self.assertTrue(ind_mod.has_delivery_monitors("sess-ind-1", pane_id="pane-ind-1"))
                self.assertFalse(ind_mod.has_delivery_monitors("sess-ind-1", pane_id="pane-other"))
                # Wait long enough for >= 3 heartbeats (animation kick fires on 3rd).
                time.sleep(0.32)
                ind1.update(run_id="888")
                time.sleep(0.12)

                # Second overlapping monitor (e.g. replacement generation or second resource) on same session.
                with ind_mod.DeliveryIndicator(
                    enabled=True,
                    requested_session="sess-ind-1",
                    resource="dest:staging-ind",
                    generation=2,
                    run_id="999",
                    branch="develop",
                    workflow="Deploy",
                    pane_id="pane-ind-2",
                    heartbeat_interval=0.08,
                ):
                    time.sleep(0.15)
                    entries = ind_mod.live_delivery_entries("sess-ind-1")
                    self.assertEqual(len(entries), 2)
                # Exiting ind2 must keep ind1's session info (never --clear while ind1 is live).
                self.assertTrue(ind_mod.has_delivery_monitors("sess-ind-1"))

            calls = read_calls()
            self.assertTrue(any("session info " in c and "#777" in c for c in calls), calls)
            self.assertTrue(any("session info " in c and "#888" in c for c in calls), calls)
            self.assertTrue(any("2 CI monitors:" in c for c in calls), calls)
            self.assertTrue(any("session progress set 0" in c for c in calls), calls)
            self.assertTrue(any("session progress indeterminate" in c and "--pane-id pane-ind-1" in c for c in calls), calls)
            self.assertTrue(any("session info --clear" in c for c in calls), calls)
            self.assertTrue(any("session progress clear" in c and "--pane-id pane-ind-1" in c for c in calls), calls)
            self.assertFalse(ind_mod.has_delivery_monitors("sess-ind-1"))

            # Crash/SIGKILL reaping: orphan .json with unlocked .lock is immediately ignored & cleaned up.
            sdir = ind_mod.session_registry_dir("sess-ind-1")
            sdir.mkdir(parents=True, exist_ok=True)
            stale_json = sdir / "999999-deadbeef.json"
            stale_lock = sdir / "999999-deadbeef.lock"
            stale_lock.write_text("", encoding="utf-8")
            stale_json.write_text(json.dumps({"pid": 999999, "token": "deadbeef", "started_at": time.time()}), encoding="utf-8")
            self.assertFalse(ind_mod.has_delivery_monitors("sess-ind-1"))
            self.assertFalse(stale_json.exists())
        finally:
            os.environ.clear()
            os.environ.update(old_env)

        # 4. --daemon startup-ready handshake guarantees registration before parent exits + SIGTERM cleans up.
        log_file.unlink(missing_ok=True)
        daemon_res = subprocess.run(
            [
                sys.executable, str(SCRIPT), "monitor",
                "--resource", sub["resource_key"], "--repo", repo, "--branch", "master",
                "--workflow", "CI", "--run-id", "777", "--generation", str(sub["generation"]),
                "--session", "sess-ind-1", "--pane-id", "pane-ind-1", "--interval", "20",
                "--daemon", "--no-notify",
                "--gh-runs-json", json.dumps([{"databaseId": 777, "workflowName": "CI", "headSha": sha1, "status": "in_progress"}]),
            ],
            env=base_env,
            capture_output=True,
            text=True,
            check=True,
        )
        daemon_out = json.loads(daemon_res.stdout)
        self.assertTrue(daemon_out["started"])
        dpid = int(daemon_out["pid"])
        try:
            # Immediately after parent returns, --has-watchers MUST already exit 0 (no startup race).
            probe = subprocess.run(
                [sys.executable, str(ind_path), "--has-watchers"],
                env=base_env,
                check=False,
            )
            self.assertEqual(probe.returncode, 0)
            self.assertTrue(any("session info " in c and "#777" in c for c in read_calls()))
        finally:
            os.kill(dpid, signal.SIGTERM)
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                try:
                    os.kill(dpid, 0)
                except ProcessLookupError:
                    break
                time.sleep(0.05)

        probe_after = subprocess.run(
            [sys.executable, str(ind_path), "--has-watchers"],
            env=base_env,
            check=False,
        )
        self.assertEqual(probe_after.returncode, 1)
        self.assertTrue(any("session info --clear" in c for c in read_calls()))
        self.assertTrue(any("session progress clear" in c for c in read_calls()))

        # 5. patch_status_wrapper patches stock Linux/Firebat wrapper idempotently.
        wrapper = tmp_root / "agterm-agent-status.sh"
        wrapper.write_text('#!/bin/bash\nstate=$1\nshift\necho "$state" "$@"\n', encoding="utf-8")
        wrapper.chmod(0o755)
        bdir = tmp_root / "wrapper-bak"
        self.assertTrue(ind_mod.patch_status_wrapper(wrapper, backup_dir=bdir).startswith("patched"))
        self.assertTrue(ind_mod.patch_status_wrapper(wrapper, backup_dir=bdir).startswith("ok"))


if __name__ == "__main__":
    unittest.main()
