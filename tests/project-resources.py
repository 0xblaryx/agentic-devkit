import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from project_manager import core, mcp


class ResourceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        state = patch.object(core, "STATE_PATH", root / "state")
        state.start()
        self.addCleanup(state.stop)
        self.path = root / "projects.json"
        self.data = {"version": 1, "resource_guard": {"unit": "devbot.service", "reserve_mib": 1024},
                     "projects": [{"root": str(root), "id": "example", "services": [
                         {"id": "web", "argv": ["sleep", "3"], "startup_mib": 2048}]}]}
        self.sample = dict(available_mib=3200, high_delta=0, psi_some_avg10=0, active=True, systemctl_ms=50)

    def load(self):
        self.path.write_text(json.dumps(self.data))
        return core.load_config(self.path)

    def test_guard(self):
        projects = self.load()
        with patch("project_manager.resources.snapshot", return_value=self.sample):
            result = mcp._call(projects, "project_resources", {})
            self.assertTrue(result["projects"]["example"]["allowed"])
            for key, value in (("available_mib", 3000), ("high_delta", 1), ("active", False),
                               ("psi_some_avg10", 10), ("systemctl_ms", 3000)):
                with self.subTest(key=key), patch.dict(self.sample, {key: value}):
                    with self.assertRaisesRegex(core.ProjectError, "deferred"):
                        core.start(projects[0])
                    self.assertFalse(core._state_file(projects[0], projects[0]["services"][0]).exists())

    def test_reuse(self):
        project = self.load()[0]
        with patch("project_manager.resources.snapshot", return_value=self.sample), patch("project_manager.resources.wrap", side_effect=lambda argv: argv):
            try:
                first = core.start(project)
                self.sample["available_mib"] = 0
                self.assertEqual(first, core.start(project))
            finally:
                core.stop(project)

    def test_pending_reservations(self):
        projects = self.load()
        core.STATE_PATH.mkdir()
        (core.STATE_PATH / "other-web.json").write_text(json.dumps({"pid": 111, "birth": "now", "startup_mib": 600}))
        with patch("project_manager.resources.snapshot", return_value=self.sample), patch.object(core, "_birth", return_value="now"), patch("project_manager.resources.scope_anon", return_value=200):
            report = core.resource_report(projects)
            self.assertEqual(report["sample"]["reserved_mib"], 400)
            self.assertFalse(report["projects"]["example"]["allowed"])

    def test_startup_lock(self):
        project = self.load()[0]
        acquired = threading.Event()
        attempted = threading.Event()

        def contender():
            attempted.set()
            with core._startup_lock(dict(project, id="second")):
                acquired.set()

        with core._startup_lock(project):
            thread = threading.Thread(target=contender)
            thread.start()
            self.assertTrue(attempted.wait(1))
            self.assertFalse(acquired.wait(0.1))
        thread.join(2)
        self.assertTrue(acquired.is_set())

    def test_opt_in(self):
        del self.data["resource_guard"]
        self.assertFalse(mcp._call(self.load(), "project_resources", {})["enabled"])

    def test_invalid_budget(self):
        self.data["projects"][0]["services"][0]["startup_mib"] = -1
        with self.assertRaises(core.ProjectError):
            self.load()


unittest.main()
