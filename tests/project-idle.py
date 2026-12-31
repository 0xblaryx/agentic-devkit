import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from project_manager import core, idle, mcp, services, state


class IdleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = dict(id="demo", idle_minutes=120, services=[dict(id="web", ports=[8080])])
        self.owner = dict(pid=42, birth="start")
        self.now = 10000
        for module, name, value in [
            (state, "STATE_PATH", Path(temp.name)),
            (state, "_owned", lambda *_: self.owner),
            (services, "_stop_locked", None),
            (idle, "_idle_activity", False),
        ]:
            mock = patch.object(module, name, value) if value else patch.object(module, name, return_value=value)
            mock.start()
            self.addCleanup(mock.stop)
        clock = patch("time.time", side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)

    def sample(self, seconds=60):
        self.now += seconds
        return core.idle_sweep([self.project])

    def quiet(self, minutes):
        for _ in range(minutes):
            self.sample()
            services._stop_locked.assert_not_called()

    def test_grace(self):
        self.quiet(130)
        self.sample()
        services._stop_locked.assert_called_once_with(self.project)

    def test_activity_and_gap(self):
        self.quiet(130)
        with patch.object(idle, "_idle_activity", return_value=True):
            self.sample()
        self.quiet(129)
        self.sample(600)
        self.quiet(129)
        self.owner["birth"] = "replacement"
        self.quiet(129)
        services._stop_locked.assert_not_called()

    def test_hold_survives_reuse(self):
        self.sample()
        mcp._call([self.project], "project_keep_alive", {"project": "demo"})
        idle._touch_idle(self.project)
        self.quiet(470)
        core.keep_alive(self.project)
        self.quiet(489)
        self.sample()
        services._stop_locked.assert_called_once()

    def test_partial_stack(self):
        self.project["services"].append(dict(id="missing"))
        with patch.object(state, "_owned", side_effect=lambda _, s: self.owner if s["id"] == "web" else None):
            self.quiet(130)
            self.sample()
            services._stop_locked.assert_called_once()

    def test_probe_failure_at_expiry(self):
        self.quiet(130)
        with patch.object(idle, "_idle_activity", side_effect=subprocess.TimeoutExpired("ss", 3)):
            self.assertEqual(self.sample(), {"demo": "activity unknown"})
        self.quiet(129)


    def test_unmanaged(self):
        self.owner = None
        self.sample()
        del self.project["idle_minutes"]
        self.sample()
        services._stop_locked.assert_not_called()

    def test_skips_locked_project_and_tracks_preview_mode(self):
        self.project["modes"] = {"preview": {"services": [dict(id="preview_web", ports=[8080])]}}
        with state._locked(self.project):
            self.assertEqual(self.sample(), {})
        preview_owner = dict(pid=77, birth="pstart", mode="preview")
        with patch.object(state, "_owned", side_effect=lambda _, s: preview_owner if s["id"] == "preview_web" else None):
            self.quiet(130)
            self.sample()
            services._stop_locked.assert_called_once_with(self.project)


class ConnectionTests(unittest.TestCase):
    def test_internal_and_external(self):
        project = dict(id="demo", services=[dict(id="web", ports=[3020])])
        with tempfile.TemporaryDirectory() as tmp, patch.object(state, "STATE_PATH", Path(tmp)), patch.object(idle, "_idle_owners", return_value=[dict(pid=42)]), patch("subprocess.run") as ss:
            log = Path(tmp) / "demo-web.log"
            log.touch()
            ss.return_value.stdout = '0 0 127.0.0.1:3020 127.0.0.1:36516 users:(("next",pid=55,fd=85))'
            self.assertTrue(idle._idle_activity(project, 1e11))
            ss.return_value.stdout += '\n0 0 127.0.0.1:36516 127.0.0.1:3020 users:(("next",pid=55,fd=86))'
            with patch("os.getpgid", return_value=42):
                self.assertFalse(idle._idle_activity(project, 1e11))
                self.assertTrue(idle._idle_activity(project, 0))
            with patch("os.getpgid", return_value=66):
                self.assertTrue(idle._idle_activity(project, 1e11))


unittest.main()
