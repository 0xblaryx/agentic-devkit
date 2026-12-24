#!/usr/bin/env python3
"""Unit and incident-replay tests for delivery-coord.py."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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

    def run_cli(self, *args: str) -> dict:
        res = subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            capture_output=True,
            text=True,
            env=self.env,
            check=False,
        )
        self.assertEqual(res.returncode, 0, f"stderr={res.stderr} stdout={res.stdout}")
        return json.loads(res.stdout)

    def test_atomic_single_owner_and_passenger_resume(self) -> None:
        first = self.run_cli(
            "submit", "--remote", "github.com/org/repo", "--branch", "master",
            "--destination", "grow-place:prod", "--required-sha", "aaa111",
            "--session", "sess-owner", "--pane-id", "pane-owner",
        )
        self.assertEqual(first["decision"], "owner")
        self.assertEqual(first["generation"], 1)
        self.assertTrue(first["decision_id"].startswith("dec-"))

        second = self.run_cli(
            "submit", "--remote", "github.com/org/repo", "--branch", "master",
            "--destination", "grow-place:prod", "--required-sha", "bbb222",
            "--session", "sess-pass", "--pane-id", "pane-pass",
        )
        self.assertEqual(second["decision"], "passenger")
        self.assertEqual(second["owner"]["session"], "sess-owner")

        resumed = self.run_cli("resume", "--intent", second["intent_id"])
        self.assertTrue(resumed["found"])
        self.assertEqual(resumed["next_action"], "wait_passenger")
        self.assertEqual(resumed["intent"]["required_sha"], "bbb222")

    def test_coalesce_window_and_green_release_precedence(self) -> None:
        waited = self.run_cli(
            "submit", "--remote", "github.com/org/repo", "--branch", "dev",
            "--required-sha", "ccc333", "--session", "sess-a", "--runner-busy",
            "--batch-window", "45", "--max-wait", "90",
        )
        self.assertEqual(waited["decision"], "coalesce_wait")
        self.assertGreater(waited["wait_seconds"], 0)

        green = self.run_cli(
            "submit", "--remote", "github.com/org/repo", "--branch", "master",
            "--destination", "grow-place:prod-green", "--required-sha", "ddd444",
            "--green-run-id", "9001", "--green-sha", "ddd444",
            "--session", "sess-b", "--runner-busy", "--batch-window", "45",
        )
        self.assertEqual(green["decision"], "owner")
        self.assertTrue(green["green_ready"])

    def test_stale_rerun_blocked_on_green_successor_or_tip_advance(self) -> None:
        failed_run = json.dumps({"databaseId": 100, "workflowName": "Build: Prod images", "headBranch": "master", "headSha": "oldsha", "status": "completed", "conclusion": "failure"})
        runs_with_green = json.dumps([
            {"databaseId": 101, "headSha": "newsha", "status": "completed", "conclusion": "success"},
            {"databaseId": 100, "headSha": "oldsha", "status": "completed", "conclusion": "failure"},
        ])
        out = self.run_cli(
            "guard-rerun", "--remote", "github.com/org/repo", "--branch", "master",
            "--run-id", "100", "--gh-run-json", failed_run, "--gh-runs-json", runs_with_green,
            "--remote-tip", "newsha", "--assume-descendants",
        )
        self.assertEqual(out["decision"], "use_green")
        self.assertEqual(out["green_run_id"], "101")

        runs_with_queued = json.dumps([
            {"databaseId": 102, "headSha": "newsha", "status": "pending", "conclusion": ""},
            {"databaseId": 100, "headSha": "oldsha", "status": "completed", "conclusion": "failure"},
        ])
        out2 = self.run_cli(
            "guard-rerun", "--remote", "github.com/org/repo", "--branch", "master",
            "--run-id", "100", "--gh-run-json", failed_run, "--gh-runs-json", runs_with_queued,
            "--remote-tip", "newsha", "--assume-descendants",
        )
        self.assertEqual(out2["decision"], "adopt_successor")
        self.assertEqual(out2["successor_run_id"], "102")

        runs_only_old = json.dumps([{"databaseId": 100, "headSha": "oldsha", "status": "completed", "conclusion": "failure"}])
        out3 = self.run_cli(
            "guard-rerun", "--remote", "github.com/org/repo", "--branch", "master",
            "--run-id", "100", "--gh-run-json", failed_run, "--gh-runs-json", runs_only_old,
            "--remote-tip", "brandnewtip", "--assume-descendants",
        )
        self.assertEqual(out3["decision"], "awaiting_successor")

        out4 = self.run_cli(
            "guard-rerun", "--remote", "github.com/org/repo", "--branch", "master",
            "--run-id", "100", "--gh-run-json", failed_run, "--gh-runs-json", runs_only_old,
            "--remote-tip", "oldsha", "--session", "sess-r",
        )
        self.assertEqual(out4["decision"], "allow_rerun")
        self.assertTrue(out4["decision_id"].startswith("dec-"))

    def test_guard_dispatch_blocks_second_owner_and_stale_generation(self) -> None:
        empty_runs = json.dumps([])
        first = self.run_cli(
            "guard-dispatch", "--remote", "github.com/org/repo", "--workflow", "deploy-prod.yml",
            "--branch", "master", "--destination", "grow-place:prod", "--expected-sha", "sha1",
            "--session", "sess-1", "--pane-id", "pane-1", "--gh-runs-json", empty_runs,
        )
        self.assertEqual(first["decision"], "allow_dispatch")
        self.assertEqual(first["generation"], 1)

        second = self.run_cli(
            "guard-dispatch", "--remote", "github.com/org/repo", "--workflow", "deploy-prod.yml",
            "--branch", "master", "--destination", "grow-place:prod", "--expected-sha", "sha1",
            "--session", "sess-2", "--pane-id", "pane-2", "--gh-runs-json", empty_runs,
        )
        self.assertEqual(second["decision"], "blocked")
        self.assertEqual(second["reason"], "active_owner_holds_destination")

        stale = self.run_cli(
            "guard-dispatch", "--remote", "github.com/org/repo", "--workflow", "deploy-prod.yml",
            "--branch", "master", "--destination", "grow-place:prod", "--expected-sha", "sha1",
            "--session", "sess-1", "--pane-id", "pane-1", "--generation", "0", "--gh-runs-json", empty_runs,
        )
        self.assertEqual(stale["decision"], "blocked")
        self.assertEqual(stale["reason"], "stale_generation")

    def test_guard_cancel_respects_project_policy(self) -> None:
        healthy = json.dumps({"databaseId": 200, "headBranch": "dev", "headSha": "s1", "status": "in_progress", "jobs": [{"conclusion": ""}]})
        refused = self.run_cli("guard-cancel", "--remote", "github.com/org/repo", "--run-id", "200", "--reason", "superseded", "--gh-run-json", healthy)
        self.assertEqual(refused["decision"], "refuse")

        allowed = self.run_cli("guard-cancel", "--remote", "github.com/org/repo", "--run-id", "200", "--reason", "superseded", "--allow-superseded-cancel", "--gh-run-json", healthy)
        self.assertEqual(allowed["decision"], "allow_cancel")

        failed_gate = json.dumps({"databaseId": 201, "headBranch": "dev", "headSha": "s2", "status": "in_progress", "jobs": [{"conclusion": "failure"}]})
        fg = self.run_cli("guard-cancel", "--remote", "github.com/org/repo", "--run-id", "201", "--reason", "failed_gate", "--gh-run-json", failed_gate)
        self.assertEqual(fg["decision"], "allow_cancel")

    def test_monitor_adopts_queue_replacement_without_waking_passengers_then_delivers(self) -> None:
        owner = self.run_cli(
            "submit", "--remote", "github.com/org/repo", "--branch", "dev",
            "--destination", "grow-place:staging", "--required-sha", "sha-a",
            "--session", "sess-owner", "--pane-id", "pane-owner",
            "--active-run-id", "500", "--active-head-sha", "sha-a",
        )
        passenger = self.run_cli(
            "submit", "--remote", "github.com/org/repo", "--branch", "dev",
            "--destination", "grow-place:staging", "--required-sha", "sha-b",
            "--session", "sess-pass", "--pane-id", "pane-pass",
        )
        res_key = owner["resource_key"]

        replaced = json.dumps([
            {"databaseId": 501, "headSha": "sha-superset", "status": "in_progress", "conclusion": ""},
            {"databaseId": 500, "headSha": "sha-a", "status": "completed", "conclusion": "cancelled"},
        ])
        step1 = self.run_cli(
            "monitor", "--resource", res_key, "--remote", "github.com/org/repo", "--branch", "dev",
            "--run-id", "500", "--once", "--no-notify", "--assume-descendants", "--gh-runs-json", replaced,
        )
        self.assertFalse(step1["terminal"])
        self.assertEqual(step1["status"], "superseded_adopted")
        self.assertEqual(step1["run_id"], "501")
        self.assertEqual(step1["passenger_wakeups"], 0)

        succeeded = json.dumps([
            {"databaseId": 501, "headSha": "sha-superset", "status": "completed", "conclusion": "success"},
        ])
        step2 = self.run_cli(
            "monitor", "--resource", res_key, "--remote", "github.com/org/repo", "--branch", "dev",
            "--run-id", "501", "--once", "--no-notify", "--assume-descendants", "--gh-runs-json", succeeded,
        )
        self.assertTrue(step2["terminal"])
        self.assertEqual(step2["status"], "success")
        self.assertEqual(len(step2["notifications"]), 2)

        resumed = self.run_cli("resume", "--intent", passenger["intent_id"])
        self.assertEqual(resumed["next_action"], "verify_live")
        self.assertEqual(resumed["intent"]["delivered_sha"], "sha-superset")
        self.assertEqual(len(resumed["notifications"]), 1)

        acked = self.run_cli("ack", "--event", resumed["notifications"][0]["event_id"])
        self.assertTrue(acked["acked"])


if __name__ == "__main__":
    unittest.main()
