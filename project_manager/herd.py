import argparse
import json
import os
import re
import signal
import subprocess
import sys
import threading
from contextlib import contextmanager
from pathlib import Path

from . import state


HOME = Path.home() / "Library/Application Support/Herd"
VALET = HOME / "config/valet"


def check_version(valet, name, php):
    if "." in name:
        parent = name.split(".", 1)[1] + ".test"
        route = (valet / "Nginx" / parent).read_text()
        hosts = re.search(r"server_name\s+([^;]+);", route)
        if route.startswith("# ISOLATED_PHP_VERSION=" + php + "\n") and hosts and "*." + parent in hosts[1].split():
            return
        raise RuntimeError(f"Expected a Herd PHP {php} wildcard route for {parent}")
    if (HOME / "bin/php").resolve() != (HOME / "bin" / ("php" + php.replace(".", ""))).resolve():
        raise RuntimeError(f"Expected Herd default PHP {php} for {name}.test")


@contextmanager
def site(valet, root, name, php, tenants=False):
    link = valet / "Sites" / name
    config = valet / "Nginx" / (name + ".test")
    certificate = valet / "Certificates" / (name + ".test.crt")
    if any(os.path.lexists(p) for p in (link, config, certificate)):
        raise RuntimeError(f"Herd site {name}.test is already in use")
    check_version(valet, name, php)
    configure(root, name, tenants)
    link.symlink_to(root)
    identity = link.lstat()
    try:
        yield
    finally:
        if link.is_symlink() and os.path.samestat(identity, link.lstat()) and link.resolve() == root:
            link.unlink()


def configure(root, name, tenants):
    path = root / ".env"
    if path.is_symlink() or not path.is_file():
        raise RuntimeError("Herd requires a private worktree .env")
    domain = name + ".test"
    host = "app." + domain if tenants else domain
    settings = {"APP_URL": "http://" + host, "SESSION_DOMAIN": "." + domain}
    if tenants:
        settings.update(CENTRAL_DOMAIN=host, BASE_DOMAIN=domain, APP_DEBUG="false", DEBUGBAR_ENABLED="false")
    values = state._env_values(path)
    if any(values.get(key) != value for key, value in settings.items()):
        state._write_env(path, path.read_bytes(), settings)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("prepare", "serve"))
    parser.add_argument("php")
    parser.add_argument("name", nargs="?")
    parser.add_argument("--tenants", action="store_true")
    args = parser.parse_args()
    root = Path.cwd()
    if sys.platform != "darwin" or not (root / ".git").is_file() or not (root / "artisan").is_file():
        raise RuntimeError("Expected a linked Laravel worktree on macOS")
    if not re.fullmatch(r"8[.][0-9]", args.php):
        raise RuntimeError("Invalid worktree site or PHP version")
    valet = json.loads((VALET / "config.json").read_text())
    if valet["tld"] != "test" or str(VALET / "Sites") not in valet["paths"]:
        raise RuntimeError("Expected Herd with linked .test sites")
    php = HOME / "bin" / ("php" + args.php.replace(".", ""))
    if args.action == "prepare":
        if (root / ".env").is_symlink() or not (root / ".env").is_file():
            raise RuntimeError("Herd requires a private worktree .env")
        if not (root / "vendor/autoload.php").is_file():
            result = subprocess.run([php, HOME / "bin/composer", "install", "--no-interaction", "--prefer-dist"])
            if result.returncode:
                sys.exit(result.returncode)
        if (root / "bootstrap/cache/config.php").exists():
            sys.exit(subprocess.call([php, "artisan", "config:clear"]))
        return
    if not re.fullmatch(r"(?:[a-z][a-z0-9-]{0,48}-wt[0-9]{1,5}|wt[0-9]{1,5}(?:\.[a-z][a-z0-9-]*)+)", args.name or ""):
        raise RuntimeError("Invalid worktree site")
    if any(os.path.lexists(Path(folder) / args.name) for folder in valet["paths"] if Path(folder) != VALET / "Sites"):
        raise RuntimeError("Herd site collides with a parked directory")
    done = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: done.set())
    with site(VALET, root, args.name, args.php, args.tenants):
        done.wait()


if __name__ == "__main__":
    main()
