import runpy
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "bin/devkit-firebat-site"
site = runpy.run_path(str(SCRIPT))


class FirebatSiteTests(unittest.TestCase):
    def test_validate_web_root_rejects_escaping_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            wt = base / "wt"
            (wt / "public").mkdir(parents=True)
            (wt / "public/index.php").write_text("<?php echo 'ok';")
            outside = base / "secret.txt"
            outside.write_text("nope")
            (wt / "public/escape.txt").symlink_to(outside)
            with self.assertRaisesRegex(RuntimeError, "escapes worktree root"):
                site["validate_web_root"](wt)
            (wt / "public/escape.txt").unlink()
            (wt / "storage").mkdir()
            (wt / "storage/ok.txt").write_text("ok")
            (wt / "public/storage").symlink_to(wt / "storage")
            self.assertEqual(site["validate_web_root"](wt), wt / "public")

    def test_render_nginx_conf_loopback_fastcgi_and_dotfiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            rd = Path(tmp) / "rt"
            pub = Path(tmp) / "public"
            pub.mkdir()
            conf = site["render_nginx_conf"](rd, 44120, "waxim.test", pub)
            self.assertIn("listen 127.0.0.1:44120;", conf)
            self.assertIn("client_max_body_size 64m;", conf)
            self.assertIn("location = /index.php", conf)
            self.assertIn("map $http_x_forwarded_proto $devkit_https", conf)
            self.assertIn("fastcgi_param HTTPS $devkit_https;", conf)
            self.assertIn("fastcgi_pass unix:/run/php/firebat.sock;", conf)
            self.assertIn("location ~ \\.php { return 404; }", conf)
            self.assertIn("location ~ /\\. { deny all; }", conf)
            self.assertTrue((rd / "body").is_dir())

    def test_render_nginx_conf_accepts_wildcard_and_rejects_injection(self):
        with tempfile.TemporaryDirectory() as tmp:
            rd = Path(tmp) / "rt"
            pub = Path(tmp) / "public"
            pub.mkdir()
            conf = site["render_nginx_conf"](rd, 44080, "grow-place-wt44080.test *.grow-place-wt44080.test", pub)
            self.assertIn("server_name grow-place-wt44080.test *.grow-place-wt44080.test;", conf)
            with self.assertRaisesRegex(RuntimeError, "Invalid server_name"):
                site["render_nginx_conf"](rd, 44080, "bad.test; return 200", pub)

    def test_select_vite_build_script_prefers_build_backend_for_monorepo(self):
        mono = {
            "devDependencies": {"vite": "^8.1.5"},
            "scripts": {
                "build": "pnpm build:frontend && pnpm build:backend",
                "build:backend": "vite build",
            },
        }
        self.assertEqual(site["select_vite_build_script"](mono), "build:backend")
        single = {
            "devDependencies": {"vite": "^6.0.0"},
            "scripts": {"build": "vite build"},
        }
        self.assertEqual(site["select_vite_build_script"](single), "build")
        self.assertEqual(site["select_vite_build_script"](single, explicit="build"), "build")
        self.assertIsNone(site["select_vite_build_script"](single, explicit="missing"))

    def test_cmd_prepare_clears_cached_config(self):
        calls = []
        with tempfile.TemporaryDirectory() as tmp:
            wt = Path(tmp).resolve()
            (wt / "artisan").write_text("#!/usr/bin/env php\n")
            (wt / "bootstrap/cache").mkdir(parents=True)
            (wt / "bootstrap/cache/config.php").write_text("<?php return [];")
            orig = site["subprocess"].run
            try:
                site["subprocess"].run = lambda argv, **kw: calls.append(argv)
                site["cmd_prepare"](wt, skip_vite=True)
            finally:
                site["subprocess"].run = orig
            self.assertEqual(calls, [["/usr/bin/php", "artisan", "config:clear"]])


if __name__ == "__main__":
    unittest.main()
