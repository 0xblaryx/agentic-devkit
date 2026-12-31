import hashlib
import importlib
import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from project_manager import core, destination, handoff, state


fixtures = importlib.import_module("project-handoff")


class DestinationTests(unittest.TestCase):
    setUp = fixtures.HandoffTests.setUp
    load = fixtures.HandoffTests.load
    commit = fixtures.HandoffTests.commit

    def prepare(self):
        self.projects = self.load()
        plan = destination.preview(self.projects, str(self.remote), "feature/test")
        self.assertEqual((plan["base_branch"], plan["base"]), ("develop", self.initial))
        self.manifest = dict(plan, origin=str(self.remote), head=self.initial, handoff_id="task",
                             included=[], excluded=[])
        self.payload = self.enterContext(patch.object(destination, "payload"))

    def receive(self, summary="Finish it"):
        return destination.receive(self.projects, self.manifest, self.base, summary)

    def test_replay_and_conflicts(self):
        self.prepare()
        first = self.receive()
        self.assertFalse(first["replayed"])
        doc = Path(first["document"])
        self.assertEqual(doc.stat().st_mode & 0o777, 0o600)
        self.assertIn("Finish it", doc.read_text())
        self.assertEqual(Path(first["root"]).parent.parent.name, ".worktrees")
        self.assertNotEqual(doc.parent, Path(first["root"]).parent)
        self.assertTrue(self.receive()["replayed"])
        self.payload.apply.assert_called_once()
        with self.assertRaises(core.ProjectError):
            self.receive("other")
        doc.write_text("changed")
        with self.assertRaises(core.ProjectError):
            self.receive()

    def test_serialized_receives_refuse_excluded_destination_edits(self):
        self.prepare()
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: self.receive(), range(2)))
        self.assertEqual(sorted(result["replayed"] for result in results), [False, True])
        self.payload.apply.assert_called_once()
        (Path(results[0]["root"]) / ".env").write_text("local")
        with self.assertRaises(core.ProjectError):
            self.receive()

    def test_clean_failure_rolls_back_and_allows_retry(self):
        self.prepare()
        self.payload.apply.side_effect = core.ProjectError("interrupted")
        with self.assertRaisesRegex(core.ProjectError, "interrupted"):
            self.receive()
        self.assertEqual(fixtures.git(self.repo, "branch", "--list", "feature/test"), "")
        self.payload.apply.side_effect = None
        self.assertTrue(self.receive()["created"])

    def test_partial_checkpoint_retry_same_id(self):
        self.parent["id"] = "lineika"
        self.prepare()
        data = b"{}"
        sha = hashlib.sha256(data).hexdigest()
        self.manifest["benchmark"] = dict(name="run", files={"run-manifest.json": sha, "cases/a.json": sha})
        (self.base / "checkpoint-0").write_bytes(data)
        (self.base / "checkpoint-1").write_bytes(b"wrong")
        with self.assertRaisesRegex(core.ProjectError, "checksum"):
            self.receive()
        self.assertFalse(list(state.STATE_PATH.rglob("checkpoint")))
        self.assertFalse(list(state.STATE_PATH.rglob("request")))
        for index in (0, 1):
            (self.base / f"checkpoint-{index}").write_bytes(data)
        result = self.receive()
        self.assertTrue(result["created"])
        self.assertTrue(self.receive()["replayed"])
        (Path(result["document"]).parent / "checkpoint/cases/extra.json").write_text("new result")
        with self.assertRaises(core.ProjectError):
            self.receive()

    def test_metadata_for_no_watchers_and_replay_integrity(self):
        self.prepare()
        self.manifest["excluded"] = ["private-path"] * 2000
        doc = Path(self.receive()["document"])
        self.assertEqual((doc.parent / "registration").stat().st_mode & 0o777, 0o700)
        self.assertLess(doc.stat().st_size, 1000)
        self.assertNotIn("private-path", doc.read_text())
        self.assertEqual(json.loads((doc.parent / "manifest.json").read_text()), self.manifest)
        self.assertEqual(json.loads((doc.parent / "runs.json").read_text()), [])
        for name in ("follow.py", "runs.json", "manifest.json"):
            path = doc.parent / name
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            original = path.read_bytes()
            path.write_text("changed")
            with self.assertRaises(core.ProjectError):
                self.receive()
            self.assertEqual(path.read_text(), "changed")
            path.write_bytes(original)

    def test_receipt_failure_releases_owned_metadata(self):
        self.prepare()
        publish = Path.hardlink_to

        def fail(path, other):
            if path.name == "transfer.json":
                raise OSError("publication failed")
            publish(path, other)

        with patch.object(Path, "hardlink_to", fail), self.assertRaisesRegex(OSError, "publication failed"):
            self.receive()
        for name in ("request", "follow.py", "runs.json", "manifest.json", "HANDOFF.md", "checkout"):
            self.assertFalse(list(state.STATE_PATH.rglob(name)))
        self.assertFalse(list((self.base / ".worktrees").rglob(".git")) if (self.base / ".worktrees").exists() else [])
        self.assertTrue(self.receive()["created"])

    def test_stale_preview(self):
        self.prepare()
        self.commit("new")
        fixtures.git(self.repo, "push", "origin", "develop")
        with self.assertRaisesRegex(core.ProjectError, "base"):
            self.receive()
        self.payload.apply.assert_not_called()
        self.assertEqual(fixtures.git(self.repo, "branch", "--list", "feature/test"), "")

    def test_dirty_failure_retained(self):
        self.prepare()
        def interrupted(root, directory, manifest):
            (root / "new").write_text("other work")
            raise core.ProjectError("interrupted")
        self.payload.apply.side_effect = interrupted
        with self.assertRaises(core.ProjectError):
            self.receive()
        root = self.payload.apply.call_args.args[0]
        self.assertEqual((root / "new").read_text(), "other work")
        with self.assertRaises(core.ProjectError):
            self.receive()

    def test_existing_worktree_preserved(self):
        self.prepare()
        existing = handoff.create(self.projects[0], branch="feature/test", handoff_id="task")
        self.payload.apply.side_effect = core.ProjectError("failure")
        with self.assertRaises(core.ProjectError):
            self.receive()
        self.assertTrue(Path(existing["root"]).exists())


if __name__ == "__main__":
    unittest.main()
