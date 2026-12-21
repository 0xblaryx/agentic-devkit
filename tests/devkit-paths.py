#!/usr/bin/env python3
"""Check literal DEVKIT_HOME references in plugin docs, JSON and hook templates.

Adapted from umputun/cc-thingz .github/scripts/check-plugin-paths.py (MIT).
See LICENSE-cc-thingz.txt. Devkit shares one clone across plugins and harnesses.
"""

import argparse
import os
import re
import sys
from pathlib import Path

# Match literal path tokens, not prefixes of globs or variable-built paths.
# An inline Markdown citation can append :line or :start-end to the path.
REF = re.compile(
    r'''(?:\$\{DEVKIT_HOME\}|\$DEVKIT_HOME\b|\{\{DEVKIT_HOME\}\})'''
    r'''(?:\\?"|')?/(?P<path>[A-Za-z0-9_./-]+)(?=$|[\s`'";)]|\\"|,(?:\s|$)|:\d+(?:-\d+)?`)'''
)
SENTENCE_STOP = re.compile(r"(?<!\.)\.$")


def references(text):
    for lineno, line in enumerate(text.splitlines(), 1):
        for match in REF.finditer(line):
            rel = match["path"]
            if not line[match.end():].startswith(("`", "'", '"', '\\"', ":")):
                rel = SENTENCE_STOP.sub("", rel)
            if rel:
                yield lineno, rel


def exists_inside(root, rel):
    # Check the original path before resolving: collapsing missing/../ first
    # can hide a runtime failure. Do not interpret the reference as shell code.
    raw = f"{root}/{rel}"
    try:
        os.stat(raw)
        return Path(raw).resolve(strict=True).is_relative_to(root)
    except (OSError, RuntimeError):
        return False


def plugin_sources(root):
    plugins = root / "plugins"
    return sorted(
        path for path in plugins.rglob("*")
        if path.suffix in (".md", ".json") and path.is_file()
    ) + sorted(plugins.glob("*/hooks/*.txt"))


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("checkout", type=Path, help="root of the devkit clone, not the consuming project")
    parser.add_argument("sources", type=Path, nargs="*", help="check only these files (installed links are accepted)")
    args = parser.parse_args()
    root = args.checkout.resolve()
    if not (root / "plugins").is_dir():
        parser.error(f"no plugin tree under {root}")
    checked = failed = 0
    for source in args.sources or plugin_sources(root):
        try:
            path = source.resolve(strict=True)
            label = path.relative_to(root)
            text = path.read_text(encoding="utf-8")
        except (OSError, RuntimeError, ValueError) as error:
            print(f"{source}: cannot read a source inside the devkit clone: {error}", file=sys.stderr)
            failed += 1
            continue
        for lineno, rel in references(text):
            checked += 1
            if not exists_inside(root, rel):
                print(f"{label}:{lineno}: DEVKIT_HOME/{rel} is missing or outside the devkit clone", file=sys.stderr)
                failed += 1
    if failed:
        return 1
    print(f"checked {checked} literal DEVKIT_HOME reference(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
