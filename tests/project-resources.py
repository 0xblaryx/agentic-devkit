import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from project_manager import core, mcp, state


class ResourceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        state_patch = patch.object(state, "STATE_PATH", root / "state")
        state_patch.start()
        self.addCleanup(state_patch.stop)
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
                    self.assertFalse(state._state_file(projects[0], projects[0]["services"][0]).exists())

    def test_reuse(self):
        project = self.load()[0]
        with patch("project_manager.resources.snapshot", return_value=self.sample), patch("project_manager.resources.wrap", side_effect=lambda argv, **_: argv), patch("project_manager.resources.stop_scope", return_value=True), patch("project_manager.resources.scope_active", return_value=False):
            try:
                first = core.start(project)
                self.sample["available_mib"] = 0
                self.assertEqual(first, core.start(project))
            finally:
                core.stop(project)

    def test_pending_reservations(self):
        projects = self.load()
        state.STATE_PATH.mkdir()
        (state.STATE_PATH / "other-web.json").write_text(json.dumps({"pid": 111, "birth": "now", "startup_mib": 600}))
        with patch("project_manager.resources.snapshot", return_value=self.sample), patch.object(state, "_birth", return_value="now"), patch("project_manager.resources.scope_anon", return_value=200):
            report = core.resource_report(projects)
            self.assertEqual(report["sample"]["reserved_mib"], 400)
            self.assertFalse(report["projects"]["example"]["allowed"])

    def test_capacity_retains_reservation_on_scope_anon_error(self):
        projects = self.load()
        state.STATE_PATH.mkdir()
        (state.STATE_PATH / "other-web.json").write_text(json.dumps({"pid": 111, "birth": "now", "startup_mib": 600}))
        with patch("project_manager.resources.snapshot", return_value=self.sample), patch.object(state, "_birth", return_value="now"), patch("project_manager.resources.scope_anon", side_effect=OSError("gone")):
            report = core.resource_report(projects)
            self.assertEqual(report["sample"]["reserved_mib"], 600)
            self.assertFalse(report["projects"]["example"]["allowed"])

    def test_wrap_flags_and_limits(self):
        from project_manager import resources
        cmd = resources.wrap(["node", "server.js"], memory_max_mib=1024, unit="devkit-app-web-abc123", runtime_max_sec=300)
        self.assertIn("OOMPolicy=stop", cmd)
        self.assertIn("MemoryMax=1024M", cmd)
        self.assertIn("--unit=devkit-app-web-abc123", cmd)
        self.assertIn("RuntimeMaxSec=300", cmd)
        self.assertFalse(any("MemoryHigh" in part or "OOMScoreAdjust" in part for part in cmd))

    def test_preview_resource_report_and_deferral_hint(self):
        self.data["projects"][0]["modes"] = {
            "preview": {
                "build_startup_mib": 1536,
                "build": [{"id": "web", "argv": ["true"], "memory_max_mib": 2048}],
                "services": [{"id": "web", "argv": ["sleep", "3"], "startup_mib": 512, "memory_max_mib": 1024}],
            }
        }
        projects = self.load()
        with patch("project_manager.resources.snapshot", return_value=dict(self.sample, available_mib=2800)):
            report = mcp._call(projects, "project_resources", {})
            self.assertFalse(report["projects"]["example"]["allowed"])
            modes = report["projects"]["example"]["modes"]
            self.assertTrue(modes["preview_cold"]["allowed"])
            self.assertTrue(modes["preview_cached"]["allowed"])
            with self.assertRaisesRegex(core.ProjectError, "hint: 'preview' mode fits"):
                core.start(projects[0])
        # Suppress preview hint when guard fails due to memory pressure (not capacity-only)
        with patch("project_manager.resources.snapshot", return_value=dict(self.sample, available_mib=2800, psi_some_avg10=10)):
            with self.assertRaises(core.ProjectError) as ctx:
                core.start(projects[0])
            self.assertNotIn("hint: 'preview'", str(ctx.exception))

    def test_scope_cleanup_failure_retains_state(self):
        project = self.load()[0]
        with patch("project_manager.resources.snapshot", return_value=self.sample), patch("project_manager.resources.wrap", side_effect=lambda argv, **_: argv), patch("project_manager.resources.scope_active", return_value=False):
            core.start(project)
        state_file = state._state_file(project, project["services"][0])
        self.assertTrue(json.loads(state_file.read_text())["scope"].endswith(".scope"))
        with patch("project_manager.resources.stop_scope", return_value=False), patch("project_manager.resources.scope_active", return_value=True):
            with self.assertRaisesRegex(core.ProjectError, "failed to stop scopes"):
                core.stop(project)
            self.assertTrue(state_file.exists())
        with patch("project_manager.resources.stop_scope", return_value=True), patch("project_manager.resources.scope_active", return_value=False):
            core.stop(project)
            self.assertFalse(state_file.exists())

    def test_scope_probe_timeout_fails_closed(self):
        import subprocess
        from project_manager import resources
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("systemctl", 3)):
            self.assertEqual(resources.scope_state("devkit-a-b.scope"), "unknown")
            self.assertTrue(resources.scope_active("devkit-a-b.scope"))
            self.assertFalse(resources.stop_scope("devkit-a-b.scope", timeout=0))

    def test_orphaned_scope_never_signals_stale_pid(self):
        project = self.load()[0]
        state.STATE_PATH.mkdir(parents=True, exist_ok=True)
        sf = state._state_file(project, project["services"][0])
        sf.write_text(json.dumps({"project": "example", "service": "web", "mode": "dev", "generation": "g1",
                                  "pid": 999999, "birth": "old-birth", "scope": "devkit-example-web-dead00.scope"}))
        with patch.object(state, "_birth", return_value="reused-birth"), \
             patch("project_manager.resources.scope_active", return_value=True), \
             patch("project_manager.resources.stop_scope", return_value=True) as stop_scope, \
             patch("os.killpg") as killpg:
            core.stop(project)
            killpg.assert_not_called()
            stop_scope.assert_called_once_with("devkit-example-web-dead00.scope", timeout=8)
            self.assertFalse(sf.exists())

    def test_replacement_resource_report(self):
        self.data["projects"][0]["modes"] = {
            "preview": {
                "build_startup_mib": 1536,
                "build": [{"id": "web", "argv": ["true"], "memory_max_mib": 2048}],
                "outputs": ["dist/ok"],
                "services": [{"id": "web", "argv": ["sleep", "3"], "startup_mib": 512}],
            }
        }
        projects = self.load()
        state.STATE_PATH.mkdir(parents=True, exist_ok=True)
        sf = state._state_file(projects[0], projects[0]["services"][0])
        sf.write_text(json.dumps({"project": "example", "service": "web", "mode": "dev", "generation": "g1",
                                  "pid": 111, "birth": "now", "startup_mib": 2048}))
        with patch("project_manager.resources.snapshot", return_value=dict(self.sample, available_mib=1200)), \
             patch.object(state, "_birth", return_value="now"), \
             patch("os.getpgid", return_value=111), \
             patch("project_manager.resources.scope_anon", return_value=1800):
            report = core.resource_report(projects)
            # Crediting 1800 MiB freed from running dev makes 1536+1024=2560 MiB cold preview fit (1200+1800=3000)
            self.assertTrue(report["projects"]["example"]["modes"]["preview_cold"]["allowed"])

    def test_startup_lock(self):
        project = self.load()[0]
        acquired = threading.Event()
        attempted = threading.Event()

        def contender():
            attempted.set()
            with state._startup_lock(dict(project, id="second")):
                acquired.set()

        with state._startup_lock(project):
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
        self.data["projects"][0]["services"][0]["startup_mib"] = 2048
        self.data["projects"][0]["services"][0]["memory_max_mib"] = 32
        with self.assertRaises(core.ProjectError):
            self.load()
        self.data["projects"][0]["services"][0]["memory_max_mib"] = 512
        self.data["projects"][0]["services"][0]["id"] = "build"
        with self.assertRaises(core.ProjectError):
            self.load()


unittest.main()
