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

        # Generation 2 monitor with platforma-only scope marks platforma intents delivered, requeues popovichfit, and releases lease
        ok_mon = self.run_cli(
            "monitor", "--resource", res_key, "--remote", "github.com/org/repo", "--branch", "master",
            "--workflow", "Deploy: Prod", "--run-id", "600", "--generation", "2", "--session", "sess-2", "--pane-id", "p2",
            "--deployed-sha", "sha-final", "--deployed-scope", "platforma",
            "--once", "--no-notify", "--assume-descendants",
            "--gh-runs-json", json.dumps([{"databaseId": 600, "workflowName": "Deploy: Prod", "headSha": "sha-final", "status": "completed", "conclusion": "success"}]),
        )
        self.assertEqual(ok_mon["status"], "success")
        self.assertEqual(len(ok_mon["notifications"]), 2)
        self.assertEqual(self.run_cli("resume", "--intent", pass_covered["intent_id"])["next_action"], "verify_live")
        uncov_resume = self.run_cli("resume", "--intent", pass_uncovered["intent_id"])
        self.assertEqual(uncov_resume["next_action"], "takeover_eligible")
        self.assertEqual(uncov_resume["intent"]["status"], "ready")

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


if __name__ == "__main__":
    unittest.main()
