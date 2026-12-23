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
        self.assertEqual(self.jobs(), [])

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


if __name__ == "__main__":
    unittest.main()
