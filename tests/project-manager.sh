#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHONPATH="$ROOT" python3 - <<'PY'
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
from unittest.mock import patch

from project_manager import config, core, mcp, state, worktrees


class ProjectManagerTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.previous_state = state.STATE_PATH
        state.STATE_PATH = self.root / "state"
        self.port = self.free_port()
        (self.root / ".env").write_text("APP_NAME=Platforma\nTENANCY_ENABLED=true\nSECRET=keep\n")
        config = {
            "version": 1,
            "projects": [{
                "id": "sample", "name": "Sample", "root": str(self.root),
                "services": [{"id": "web", "argv": [sys.executable, "-m", "http.server", str(self.port), "--bind", "127.0.0.1"],
                              "ports": [self.port], "checks": [{"type": "tcp", "host": "127.0.0.1", "port": self.port}]}],
                "profile_env_file": ".env",
                "profiles": {"Platforma": {"set": {"APP_NAME": "Platforma", "TENANCY_ENABLED": "true"}},
                             "Kochfit": {"set": {"APP_NAME": "Kochfit", "TENANCY_ENABLED": "false"}}}
            }]
        }
        path = self.root / "projects.json"
        path.write_text(json.dumps(config))
        self.project = core.load_config(path)[0]

    def tearDown(self):
        core.stop(self.project)
        state.STATE_PATH = self.previous_state
        self.temp.cleanup()

    @staticmethod
    def free_port():
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            return sock.getsockname()[1]

    def test_start_and_stop_only_managed_process(self):
        self.assertEqual(core.start(self.project, timeout=5)["state"], "running")
        self.assertEqual(core.stop(self.project)["state"], "stopped")
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", self.port))
            listener.listen()
            with self.assertRaisesRegex(core.ProjectError, "ports in use"):
                core.start(self.project, timeout=1)
            self.assertEqual(core.status(self.project)["state"], "conflict")
            self.assertEqual(core.stop(self.project)["state"], "conflict")
            self.assertEqual(listener.getsockname()[1], self.port)

    def test_release_port_checks_external_process_identity(self):
        if not shutil.which("lsof"):
            self.skipTest("lsof is unavailable")
        process = subprocess.Popen([sys.executable, "-m", "http.server", str(self.port), "--bind", "127.0.0.1"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            deadline = time.monotonic() + 5
            while not state._port_busy(self.port) and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertEqual(core.status(self.project)["state"], "conflict")
            owner = next(item for item in state._port_listeners(self.port) if item["pid"] == process.pid)
            self.assertTrue(owner["stoppable"])
            with self.assertRaisesRegex(core.ProjectError, "Port owner changed"):
                core.release_port(self.project, self.port, process.pid, "wrong birth")
            self.assertIsNone(process.poll())
            self.assertEqual(core.release_port(self.project, self.port, process.pid, owner["birth"])["state"], "stopped")
            process.wait(timeout=5)
            self.assertEqual(core.start(self.project, timeout=5)["state"], "running")
            managed = next(item for item in state._port_listeners(self.port) if item["pid"] == core.status(self.project)["services"][0]["pid"])
            self.assertEqual(managed["reason"], "managed")
            with self.assertRaisesRegex(core.ProjectError, "cannot be stopped"):
                core.release_port(self.project, self.port, managed["pid"], managed["birth"])
            self.assertEqual(core.status(self.project)["state"], "running")
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)

    def test_profile_preserves_unrelated_env_and_log_redaction(self):
        self.assertEqual(core.select_profile(self.project, "Kochfit")["profile"], "Kochfit")
        self.assertIn("SECRET=keep", (self.root / ".env").read_text())
        self.assertEqual(core.select_profile(self.project, "Platforma")["profile"], "Platforma")
        log = state.STATE_PATH / "sample-web.log"
        log.write_text('TOKEN=private\nSENTRY_AUTH_TOKEN=hidden\nBearer bearer-value\nAuthorization: Bearer auth-secret\n{"token": "json-secret"}\nDATABASE_URL=postgres://user:db-secret@host/db\n')
        output = core.logs(self.project, "web")
        for secret in ("private", "hidden", "bearer-value", "auth-secret", "json-secret", "db-secret"):
            self.assertNotIn(secret, output)

    def test_tenant_profiles_select_links_for_the_same_application(self):
        config_path = self.root / "projects.json"
        config = json.loads(config_path.read_text())
        project = config["projects"][0]
        project["links"] = {"Open": "http://sample.test"}
        for school in ("Yoga", "Pilates"):
            origin = f"http://{school.lower()}.sample.test"
            project["profiles"][school] = {
                "set": {"APP_NAME": "Platforma", "TENANCY_ENABLED": "true", "DEVKIT_PROFILE": school},
                "links": {"Open": origin, "Admin": origin + "/admin"},
            }
        project["profiles"]["Platforma"]["set"]["DEVKIT_PROFILE"] = "Platforma"
        config_path.write_text(json.dumps(config))
        projects = core.load_config(config_path)
        for school in ("Yoga", "Pilates"):
            with self.subTest(school=school):
                result = mcp._call(projects, "project_select_profile", {"project": "sample", "profile": school})
                self.assertEqual(result["profile"], school)
                self.assertEqual(result["links"], project["profiles"][school]["links"])
                self.assertEqual(state._env_values(self.root / ".env")["APP_NAME"], "Platforma")
        for profile in ("Platforma", "Kochfit"):
            result = core.select_profile(projects[0], profile)
            self.assertEqual(result["profile"], profile)
            self.assertEqual(result["links"], project["links"])
        project["profiles"]["Yoga"]["links"]["Admin"] = "javascript:alert(1)"
        config_path.write_text(json.dumps(config))
        with self.assertRaisesRegex(core.ProjectError, "Invalid links for sample/Yoga"):
            core.load_config(config_path)

    def test_profile_switch_restarts_and_failed_hook_restores_env(self):
        before = core.start(self.project, timeout=5)["services"][0]["pid"]
        switched = core.select_profile(self.project, "Kochfit")
        self.assertEqual(switched["state"], "running")
        self.assertNotEqual(switched["services"][0]["pid"], before)
        self.project["profile_hooks"] = [[sys.executable, "-c", "raise SystemExit(1)"]]
        with self.assertRaisesRegex(core.ProjectError, "Profile hook failed"):
            core.select_profile(self.project, "Platforma")
        self.assertEqual(core.selected_profile(self.project), "Kochfit")
        deadline = time.monotonic() + 5
        while core.status(self.project)["state"] != "running" and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(core.status(self.project)["state"], "running")

    def test_invalid_config_has_actionable_error(self):
        for data in ([], {"version": 1, "projects": [{"id": "sample", "root": str(self.root), "services": ["bad"]}]}):
            with self.subTest(data=data):
                path = self.root / "invalid.json"
                path.write_text(json.dumps(data))
                with self.assertRaises(core.ProjectError):
                    core.load_config(path)

    def test_http_check_rejects_missing_endpoint(self):
        class Handler(BaseHTTPRequestHandler):
            code = 302

            def do_GET(self):
                self.send_response(self.code)
                self.end_headers()

            def log_message(self, *_):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            check = {"type": "http", "url": f"http://127.0.0.1:{server.server_port}/health"}
            self.assertTrue(state._check(check))
            Handler.code = 404
            self.assertFalse(state._check(check))
            check["allow_statuses"] = [404]
            config._validate_check(check)
            self.assertTrue(state._check(check))
            check["allow_statuses"] = ["404"]
            with self.assertRaises(core.ProjectError):
                config._validate_check(check)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_external_check_retries_and_names_persistent_failure(self):
        core.start(self.project, timeout=5)
        self.project["external"] = [{"id": "Mock Herd", "type": "http", "url": "http://example.invalid"}]
        original_check = state._check
        attempts = 0

        def transient(check):
            nonlocal attempts
            if check["type"] == "http":
                attempts += 1
                return attempts > 1
            return original_check(check)

        with patch.object(state, "_check", side_effect=transient):
            self.assertEqual(core.start(self.project, timeout=2)["state"], "running")
        self.assertGreaterEqual(attempts, 2)

        def unavailable(check):
            return False if check["type"] == "http" else original_check(check)

        with patch.object(state, "_check", side_effect=unavailable):
            with self.assertRaisesRegex(core.ProjectError, "Mock Herd"):
                core.start(self.project, timeout=0.6)

    def test_worktrees_get_isolated_reusable_port_slots(self):
        repo = self.root / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.test",
                        "commit", "-qm", "initial", "--allow-empty"], check=True)
        for name in ("one", "two"):
            subprocess.run(["git", "-C", str(repo), "worktree", "add", "--quiet", "--detach", str(self.root / name)], check=True)
        worktree_port = self.free_port()
        while worktree_port == self.port:
            worktree_port = self.free_port()
        config = {"version": 1, "projects": [{
            "id": "sample", "root": str(repo), "services": [{"id": "base", "argv": [sys.executable, "-m", "http.server", str(self.port)], "ports": [self.port]}],
            "worktrees": {"port_base": worktree_port, "slot_size": 1, "slots": 1, "services": [{
                "id": "web", "argv": [sys.executable, "-m", "http.server", "{port0}", "--bind", "127.0.0.1"],
                "ports": ["{port0}"], "checks": [{"type": "tcp", "host": "127.0.0.1", "port": "{port0}"}]
            }], "links": {"Front": "http://127.0.0.1:{port0}"}}
        }]}
        path = self.root / "worktrees.json"
        path.write_text(json.dumps(config))
        projects = core.load_config(path)
        parent = projects[0]
        children = [project for project in projects if project.get("parent_id") == "sample"]
        self.assertEqual(len(children), 2)
        self.assertEqual(parent["_worktree_count"], 2)
        self.assertTrue(all(isinstance(core.status(child)["created_at"], int) for child in children))
        self.assertTrue(all(core.status(child)["state"] == "stopped" for child in children))
        first, second = children
        try:
            started = mcp._call(projects, "project_start", {"project": first["id"]})
            self.assertEqual(started["state"], "running")
            self.assertEqual(started["slot"], 0)
            self.assertEqual(started["created_at"], first["created_at"])
            self.assertEqual(started["links"]["Front"], f"http://127.0.0.1:{worktree_port}")
            self.assertEqual(core.project_status(core.load_config(path), first["id"])["state"], "running")
            with self.assertRaisesRegex(core.ProjectError, "No free worktree port slots"):
                core.start(second, timeout=1)
            self.assertEqual(mcp._call(projects, "project_stop", {"project": first["id"]})["state"], "stopped")
            self.assertEqual(core.start(second, timeout=5)["state"], "running")
            refreshed = core.load_config(path)
            self.assertEqual(core.project_status(refreshed, second["id"])["state"], "running")
            self.assertEqual(core.project_status(refreshed, first["id"])["state"], "stopped")
        finally:
            core.stop(first)
            core.stop(second)

    def test_worktrees_inherit_profiles_and_prepare_local_dependencies(self):
        repo = self.root / "profile-repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        identity = ["-c", "user.name=Test", "-c", "user.email=test@example.test"]
        subprocess.run(["git", "-C", str(repo), *identity, "commit", "-qm", "initial", "--allow-empty"], check=True)
        (repo / ".env").write_text("APP_NAME=Platforma\nTENANCY_ENABLED=true\n")
        (repo / "composer.json").write_text("{}\n")
        (repo / "vendor").mkdir()
        (repo / "vendor" / "autoload.php").write_text("<?php\n")
        checkout = self.root / "profile-worktree"
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "--quiet", "-b", "profile", str(checkout)], check=True)
        (checkout / "vendor").symlink_to(repo / "vendor", target_is_directory=True)
        port = self.free_port()
        path = self.root / "profile-worktrees.json"
        path.write_text(json.dumps({"version": 1, "projects": [{
            "id": "profile-parent", "root": str(repo),
            "services": [{"id": "base", "argv": [sys.executable, "-m", "http.server", str(self.port)], "ports": [self.port]}],
            "profile_env_file": ".env",
            "profiles": {"Popovichfit": {"set": {"APP_NAME": "Popovichfit", "TENANCY_ENABLED": "false"},
                                         "links": {"Open": "http://sample.test"}}},
            "worktrees": {"port_base": port, "slot_size": 1, "slots": 1, "env_source": ".env", "shared_paths": ["vendor"],
                           "setup": [[sys.executable, "-c", "from pathlib import Path; Path('vendor').mkdir(exist_ok=True); Path('vendor/checkout.marker').write_text('ok'); Path('setup.marker').write_text('ok')"]],
                           "services": [{"id": "web", "argv": [sys.executable, "-m", "http.server", "{port0}", "--bind", "127.0.0.1"],
                                         "ports": ["{port0}"], "checks": [{"type": "tcp", "host": "127.0.0.1", "port": "{port0}"}]}]}
        }]}))
        projects = core.load_config(path)
        child = next(project for project in projects if project.get("parent_id") == "profile-parent")
        self.assertEqual(core.status(child)["profiles"], ["Popovichfit"])
        self.assertIsNone(core.status(child)["profile"])
        try:
            started = core.start(child, timeout=5)
            self.assertEqual(started["state"], "running")
            self.assertEqual((checkout / ".env").read_text(), (repo / ".env").read_text())
            self.assertFalse((checkout / "vendor").is_symlink())
            self.assertTrue((checkout / "vendor" / "checkout.marker").is_file())
            self.assertFalse((repo / "vendor" / "checkout.marker").exists())
            self.assertEqual((checkout / "setup.marker").read_text(), "ok")
            switched = core.select_profile(child, "Popovichfit")
            self.assertEqual(switched["profile"], "Popovichfit")
            self.assertEqual(switched["links"], {"Open": "http://sample.test"})
        finally:
            core.stop(child)

    def test_symlinked_worktree_env_does_not_break_status_and_detaches_on_prepare(self):
        repo = self.root / "symlink-env-repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        identity = ["-c", "user.name=Test", "-c", "user.email=test@example.test"]
        subprocess.run(["git", "-C", str(repo), *identity, "commit", "-qm", "initial", "--allow-empty"], check=True)
        (repo / ".env").write_text("APP_NAME=Platforma\nTENANCY_ENABLED=true\n")
        os.chmod(repo / ".env", 0o600)
        outside_env = self.root / "outside.env"
        outside_env.write_text("APP_NAME=Popovichfit\nTENANCY_ENABLED=false\n")
        shared_wt = self.root / "shared-env-wt"
        chained_wt = self.root / "chained-env-wt"
        outside_wt = self.root / "outside-env-wt"
        dangling_wt = self.root / "dangling-env-wt"
        loop_wt = self.root / "loop-env-wt"
        unreadable_wt = self.root / "unreadable-env-wt"
        for branch, target_wt in [
            ("shared-env", shared_wt),
            ("chained-env", chained_wt),
            ("outside-env", outside_wt),
            ("dangling-env", dangling_wt),
            ("loop-env", loop_wt),
            ("unreadable-env", unreadable_wt),
        ]:
            subprocess.run(["git", "-C", str(repo), "worktree", "add", "--quiet", "-b", branch, str(target_wt)], check=True)
        (shared_wt / ".env").symlink_to(os.path.relpath(repo / ".env", shared_wt))
        (chained_wt / ".env-hop").symlink_to(repo / ".env")
        (chained_wt / ".env").symlink_to(".env-hop")
        (outside_wt / ".env").symlink_to(outside_env)
        (dangling_wt / ".env").symlink_to("missing.env")
        (loop_wt / ".env-a").symlink_to(".env-b")
        (loop_wt / ".env-b").symlink_to(".env-a")
        (loop_wt / ".env").symlink_to(".env-a")
        (unreadable_wt / ".env").write_text("APP_NAME=Platforma\nTENANCY_ENABLED=true\n")
        os.chmod(unreadable_wt / ".env", 0o000)
        port = self.free_port()
        path = self.root / "symlink-env.json"
        path.write_text(json.dumps({"version": 1, "projects": [{
            "id": "symlink-parent", "root": str(repo),
            "services": [{"id": "base", "argv": [sys.executable, "-m", "http.server", str(self.port)], "ports": [self.port]}],
            "profile_env_file": ".env",
            "profiles": {
                "Platforma": {"set": {"APP_NAME": "Platforma", "TENANCY_ENABLED": "true"}},
                "Popovichfit": {"set": {"APP_NAME": "Popovichfit", "TENANCY_ENABLED": "false"}},
            },
            "worktrees": {
                "port_base": port, "slot_size": 1, "slots": 6, "env_source": ".env",
                "services": [{"id": "web", "argv": [sys.executable, "-m", "http.server", "{port0}", "--bind", "127.0.0.1"],
                              "ports": ["{port0}"], "checks": [{"type": "tcp", "host": "127.0.0.1", "port": "{port0}"}]}]
            }
        }]}))
        projects = core.load_config(path)
        try:
            parent_status = core.project_status(projects, "symlink-parent")
            self.assertEqual(len(parent_status["worktrees"]), 6)
            by_root = {p["root"]: p for p in projects if p.get("parent_id") == "symlink-parent"}
            shared_child = by_root[str(shared_wt.resolve())]
            chained_child = by_root[str(chained_wt.resolve())]
            outside_child = by_root[str(outside_wt.resolve())]
            dangling_child = by_root[str(dangling_wt.resolve())]
            loop_child = by_root[str(loop_wt.resolve())]
            unreadable_child = by_root[str(unreadable_wt.resolve())]
            for child in (shared_child, chained_child, outside_child, dangling_child, loop_child, unreadable_child):
                self.assertIsNone(core.status(child)["profile"])
            # Read-only status must leave symlinks untouched.
            self.assertTrue((shared_wt / ".env").is_symlink())
            self.assertTrue((chained_wt / ".env").is_symlink())
            # Relative and chained symlinks to env_source detach atomically and preserve mode.
            switched = core.select_profile(shared_child, "Popovichfit")
            self.assertEqual(switched["profile"], "Popovichfit")
            self.assertFalse((shared_wt / ".env").is_symlink())
            self.assertEqual((shared_wt / ".env").stat().st_mode & 0o777, 0o600)
            self.assertIn("APP_NAME=Popovichfit", (shared_wt / ".env").read_text())
            self.assertIn("APP_NAME=Platforma", (repo / ".env").read_text())
            switched_chained = core.select_profile(chained_child, "Platforma")
            self.assertEqual(switched_chained["profile"], "Platforma")
            self.assertFalse((chained_wt / ".env").is_symlink())
            self.assertEqual((chained_wt / ".env").stat().st_mode & 0o777, 0o600)
            # Outside, dangling, and looping symlinks are rejected on start.
            with self.assertRaisesRegex(core.ProjectError, "inside the checkout|inside the project"):
                core.start(outside_child, timeout=1)
            with self.assertRaisesRegex(core.ProjectError, "broken symlink"):
                core.start(dangling_child, timeout=1)
            with self.assertRaisesRegex(core.ProjectError, "broken symlink|inside the checkout|inside the project"):
                core.start(loop_child, timeout=1)
            with self.assertRaisesRegex(core.ProjectError, "broken symlink|inside the project"):
                state._profile_file(loop_child)
        finally:
            os.chmod(unreadable_wt / ".env", 0o600)
            for child in [p for p in projects if p.get("parent_id") == "symlink-parent"]:
                core.stop(child)

    def test_worktree_env_containment_enforced_without_env_source_and_on_traversal(self):
        repo = self.root / "no-env-source-repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        identity = ["-c", "user.name=Test", "-c", "user.email=test@example.test"]
        subprocess.run(["git", "-C", str(repo), *identity, "commit", "-qm", "initial", "--allow-empty"], check=True)
        outside_env = self.root / "secret.env"
        outside_env.write_text("SECRET=1\n")
        wt = self.root / "no-source-wt"
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "--quiet", "-b", "no-source", str(wt)], check=True)
        (wt / ".env").symlink_to(outside_env)
        port = self.free_port()
        path = self.root / "no-env-source.json"
        path.write_text(json.dumps({"version": 1, "projects": [{
            "id": "no-source-parent", "root": str(repo),
            "services": [{"id": "base", "argv": [sys.executable, "-m", "http.server", str(self.port)], "ports": [self.port]}],
            "worktrees": {
                "port_base": port, "slot_size": 1, "slots": 1,
                "services": [{"id": "web", "argv": [sys.executable, "-m", "http.server", "{port0}", "--bind", "127.0.0.1"],
                              "ports": ["{port0}"], "checks": [{"type": "tcp", "host": "127.0.0.1", "port": "{port0}"}]}]
            }
        }]}))
        projects = core.load_config(path)
        child = next(p for p in projects if p["root"] == str(wt.resolve()))
        try:
            with self.assertRaisesRegex(core.ProjectError, "inside the checkout"):
                core.start(child, timeout=1)
            traversal_child = dict(child, profile_env_file="../secret.env")
            with self.assertRaisesRegex(core.ProjectError, "inside the checkout|inside the project"):
                worktrees._worktree_env_paths(traversal_child)
        finally:
            core.stop(child)

    def test_failed_worktree_setup_releases_pending_slot(self):
        repo = self.root / "setup-repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        identity = ["-c", "user.name=Test", "-c", "user.email=test@example.test"]
        subprocess.run(["git", "-C", str(repo), *identity, "commit", "-qm", "initial", "--allow-empty"], check=True)
        (repo / "composer.json").write_text("{}\n")
        checkout = self.root / "setup-worktree"
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "--quiet", "-b", "setup", str(checkout)], check=True)
        port = self.free_port()
        path = self.root / "setup-worktrees.json"
        path.write_text(json.dumps({"version": 1, "projects": [{
            "id": "setup-parent", "root": str(repo),
            "services": [{"id": "base", "argv": [sys.executable, "-m", "http.server", str(self.port)], "ports": [self.port]}],
            "worktrees": {"port_base": port, "slot_size": 1, "slots": 1,
                           "setup": [[sys.executable, "-c", "raise SystemExit(1)"]],
                           "services": [{"id": "web", "argv": [sys.executable, "-m", "http.server", "{port0}"],
                                         "ports": ["{port0}"]}]}
        }]}))
        projects = core.load_config(path)
        child = next(project for project in projects if project.get("parent_id") == "setup-parent")
        with self.assertRaisesRegex(core.ProjectError, "Worktree setup failed"):
            core.start(child, timeout=1)
        entry = worktrees._worktree_registry()[child["_worktree_registry_key"]][child["root"]]
        self.assertNotIn("pending_until", entry)

    def test_worktrees_from_two_repositories_share_one_project_card(self):
        roots = []
        checkouts = []
        identity = ["-c", "user.name=Test", "-c", "user.email=test@example.test"]
        for name in ("front", "api"):
            root = self.root / name
            root.mkdir()
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            subprocess.run(["git", "-C", str(root), *identity, "commit", "-qm", "initial", "--allow-empty"], check=True)
            checkout = self.root / f"{name}-worktree"
            subprocess.run(["git", "-C", str(root), "worktree", "add", "--quiet", "-b", "topic", str(checkout)], check=True)
            roots.append(root)
            checkouts.append(checkout)
        ports = []
        while len(ports) < 2:
            port = self.free_port()
            if port != self.port and port not in ports:
                ports.append(port)
        sources = []
        for name, root, port in zip(("front", "api"), roots, ports):
            sources.append({"id": name, "name": name.upper(), "root": str(root), "port_base": port, "slot_size": 1, "slots": 1,
                            "services": [{"id": "web", "argv": [sys.executable, "-m", "http.server", "{port0}", "--bind", "127.0.0.1"],
                                          "ports": ["{port0}"], "checks": [{"type": "tcp", "host": "127.0.0.1", "port": "{port0}"}]}],
                            "links": {"Open": "http://127.0.0.1:{port0}"}})
        path = self.root / "two-repositories.json"
        path.write_text(json.dumps({"version": 1, "projects": [{
            "id": "sample", "root": str(roots[0]),
            "services": [{"id": "base", "argv": [sys.executable, "-m", "http.server", str(self.port)], "ports": [self.port]}],
            "worktrees": sources,
        }]}))
        projects = core.load_config(path)
        parent = projects[0]
        children = {project["source"]: project for project in projects if project.get("parent_id") == "sample"}
        self.assertEqual(set(children), {"FRONT", "API"})
        self.assertEqual({project["root"] for project in children.values()}, {str(checkout.resolve()) for checkout in checkouts})
        self.assertEqual(core.project_status(projects, "sample")["worktree_count"], 2)
        self.assertEqual({source["name"] for source in core.status(parent)["worktree_sources"]}, {"FRONT", "API"})
        try:
            for name, port in zip(("FRONT", "API"), ports):
                self.assertEqual(core.start(children[name], timeout=5)["links"]["Open"], f"http://127.0.0.1:{port}")
            self.assertEqual(core.status(children["FRONT"])["state"], "running")
            self.assertEqual(core.status(children["API"])["state"], "running")
            core.stop(children["API"])
            self.assertTrue(core.remove_worktree(children["API"], parent)["deleted"])
            self.assertFalse(checkouts[1].exists())
            self.assertTrue(checkouts[0].exists())
        finally:
            core.stop(children["FRONT"])
            if checkouts[1].exists():
                core.stop(children["API"])

    def test_worktree_flags_and_guarded_removal(self):
        repo = self.root / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        identity = ["-c", "user.name=Test", "-c", "user.email=test@example.test"]
        (repo / ".gitignore").write_text(".env\n")
        subprocess.run(["git", "-C", str(repo), "add", ".gitignore"], check=True)
        subprocess.run(["git", "-C", str(repo), *identity, "commit", "-qm", "initial"], check=True)
        nested = repo / ".claude" / "worktrees" / "feature"
        sibling = self.root / "sibling"
        created_after = int(time.time())
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "--quiet", "-b", "feature", str(nested)], check=True)
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "--quiet", "--detach", str(sibling)], check=True)
        path = self.root / "worktrees.json"
        path.write_text(json.dumps({"version": 1, "projects": [{
            "id": "sample", "root": str(repo), "services": [{"id": "base", "argv": [sys.executable, "-m", "http.server", str(self.port)], "ports": [self.port]}],
            "worktrees": {"port_base": self.free_port(), "slot_size": 1, "services": [{
                "id": "web", "argv": [sys.executable, "-m", "http.server", "{port0}"], "ports": ["{port0}"]
            }]}
        }]}))
        projects = core.load_config(path)
        children = [project for project in projects if project.get("parent_id")]
        self.assertEqual({project["root"] for project in children}, {str(nested.resolve()), str(sibling.resolve())})
        feature = next(project for project in children if project["root"] == str(nested.resolve()))
        detached = next(project for project in children if project["root"] == str(sibling.resolve()))
        self.assertTrue(all(created_after <= child["created_at"] <= int(time.time()) for child in children))
        note = nested / "note.txt"
        note.write_text("saved\n")
        self.assertTrue(core.worktree_flags(feature)["untracked"])
        self.assertTrue(mcp._call(projects, "worktree_flags", {"project": feature["id"]})["untracked"])
        with self.assertRaisesRegex(core.ProjectError, "confirmation"):
            core.remove_worktree(feature, projects[0])
        subprocess.run(["git", "-C", str(nested), "add", "note.txt"], check=True)
        subprocess.run(["git", "-C", str(nested), *identity, "commit", "-qm", "saved"], check=True)
        note.write_text("changed\n")
        self.assertTrue(core.worktree_flags(feature)["dirty"])
        note.write_text("saved\n")
        self.assertTrue(core.worktree_flags(feature)["unpushed"])
        self.assertTrue(core.worktree_flags(detached)["detached"])
        with self.assertRaisesRegex(core.ProjectError, "Detached worktree"):
            core.remove_worktree(detached, projects[0])
        remote = self.root / "remote.git"
        subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
        subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", str(remote)], check=True)
        subprocess.run(["git", "-C", str(repo), "push", "-q", "origin", "HEAD:refs/heads/feature"], check=True)
        subprocess.run(["git", "-C", str(nested), "branch", "--set-upstream-to=origin/feature", "feature"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), *identity, "merge", "--no-ff", "-qm", "merge feature", "feature"], check=True)
        subprocess.run(["git", "-C", str(repo), "push", "-q", "origin", "HEAD:refs/heads/integration"], check=True)
        self.assertFalse(core.worktree_flags(feature)["unpushed"])
        note.write_text("changed again\n")
        (nested / "scratch.txt").write_text("local\n")
        (nested / ".env").write_text("LOCAL=secret\n")
        flags = core.worktree_flags(feature)
        self.assertTrue(flags["dirty"] and flags["untracked"] and flags["ignored"])
        self.assertIn("worktree_remove", {tool["name"] for tool in mcp._tools()})
        with self.assertRaisesRegex(core.ProjectError, "confirmation"):
            mcp._call(projects, "worktree_remove", {"project": feature["id"]})
        subprocess.run(["git", "-C", str(repo), "worktree", "lock", str(nested)], check=True)
        with self.assertRaisesRegex(core.ProjectError, "locked"):
            core.remove_worktree(feature, projects[0], "feature")
        subprocess.run(["git", "-C", str(repo), "worktree", "unlock", str(nested)], check=True)
        self.assertTrue(mcp._call(projects, "worktree_remove", {"project": feature["id"], "confirmation": "feature"})["deleted"])
        self.assertFalse(nested.exists())
        self.assertIn("feature", subprocess.run(["git", "-C", str(repo), "branch", "--list", "feature"], capture_output=True, text=True, check=True).stdout)
        self.assertNotIn(feature["id"], [project["id"] for project in core.load_config(path)])

    def test_dashboard_offers_current_token_after_stale_action(self):
        path = self.root / "dashboard.json"
        path.write_text(json.dumps({"version": 1, "projects": [self.project]}))
        port = self.free_port()
        origin = f"http://127.0.0.1:{port}"
        proxy_origin = "http://agentic-devkit.test"
        process = subprocess.Popen(
            [sys.executable, str(Path(core.__file__).resolve().parent.parent / "bin/devkit-projects"),
             "--config", str(path), "ui", "--port", str(port), "--origin", proxy_origin],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        opener = build_opener(ProxyHandler({}))
        try:
            deadline = time.monotonic() + 5
            while True:
                try:
                    with opener.open(origin + "/api/projects", timeout=0.2) as response:
                        current_token = response.headers["X-Devkit-Token"]
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        self.fail("Dashboard did not start")
                    time.sleep(0.05)

            data = json.dumps({"project": "sample", "action": "stop"}).encode()
            def action(token):
                return Request(origin + "/api/action", data=data, headers={
                    "Content-Type": "application/json", "X-Devkit-Token": token, "Origin": origin,
                })

            with self.assertRaises(HTTPError) as denied:
                opener.open(action("stale"), timeout=2)
            self.assertEqual(denied.exception.code, 403)
            self.assertEqual(denied.exception.headers["X-Devkit-Token"], current_token)
            denied.exception.close()
            with opener.open(action(current_token), timeout=2) as response:
                self.assertEqual(json.load(response)["state"], "stopped")
            with opener.open(Request(origin + "/api/projects", headers={"Host": "agentic-devkit.test"}), timeout=2) as response:
                self.assertEqual(response.headers["X-Devkit-Token"], current_token)
            with opener.open(Request(origin + "/api/action", data=data, headers={
                "Content-Type": "application/json", "X-Devkit-Token": current_token,
                "Host": "agentic-devkit.test", "Origin": proxy_origin,
            }), timeout=2) as response:
                self.assertEqual(json.load(response)["state"], "stopped")
            with self.assertRaises(HTTPError) as wrong_origin:
                opener.open(Request(origin + "/api/action", data=data, headers={
                    "Content-Type": "application/json", "X-Devkit-Token": current_token,
                    "Host": "agentic-devkit.test", "Origin": "http://untrusted.test",
                }), timeout=2)
            self.assertEqual(wrong_origin.exception.code, 403)
            wrong_origin.exception.close()
            with self.assertRaises(HTTPError) as untrusted:
                opener.open(Request(origin + "/api/projects", headers={"Host": "other"}), timeout=2)
            self.assertEqual(untrusted.exception.code, 403)
            self.assertIsNone(untrusted.exception.headers.get("X-Devkit-Token"))
            untrusted.exception.close()
        finally:
            process.terminate()
            process.wait(timeout=5)

    def test_mcp_jsonrpc_envelopes_and_server_discover(self):
        import io
        payloads = "\n".join([
            "{not json",
            "null",
            "[]",
            json.dumps({"jsonrpc": "2.0", "id": None, "method": "ping"}),
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": True}),
            json.dumps({"jsonrpc": "2.0", "id": 2}),
            json.dumps({"jsonrpc": "2.0", "method": "unknown/notification"}),
            json.dumps({"jsonrpc": "2.0", "id": 0, "method": "server/discover", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "ping"}),
        ]) + "\n"
        out = io.StringIO()
        with patch.object(sys, "stdin", io.StringIO(payloads)), patch.object(sys, "stdout", out):
            mcp.serve(self.root / "projects.json")
        responses = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
        self.assertEqual([r["error"]["code"] if "error" in r else r["result"] for r in responses], [
            -32700,  # parse error
            -32600,  # null envelope
            -32600,  # array envelope
            -32600,  # null id
            -32600,  # boolean method
            -32600,  # missing method
            -32601,  # server/discover (id=0)
            {},      # valid ping survived all malformed inputs
        ])
        self.assertEqual(responses[-2]["id"], 0)
        self.assertEqual(responses[-1]["id"], 3)

    def test_worktree_env_overrides_render_ports_and_preserve_secrets(self):
        repo = self.root / "repo"
        wt = self.root / "repo-wt"
        repo.mkdir()
        subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.test"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
        (repo / "README.md").write_text("ok\n")
        subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b", "feat", str(wt)], check=True)
        (repo / ".env").write_text("APP_URL=http://api.app.test\nCORS_ALLOWED_ORIGINS=http://app.test\nSECRET=keep\n")
        base = self.free_port()
        while base > 65000:
            base = self.free_port()
        cfg = {
            "version": 1,
            "projects": [{
                "id": "app", "name": "App", "root": str(repo),
                "services": [{"id": "web", "argv": [sys.executable, "-m", "http.server", str(self.port), "--bind", "127.0.0.1"],
                              "ports": [self.port], "checks": [{"type": "tcp", "host": "127.0.0.1", "port": self.port}]}],
                "worktrees": {
                    "port_base": base, "slot_size": 2, "slots": 2,
                    "env_source": ".env",
                    "env_overrides": {
                        "APP_URL": "http://api.app-wt{port0}.test",
                        "CORS_ALLOWED_ORIGINS": "http://app-wt{port0}.test,http://127.0.0.1:{port1}",
                    },
                    "services": [
                        {"id": "web", "argv": [sys.executable, "-m", "http.server", "{port0}", "--bind", "127.0.0.1"],
                         "ports": ["{port0}"], "checks": [{"type": "tcp", "host": "127.0.0.1", "port": "{port0}"}]},
                        {"id": "api", "argv": [sys.executable, "-m", "http.server", "{port1}", "--bind", "127.0.0.1"],
                         "ports": ["{port1}"], "checks": [{"type": "tcp", "host": "127.0.0.1", "port": "{port1}"}]},
                    ],
                },
            }],
        }
        cfg_path = self.root / "wt-projects.json"
        cfg_path.write_text(json.dumps(cfg))
        projects = core.load_config(cfg_path)
        child = next(p for p in projects if p.get("parent_id") == "app")
        try:
            started = core.start(child, timeout=5)
            self.assertEqual(started["state"], "running")
            env_text = (wt / ".env").read_text()
            self.assertIn(f"APP_URL=http://api.app-wt{base}.test\n", env_text)
            self.assertIn(f"CORS_ALLOWED_ORIGINS=http://app-wt{base}.test,http://127.0.0.1:{base + 1}\n", env_text)
            self.assertIn("SECRET=keep\n", env_text)
            # Parent .env stays untouched
            self.assertIn("APP_URL=http://api.app.test\n", (repo / ".env").read_text())
        finally:
            core.stop(child)

    def test_devkit_root_placeholder_expands_in_main_and_worktree_commands(self):
        repo = self.root / "repo-dk"
        wt = self.root / "repo-dk-wt"
        repo.mkdir()
        subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.test"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
        (repo / "README.md").write_text("ok\n")
        subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b", "feat", str(wt)], check=True)
        base = self.free_port()
        while base > 65000:
            base = self.free_port()
        marker = wt / "setup-ran.txt"
        cfg = {
            "version": 1,
            "projects": [{
                "id": "dk", "name": "DK", "root": str(repo),
                "services": [{"id": "web", "argv": [sys.executable, "-c", "print('{devkit_root}')"],
                              "ports": [self.port], "checks": [{"type": "tcp", "host": "127.0.0.1", "port": self.port}]}],
                "worktrees": {
                    "port_base": base, "slot_size": 1, "slots": 1,
                    "setup": [[sys.executable, "-c", f"from pathlib import Path; Path({str(marker)!r}).write_text('{{devkit_root}}')"]],
                    "services": [{"id": "web", "argv": [sys.executable, "-m", "http.server", "{port0}", "--bind", "127.0.0.1"],
                                  "env": {"TOOL": "{devkit_root}/bin/devkit-projects"},
                                  "ports": ["{port0}"], "checks": [{"type": "tcp", "host": "127.0.0.1", "port": "{port0}"}]}],
                },
            }],
        }
        cfg_path = self.root / "dk-projects.json"
        cfg_path.write_text(json.dumps(cfg))
        projects = core.load_config(cfg_path)
        parent = core.find_project(projects, "dk")
        self.assertEqual(parent["services"][0]["argv"][2], f"print('{core.DEVKIT_ROOT}')")
        child = next(p for p in projects if p.get("parent_id") == "dk")
        try:
            started = core.start(child, timeout=5)
            self.assertEqual(started["state"], "running")
            self.assertEqual(marker.read_text(), core.DEVKIT_ROOT)
            self.assertEqual(child["services"][0]["env"]["TOOL"], f"{core.DEVKIT_ROOT}/bin/devkit-projects")
        finally:
            core.stop(child)

    def test_preview_mode_build_fingerprint_switch_and_generation_guards(self):
        repo = self.root / "mode-repo"
        repo.mkdir()
        subprocess.run(["git", "-C", str(repo), "init", "-q", "-b", "main"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
        (repo / ".gitignore").write_text(".env\nbuild-count.txt\nfail-build.flag\ndist/\n")
        (repo / ".env").write_text("APP_NAME=Alpha\nTOKEN=build-secret-val\n")
        (repo / "src.txt").write_text("v1\n")
        subprocess.run(["git", "-C", str(repo), "add", ".gitignore", "src.txt"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
        port = self.free_port()
        build_count = repo / "build-count.txt"
        fail_flag = repo / "fail-build.flag"
        build_script = (
            "from pathlib import Path; import sys; "
            "c = Path('build-count.txt'); "
            "n = int(c.read_text()) + 1 if c.exists() else 1; "
            "c.write_text(str(n)); "
            "print('TOKEN=build-secret-val'); "
            "sys.exit(2) if Path('fail-build.flag').exists() else None; "
            "Path('dist').mkdir(exist_ok=True); "
            "Path('dist/BUILD_ID').write_text(f'build-{n}')"
        )
        cfg = {
            "version": 1,
            "projects": [{
                "id": "demo", "name": "Demo", "root": str(repo),
                "profile_env_file": ".env",
                "profiles": {
                    "Alpha": {"set": {"APP_NAME": "Alpha"}},
                    "Beta": {"set": {"APP_NAME": "Beta"}},
                },
                "services": [{
                    "id": "stack",
                    "argv": [sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1"],
                    "ports": [port],
                    "checks": [{"type": "tcp", "host": "127.0.0.1", "port": port}],
                }],
                "modes": {
                    "preview": {
                        "build": [{
                            "id": "compile",
                            "argv": [sys.executable, "-c", build_script],
                            "timeout_seconds": 30,
                        }],
                        "outputs": ["dist/BUILD_ID"],
                        "services": [{
                            "id": "web",
                            "argv": [sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1"],
                            "ports": [port],
                            "checks": [{"type": "tcp", "host": "127.0.0.1", "port": port}],
                        }],
                    }
                },
            }],
        }
        cfg_path = self.root / "mode-projects.json"
        cfg_path.write_text(json.dumps(cfg))
        projects = core.load_config(cfg_path)
        proj = core.find_project(projects, "demo")
        try:
            # Start in dev first
            dev = core.start(proj, timeout=5)
            self.assertEqual(dev["state"], "running")
            self.assertEqual(dev["mode"], "dev")
            self.assertEqual(dev["modes"], ["dev", "preview"])
            dev_gen = dev["generation"]
            self.assertTrue(dev_gen)

            # Switch dev -> preview stops dev stack before building and serves web
            prev = mcp._call(projects, "project_start", {"project": "demo", "mode": "preview"})
            self.assertEqual(prev["state"], "running")
            self.assertEqual(prev["mode"], "preview")
            self.assertEqual(build_count.read_text(), "1")
            self.assertIsNone(state._owned(proj, proj["services"][0]))
            self.assertIn("[redacted]", core.logs(proj, "build"))
            self.assertNotIn("build-secret-val", core.logs(proj, "build"))
            prev_gen = prev["generation"]
            self.assertNotEqual(prev_gen, dev_gen)

            # Omitted mode preserves active preview mode (B1)
            reused = mcp._call(projects, "project_start", {"project": "demo"})
            self.assertEqual(reused["mode"], "preview")
            self.assertEqual(reused["generation"], prev_gen)
            self.assertEqual(build_count.read_text(), "1")

            # Wrong generation refuses stop; matching generation stops cleanly (B1)
            with self.assertRaisesRegex(core.ProjectError, "generation changed"):
                mcp._call(projects, "project_stop", {"project": "demo", "generation": "wrong"})
            self.assertEqual(mcp._call(projects, "project_stop", {"project": "demo", "generation": prev_gen})["state"], "stopped")

            # Restarting preview with unchanged inputs skips build via stamp
            warm = core.start(proj, timeout=5, mode="preview")
            self.assertEqual(warm["mode"], "preview")
            self.assertEqual(build_count.read_text(), "1")

            # Editing a file inside a new untracked directory invalidates stamp (B4)
            untracked_dir = repo / "extra"
            untracked_dir.mkdir()
            (untracked_dir / "note.txt").write_text("a")
            core.start(proj, timeout=5, mode="preview")
            self.assertEqual(build_count.read_text(), "2")
            (untracked_dir / "note.txt").write_text("b")
            core.start(proj, timeout=5, mode="preview")
            self.assertEqual(build_count.read_text(), "3")

            # Profile switch preserves preview mode and rebuilds due to .env digest change (B5)
            switched = core.select_profile(proj, "Beta")
            self.assertEqual(switched["profile"], "Beta")
            self.assertEqual(switched["mode"], "preview")
            self.assertEqual(build_count.read_text(), "4")

            # Failed forced rebuild invalidates old stamp so stale artifacts cannot be reused (B4)
            fail_flag.write_text("fail")
            with self.assertRaisesRegex(core.ProjectError, "Build step 'compile' failed"):
                core.start(proj, timeout=5, mode="preview", rebuild=True)
            self.assertFalse(state._stamp_path(proj, "preview").exists())
            fail_flag.unlink()

            # Async MCP cold start returns building immediately and finishes via CLI worker (M1)
            async_state = mcp._call(projects, "project_start", {"project": "demo", "mode": "preview"}, config_path=cfg_path)
            self.assertEqual(async_state["state"], "building")
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                cur = core.status(proj)
                if cur["state"] == "running":
                    break
                time.sleep(0.2)
            cur = core.status(proj)
            self.assertEqual(cur["state"], "running")
            self.assertEqual(cur["mode"], "preview")
            self.assertEqual(build_count.read_text(), "6")
        finally:
            core.stop(proj)

    def test_worktree_preview_mode_slots_and_removal_guard(self):
        repo = self.root / "wt-mode-repo"
        wt = self.root / "wt-mode-branch"
        repo.mkdir()
        subprocess.run(["git", "-C", str(repo), "init", "-q", "-b", "main"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
        (repo / "README.md").write_text("ok\n")
        subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b", "feat-preview", str(wt)], check=True)
        base = self.free_port()
        while base > 65000:
            base = self.free_port()
        cfg = {
            "version": 1,
            "projects": [{
                "id": "wtm", "name": "WTM", "root": str(repo),
                "services": [{"id": "web", "argv": [sys.executable, "-m", "http.server", str(self.port), "--bind", "127.0.0.1"],
                              "ports": [self.port], "checks": [{"type": "tcp", "host": "127.0.0.1", "port": self.port}]}],
                "worktrees": {
                    "port_base": base, "slot_size": 1, "slots": 1,
                    "services": [{"id": "dev_web", "argv": [sys.executable, "-m", "http.server", "{port0}", "--bind", "127.0.0.1"],
                                  "ports": ["{port0}"], "checks": [{"type": "tcp", "host": "127.0.0.1", "port": "{port0}"}]}],
                    "modes": {
                        "preview": {
                            "services": [{"id": "preview_web", "argv": [sys.executable, "-m", "http.server", "{port0}", "--bind", "127.0.0.1"],
                                          "ports": ["{port0}"], "checks": [{"type": "tcp", "host": "127.0.0.1", "port": "{port0}"}]}],
                        }
                    },
                },
            }],
        }
        cfg_path = self.root / "wtm-projects.json"
        cfg_path.write_text(json.dumps(cfg))
        projects = core.load_config(cfg_path)
        parent = core.find_project(projects, "wtm")
        child = next(p for p in projects if p.get("parent_id") == "wtm")
        # Unassigned worktree still advertises preview capability
        self.assertEqual(core.status(child)["modes"], ["dev", "preview"])
        try:
            started = core.start(child, timeout=5, mode="preview")
            self.assertEqual(started["state"], "running")
            self.assertEqual(started["mode"], "preview")
            # Removal guard must block deletion while preview-only service runs (B3)
            with self.assertRaisesRegex(core.ProjectError, "Stop this worktree"):
                core.remove_worktree(child, parent, confirmation="feat-preview")
            self.assertTrue(worktrees._worktree_slot_running("wtm", Path(child["root"]), child["_worktree_template"]))
        finally:
            core.stop(child)

    def test_codex_regressions_omitted_mcp_reuse_midbuild_drift_async_failure_and_profile_rollback(self):
        repo = self.root / "reg-repo"
        repo.mkdir()
        subprocess.run(["git", "-C", str(repo), "init", "-q", "-b", "main"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
        (repo / ".gitignore").write_text(".env\ndist/\n*.flag\n")
        (repo / ".env").write_text("APP_NAME=Alpha\n")
        (repo / "src.txt").write_text("v1\n")
        subprocess.run(["git", "-C", str(repo), "add", ".gitignore", "src.txt"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
        port = self.free_port()
        build_script = (
            "from pathlib import Path; import sys; "
            "Path('dist').mkdir(exist_ok=True); "
            "Path('dist/BUILD_ID').write_text('ok'); "
            "Path('src.txt').write_text('mutated-mid-build\\n') if Path('drift.flag').exists() else None; "
            "sys.exit(3) if Path('fail.flag').exists() else None; "
            "sys.exit(4) if 'APP_NAME=Beta' in Path('.env').read_text() and Path('fail-beta.flag').exists() else None"
        )
        cfg = {
            "version": 1,
            "projects": [{
                "id": "reg", "name": "Reg", "root": str(repo),
                "profile_env_file": ".env",
                "profiles": {
                    "Alpha": {"set": {"APP_NAME": "Alpha"}},
                    "Beta": {"set": {"APP_NAME": "Beta"}},
                },
                "services": [{"id": "dev", "argv": [sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1"],
                              "ports": [port], "checks": [{"type": "tcp", "host": "127.0.0.1", "port": port}]}],
                "modes": {"preview": {
                    "build": [{"id": "compile", "argv": [sys.executable, "-c", build_script], "timeout_seconds": 30}],
                    "outputs": ["dist/BUILD_ID"],
                    "services": [{"id": "web", "argv": [sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1"],
                                  "ports": [port], "checks": [{"type": "tcp", "host": "127.0.0.1", "port": port}]}],
                }},
            }],
        }
        cfg_path = self.root / "reg-projects.json"
        cfg_path.write_text(json.dumps(cfg))
        projects = core.load_config(cfg_path)
        proj = core.find_project(projects, "reg")
        try:
            # Start preview cleanly
            prev = core.start(proj, timeout=5, mode="preview")
            self.assertEqual(prev["mode"], "preview")
            prev_gen = prev["generation"]
            # Make fingerprint stale, then call MCP project_start with OMITTED mode -> must preserve running preview (B1)
            (repo / "src.txt").write_text("v2\n")
            kept = mcp._call(projects, "project_start", {"project": "reg"}, config_path=cfg_path)
            self.assertEqual(kept["state"], "running")
            self.assertEqual(kept["mode"], "preview")
            self.assertEqual(kept["generation"], prev_gen)
            core.stop(proj)

            # Mid-build source drift rejects build and refuses to spawn services (B5)
            (repo / "drift.flag").write_text("1")
            with self.assertRaisesRegex(core.ProjectError, "inputs changed during build"):
                core.start(proj, timeout=5, mode="preview")
            self.assertEqual(core.status(proj)["state"], "stopped")
            (repo / "drift.flag").unlink()

            # Failed async MCP build surfaces terminal state='failed' with error (M1)
            (repo / "fail.flag").write_text("1")
            started = mcp._call(projects, "project_start", {"project": "reg", "mode": "preview"}, config_path=cfg_path)
            self.assertIn(started["state"], ("building", "failed"))
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                cur = core.status(proj)
                if cur["state"] == "failed":
                    break
                time.sleep(0.2)
            cur = core.status(proj)
            self.assertEqual(cur["state"], "failed")
            self.assertIn("Build step 'compile' failed", cur["building"]["error"])
            (repo / "fail.flag").unlink()

            # Profile switch build failure rolls back .env to Alpha (M4)
            core.start(proj, timeout=5, mode="preview")
            (repo / "fail-beta.flag").write_text("1")
            with self.assertRaisesRegex(core.ProjectError, "restored previous profile"):
                core.select_profile(proj, "Beta")
            self.assertEqual(core.selected_profile(proj), "Alpha")
            self.assertEqual(core.status(proj)["state"], "running")

            # Non-blocking MCP stop and profile switch fail fast while project lock is held (M2)
            with state._locked(proj):
                with self.assertRaisesRegex(core.ProjectError, "active build or operation in progress"):
                    mcp._call(projects, "project_stop", {"project": "reg"}, config_path=cfg_path)
                with self.assertRaisesRegex(core.ProjectError, "active build or operation in progress"):
                    mcp._call(projects, "project_select_profile", {"project": "reg", "profile": "Beta"}, config_path=cfg_path)

            # Ambiguous state filename collision between distinct projects rejected at load_config (M9)
            bad_cfg = {
                "version": 1,
                "projects": [
                    {"id": "foo-bar", "root": str(repo), "services": [{"id": "web", "argv": ["true"]}]},
                    {"id": "foo", "root": str(repo), "services": [{"id": "bar-web", "argv": ["true"]}]},
                ],
            }
            bad_path = self.root / "collision.json"
            bad_path.write_text(json.dumps(bad_cfg))
            with self.assertRaisesRegex(core.ProjectError, "State filename collision"):
                core.load_config(bad_path)
        finally:
            core.stop(proj)

    def test_canonical_config_resolution_prevents_clone_split_brain(self):
        fake_clone = self.root / "clone"
        fake_clone.mkdir()
        clone_cfg = fake_clone / "projects.json"
        clone_cfg.write_text(json.dumps({
            "version": 1,
            "projects": [{"id": "clone_only", "root": str(self.root), "services": [{"id": "web", "argv": ["true"]}]}],
        }))
        xdg = self.root / "xdg-config"
        canonical = xdg / "agentic-devkit" / "projects.json"
        canonical.parent.mkdir(parents=True)
        canonical.write_text(json.dumps({
            "version": 1,
            "projects": [
                {"id": "clone_only", "root": str(self.root), "services": [{"id": "web", "argv": ["true"]}]},
                {"id": "waxim", "root": str(self.root), "services": [{"id": "web", "argv": ["true"]}]},
            ],
        }))
        explicit = self.root / "explicit.json"
        explicit.write_text(json.dumps({
            "version": 1,
            "projects": [{"id": "explicit_only", "root": str(self.root), "services": [{"id": "web", "argv": ["true"]}]}],
        }))

        # 1. Without canonical file, falls back to clone-root projects.json
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root / "empty-xdg")}, clear=False):
            os.environ.pop("DEVKIT_PROJECTS_CONFIG", None)
            self.assertEqual(core.resolve_config_path(fake_clone), clone_cfg)

        # 2. With canonical XDG config present, canonical wins over clone-root projects.json
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(xdg)}, clear=False):
            os.environ.pop("DEVKIT_PROJECTS_CONFIG", None)
            self.assertEqual(core.resolve_config_path(fake_clone), canonical)
            loaded = core.load_config()
            self.assertEqual([p["id"] for p in loaded], ["clone_only", "waxim"])

        # 3. Explicit DEVKIT_PROJECTS_CONFIG overrides canonical
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(xdg), "DEVKIT_PROJECTS_CONFIG": str(explicit)}, clear=False):
            self.assertEqual(core.resolve_config_path(fake_clone), explicit)
            loaded = core.load_config()
            self.assertEqual([p["id"] for p in loaded], ["explicit_only"])

        # 4. CLI and MCP both default to canonical config without --config
        cli_env = dict(os.environ, XDG_CONFIG_HOME=str(xdg), DEVKIT_PROJECTS_STATE_DIR=str(self.root / "state"))
        cli_env.pop("DEVKIT_PROJECTS_CONFIG", None)
        cli = Path(core.__file__).resolve().parent.parent / "bin/devkit-projects"
        out = subprocess.check_output([sys.executable, str(cli), "status"], env=cli_env, text=True)
        self.assertEqual([p["id"] for p in json.loads(out)], ["clone_only", "waxim"])

        mcp_req = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "projects_status", "arguments": {}}}) + "\n"
        mcp_out = subprocess.check_output([sys.executable, str(cli), "mcp"], input=mcp_req, env=cli_env, text=True)
        mcp_projects = json.loads(json.loads(mcp_out)["result"]["content"][0]["text"])
        self.assertEqual([p["id"] for p in mcp_projects], ["clone_only", "waxim"])


unittest.main(verbosity=2)
PY
