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
            self.assertIn("location = /index.php", conf)
            self.assertIn("fastcgi_pass unix:/run/php/firebat.sock;", conf)
            self.assertIn("location ~ \\.php { return 404; }", conf)
            self.assertIn("location ~ /\\. { deny all; }", conf)
            self.assertTrue((rd / "body").is_dir())


if __name__ == "__main__":
    unittest.main()
