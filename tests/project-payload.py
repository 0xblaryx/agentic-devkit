import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from project_manager import core, payload


def git(root, *args):
    return subprocess.check_output(["git", "-C", root, "-c", "user.name=Test", "-c",
                                    "user.email=test@example.test", "-c", "commit.gpgsign=false",
                                    *args], stderr=subprocess.PIPE).decode().strip()


class PayloadTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.src, self.dst, self.data = root / "source", root / "destination", root / "data"
        self.data.mkdir()
        git(root, "init", "-b", "master", self.src)
        for name in ("file", "delete", "rename"):
            (self.src / name).write_bytes(b"initial\x00")
        (self.src / ".gitignore").write_text("ignore\n")
        git(self.src, "add", ".")
        git(self.src, "commit", "-m", "base")
        self.base = git(self.src, "rev-parse", "HEAD")
        git(root, "clone", self.src, self.dst)

    def capture(self):
        return json.loads(json.dumps(payload.capture(self.src, self.data, self.base)))

    def test_transfer(self):
        git(self.src, "switch", "-c", "feature")
        (self.src / "local").write_text("unpushed")
        git(self.src, "add", "local")
        git(self.src, "commit", "-m", "new")
        git(self.src, "mv", "rename", "new name")
        (self.src / "delete").unlink()
        file = self.src / "file"
        file.write_bytes(b"stage\x00")
        git(self.src, "add", "file")
        file.write_bytes(b"work\x00")
        (self.src / "link").symlink_to("file")
        script = self.src / "run me"
        script.write_bytes(b"\x00test")
        script.chmod(0o755)
        for name in ("ignore", ".env.production", "id_rsa"):
            (self.src / name).write_text("hidden")
        manifest = self.capture()
        self.assertEqual(set(manifest["excluded"]), {"ignore", ".env.production", "id_rsa"})
        repeat = self.data.parent / "repeat"
        repeat.mkdir()
        self.assertEqual(manifest, payload.capture(self.src, repeat, self.base))
        payload.apply(self.dst, self.data, manifest)
        payload.verify(self.dst, manifest)
        self.assertEqual(git(self.dst, "show", ":file"), "stage\x00")
        self.assertEqual((self.dst / "file").read_bytes(), b"work\x00")
        self.assertEqual(os.readlink(self.dst / "link"), "file")
        self.assertTrue(os.access(self.dst / "run me", os.X_OK))
        self.assertFalse((self.dst / "delete").exists())
        self.assertFalse((self.dst / ".env.production").exists())
        (self.dst / "file").write_bytes(b"edited")
        with self.assertRaises(core.ProjectError):
            payload.verify(self.dst, manifest)

    def test_private_and_oversized_paths(self):
        (self.src / ".env").write_bytes(b"private")
        git(self.src, "add", ".env")
        (self.src / "large").write_bytes(b"too large")
        (self.src / "safe").write_bytes(b"ok")
        with patch.object(payload, "LIMIT", 5):
            manifest = self.capture()
        self.assertEqual(manifest["included"], ["safe"])
        self.assertEqual(manifest["excluded"], [".env", "large"])
        payload.apply(self.dst, self.data, manifest)
        self.assertFalse((self.dst / ".env").exists())
        self.assertFalse((self.dst / "large").exists())

    def test_private_tool_configs(self):
        names = [".mcp.json", ".git-credentials", "auth.json", "token.json", ".docker/config.json",
                 "nested/AuthKey_ABC123.p8", "deploy.PPK", ".kube/config", "logs/worker.log", "test.log.1"]
        for name in names:
            path = self.src / name
            path.parent.mkdir(exist_ok=True)
            path.write_text("private")
        manifest = self.capture()
        self.assertEqual(manifest["excluded"], sorted(names))
        self.assertFalse(manifest["checksums"])

    def test_excluded_index_descendant(self):
        git(self.src, "rm", "file")
        path = self.src / "file/.env"
        path.parent.mkdir()
        path.write_text("private")
        git(self.src, "add", "-f", "file/.env")
        path.unlink()
        path.parent.rmdir()
        with self.assertRaisesRegex(core.ProjectError, "index path"):
            self.capture()
        self.assertFalse(list(self.data.iterdir()))

    def test_unexpected_patch_paths(self):
        original = payload._git
        for staged in (True, False):
            with self.subTest(staged=staged):
                (self.src / "file").write_text("draft")
                (self.src / ".env").write_text("private")
                git(self.src, "add", "-f", "file", ".env")
                (self.src / ".env").write_text("other")
                def changed(root, *args, **kwargs):
                    if args[0] == "diff" and ("--cached" in args) == staged:
                        args = (*args, ".env")
                    return original(root, *args, **kwargs)
                with tempfile.TemporaryDirectory() as tmp, patch.object(payload, "_git", changed):
                    with self.assertRaisesRegex(core.ProjectError, "patch path"):
                        payload.capture(self.src, Path(tmp), self.base)
                    self.assertFalse(any(b"private" in p.read_bytes() for p in Path(tmp).iterdir()))

    def test_unpublished_key(self):
        (self.src / "key.p8").write_text("private")
        git(self.src, "add", "-f", "key.p8")
        git(self.src, "commit", "-m", "temporary key")
        git(self.src, "rm", "key.p8")
        git(self.src, "commit", "-m", "removed")
        with self.assertRaisesRegex(core.ProjectError, "private path"):
            self.capture()

    def test_unpublished_root_commit(self):
        git(self.src, "switch", "--orphan", "other")
        (self.src / ".env").write_text("private")
        git(self.src, "add", "-f", ".env")
        git(self.src, "commit", "-m", "private")
        git(self.src, "switch", "master")
        git(self.src, "merge", "--allow-unrelated-histories", "-s", "ours", "other", "-m", "merge")
        git(self.src, "config", "log.showRoot", "false")
        with self.assertRaisesRegex(core.ProjectError, "private path"):
            self.capture()

    def test_no_bundle_for_earlier_commit(self):
        (self.dst / "file").write_text("ahead")
        git(self.dst, "commit", "-am", "ahead")
        self.base = git(self.dst, "rev-parse", "HEAD")
        git(self.src, "fetch", self.dst, self.base)
        manifest = self.capture()
        self.assertFalse(manifest["checksums"])
        payload.apply(self.dst, self.data, manifest)
        self.assertEqual(git(self.dst, "rev-parse", "HEAD"), manifest["head"])

    def test_symlink_parent(self):
        (self.src / "dir").mkdir()
        (self.src / "dir/file").write_text("draft")
        manifest = self.capture()
        (self.dst / "dir").symlink_to(self.data)
        with self.assertRaises(core.ProjectError):
            payload.apply(self.dst, self.data, manifest)
        self.assertFalse((self.data / "file").exists())

    def test_commit_secret_removed(self):
        (self.src / ".env").write_text("secret")
        git(self.src, "add", ".env")
        git(self.src, "commit", "-m", "secret")
        git(self.src, "rm", ".env")
        git(self.src, "commit", "-m", "removed")
        with self.assertRaises(core.ProjectError):
            self.capture()

    def test_changed_during_capture(self):
        original = payload.verify
        def changed(root, manifest):
            (self.src / "file").write_bytes(b"changed")
            original(root, manifest)
        with patch.object(payload, "verify", changed), self.assertRaises(core.ProjectError):
            self.capture()

    def test_tampered(self):
        (self.src / "file").write_text("changed")
        manifest = self.capture()
        next(self.data.iterdir()).write_text("broken")
        with self.assertRaises(core.ProjectError):
            payload.apply(self.dst, self.data, manifest)
        self.assertEqual((self.dst / "file").read_bytes(), b"initial\x00")


if __name__ == "__main__":
    unittest.main()
