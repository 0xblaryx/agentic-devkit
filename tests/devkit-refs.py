#!/usr/bin/env python3
"""Check relative Markdown links, backticked plugins/... paths, and symbolic skill names."""

import argparse
import os
import re
import sys
from pathlib import Path

FENCE_RE = re.compile(r"^\s*(?:```|~~~)")
MD_LINK_RE = re.compile(r"(?<!!)\[[^\]]+\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
BACKTICK_PLUGIN_RE = re.compile(r"`(plugins/[A-Za-z0-9_./-]+(?::\d+(?:-\d+)?)?)`")
HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$")
SKILL_CALL_RE = re.compile(
    r"(?:Skill\(|`)(devkit-[a-z0-9-]+(?:--[a-z0-9-]+)?)(?:\)|`)"
)
FRONTMATTER_NAME_RE = re.compile(r"^name:\s*([A-Za-z0-9_.-]+)\s*$", re.MULTILINE)


def strip_fences(lines):
    in_fence = False
    for lineno, line in enumerate(lines, 1):
        if FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if not in_fence:
            yield lineno, line


def heading_slugs(path: Path) -> set[str]:
    slugs: set[str] = set()
    counts: dict[str, int] = {}
    in_fence = False
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = HEADING_RE.match(line)
        if not match:
            continue
        raw = re.sub(r"`([^`]*)`", r"\1", match.group(1)).strip().lower()
        cleaned = re.sub(r"[^\w\s-]", "", raw, flags=re.UNICODE)
        slug = cleaned.replace(" ", "-").strip("-")
        if not slug:
            continue
        n = counts.get(slug, 0)
        counts[slug] = n + 1
        slugs.add(slug if n == 0 else f"{slug}-{n}")
    return slugs


def build_symbol_catalog(root: Path) -> set[str]:
    valid: set[str] = set()
    plugins_dir = root / "plugins"
    if plugins_dir.is_dir():
        for plugin_json in plugins_dir.glob("*/plugin.json"):
            plugin = plugin_json.parent.name
            valid.add(f"devkit-{plugin}")
        for skill_md in plugins_dir.glob("*/skills/*/SKILL.md"):
            plugin = skill_md.parents[2].name
            slug = skill_md.parent.name
            valid.add(f"devkit-{plugin}--{slug}")
            text = skill_md.read_text(encoding="utf-8", errors="replace")
            parts = text.split("---", 2)
            if len(parts) == 3 and not parts[0].strip():
                match = FRONTMATTER_NAME_RE.search(parts[1])
                if match:
                    valid.add(match.group(1))
    bin_dir = root / "bin"
    if bin_dir.is_dir():
        for entry in bin_dir.iterdir():
            if entry.is_file() and entry.name.startswith("devkit-"):
                valid.add(entry.name)
    valid.update({
        "devkit-toolkit",
        "devkit-skill-policy",
        "devkit-projects",
        "devkit-senior",
        "devkit-hooks",
        "devkit-coder-active",
        "devkit-comment-gate",
    })
    return valid


def is_placeholder(token: str) -> bool:
    return (
        any(ch in token for ch in ("<", ">", "*", "{", "}", "$", "…"))
        or "..." in token
        or token.endswith("-")
    )


def exists_inside(root: Path, candidate: Path) -> bool:
    try:
        os.stat(candidate)
        return candidate.resolve(strict=True).is_relative_to(root)
    except (OSError, RuntimeError):
        return False


def check_repo(root: Path, sources: list[Path] | None = None) -> tuple[int, list[str]]:
    root = root.resolve(strict=True)
    valid_symbols = build_symbol_catalog(root)
    slug_cache: dict[Path, set[str]] = {}
    if sources is None:
        sources = sorted((root / "plugins").rglob("*.md")) if (root / "plugins").is_dir() else []

    checked = 0
    errors: list[str] = []

    for src in sources:
        resolved_src = src.resolve(strict=True)
        try:
            display = str(resolved_src.relative_to(root))
        except ValueError:
            display = str(src)
        lines = resolved_src.read_text(encoding="utf-8", errors="replace").splitlines()
        for lineno, line in strip_fences(lines):
            for match in MD_LINK_RE.finditer(line):
                href = match.group(1)
                if href.startswith(("http://", "https://", "mailto:", "file://", "#")) or is_placeholder(href):
                    continue
                rel_part, _, anchor = href.partition("#")
                if not rel_part:
                    continue
                target = resolved_src.parent / rel_part
                checked += 1
                if not exists_inside(root, target):
                    errors.append(f"{display}:{lineno}: broken relative link {href}")
                    continue
                if anchor and target.is_file() and target.suffix == ".md":
                    real_target = target.resolve()
                    if real_target not in slug_cache:
                        slug_cache[real_target] = heading_slugs(real_target)
                    if anchor.lower() not in slug_cache[real_target]:
                        errors.append(f"{display}:{lineno}: missing anchor #{anchor} in {rel_part}")

            for match in BACKTICK_PLUGIN_RE.finditer(line):
                raw_path = match.group(1)
                if is_placeholder(raw_path):
                    continue
                clean_path = re.sub(r":\d+(?:-\d+)?$", "", raw_path)
                if clean_path.endswith("/"):
                    clean_path = clean_path.rstrip("/")
                target = root / clean_path
                checked += 1
                if not exists_inside(root, target):
                    errors.append(f"{display}:{lineno}: missing repo path {raw_path}")

            for match in SKILL_CALL_RE.finditer(line):
                sym = match.group(1)
                if is_placeholder(sym):
                    continue
                if sym.endswith((".md", ".mdc", ".json", ".sh", ".py", ".txt", ".toml")):
                    continue
                checked += 1
                if sym not in valid_symbols:
                    errors.append(f"{display}:{lineno}: unresolved skill symbol {sym}")

    return checked, errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("sources", nargs="*", type=Path)
    args = parser.parse_args()
    checked, errors = check_repo(args.root, args.sources or None)
    if errors:
        for err in errors:
            print(err, file=sys.stderr)
        return 1
    print(f"checked {checked} relative/repo/symbol reference(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
