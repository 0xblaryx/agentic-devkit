import json
import signal
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from project_manager import watchers


class WatcherTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.active, self.state = Path(tmp, "active"), Path(tmp, "state")
        self.enterContext(patch.multiple(watchers, ACTIVE_ROOT=self.active, STATE_ROOT=self.state))
        self.file = self.active / "session/12.json"
        self.file.parent.mkdir(parents=True)
        self.record = dict(pid=12, pgid=12, lstart="start", thread="id", pane_id="pane", label="private")
        self.file.write_text(json.dumps(self.record))
        self.table = {12: (1, 12, "start", "Python"), 14: (12, 12, "later", "/usr/bin/gh")}
        self.prefix = f"python3 {watchers.WORKER} --_worker --thread id --poll-seconds 5.0 --label private"
        gh = "gh run watch 789 -R org/repo --interval 10 --exit-status"
        self.commands = {12: self.prefix + " -- " + gh, 14: gh}
        self.enterContext(patch.object(watchers, "_processes", return_value=self.table))
        self.enterContext(patch.object(watchers, "_command", side_effect=self.commands.get))
        self.enterContext(patch.object(watchers, "_ps", return_value="start"))
        self.enterContext(patch("shutil.which", return_value="/usr/bin/gh"))
        self.leader = self.enterContext(patch.object(watchers, "_leader", create=True, return_value=10))
        self.table[10] = (1, 10, "before", "-zsh")
        self.kill = self.enterContext(patch("os.kill"))

    def jobs(self):
        return watchers.inventory("session", "pane")

    def test_github(self):
        job = dict(pid=12, lstart="start", kind="github", repo="org/repo", run="789")
        job.update(child=14, child_start="later", thread="id")
        self.assertEqual(self.jobs(), [job])
        self.assertFalse(watchers.inventory("session", "other"))
        self.kill.side_effect = lambda *args: (self.table.clear(), self.file.unlink())
        self.assertTrue(watchers.cancel_github("session", "pane", job))
        self.kill.assert_called_once_with(12, signal.SIGTERM)

    def test_revalidate(self):
        job = self.jobs()[0]
        self.commands[14] += " --extra"
        self.assertNotEqual(self.jobs()[0]["kind"], "github")
        self.assertFalse(watchers.cancel_github("session", "pane", job))
        self.table[12] = (1, 12, "reused", "Python")
        self.assertEqual(self.jobs(), [])
        self.assertFalse(watchers.cancel_github("session", "pane", job))
        self.kill.assert_not_called()

    def test_lookalike_child(self):
        self.table[14] = (12, 12, "later", "/tmp/lookalike/gh")
        self.assertEqual(self.jobs()[0]["kind"], "unknown")

    def test_unconfirmed_shutdown(self):
        job = self.jobs()[0]
        with patch.object(watchers, "STOP_SECONDS", 0, create=True):
            self.assertFalse(watchers.cancel_github("session", "pane", job))

    def test_remaining_child_blocks_success(self):
        job = self.jobs()[0]
        self.kill.side_effect = lambda *args: (self.table.pop(12), self.file.unlink())
        with patch.object(watchers, "STOP_SECONDS", 0.01), patch.object(watchers.time, "sleep"):
            self.assertFalse(watchers.cancel_github("session", "pane", job))

    def test_log_is_carried_without_command(self):
        self.file.write_text(json.dumps(dict(self.record, log="/tmp/job.log")))
        job = self.jobs()[0]
        self.assertEqual(job["log"], "/tmp/job.log")
        self.assertNotIn("private", json.dumps(job))

    def test_legacy_observer_requires_target_in_selected_pane(self):
        self.file.write_text(json.dumps(dict(self.record, pane_id="")))
        self.commands[12] = self.prefix + " --watch-pid 14"
        self.assertEqual(self.jobs()[0]["kind"], "unknown")
        self.table[14] = (10, 14, "later", "node")
        self.commands[14] = "node dist/scenarios/run-blackbox-benchmark.js --mode demo"
        self.assertEqual(len(self.jobs()), 1)
        self.assertEqual(watchers.benchmark_pid(self.jobs()[0]), 14)

    def test_registered_drain(self):
        self.commands[12] = self.prefix + " --watch-pid 14"
        self.commands[14] = "node dist/scenarios/run-blackbox-benchmark.js"
        self.table[14] = (10, 14, "later", "node")
        self.record.update(drain_target=14, drain_lstart="later")
        self.file.write_text(json.dumps(self.record))
        job = self.jobs()[0]
        folder = self.file.parent
        with patch.object(watchers.checkpoint, "_validate", return_value=["case"]):
            watchers.expect_drain(job, folder, "a" * 32)
        marker = json.loads(self.file.with_suffix(".drain").read_text())
        self.assertEqual(marker["nonce"], "a" * 32)
        self.assertEqual(marker["pid"], 14)
        self.table[14] = (10, 14, "stale", "node")
        with self.assertRaises(watchers.ProjectError):
            watchers.expect_drain(job, folder, "b" * 32)
        self.kill.assert_not_called()

    def test_ambiguous_worker(self):
        self.file.write_text(json.dumps(dict(self.record, pane_id="")))
        self.assertEqual(self.jobs()[0]["kind"], "unknown")

    def test_unregistered_child(self):
        self.file.unlink()
        self.table[12] = (10, 12, "start", "codex")
        self.table[14] = (12, 14, "later", "node")
        self.commands[14] = "node dist/scenarios/run-blackbox-benchmark.js --mode demo"
        job = self.jobs()[0]
        self.assertEqual(watchers.benchmark_pid(job), 14)
        self.table[14] = (12, 14, "reused", "node")
        self.assertIsNone(watchers.benchmark_pid(job))
        self.table.pop(14)
        self.table[15] = (12, 15, "time", "npm exec chrome-devtools-mcp@latest --headless")
        self.table[16] = (12, 16, "time", "Python")
        self.commands[16] = "python3 -u /home/test/quotio-statusline.py"
        self.table[17] = (12, 17, "time", "php")
        self.commands[17] = "php artisan boost:mcp"
        self.table[18] = (12, 18, "time", "npm exec shadcn-vue@2.6.2 mcp")
        self.table[19] = (18, 19, "time", "node")
        self.commands[19] = "node /repo/node_modules/shadcn-vue/dist/index.js mcp"
        self.table[20] = (12, 20, "time", "node")
        self.commands[20] = "node /home/test/.local/share/agentic-devkit/adapters/_lib/mcp-sse.mjs http://127.0.0.1:3030/__mcp/sse"
        self.table[21] = (12, 21, "time", "npm exec @mobilenext/mobile-mcp@latest")
        self.table[22] = (21, 22, "time", "node")
        self.commands[22] = "node /home/test/node_modules/@mobilenext/mobile-mcp/lib/index.js"
        self.table[26] = (12, 26, "time", "npm exec shadcn@latest mcp")
        self.table[27] = (26, 27, "time", "node")
        self.commands[27] = "node /home/test/.npm/_npx/hash/node_modules/.bin/shadcn mcp"
        self.table[28] = (21, 28, "time", "node")
        self.commands[28] = "node /home/test/.npm/_npx/hash/node_modules/.bin/mcp-server-mobile"
        self.table[29] = (15, 29, "time", "node")
        self.commands[29] = "node /home/test/.npm/_npx/hash/node_modules/.bin/chrome-devtools-mcp --headless"
        self.table[31] = (12, 31, "time", "Python")
        self.commands[31] = "python3 /home/test/.agents/skills/devkit-pair/scripts/mailbox-chat.py claude-hook"
        self.assertEqual(self.jobs(), [])
        self.table[23] = (12, 23, "time", "php")
        self.commands[23] = "php artisan queue:work"
        self.table[24] = (12, 24, "time", "php")
        self.commands[24] = "php artisan boost:mcp --extra"
        self.table[25] = (12, 25, "time", "node")
        self.commands[25] = "node /tmp/other/adapters/_lib/mcp-sse.mjs http://127.0.0.1:3030/__mcp/sse"
        self.table[30] = (12, 30, "time", "node")
        self.commands[30] = "node /home/test/.npm/_npx/hash/node_modules/.bin/shadcn add button"
        self.assertEqual([j["pid"] for j in self.jobs()], [23, 24, 25, 30])

    def test_stoppable_jobs_excludes_external_and_github_and_pid0(self):
        # PID 12 is a GitHub watcher with child 14; PID 20 is an external --watch-pid target; PID 30 is pane-owned.
        self.table[15] = (10, 15, "start", "codex")
        self.table[30] = (15, 30, "later", "node")
        self.commands[30] = "node scripts/build.js"
        self.table[20] = (1, 20, "later", "sleep")
        self.commands[20] = "sleep 999"
        stoppable = watchers.stoppable_jobs("session", "pane")
        self.assertEqual([item["pid"] for item in stoppable], [30])
        self.assertNotIn("build.js", stoppable[0]["label"])

    def test_stop_local_never_signals_pid0_or_protected_or_shared_pgid(self):
        self.file.unlink()
        self.table[15] = (10, 15, "start", "codex")
        self.table[30] = (15, 15, "later", "node")  # shares pgid 15 with agent!
        self.commands[30] = "node build.js"
        with patch("os.killpg") as killpg, patch.object(watchers.time, "sleep"):
            watchers.stop_local("session", "pane", term_seconds=0.0)
        killpg.assert_not_called()
        self.kill.assert_any_call(30, signal.SIGTERM)
        for call in self.kill.call_args_list:
            self.assertGreater(call.args[0], 1)
            self.assertNotEqual(call.args[0], 15)

    def test_direct_pane_process(self):
        self.file.unlink()
        self.table[10] = (1, 10, "before", "node")
        self.commands[10] = "node dist/scenarios/run-blackbox-benchmark.js"
        self.assertEqual(watchers.benchmark_pid(self.jobs()[0]), 10)

    def test_single_digit_day_hook(self):
        self.file.unlink()
        folder = self.state / "session/panes/pane/items"
        folder.mkdir(parents=True)
        self.table[12] = (1, 12, "Mon Jan  5 09:00:00 2026", "Python")
        owner = dict(self.record, lstart="Mon Jan 5 09:00:00 2026")
        (folder / "item.json").write_text(json.dumps(dict(kind="watcher", owner=owner)))
        self.assertEqual(len(self.jobs()), 1)

    def test_hooked_sibling(self):
        self.file.unlink()
        folder = self.state / "session/panes/pane"
        (folder / "items").mkdir(parents=True)
        (self.state / "session/owner.json").write_text(json.dumps(dict(self.record, pane_id="other")))
        for kind in ("tool", "subagent", "watcher"):
            (folder / "items/item.json").write_text(json.dumps(dict(kind=kind, owner=self.record)))
            self.assertTrue(self.jobs())
            self.assertFalse(watchers.inventory("session", "other"))

    def test_nonportable(self):
        self.commands[12] = self.prefix + " -- bash -c private"
        self.assertEqual(self.jobs(), [dict(pid=12, lstart="start", kind="runner", target=14, target_lstart="later")])
        self.commands[12] = self.prefix + " --watch-pid 14"

        self.assertEqual(self.jobs(), [dict(pid=12, lstart="start", kind="pid", target=14, target_lstart="later")])
        self.assertFalse(watchers.cancel_github("session", "pane", self.jobs()[0]))
        self.kill.assert_not_called()

    def test_corrupt_and_hook(self):
        self.file.write_text("{")
        self.assertEqual(self.jobs()[0]["kind"], "unknown")
        self.file.unlink()
        folder = self.state / "session"
        (folder / "items").mkdir(parents=True)
        (folder / "owner.json").write_text(json.dumps(self.record))
        item = folder / "items/job.json"
        item.write_text(json.dumps(dict(kind="watcher", label="private")))
        self.assertEqual(self.jobs()[0]["kind"], "unknown")
        self.assertTrue(watchers.inventory("session", "other"))
        item.write_text(json.dumps(dict(kind="watcher", expires_at=1)))
        self.assertFalse(self.jobs())

    def test_delivery_monitor_discovered_and_protected(self):
        import os

        mod = watchers._load_delivery_indicator()
        self.assertIsNotNone(mod)
        self.file.unlink()
        reg_dir = self.state / "delivery-active"
        env = {
            "DEVKIT_DELIVERY_INDICATOR_DIR": str(reg_dir),
            "AGTERM_ENABLED": "1",
            "AGTERM_SESSION_ID": "session",
            "AGTERM_PANE_ID": "pane",
            "AGTERMCTL": "/bin/true",
        }
        with patch.dict(os.environ, env):
            with mod.DeliveryIndicator(
                enabled=True,
                requested_session="session",
                resource="dest:production",
                generation=5,
                run_id="53289173307",
                branch="master",
                workflow="CI",
                pane_id="pane",
                heartbeat_interval=60.0,
            ):
                found = self.jobs()
                self.assertEqual(len(found), 1)
                self.assertEqual(found[0]["kind"], "delivery_monitor")
                self.assertEqual(found[0]["resource"], "dest:production")
                self.assertEqual(found[0]["run"], "53289173307")
                self.assertFalse(watchers.inventory("session", "other"))
                self.assertFalse(watchers.cancel_github("session", "pane", found[0]))
            self.assertFalse(self.jobs())


class ProcessTableTests(unittest.TestCase):
    def test_zombie_processes_ignored_in_process_table(self):
        uid = watchers.os.getuid()
        sample = (
            f"  10     1    10   {uid} Ss   Thu Dec 24 16:00:00 2026 -zsh\n"
            f"  12    10    12   {uid} Z    Thu Dec 24 16:01:00 2026 (Python)\n"
            f"  13    10    13   {uid} S+   Thu Dec 24 16:02:00 2026 agy\n"
        )
        with patch.object(watchers, "_ps", return_value=sample):
            table = watchers._processes()
        self.assertIn(10, table)
        self.assertIn(13, table)
        self.assertNotIn(12, table)


if __name__ == "__main__":
    unittest.main()
