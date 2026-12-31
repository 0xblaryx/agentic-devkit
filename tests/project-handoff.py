import json
import os
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from project_manager import core, mcp, services, state


def git(root, *args):
    return subprocess.check_output(["git", "-C", root, *args], text=True, stderr=subprocess.PIPE).strip()


class HandoffTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        state_patch = patch.object(state, "STATE_PATH", self.base / "private state")
        state_patch.start()
        self.addCleanup(state_patch.stop)
        self.repo = self.base / "local checkout"
        self.remote = self.base / "remote.git"
        git(self.base, "init", "--bare", "-b", "develop", self.remote)
        git(self.base, "init", "-b", "develop", self.repo)
        git(self.repo, "remote", "add", "origin", self.remote)
        self.commit("base")
        git(self.repo, "push", "origin", "develop")
        self.initial = git(self.repo, "rev-parse", "HEAD")
        self.template = dict(port_base=38000, slot_size=1, services=[dict(id="web", argv=["true"], ports=["{port0}"])])
        self.parent = dict(id="example", root=str(self.repo), services=[dict(id="base", argv=["true"])], worktrees=self.template)
        self.config = self.base / "projects.json"

    def commit(self, content):
        (self.repo / "file").write_text(content)
        git(self.repo, "add", "file")
        git(self.repo, "-c", "user.name=Test", "-c", "user.email=test@example.test", "-c", "commit.gpgsign=false", "commit", "-m", content)

    def load(self, *others):
        self.config.write_text(json.dumps(dict(version=1, projects=[self.parent, *others])))
        return core.load_config(self.config)

    def create(self, **overrides):
        args = dict(project="example", branch="feature/task", handoff_id="task-1")
        return mcp._call(self.load(), "worktree_create", {**args, **overrides})

    def test_handoff_preserves_herd_parent(self):
        links = {"Site": "https://example.test"}
        herd = dict(id="Laravel · Herd", type="http", url=links["Site"])
        self.parent.update(links=links, external=[herd])
        self.template["links"] = {"Site": "http://example.test:{port0}"}
        projects = self.load()
        original = self.config.read_bytes()
        with patch.object(services, "_spawn") as spawn, patch.object(state, "_check", return_value=True) as check:
            match = mcp._call(projects, "project_match", {"path": str(self.repo)})
            created = mcp._call(projects, "worktree_create", dict(project=match["project"], origin=match["origin"],
                                                                  branch="task", handoff_id="herd"))
            current = core.load_config(self.config)
            parent = mcp._call(current, "projects_status", {"project": match["project"]})
            self.assertEqual(parent["links"], links)
            self.assertEqual(parent["external"], [{"id": herd["id"], "ok": True}])
            check.assert_called_once_with(herd)
            spawn.assert_not_called()
            self.assertEqual(self.config.read_bytes(), original)
            self.assertFalse(core.resource_report(current)["enabled"])
            child = core.find_project(current, created["id"])
            self.assertIsNone(child["slot"])
            self.assertEqual(core.status(child)["links"], {})

    def test_match_origins(self):
        git(self.repo, "remote", "set-url", "origin", "git@GitHub.com:Org/Example.git")
        projects = self.load()
        for origin in ("https://token@github.com/org/example/", "ssh://git@github.com:22/Org/Example.git"):
            match = mcp._call(projects, "project_match", dict(origin=origin))
            self.assertEqual(match["project"], "example")
            self.assertNotIn("token", json.dumps(match))
            self.assertTrue(match["can_create"])
        for origin in ("https://github.com/other/example", "https://github.com:9443/org/example"):
            with self.assertRaises(core.ProjectError):
                mcp._call(projects, "project_match", dict(origin=origin))

    def test_unpublished_and_retry(self):
        self.commit("unpublished")
        (self.repo / "file").write_text("dirty")
        result = self.create()
        self.assertEqual(result["base_branch"], "develop")
        self.assertEqual(result["head"], self.initial)
        self.assertTrue(result["created"])
        self.assertEqual((self.repo / "file").read_text(), "dirty")
        self.assertEqual(git(self.repo, "branch", "--show-current"), "develop")
        self.assertFalse(self.create()["created"])
        projects = self.load()
        child = core.find_project(projects, result["id"])
        self.assertIsNone(child["slot"])
        self.assertEqual(mcp._call(projects, "project_match", dict(path=child["root"]))["worktree"], child["id"])
        with self.assertRaises(core.ProjectError):
            self.create(branch="other")
        (Path(child["root"]) / "new").write_text("keep")
        with self.assertRaises(core.ProjectError):
            self.create()
        self.assertEqual((Path(child["root"]) / "new").read_text(), "keep")

    def test_live_remote_and_collision(self):
        self.commit("published")
        git(self.repo, "push", "origin", "HEAD:refs/heads/feature/task")
        git(self.repo, "branch", "feature/task", self.initial)
        result = self.create()
        self.assertEqual(result["base_branch"], "feature/task")
        self.assertNotEqual(result["branch"], "feature/task")
        self.assertEqual(result["head"], git(self.repo, "rev-parse", "HEAD"))
        self.assertEqual(git(self.repo, "rev-parse", "feature/task"), self.initial)
        git(self.remote, "update-ref", "-d", "refs/heads/feature/task")
        self.assertEqual(self.create(handoff_id="new")["head"], self.initial)

    def test_multi_source(self):
        second = self.base / "api"
        git(self.base, "clone", self.remote, second)
        self.parent["worktrees"] = [dict(self.template, id="web"), dict(self.template, id="api", root=str(second), port_base=39000)]
        with self.assertRaisesRegex(core.ProjectError, "mbiguous"):
            mcp._call(self.load(), "project_match", dict(origin=str(self.remote)))
        with self.assertRaises(core.ProjectError):
            self.create()
        result = self.create(source="api")
        self.assertEqual(result["source"], "api")
        self.assertEqual(core.find_project(self.load(), result["id"])["_worktree_source_root"], str(second))

    def test_invalid(self):
        for args in [dict(branch="--force"), dict(branch="../bad"), dict(branch="HEAD"), dict(handoff_id="../x"),
                     dict(source="missing"), dict(origin="https://example.org/unrelated.git")]:
            with self.subTest(args=args), self.assertRaises(core.ProjectError):
                self.create(**args)
        del self.parent["worktrees"]
        self.assertFalse(mcp._call(self.load(), "project_match", dict(origin=str(self.remote)))["can_create"])
        with self.assertRaises(core.ProjectError):
            self.create()
        self.assertEqual(len(self.load()), 1)

    def test_default_fallback_and_offline_failure(self):
        git(self.remote, "symbolic-ref", "HEAD", "refs/heads/gone")
        for base in ("master", "main"):
            git(self.repo, "push", "origin", "HEAD:refs/heads/" + base)
            self.assertEqual(self.create(handoff_id=base)["base_branch"], base)
        git(self.repo, "remote", "set-url", "origin", str(self.base / "missing"))
        with self.assertRaisesRegex(core.ProjectError, "ls-remote"):
            self.create(handoff_id="unreachable")
        self.assertEqual(len(self.load()), 3)

    def test_fresh_remote_and_cleanup(self):
        writer = self.base / "writer"
        git(self.base, "clone", self.remote, writer)
        git(writer, "-c", "user.name=Test", "-c", "user.email=test@example.test", "-c", "commit.gpgsign=false",
            "commit", "--allow-empty", "-m", "new")
        git(writer, "push", "origin", "HEAD:refs/heads/feature/task")
        result = self.create()
        self.assertEqual(result["head"], git(writer, "rev-parse", "HEAD"))
        projects = self.load()
        self.assertFalse(mcp._call(projects, "worktree_flags", {"project": result["id"]})["unpushed"])
        mcp._call(projects, "worktree_remove", {"project": result["id"]})
        self.assertFalse(Path(result["root"]).exists())
        self.assertEqual(len(self.load()), 1)
        with self.assertRaisesRegex(core.ProjectError, "missing"):
            self.create()

    def test_transport(self):
        self.load()
        cli = Path(__file__).resolve().parents[1] / "bin/devkit-projects"
        command = [cli, "--config", self.config]
        env = dict(os.environ, XDG_STATE_HOME=str(self.base / "state"))
        match = json.loads(subprocess.check_output([*command, "match", "--path", self.repo], env=env))
        self.assertEqual(match["project"], "example")
        args = dict(project="example", branch="task", handoff_id="transport", origin=match["origin"])
        calls = [("project_match", {"origin": match["origin"]}), ("worktree_create", args),
                 ("projects_status", {"project": "example"})]
        requests = [dict(jsonrpc="2.0", id=i, method="tools/call", params=dict(name=n, arguments=a))
                    for i, (n, a) in enumerate(calls)]
        response = subprocess.check_output([*command, "mcp"], text=True, env=env,
                                           input="".join(json.dumps(r) + "\n" for r in requests))
        results = [json.loads(json.loads(line)["result"]["content"][0]["text"]) for line in response.splitlines()]
        self.assertEqual(results[0], match)
        self.assertEqual(results[1]["id"], results[2]["worktrees"][0]["id"])
        retry = json.loads(subprocess.check_output([*command, "worktree-create", "example", "task",
                                                   "--handoff-id", "transport"], env=env))
        self.assertFalse(retry["created"])
        self.assertEqual(retry["root"], results[1]["root"])

    def test_concurrent_retry(self):
        projects = self.load()
        def create(_):
            return mcp._call(projects, "worktree_create", dict(project="example", branch="task", handoff_id="same"))
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(create, range(2)))
        self.assertEqual(sorted(r["created"] for r in results), [False, True])
        self.assertEqual(len(self.load()), 2)

    def test_worktree_checkout_rejects_symlink_in_worktrees_dir(self):
        outside = self.base / "outside"
        outside.mkdir()
        (self.base / ".worktrees").symlink_to(outside)
        with self.assertRaisesRegex(core.ProjectError, "symlink"):
            self.create(handoff_id="sym-test")

    def test_handoff_prune_preview_guards_and_explicit_delete(self):
        from project_manager import destination, handoff
        projects = self.load()
        plan = destination.preview(projects, str(self.remote), "feature/prune")
        manifest = dict(plan, origin=str(self.remote), head=self.initial, handoff_id="prune-1",
                        included=[], excluded=[])
        with patch.object(destination, "payload"):
            res = destination.receive(projects, manifest, self.base, "Ready")
        folder = Path(res["document"]).parent
        root = Path(res["root"])
        # Unaccepted handoff is skipped even with --force
        with patch.object(handoff, "_live_cwds", return_value=set()):
            rep = handoff.prune(self.load(), ids=["prune-1"], force=True)
        self.assertEqual(rep["removed"], [])
        self.assertTrue(any("not accepted" in s["reason"] for s in rep["skipped"]))
        # Mark accepted; live cwd in private folder still blocks deletion
        (folder / "registration/accepted.json").write_text("{}")
        with patch.object(handoff, "_live_cwds", return_value={folder}):
            rep = handoff.prune(self.load(), ids=["prune-1"], force=True)
        self.assertEqual(rep["removed"], [])
        self.assertTrue(any("live process cwd" in s["reason"] for s in rep["skipped"]))
        # Preview mode lists candidate without deleting
        with patch.object(handoff, "_live_cwds", return_value=set()):
            prev = handoff.prune(self.load())
            self.assertEqual(prev["mode"], "preview")
            self.assertEqual([c["id"] for c in prev["candidates"]], ["prune-1"])
            self.assertTrue(root.is_dir())
            # Dirty/untracked file skips without --force
            (root / ".env").write_text("SECRET=1")
            blocked = handoff.prune(self.load(), ids=["prune-1"])
            self.assertEqual(blocked["removed"], [])
            self.assertTrue(any("--force" in s["reason"] for s in blocked["skipped"]))
            # Explicit --id + --force deletes worktree & private metadata, leaves Git branch intact
            deleted = handoff.prune(self.load(), ids=["prune-1"], force=True)
            self.assertEqual([r["id"] for r in deleted["removed"]], ["prune-1"])
            self.assertFalse(root.exists())
            self.assertFalse(folder.exists())
            self.assertEqual(git(self.repo, "branch", "--list", "feature/prune"), "feature/prune")


if __name__ == "__main__":
    unittest.main()
