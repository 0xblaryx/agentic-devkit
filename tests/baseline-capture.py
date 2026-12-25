#!/usr/bin/env python3
"""Capture an isolated, deterministic baseline snapshot of agentic-devkit outputs."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def run_cmd(cmd: list[str], env: dict[str, str], cwd: Path) -> str:
    proc = subprocess.run(cmd, env=env, cwd=cwd, text=True, capture_output=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"command failed ({proc.returncode}): {' '.join(cmd)}\n{proc.stderr}\n{proc.stdout}")
    return proc.stdout


def dir_digest(root: Path) -> dict[str, dict]:
    out = {}
    if not root.exists():
        return out
    for p in sorted(root.rglob("*")):
        rel = str(p.relative_to(root))
        if p.is_symlink():
            out[rel] = {"type": "symlink", "target": os.readlink(p)}
        elif p.is_file():
            data = p.read_bytes()
            out[rel] = {"type": "file", "bytes": len(data), "sha256": sha256_bytes(data)}
    return out


def capture_baseline(repo_root: Path, allow_dirty: bool = False) -> dict:
    rev = subprocess.check_output(["git", "-C", str(repo_root), "rev-parse", "HEAD"], text=True).strip()
    dirty = bool(subprocess.check_output(["git", "-C", str(repo_root), "status", "--porcelain"], text=True).strip())
    if dirty and not allow_dirty:
        raise RuntimeError(
            "working tree is dirty; commit or pass --allow-dirty (browser-policy reads committed HEAD while adapters read working tree)"
        )
    policy_out = subprocess.check_output(
        [sys.executable, str(repo_root / "bin/devkit-browser-policy"), "--root", str(repo_root)],
        text=True,
    )

    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        home = tmp / "home"
        home.mkdir()
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(home),
            "DEVKIT_HOME_DIR": str(repo_root),
            "CODEX_HOME": str(home / ".codex"),
            "CURSOR_HOME": str(home / ".cursor"),
            "AGY_CONFIG_HOME": str(home / ".gemini/config"),
            "XDG_STATE_HOME": str(home / ".local/state"),
            "DEVKIT_FEEDBACK_WORKER": "1",
        }
        run_cmd(["bash", str(repo_root / "bin/devkit-install")], env=env, cwd=repo_root)

        global_files = {
            "codex_agents_md": home / ".codex/AGENTS.md",
            "agy_skill_policy": home / ".gemini/config/rules/devkit-skill-policy.md",
            "claude_md": home / ".claude/CLAUDE.md",
            "cursor_skill_policy": home / ".cursor/rules/devkit-skill-policy.mdc",
        }
        global_snapshot = {}
        for key, path in global_files.items():
            if path.is_file():
                data = path.read_bytes()
                global_snapshot[key] = {"bytes": len(data), "chars": len(data.decode()), "sha256": sha256_bytes(data)}

        global_skill_counts = {
            "codex": len(list((home / ".codex/skills").iterdir())) if (home / ".codex/skills").is_dir() else 0,
            "agy": len(list((home / ".agents/skills").iterdir())) if (home / ".agents/skills").is_dir() else 0,
            "claude_skills": len(list((home / ".claude/skills").iterdir())) if (home / ".claude/skills").is_dir() else 0,
            "claude_agents": len(list((home / ".claude/agents").iterdir())) if (home / ".claude/agents").is_dir() else 0,
            "cursor_skills": len(list((home / ".cursor/skills").iterdir())) if (home / ".cursor/skills").is_dir() else 0,
        }

        express_example = json.loads((repo_root / "examples/express-native-desktop.json").read_text(encoding="utf-8"))
        fixtures = {
            "core_only": [],
            "laravel_vue_inertia_tailwind": ["devkit-laravel", "devkit-vue", "devkit-inertia", "devkit-tailwind"],
            "express_native_desktop": express_example["enabled"],
        }
        fixture_results = {}
        for name, enabled in fixtures.items():
            proj = tmp / f"proj-{name}"
            (proj / ".devkit").mkdir(parents=True)
            subprocess.check_call(["git", "-C", str(proj), "init", "-q"])
            (proj / ".devkit/toolkit.json").write_text(json.dumps({"version": 1, "enabled": enabled}) + "\n")
            p_env = {**env, "DEVKIT_PROJECT_ROOT": str(proj)}

            run_cmd(["bash", str(repo_root / "adapters/codex/generate")], env=p_env, cwd=proj)
            run_cmd(["bash", str(repo_root / "adapters/agy/generate")], env=p_env, cwd=proj)
            first_agents = (proj / "AGENTS.md").read_bytes()
            first_agy_rules = dir_digest(proj / ".agents/rules")

            run_cmd(["bash", str(repo_root / "adapters/codex/generate")], env=p_env, cwd=proj)
            run_cmd(["bash", str(repo_root / "adapters/agy/generate")], env=p_env, cwd=proj)
            second_agents = (proj / "AGENTS.md").read_bytes()
            second_agy_rules = dir_digest(proj / ".agents/rules")

            agy_rule_bytes = sum(v["bytes"] for v in first_agy_rules.values() if v["type"] == "file")
            fixture_results[name] = {
                "codex_agents_bytes": len(first_agents),
                "codex_agents_idempotent": first_agents == second_agents,
                "codex_proj_skills": len(list((proj / ".codex/skills").iterdir())) if (proj / ".codex/skills").is_dir() else 0,
                "agy_rules_count": len(first_agy_rules),
                "agy_rules_bytes": agy_rule_bytes,
                "agy_rules_idempotent": first_agy_rules == second_agy_rules,
                "agy_proj_skills": len(list((proj / ".agents/skills").iterdir())) if (proj / ".agents/skills").is_dir() else 0,
            }

    return {
        "committed_head": rev,
        "working_tree_dirty": dirty,
        "browser_policy_source": "committed_head",
        "adapter_source": "working_tree" if dirty else "committed_head",
        "browser_policy_bytes": len(policy_out.encode()),
        "browser_policy_sha256": sha256_bytes(policy_out.encode()),
        "global_rules": global_snapshot,
        "global_skill_counts": global_skill_counts,
        "fixtures": fixture_results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path)
    parser.add_argument("--allow-dirty", action="store_true")
    args = parser.parse_args()
    data = capture_baseline(args.root.resolve(), allow_dirty=args.allow_dirty)
    rendered = json.dumps(data, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
