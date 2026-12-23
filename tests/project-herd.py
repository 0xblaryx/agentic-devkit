import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from project_manager import herd


class HerdTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.checkout = root / "checkout"
        self.checkout.mkdir()
        self.valet = root / "valet"
        for folder in ("Sites", "Nginx", "Certificates"):
            (self.valet / folder).mkdir(parents=True)
        self.name = "example-wt44041"
        self.link = self.valet / "Sites" / self.name
        self.config = self.valet / "Nginx" / (self.name + ".test")
        self.env = self.checkout / ".env"
        self.env.write_text("APP_URL=http://example.test\nSESSION_DOMAIN=.example.test\nOTHER=value\n")

    def site(self):
        return herd.site(self.valet, self.checkout, self.name, "8.4")

    def test_owned_link(self):
        with patch.object(herd, "check_version") as run:
            with self.site():
                self.assertEqual(self.link.resolve(), self.checkout)
            self.assertFalse(self.link.is_symlink())
            self.assertTrue(run.called)

    def test_collisions(self):
        with patch.object(herd, "check_version") as run:
            for path in (self.link, self.config):
                path.write_text("keep")
                with self.assertRaises(RuntimeError), self.site():
                    self.fail()
                self.assertEqual(path.read_text(), "keep")
                path.unlink()
            run.assert_not_called()

    def test_replaced_link(self):
        with patch.object(herd, "check_version"):
            with self.site():
                self.link.unlink()
                self.link.symlink_to(self.valet)
            self.assertEqual(self.link.resolve(), self.valet)

    def test_wrong_php(self):
        with patch.object(herd, "check_version", side_effect=RuntimeError("failed")):
            with self.assertRaises(RuntimeError), self.site():
                self.fail()
        self.assertFalse(self.link.is_symlink())

    def test_version_route(self):
        route = self.valet / "Nginx/api.example.test"
        route.write_text("# ISOLATED_PHP_VERSION=8.3\nserver_name api.example.test *.api.example.test;\n")
        herd.check_version(self.valet, "wt44100.api.example", "8.3")
        with self.assertRaises(RuntimeError):
            herd.check_version(self.valet, "wt44100.api.example", "8.4")
        route.write_text("# ISOLATED_PHP_VERSION=8.3\nserver_name *.api.example.test.invalid;\n")
        with self.assertRaises(RuntimeError):
            herd.check_version(self.valet, "wt44100.api.example", "8.3")

    def test_env(self):
        herd.configure(self.checkout, self.name, True)
        self.assertIn("APP_URL=http://app.example-wt44041.test\n", self.env.read_text())
        self.assertIn("SESSION_DOMAIN=.example-wt44041.test\n", self.env.read_text())
        self.assertIn("BASE_DOMAIN=example-wt44041.test\n", self.env.read_text())
        self.assertIn("OTHER=value\n", self.env.read_text())
        source = self.valet / ".env"
        self.env.rename(source)
        self.env.symlink_to(source)
        with self.assertRaises(RuntimeError):
            herd.configure(self.checkout, self.name, False)
        self.assertTrue(self.env.is_symlink())


unittest.main()
