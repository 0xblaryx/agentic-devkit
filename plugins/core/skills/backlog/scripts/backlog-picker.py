#!/usr/bin/env python3
"""Pick a backlog item of THIS session's repo safely from an agterm keymap shortcut.

Runs as an agterm keymap custom command, so the runner exports $AGT_* and the app spawns it with
launchd's PATH and stdout on /dev/null.

    1. Refuses remote sessions (AGT_SESSION_HOST set) rather than reading a local Mac path.
    2. Loads docs/backlog/*.md newest first, excluding README.md, option-like stems (-*),
       and filenames containing control characters.
    3. Opens agterm's native picker; after a choice, shows an explicit action dialog pinned to
       the invoking pane so nothing is ever typed or submitted unsolicited:
         - Open preview  -> opens docs/backlog/<slug>.md in agterm's native Markdown overlay
         - Copy prompt   -> copies a harness-appropriate prompt to the clipboard
         - Paste unsent  -> offered only when live re-check verifies a known agent pane
                            (claude/agy/codex) in the same repo; pastes via --pane-id with
                            NO trailing newline (never presses Return)

Environment:
    AGTERMCTL           agtermctl to use, taken as given, when the one on PATH is not the right one
    BACKLOG_DIR         item directory relative to the repo root (default docs/backlog)
    BACKLOG_CLAUDE_CMD  launcher name used by command_for() helper (default claude)
    BACKLOG_FG_MATCH    argv pattern that means "claude runs here" (default (^|/)claude$)
    BACKLOG_AGY_MATCH   argv pattern that means "agy runs here" (default (^|/)(agy|antigravity)$)
    BACKLOG_CODEX_MATCH argv pattern that means "codex runs here" (default (^|/)codex$)
    BACKLOG_PICKER_LOG  run log (default /tmp/backlog-picker.log)

Usage: backlog-picker.py [--list] [--test]
    --list  print the parsed items and exit, without opening the picker
    --test  run the self-tests
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, NamedTuple

BACKLOG_DIR = os.environ.get("BACKLOG_DIR", "docs/backlog")
CLAUDE_CMD = os.environ.get("BACKLOG_CLAUDE_CMD", "claude")
FG_MATCH = re.compile(os.environ.get("BACKLOG_FG_MATCH", r"(^|/)claude$"))
AGY_FG_MATCH = re.compile(os.environ.get("BACKLOG_AGY_MATCH", r"(^|/)(agy|antigravity)$"))
CODEX_FG_MATCH = re.compile(os.environ.get("BACKLOG_CODEX_MATCH", r"(^|/)codex$"))
LOG = Path(os.environ.get("BACKLOG_PICKER_LOG", "/tmp/backlog-picker.log"))

FRONTMATTER_RE = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
FIELD_RE = re.compile(r"^(\w+):\s*(.*)$", re.MULTILINE)
H1_RE = re.compile(r"^#\s+(.+?)\s*$", re.MULTILINE)
# `worth` is the triage call, so it leads the subtitle. It orders nothing: the skill reports
# yes-then-later-then-no, while this picker is newest-first. The bare frontmatter value reads as
# nothing in a subtitle ("yes" answers a question the row does not ask), so spell it out; an
# unrecognized value passes through verbatim rather than being dropped.
WORTH_LABELS = {"yes": "worth fixing", "later": "worth fixing later", "no": "not worth fixing"}


class Item(NamedTuple):
    """Item is one docs/backlog/<slug>.md file."""

    slug: str
    title: str
    worth: str
    where: str
    added: str   # the frontmatter's ISO date, "" when absent or unparseable
    mtime: float


class PaneState(NamedTuple):
    """Live pane identity and foreground classification resolved from `agtermctl tree --json`."""

    kind: str       # "agent" | "shell" | "other" | "unknown"
    harness: str    # "claude" | "agy" | "codex" | ""
    role: str       # "left" | "right" | ""
    pane_id: str    # stable surfaces[].paneID when verified, else ""
    cwd: str        # pane cwd from tree when available, else ""
    argv: tuple[str, ...] = ()


def log(message: str) -> None:
    """log appends a line to the run log; a keybinding has no stdout anyone reads."""
    try:
        with LOG.open("a") as fh:
            fh.write(f"{time.strftime('%F %T')}  {message}\n")
    except OSError:
        pass


def parse_item(path: Path, text: str, mtime: float) -> Item:
    """parse_item reads one item file; a missing field costs that field, never the item."""
    fields: dict[str, str] = {}
    front = FRONTMATTER_RE.match(text)
    if front:
        fields = {m.group(1): m.group(2).strip() for m in FIELD_RE.finditer(front.group(1))}
    title = H1_RE.search(text)
    added = fields.get("added", "")
    try:
        date.fromisoformat(added)
    except ValueError:
        added = ""
    return Item(slug=path.stem,
                title=title.group(1) if title else path.stem,
                worth=fields.get("worth", ""),
                where=fields.get("where", ""),
                added=added,
                mtime=mtime)


def age_label(added: str, today: date) -> str:
    """age_label turns the `added` date into how old the item is; "" when there is no usable date."""
    try:
        when = date.fromisoformat(added)
    except ValueError:
        return ""
    days = (today - when).days
    if days <= 0:
        return "today"
    if days < 31:
        return f"{days}d"
    if days < 365:
        return f"{days // 31}mo"
    return f"{days // 365}y"


def local_today() -> date:
    """local_today is today in the machine's own zone; an item's age is read in local terms."""
    return datetime.now(timezone.utc).astimezone().date()


def load_items(root: Path) -> list[Item]:
    """load_items reads the repo's backlog newest first.

    Aligns with devkit-backlog SKILL.md: excludes README.md, rejects option-like stems starting
    with `-` (including `--all`), and skips filenames carrying control characters.
    """
    directory = root / BACKLOG_DIR
    items: list[Item] = []
    for path in sorted(directory.glob("*.md")):
        if path.name.lower() == "readme.md":
            continue
        if path.stem.startswith("-"):
            log(f"skipped {path!r}: reserved option-like stem")
            continue
        if any(ch < " " or ch == "\x7f" for ch in path.stem):
            log(f"skipped {path!r}: control character in the file name")
            continue
        try:
            items.append(parse_item(path, path.read_text(errors="replace"), path.stat().st_mtime))
        except OSError as err:
            log(f"skipped {path}: {err}")
    return sorted(items, key=lambda i: (i.added, i.mtime), reverse=True)


def items_of(items: list[Item], today: date) -> list[dict[str, str]]:
    """items_of renders the picker rows: the triage call, the age, then where the item lives."""
    rows = []
    for item in items:
        worth = WORTH_LABELS.get(item.worth, item.worth)
        parts = [p for p in (worth, age_label(item.added, today), item.where) if p]
        rows.append({"id": item.slug, "label": item.title, "subtitle": " · ".join(parts)})
    return rows


def classify_harness(argv: list[str]) -> str:
    """Return 'claude', 'agy', 'codex', or '' for a live foreground argv."""
    if not argv:
        return ""
    for part in argv:
        if FG_MATCH.search(part):
            return "claude"
    for part in argv:
        if AGY_FG_MATCH.search(part):
            return "agy"
    for part in argv:
        if CODEX_FG_MATCH.search(part):
            return "codex"
    return ""


def parse_pane_state(tree: dict[str, Any], sid: str, pane_id: str, pane_role: str) -> PaneState:
    """Resolve live pane classification from a `tree --json` payload without assuming shell on errors."""
    if not sid:
        return PaneState("unknown", "", "", "", "")
    session = None
    for workspace in tree.get("workspaces") or []:
        for candidate in workspace.get("sessions") or []:
            if candidate.get("id") == sid:
                session = candidate
                break
        if session is not None:
            break
    if session is None:
        return PaneState("unknown", "", "", "", "")

    surfaces = [s for s in (session.get("surfaces") or []) if isinstance(s, dict)]
    matched = None
    if pane_id:
        for surface in surfaces:
            if surface.get("paneID") == pane_id:
                matched = surface
                break
        if matched is None:
            return PaneState("unknown", "", "", "", "")
    elif pane_role in ("left", "right"):
        for surface in surfaces:
            if surface.get("kind") == pane_role:
                matched = surface
                break
    if matched is None:
        return PaneState("unknown", "", "", "", "")

    live_role = str(matched.get("kind") or "")
    live_pane_id = str(matched.get("paneID") or "")
    if live_role not in ("left", "right") or not live_pane_id:
        return PaneState("unknown", "", "", "", "")

    fg_key = "foreground" if live_role == "left" else "splitForeground"
    shell_key = "foregroundShell" if live_role == "left" else "splitForegroundShell"
    cwd_key = "cwd" if live_role == "left" else "splitCwd"
    pane_cwd = str(session.get(cwd_key) or session.get("cwd") or "")
    raw_fg = session.get(fg_key)
    if isinstance(raw_fg, list) and raw_fg:
        argv = [str(part) for part in raw_fg]
        harness = classify_harness(argv)
        kind = "agent" if harness else "other"
        return PaneState(kind, harness, live_role, live_pane_id, pane_cwd, tuple(argv))

    shell_name = str(session.get(shell_key) or "")
    if shell_name:
        return PaneState("shell", "", live_role, live_pane_id, pane_cwd, (shell_name,))

    return PaneState("unknown", "", live_role, live_pane_id, pane_cwd)


class Agt:
    """Agt is the agterm control channel: the resolved agtermctl plus this session's addressing."""

    def __init__(self) -> None:
        self.bin = self.resolve_bin()
        self.socket = os.environ.get("AGT_SOCKET", "")
        self.sid = os.environ.get("AGT_SESSION_ID", "")
        self.window = os.environ.get("AGT_WINDOW_ID", "active")

    @staticmethod
    def resolve_bin() -> str:
        """resolve_bin finds an agtermctl carrying `pick`, preferring the app actually running."""
        override = os.environ.get("AGTERMCTL", "")
        if override:
            return override if os.access(override, os.X_OK) else ""
        candidates = [running_app_ctl(),
                      f"{os.environ.get('GHOSTTY_BIN_DIR', '')}/agtermctl",
                      "/usr/local/bin/agtermctl",
                      "/Applications/agterm.app/Contents/MacOS/agtermctl",
                      str(Path.home() / "Applications/agterm.app/Contents/MacOS/agtermctl"),
                      shutil.which("agtermctl") or ""]
        for candidate in candidates:
            if candidate and os.access(candidate, os.X_OK) and probe(candidate, "pick"):
                return candidate
        return ""

    def run(self, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
        """run invokes agtermctl with the socket appended, never raising on a nonzero exit."""
        cmd = [self.bin, *args]
        if self.socket:
            cmd += ["--socket", self.socket]
        return subprocess.run(cmd, input=stdin, capture_output=True, text=True, check=False)

    def inspect_pane(self, pane_id: str, pane_role: str) -> PaneState:
        """Resolve live pane state from tree; returns unknown on any read/parse failure."""
        if not self.sid:
            return PaneState("unknown", "", "", "", "")
        res = self.run("tree", "--json", "--window", self.window)
        if res.returncode != 0:
            log(f"tree read failed (exit {res.returncode}): {res.stderr.strip()}")
            return PaneState("unknown", "", "", "", "")
        try:
            tree = json.loads(res.stdout)["result"]["tree"]
        except (ValueError, KeyError, TypeError) as err:
            log(f"tree parse failed: {err}")
            return PaneState("unknown", "", "", "", "")
        return parse_pane_state(tree, self.sid, pane_id, pane_role)

    def pick(self, rows: list[dict[str, str]]) -> str:
        """pick opens the native picker and returns the chosen slug, '' when cancelled."""
        res = self.run("pick", "--prompt", "backlog", "--window", self.window, stdin=json.dumps(rows))
        if res.returncode == 2:
            return ""
        if res.returncode != 0:
            fail(f"picker failed (exit {res.returncode})", self)
        try:
            choice = json.loads(res.stdout)
        except ValueError:
            return ""
        return str(choice.get("id", "")) if choice.get("result") == "picked" else ""

    def ask_action(self, item: Item, state: PaneState, can_paste: bool) -> str:
        """Prompt for an explicit action on the chosen item; never submits text automatically."""
        rel_path = f"{BACKLOG_DIR}/{item.slug}.md"
        details = [f"File: {rel_path}"]
        if item.worth:
            details.append(f"Worth: {WORTH_LABELS.get(item.worth, item.worth)}")
        if item.where:
            details.append(f"Where: {item.where}")
        if state.kind == "agent":
            details.append(f"Pane: {state.harness} ({state.role})")
        elif state.kind == "shell":
            details.append(f"Pane: shell ({state.role})")
        else:
            details.append("Pane: unverified target (preview/copy only)")

        args = [
            "ask", "open", item.title[:80],
            "--target", self.sid or "active",
            "--window", self.window,
            "--message", "\n".join(details),
            "--button", "preview=Open preview",
            "--button", "copy=Copy prompt",
        ]
        if state.pane_id:
            args += ["--pane-id", state.pane_id]
        if can_paste:
            args += ["--button", "paste=Paste unsent"]
        args += ["--button", "cancel=Cancel", "--cancel", "cancel"]

        res = self.run(*args)
        if res.returncode in (2, 3):
            return "cancel"
        if res.returncode != 0:
            fail(f"action dialog failed (exit {res.returncode})", self)
        try:
            reply = json.loads(res.stdout)
        except ValueError:
            return "cancel"
        return str(reply.get("id", "cancel")) if reply.get("result") == "answered" else "cancel"

    def preview_markdown(self, file_path: Path) -> subprocess.CompletedProcess[str]:
        """Open the backlog item in agterm's native read-only Markdown overlay."""
        return self.run(
            "session", "overlay", "open",
            "--markdown", str(file_path),
            "--size-percent", "85",
            "--target", self.sid or "active",
            "--window", self.window,
        )

    def paste_unsent(self, text: str, pane_id: str) -> subprocess.CompletedProcess[str]:
        """Paste text via stable --pane-id without a trailing newline (never presses Return)."""
        clean = text.replace("\r", "").replace("\n", " ").strip()
        return self.run(
            "session", "paste", "--stdin",
            "--target", self.sid or "active",
            "--pane-id", pane_id,
            "--window", self.window,
            stdin=clean,
        )

    def hud(self, message: str) -> None:
        if self.bin:
            self.run(
                "session", "hud", "open",
                "--target", self.sid or "active",
                "--window", self.window,
                "--hide-after", "4",
                message[:200],
            )

    def notify(self, message: str) -> None:
        """notify is the fallback channel for keybinding errors: stdout goes to /dev/null."""
        if self.bin:
            self.run("notify", message, "--title", "Backlog")


def copy_to_clipboard(text: str) -> bool:
    """Copy text to the macOS clipboard via pbcopy."""
    pbcopy = shutil.which("pbcopy") or "/usr/bin/pbcopy"
    if not os.access(pbcopy, os.X_OK):
        return False
    res = subprocess.run([pbcopy], input=text, text=True, capture_output=True, check=False)
    return res.returncode == 0


def probe(binary: str, subcommand: str) -> bool:
    """probe reports whether the binary's top-level help offers the named subcommand."""
    try:
        res = subprocess.run([binary, "--help"], capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return any(line.startswith(f"  {subcommand}") for line in (res.stdout + res.stderr).splitlines())


def running_app_ctl() -> str:
    """running_app_ctl returns the agtermctl of the agterm process actually running, '' when none."""
    try:
        res = subprocess.run(["ps", "-axo", "comm="], capture_output=True, text=True, timeout=5,
                             check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    for line in res.stdout.splitlines():
        if line.endswith("agterm.app/Contents/MacOS/agterm"):
            return str(Path(line).parent / "agtermctl")
    return ""


def repo_root(cwd: str) -> Path:
    """repo_root returns the repo the session sits in, or its cwd when that is not a repo."""
    try:
        res = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=cwd, capture_output=True,
                             text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return Path(cwd)
    return Path(res.stdout.strip()) if res.returncode == 0 and res.stdout.strip() else Path(cwd)


def fail(message: str, agt: Agt | None = None) -> Any:
    """fail reports through the only channels a keybinding has, then exits."""
    log(message)
    print(f"backlog-picker: {message}", file=sys.stderr)
    if agt:
        agt.notify(message)
    sys.exit(1)


def prompt_for(slug: str, harness: str) -> str:
    """Build a safe single-line backlog prompt tailored to the verified harness.

    Never assumes `/backlog` exists in agy or Codex; references the canonical file path so
    devkit-backlog routes cleanly across harnesses.
    """
    if harness == "claude":
        return f"/backlog {slug}"
    return f"Review backlog item {BACKLOG_DIR}/{slug}.md (slug: {slug})"


def command_for(slug: str, running: bool) -> str:
    """Legacy helper retained for quoted Claude invocation formatting; not auto-submitted."""
    return f"/backlog {slug}" if running else f"{CLAUDE_CMD} {shlex.quote(f'/backlog {slug}')}"


def same_checkout(pane_cwd: str, expected_root: Path) -> bool:
    """Verify the live pane directory still belongs to expected_root."""
    if not pane_cwd:
        return False
    try:
        return repo_root(pane_cwd).resolve() == expected_root.resolve()
    except OSError:
        return False


def main(argv: list[str]) -> int:
    remote_host = os.environ.get("AGT_SESSION_HOST", "").strip()
    if "--list" not in argv and remote_host:
        agt = Agt()
        fail(f"backlog picker only supports local Mac sessions (remote host: {remote_host})", agt if agt.bin else None)

    cwd = os.environ.get("AGT_SESSION_PWD") or os.getcwd()
    pane_role = os.environ.get("AGT_PANE", "left")
    pane_id = os.environ.get("AGT_PANE_ID", "")
    root = repo_root(cwd)
    items = load_items(root)

    if "--list" in argv:
        today = local_today()
        for item in items:
            print(f"{item.slug:46} {item.worth:6} {age_label(item.added, today):6} {item.where}")
        print(f"{len(items)} items in {root / BACKLOG_DIR}")
        return 0

    agt = Agt()
    if not agt.bin:
        fail(f"AGTERMCTL is not executable: {os.environ['AGTERMCTL']}" if os.environ.get("AGTERMCTL")
             else "no agtermctl with pick support found (the one on PATH is too old)")
    if not items:
        fail(f"no backlog items in {root / BACKLOG_DIR}", agt)

    chosen = agt.pick(items_of(items, local_today()))
    if not chosen:
        return 0
    by_slug = {i.slug: i for i in items}
    item = by_slug.get(chosen)
    if item is None:
        fail(f"picker returned an unknown item: {chosen}", agt)

    item_path = root / BACKLOG_DIR / f"{item.slug}.md"
    state = agt.inspect_pane(pane_id, pane_role)
    can_paste = (
        state.kind == "agent"
        and bool(state.pane_id)
        and same_checkout(state.cwd, root)
    )
    action = agt.ask_action(item, state, can_paste=can_paste)
    if action == "cancel":
        return 0

    if action == "preview":
        res = agt.preview_markdown(item_path)
        if res.returncode != 0:
            fail(f"could not open preview: {res.stderr.strip() or f'exit {res.returncode}'}", agt)
        return 0

    prompt = prompt_for(item.slug, state.harness)
    if action == "copy":
        if not copy_to_clipboard(prompt):
            fail("could not copy backlog prompt to clipboard", agt)
        agt.hud(f"Copied: {prompt}")
        return 0

    if action == "paste":
        if os.environ.get("AGT_SESSION_HOST", "").strip():
            fail("refused paste: remote session host detected", agt)
        # Re-verify live pane token, harness, and checkout right before pasting (never submit Return).
        live = agt.inspect_pane(state.pane_id or pane_id, state.role or pane_role)
        if live.kind != "agent" or live.pane_id != state.pane_id or live.harness != state.harness:
            fail("refused paste: target pane changed or no longer runs the verified agent", agt)
        if not same_checkout(live.cwd, root):
            fail("refused paste: target pane checkout changed", agt)
        res = agt.paste_unsent(prompt_for(item.slug, live.harness), live.pane_id)
        if res.returncode != 0:
            fail(f"could not paste into pane: {res.stderr.strip() or f'exit {res.returncode}'}", agt)
        agt.hud("Pasted unsent — review composer before submitting")
        return 0

    return 0


class Tests(unittest.TestCase):
    ITEM = ("---\n"
            "worth: later\n"
            "where: internal/store/reopen.go:537\n"
            "added: 2026-08-05\n"
            "---\n"
            "# reopen fallback ignores which window was last frontmost\n"
            "\n"
            "Body prose that is not the title.\n")

    def test_parse_item(self) -> None:
        item = parse_item(Path("/x/reopen-fallback.md"), self.ITEM, 1.0)
        self.assertEqual(item.slug, "reopen-fallback")
        self.assertEqual(item.title, "reopen fallback ignores which window was last frontmost")
        self.assertEqual(item.worth, "later")
        self.assertEqual(item.where, "internal/store/reopen.go:537")
        self.assertEqual(item.added, "2026-08-05")

    def test_parse_item_tolerates_missing_pieces(self) -> None:
        cases = [
            ("no frontmatter", "# just a title\n", "just a title", "", ""),
            ("no h1", "---\nworth: no\n---\nbody\n", "slug", "no", ""),
            ("unanchored", "---\nworth: yes\nadded: 2026-01-02\n---\n# t\n", "t", "yes", ""),
        ]
        for name, text, title, worth, where in cases:
            with self.subTest(name):
                item = parse_item(Path("/x/slug.md"), text, 1.0)
                self.assertEqual((item.title, item.worth, item.where), (title, worth, where))

    def test_parse_item_drops_an_unusable_added(self) -> None:
        for added in ["2026-8-5", "nonsense", "", "2026-13-01"]:
            with self.subTest(added):
                item = parse_item(Path("/x/slug.md"), f"---\nadded: {added}\n---\n# t\n", 1.0)
                self.assertEqual(item.added, "")
        item = parse_item(Path("/x/slug.md"), "---\nadded: 2026-08-05\n---\n# t\n", 1.0)
        self.assertEqual(item.added, "2026-08-05")

    def test_age_label(self) -> None:
        today = date(2026, 8, 5)
        for added, want in [("2026-08-05", "today"), ("2026-08-04", "1d"), ("2026-07-06", "30d"),
                            ("2026-06-01", "2mo"), ("2025-01-01", "1y"), ("", ""), ("nonsense", "")]:
            with self.subTest(added):
                self.assertEqual(age_label(added, today), want)

    def test_command_for_and_prompt_for(self) -> None:
        self.assertEqual(command_for("some-slug", running=True), "/backlog some-slug")
        self.assertEqual(command_for("some-slug", running=False), "claude '/backlog some-slug'")
        self.assertEqual(prompt_for("some-slug", "claude"), "/backlog some-slug")
        self.assertEqual(prompt_for("some-slug", "agy"), "Review backlog item docs/backlog/some-slug.md (slug: some-slug)")
        self.assertEqual(prompt_for("some-slug", "codex"), "Review backlog item docs/backlog/some-slug.md (slug: some-slug)")

    def test_command_for_quotes_a_hostile_slug(self) -> None:
        for slug in ['a"; id; :"b', "x$(id)", "y`id`", "z'q"]:
            with self.subTest(slug):
                line = command_for(slug, running=False)
                self.assertEqual(shlex.split(line), ["claude", f"/backlog {slug}"])

    def test_items_of(self) -> None:
        today = date(2026, 8, 5)
        rows = items_of([Item("a", "title a", "yes", "f.go:1", "2026-08-05", 1.0),
                         Item("b", "title b", "later", "", "2026-01-01", 2.0),
                         Item("c", "title c", "", "", "", 3.0),
                         Item("d", "title d", "no", "", "2026-08-05", 4.0),
                         Item("e", "title e", "maybe", "", "2026-08-05", 5.0)], today)
        self.assertEqual(rows, [
            {"id": "a", "label": "title a", "subtitle": "worth fixing · today · f.go:1"},
            {"id": "b", "label": "title b", "subtitle": "worth fixing later · 6mo"},
            {"id": "c", "label": "title c", "subtitle": ""},
            {"id": "d", "label": "title d", "subtitle": "not worth fixing · today"},
            {"id": "e", "label": "title e", "subtitle": "maybe · today"},
        ])

    def test_load_items_excludes_readme_and_option_stems(self) -> None:
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / BACKLOG_DIR
            directory.mkdir(parents=True)
            (directory / "README.md").write_text("# Backlog index\n")
            (directory / "--all.md").write_text("# trap\n")
            (directory / "-v.md").write_text("# trap2\n")
            (directory / "real-item.md").write_text("---\nworth: yes\nadded: 2026-08-05\n---\n# real\n")
            self.assertEqual([i.slug for i in load_items(Path(tmp))], ["real-item"])

    def test_load_items_is_newest_first(self) -> None:
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / BACKLOG_DIR
            directory.mkdir(parents=True)
            for slug, added in [("old", "2026-01-01"), ("new", "2026-08-05"), ("mid", "2026-05-05")]:
                (directory / f"{slug}.md").write_text(f"---\nworth: yes\nadded: {added}\n---\n# {slug}\n")
            (directory / "same-day.md").write_text("---\nworth: yes\nadded: 2026-08-05\n---\n# same\n")
            os.utime(directory / "same-day.md", (0, 0))
            self.assertEqual([i.slug for i in load_items(Path(tmp))], ["new", "same-day", "mid", "old"])

    def test_parse_pane_state_classifies_harnesses_and_never_assumes_shell(self) -> None:
        tree = {
            "workspaces": [{
                "sessions": [{
                    "id": "s1",
                    "cwd": "/repo",
                    "splitCwd": "/repo",
                    "foreground": ["agy"],
                    "splitForeground": ["/opt/homebrew/bin/codex", "--no-daemon"],
                    "surfaces": [
                        {"kind": "left", "paneID": "p-left"},
                        {"kind": "right", "paneID": "p-right"},
                        {"kind": "scratch", "paneID": "p-scratch"},
                    ],
                }, {
                    "id": "s2",
                    "cwd": "/repo",
                    "foregroundShell": "zsh",
                    "surfaces": [{"kind": "left", "paneID": "p-shell"}],
                }]
            }]
        }
        left = parse_pane_state(tree, "s1", "p-left", "left")
        self.assertEqual((left.kind, left.harness, left.pane_id), ("agent", "agy", "p-left"))
        right = parse_pane_state(tree, "s1", "p-right", "right")
        self.assertEqual((right.kind, right.harness, right.pane_id), ("agent", "codex", "p-right"))
        scratch = parse_pane_state(tree, "s1", "p-scratch", "scratch")
        self.assertEqual(scratch.kind, "unknown")
        missing = parse_pane_state(tree, "s1", "p-gone", "left")
        self.assertEqual(missing.kind, "unknown")
        shell = parse_pane_state(tree, "s2", "p-shell", "left")
        self.assertEqual((shell.kind, shell.harness), ("shell", ""))

    def test_main_refuses_remote_host(self) -> None:
        from unittest import mock
        with mock.patch.dict(os.environ, {"AGT_SESSION_HOST": "dev-blaryx"}), \
                mock.patch.object(Agt, "resolve_bin", return_value=""):
            with self.assertRaises(SystemExit) as ctx:
                main([])
            self.assertEqual(ctx.exception.code, 1)

    def test_main_paste_rechecks_live_pane_and_sends_no_newline(self) -> None:
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            bdir = root / BACKLOG_DIR
            bdir.mkdir(parents=True)
            (bdir / "fix-thing.md").write_text("---\nworth: yes\nadded: 2026-08-05\n---\n# Fix thing\n")
            pasted: list[tuple[str, str]] = []
            live_state = PaneState("agent", "agy", "left", "p-left", str(root), ("agy",))

            with mock.patch.dict(os.environ, {
                "AGT_SESSION_HOST": "",
                "AGT_SESSION_PWD": str(root),
                "AGT_SESSION_ID": "s1",
                "AGT_PANE": "left",
                "AGT_PANE_ID": "p-left",
                "AGT_WINDOW_ID": "w1",
            }), \
                    mock.patch.object(Agt, "resolve_bin", return_value="/bin/true"), \
                    mock.patch.object(Agt, "pick", return_value="fix-thing"), \
                    mock.patch.object(Agt, "inspect_pane", return_value=live_state), \
                    mock.patch.object(Agt, "ask_action", return_value="paste"), \
                    mock.patch.object(Agt, "hud"), \
                    mock.patch.object(Agt, "paste_unsent", side_effect=lambda txt, pid: (
                        pasted.append((txt, pid)),
                        subprocess.CompletedProcess([], 0, "", ""),
                    )[1]):
                self.assertEqual(main([]), 0)
            self.assertEqual(len(pasted), 1)
            self.assertEqual(pasted[0][1], "p-left")
            self.assertNotIn("\n", pasted[0][0])
            self.assertIn("docs/backlog/fix-thing.md", pasted[0][0])

    def test_resolve_bin_takes_the_override_as_given(self) -> None:
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            wrapper = Path(tmp) / "agtermctl-wrapper"
            wrapper.write_text("#!/bin/sh\nexec true\n")
            wrapper.chmod(0o755)
            with mock.patch.dict(os.environ, {"AGTERMCTL": str(wrapper)}):
                self.assertEqual(Agt.resolve_bin(), str(wrapper))
            with mock.patch.dict(os.environ, {"AGTERMCTL": str(Path(tmp) / "not-there")}):
                self.assertEqual(Agt.resolve_bin(), "")

    def test_load_items_missing_dir(self) -> None:
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(load_items(Path(tmp)), [])

    def test_load_items_refuses_a_control_character_in_the_name(self) -> None:
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / BACKLOG_DIR
            directory.mkdir(parents=True)
            (directory / "ok.md").write_text("# ok\n")
            (directory / "bad\nrm -rf x.md").write_text("# bad\n")
            self.assertEqual([i.slug for i in load_items(Path(tmp))], ["ok"])


if __name__ == "__main__":
    if "--test" in sys.argv:
        sys.argv.remove("--test")
        unittest.main()
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(130)
