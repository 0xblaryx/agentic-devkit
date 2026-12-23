import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from project_manager import checkpoint, core


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.head = "a" * 40
        self.name = "bb-2026-12-23T15-44-24-566Z-98765"
        self.run_dir = self.root / checkpoint.BASE / self.head / self.name
        (self.run_dir / "cases").mkdir(parents=True)
        self.manifest = self.run_dir / "run-manifest.json"
        self.manifest.write_text(json.dumps(dict(schemaVersion=2, gitSha=self.head, dirty=False)))
        self.case = self.run_dir / "cases/v5__case.json"
        self.case.write_text('{"scenarioId":"case","status":"PASS"}')
        (self.run_dir / ".env").write_text("private")
        self.staging = self.root / "data"
        self.staging.mkdir()
        self.enterContext(patch.object(checkpoint, "running", return_value=False))

    def capture(self):
        return checkpoint.capture(self.root, self.head, self.name, self.staging)

    def claim(self):
        self.identity = dict(pid=4321, nonce="b" * 32)
        self.marker = self.run_dir / "handoff-active.json"
        self.marker.write_text(json.dumps(self.identity))
        self.gate = self.run_dir / ("handoff-open-" + self.identity["nonce"])
        self.gate.touch()
        self.request = self.run_dir / ("handoff-drain-" + self.identity["nonce"])
        self.ack = self.run_dir / ("handoff-drained-" + self.identity["nonce"] + ".json")
        self.manifest.write_text(json.dumps(dict(schemaVersion=2, gitSha=self.head, dirty=False,
                                                 plannedObligations=["v5::case", "v5::next"])))
        self.case.write_text('{"arm":"v5","scenarioId":"case","status":"PASS"}')
        self.alive = self.enterContext(patch.object(checkpoint, "_alive", return_value=True))
        self.enterContext(patch.object(checkpoint.payload, "_ref", return_value=self.head))
        self.enterContext(patch.object(checkpoint.payload, "_git", return_value=b""))

    def test_closed_scheduler_cannot_leave_unacknowledged_request(self):
        self.claim()
        folder, nonce = checkpoint.active(self.root, self.head, 4321)
        self.gate.unlink()
        with self.assertRaises(core.ProjectError):
            checkpoint.request(folder, 4321, nonce)
        self.assertFalse(self.request.exists())
        with self.assertRaises(core.ProjectError):
            checkpoint.active(self.root, self.head, 4321)

    def test_drain(self):
        self.claim()
        folder, nonce = checkpoint.active(self.root, self.head, 4321)
        self.assertEqual(folder, self.run_dir)
        args = folder, 4321, nonce
        checkpoint.request(*args)
        checkpoint.request(*args)
        self.assertFalse(self.gate.exists())
        self.assertEqual(self.request.read_bytes(), b"")
        self.assertFalse(checkpoint.drained(*args))
        self.ack.write_text(json.dumps(dict(self.identity, completed=1, remaining=1)))
        self.assertFalse(checkpoint.drained(*args))
        self.marker.unlink()
        self.assertFalse(checkpoint.drained(*args))
        self.alive.return_value = False
        self.assertTrue(checkpoint.drained(*args))
        self.assertTrue(self.capture())
        self.ack.write_text(json.dumps(dict(self.identity, completed=2, remaining=0)))
        with self.assertRaises(core.ProjectError):
            self.capture()

    def test_old_or_replaced_runner(self):
        self.claim()
        with self.assertRaises(core.ProjectError):
            checkpoint.active(self.root, self.head, 98765)
        with self.assertRaises(core.ProjectError):
            checkpoint.request(self.run_dir, 4321, "c" * 32)
        with self.assertRaises(core.ProjectError):
            self.capture()
        self.request.symlink_to(self.case)
        with self.assertRaises(core.ProjectError):
            checkpoint.request(self.run_dir, 4321, self.identity["nonce"])

    def test_ambiguous_claim_or_dirty_checkout(self):
        self.claim()
        with patch.object(checkpoint.payload, "_git", return_value=b" M tracked"), self.assertRaises(core.ProjectError):
            checkpoint.active(self.root, self.head, 4321)
        second = self.run_dir.with_name("bb-2026-01-03T15-44-24-566Z-98766")
        second.mkdir()
        (second / self.marker.name).write_bytes(self.marker.read_bytes())
        (second / self.manifest.name).write_bytes(self.manifest.read_bytes())
        with self.assertRaises(core.ProjectError):
            checkpoint.active(self.root, self.head, 4321)

    def test_no_ack_after_exit(self):
        self.claim()
        args = self.run_dir, 4321, self.identity["nonce"]
        checkpoint.request(*args)
        self.marker.unlink()
        self.alive.return_value = False
        with self.assertRaises(core.ProjectError):
            checkpoint.drained(*args)
        with self.assertRaises(core.ProjectError):
            self.capture()

    def test_restore(self):
        record = self.capture()
        target = self.root / "checkpoint"
        checkpoint.restore(self.staging, target, record)
        self.assertEqual((target / "cases" / self.case.name).read_bytes(), self.case.read_bytes())
        self.assertFalse((target / ".env").exists())
        self.assertFalse(list(self.staging.iterdir()))

    def test_changed_or_unsafe(self):
        record = self.capture()
        (self.staging / "checkpoint-0").write_text("other")
        with self.assertRaises(core.ProjectError):
            checkpoint.restore(self.staging, self.root / "checkpoint", record)
        self.case.unlink()
        self.case.symlink_to(self.manifest)
        with self.assertRaises(core.ProjectError):
            self.capture()

    def test_live_or_mismatched(self):
        with patch.object(checkpoint, "running", return_value=True), self.assertRaises(core.ProjectError):
            self.capture()
        self.manifest.write_text('{"schemaVersion":2,"gitSha":"other"}')
        with self.assertRaises(core.ProjectError):
            self.capture()


if __name__ == "__main__":
    unittest.main()
