#!/usr/bin/env python3
"""Deliver one guarded pair or delivery-coordination message to an agterm agent."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
import uuid
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, replace
from functools import partial
from pathlib import Path
from typing import Any

# Live reproduction accepted 1,627 bytes and began losing 1,022-byte windows at
# 1,663 bytes. A narrow Claude composer also scrolls the opening of a 512-byte
# event out of its visible box, so keep each independently observed event small
# enough to remain readable by the post-write check.
TYPE_CHUNK_BYTES = 197
CHUNK_VERIFY_OVERLAP = 32
CHUNK_SETTLE_DELAY = 0.1
COMPOSER_SETTLE_DELAY = 0.5
PROBE_TIMEOUT = 3.0
PROBE_INTERVAL = 0.05
RETRY_ATTEMPTS = 5
RETRY_DELAY = 10.0
BOX_LINES = 80
EMPTY_CURSOR_COLUMN = 2
MAX_MESSAGE_BYTES = 64 * 1024
CLAUDE_MAX_MESSAGE_UNITS = 9000
CLEANUP_RETRY_ATTEMPTS = 4
CLEANUP_RETRY_DELAY = 15.0
# Claude can put a short context label inside the top composer rule, for example `e2e`.
RULE_RE = re.compile(r"^\s*[─\u2014-]{10,}(?:\s+[^─\u2014-].*?\s+[─\u2014-]+)?\s*$")
# Codex draws the composer prompt as `›`; with reasoning effort set to ultra it upgrades
# the glyph to `»` (codex-rs/tui/src/bottom_pane/effort_ignition.rs). Both prompt patterns
# are anchored at column zero so prompt-shaped output cannot be mistaken for live input.
# Shell mode shows `!` and is deliberately not matched, so nothing is ever typed there.
CODEX_PROMPT_RE = re.compile(r"^[›»][\s \u2800-\u28FF]?[\s ]*(.*?)\s*$")
CODEX_SHELL_PROMPT_RE = re.compile(r"^![\s ]*(.*?)\s*$")
CODEX_CHOICE_RE = re.compile(r"^\d+\.\s")
# Codex sprays an idle animation of braille particles (U+2800-U+28FF) across the composer
# box, prompt row included, and a single particle can sit in one cell for seconds, so no
# burst of reads sees the text underneath. For the Codex pane only: rows that hold nothing
# but particles count as blank, so they neither hide the prompt row nor glue a notice to
# it; the cell after the prompt marker and the two-cell indent of wrapped rows are
# decoration; everywhere else a particle stands for the one cell it covers, or for an
# empty cell when it trails the text (row_matches, trailing_particle_variants), and the
# empty placeholder is read the same way. A particle can hide a wrong character until it
# moves, which is why send() verifies the whole body again just before Return. Claude's
# composer shows no animation and is compared verbatim.
CODEX_PARTICLE_RE = re.compile(r"[\u2800-\u28FF]")
CODEX_INDENT_RE = re.compile(r"^[\s\u2800-\u28FF]{0,2}")
CODEX_EMPTY_PROMPT = "Ask Codex to do anything"
CODEX_FOOTER_RE = re.compile(r"^ {2,}\S.*$")
CODEX_FOOTER_ROWS = 2
CODEX_CONTEXT_STATUS_RE = re.compile(r"^ {2,}\S.*\bContext \d+(?:\.\d+)?% used(?:\s*·.*)?\s*$")
CODEX_STATUS_FIELD_PATTERN = (
    r"(?:\d+(?:\.\d+)?[KMB]? (?:used|in|out)"
    r"|Main \[(?:default|plan)\]"
    r"|Quotio"
    r"|(?:[A-Za-z0-9_-]+\s+){0,2}\d+(?:\.\d+)?% left(?:\s*\([^)]+\))?)"
)
CODEX_STATUS_CONTINUATION_RE = re.compile(
    rf"^ {{2,}}(?:·\s*)?{CODEX_STATUS_FIELD_PATTERN}(?:\s*·\s*{CODEX_STATUS_FIELD_PATTERN})*(?:\s*·)?\s*$"
)
CODEX_HINT_STATUS_RE = re.compile(
    r"^ {2,}(?:← for agents · \? for shortcuts(?:\s+⚠ \d+ warnings? · f2 to view)?"
    r"|⚠ \d+ warnings? · f2 to view|tab to queue message)\s*$"
)
CLAUDE_PROMPT_RE = re.compile(r"^\s*❯[\s ]*(.*?)\s*$")
# status-line commands can add padding beyond Claude Code's two-space indent.
CLAUDE_FOOTER_RE = re.compile(r"^ {2,}\S.*$")
CLAUDE_EMPTY_PROMPTS = {
    "",
    "Press up to edit queued messages",
    "Press up to edit queued messages, Enter to send them immediately",
}
# a freshly started Claude Code draws a suggestion in its empty composer. The suggested text is built
# from the user's own frequently-edited files, so only this wrapper is fixed and no literal set can
# cover it. `.+` rather than `[^"]*` because git quotes and escapes a path containing a double quote,
# which then reaches the suggestion with its own quotes intact.
CLAUDE_STARTUP_HINT_RE = re.compile(r'^Try ".+"$')
CURSOR_TOP_RULE_RE = re.compile(r"^ ▄{10,}\s*$")
CURSOR_BOTTOM_RULE_RE = re.compile(r"^ ▀{10,}\s*$")
CURSOR_PROMPT_RE = re.compile(r"^  → (.*?)\s*$")
CURSOR_BUSY_HINT_RE = re.compile(r" {2,}ctrl\+c to stop$")
CURSOR_MODE_RE = re.compile(r"^  (?:Agent|Plan|Ask|Debug) \(shift\+tab to cycle\)\s*$")
CURSOR_PATH_RE = re.compile(r"^  (?:/|~/|[A-Za-z]:[\\/])\S.*$")
CURSOR_MODEL_STATUS_RE = re.compile(
    r"^  \S.*\bctx \d+(?:\.\d+)?% {2,}weekly \d+(?:\.\d+)?% left\s*$"
)
CURSOR_EMPTY_PROMPTS = {
    "Plan, search, build anything",
    "Add a follow-up",
    "Add a follow-up — /plan to review and build",
}
CURSOR_JSON_PREFIX = "JSON peer message: "
GROK_TOP_RULE_RE = re.compile(r"^  ╭(─{10,})╮\s*$")
GROK_BOTTOM_RULE_RE = re.compile(r"^  ╰(─{4,} [^╭╮╰╯│]+ ─)╯\s*$")
GROK_STATUS_RE = re.compile(
    r"^  [^│]+ │ [^│]+ │ Grok [^│]+ │ \d+% ctx"
    r"(?: │ week \d+% left · resets [^│]+)?\s*$"
)
GROK_HINTS_RE = re.compile(
    r"^  (?:Shift\+Tab:mode\s+│\s+(?:Ctrl\+c:cancel\s+│\s+)?"
    r"(?:Ctrl\+b:send to bg\s+│\s+)?Ctrl\+x:shortcuts"
    r"|Enter:(?:send|queue)\s+│\s+Shift\+Enter/Opt\+Enter:newline\s+│\s+Shift\+Tab:mode"
    r"(?:\s+│\s+Ctrl\+x:shortcuts)?)\s*$"
)
AGY_PROMPT_RE = re.compile(r"^>[ \u00a0]?(.*?)\s*$")
AGY_BG_TASK_RE = re.compile(r"^\s+●\s+\[\d{2}:\d{2}:\d{2}\]\s+(.*)$")
AGY_BG_OVERFLOW_RE = re.compile(r"^\s+(?:…|\.\.\.)?\s*\+\d+\s+more\s*$")
AGY_TRAILING_BLOCK_RE = re.compile(
    r"^(?:\d+\.\s|Error:|Press enter to confirm|Do you trust|[$%#]\s|.*\S\s+[%$#]\s*$)"
)
AGY_EMPTY_PROMPTS = {
    "",
    "Plan mode: research & plan only (shift+tab to cycle)",
    "Accept-edits mode: file edits auto-approved (shift+tab to cycle)",
    "Auto mode: edits & safe commands auto-approved (shift+tab to cycle)",
    "Best-of-N mode: parallel arms, /model to pick models (shift+tab to cycle)",
}
MESSAGE_NAME_RE = re.compile(r"peer-chat-[a-z0-9][a-z0-9-]{2,48}\.txt")
MESSAGE_SPOOL = Path(tempfile.gettempdir()) / f"agterm-peer-chat-{os.getuid()}"


@dataclass(frozen=True)
class PaneIdentity:
    session: str
    window: str
    pane: str
    paneID: str
    command: str
    harness: str = ""


@dataclass(frozen=True)
class Profile:
    pane: str
    agent: str
    command: str
    label: str
    submit: str
    empty_cursor_column: int = EMPTY_CURSOR_COLUMN
    supervisor: bool = False
    delivery: str = "steer"
    coordination_sender: PaneIdentity | None = None
    coordination_target: PaneIdentity | None = None


@dataclass
class BodyProgress:
    """Exact composer text owned at the latest body transaction boundary."""

    owned_text: str = ""


@dataclass
class DeliveryProgress:
    """Conservative delivery state shared with the outer CLI boundary."""

    phase: str = "not_started"
    outcome: str = "submitted"


PROFILES = {
    "claude": Profile("left", "claude", "claude", "Chat from peer: ", "\n", delivery="submit"),
    "codex": Profile("right", "codex", "codex", "Chat from peer: ", "\n"),
    "cursor": Profile("left", "cursor", "cursor-agent", "Chat from peer: ", "\n", 0),
    "grok": Profile("right", "grok", "grok", "Chat from peer: ", "\r", 6, delivery="submit"),
    "agy": Profile("right", "agy", "agy", "Chat from peer: ", "\r", 2, delivery="submit"),
}
SHELL_COMMANDS = {"sh", "bash", "zsh", "fish", "dash", "login"}


class PromptBlocked(RuntimeError):
    """The target prompt is occupied before any text was written."""


class ComposerDirty(RuntimeError):
    """A body write started but could not be verified before submission."""

    def __init__(
        self, message: str, owned_text: str, interrupted: bool = False
    ) -> None:
        super().__init__(message)
        self.owned_text = owned_text
        self.interrupted = interrupted


class DeliveryAmbiguous(RuntimeError):
    """Submission may have started, so the caller must not resend."""


def ctl(*args: str, input_text: str | None = None) -> str:
    command = os.environ.get("AGTERMCTL", "agtermctl")
    socket = os.environ.get("AGTERM_SOCKET")
    socket_args = ("--socket", socket) if socket else ()
    result = subprocess.run(
        [command, *args, *socket_args],
        capture_output=True,
        check=False,
        input=input_text,
        **({"stdin": subprocess.DEVNULL} if input_text is None else {}),
        text=True,
        timeout=30,
    )
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(f"agtermctl {' '.join(args)} failed: {detail}")
    return result.stdout


def window_option(window: str | None) -> tuple[str, ...]:
    return ("--window", window) if window else ()


def configured_selector(
    explicit: str | None,
    environment: str,
    label: str,
    default: str | None = None,
) -> str | None:
    """Resolve one explicit or environment selector without blank fallback."""
    raw = explicit if explicit is not None else os.environ.get(environment)
    if raw is None:
        return default
    value = raw.strip()
    if not value:
        raise RuntimeError(f"{label} selector is empty")
    return value


def tree(window: str | None = None) -> Any:
    return json.loads(ctl("tree", "--json", *window_option(window)))


def resolve_window(explicit: str | None) -> str:
    target = configured_selector(
        explicit, "AGTERM_WINDOW_ID", "window", "active"
    )
    assert target is not None
    payload = json.loads(ctl("window", "list", "--json"))
    windows = payload.get("result", {}).get("windows", [])
    if target.lower() == "active":
        matches = [item for item in windows if item.get("active")]
    else:
        exact = [
            item
            for item in windows
            if str(item.get("id", "")).lower() == target.lower()
        ]
        matches = exact or [
            item
            for item in windows
            if str(item.get("id", "")).lower().startswith(target.lower())
        ]
    if len(matches) != 1 or not matches[0].get("id"):
        detail = "ambiguous" if len(matches) > 1 else "not found"
        raise RuntimeError(f"agterm window {target!r} is {detail}")
    if not matches[0].get("open"):
        raise RuntimeError(f"agterm window {target!r} is not open")
    return str(matches[0]["id"])


def open_window_ids() -> list[str]:
    """Return every open window id for an explicit-session lookup."""
    payload = json.loads(ctl("window", "list", "--json"))
    return [
        str(item["id"])
        for item in payload.get("result", {}).get("windows", [])
        if item.get("open") and item.get("id")
    ]


def checkout_key(path: str) -> str:
    command = [
        "git", "-C", path, "rev-parse", "--path-format=absolute", "--git-common-dir"
    ]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            check=False,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return os.path.realpath(path)
    if result.returncode == 0 and result.stdout.strip():
        return os.path.realpath(result.stdout.strip())
    return os.path.realpath(path)


def walk(value: Any) -> Iterator[dict[str, Any]]:
    if isinstance(value, dict):
        if "id" in value and ("foreground" in value or "splitForeground" in value):
            yield value
        for child in value.values():
            yield from walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk(child)


def command_name(value: str) -> str:
    name = os.path.basename(value.strip())
    if not name or name in {".", ".."} or any(char.isspace() for char in name):
        raise ValueError("target command must be one executable name or path")
    return name


def target_profile(
    target: str, explicit_command: str | None, queue: bool = False,
    pane: str | None = None, supervisor: bool = False,
) -> Profile:
    profile = PROFILES[target]
    env_name = f"PEER_CHAT_{profile.agent.upper()}_COMMAND"
    configured = explicit_command or os.environ.get(env_name) or profile.command
    submit = "\t" if queue and target == "codex" else profile.submit
    return replace(
        profile, command=command_name(configured), submit=submit,
        pane=pane or profile.pane, supervisor=supervisor,
        delivery="queue" if queue else profile.delivery,
    )


def runs(foreground: Any, command: str) -> bool:
    if not isinstance(foreground, list) or not command:
        return False
    pattern = re.compile(rf"(?:^|[/\s]){re.escape(command)}(?:$|[\s/])")
    return any(pattern.search(str(part)) for part in foreground)


def cursor_entrypoint(foreground: list) -> bool:
    if not foreground or os.path.basename(str(foreground[0])) != "agent":
        return False
    return runs(foreground, "cursor-agent")


def has_target(info: dict[str, Any], profile: Profile) -> bool:
    if not info.get("hasSplit") and (not profile.supervisor or profile.pane != "left"):
        return False
    field = "foreground" if profile.pane == "left" else "splitForeground"
    if not runs(info.get(field), profile.command):
        return False
    if profile.supervisor:
        return True
    opposite = "splitForeground" if profile.pane == "left" else "foreground"
    sender = info.get(opposite) or []
    return bool(sender) and command_name(str(sender[0])) not in SHELL_COMMANDS


def with_sender_label(
    sid: str, profile: Profile, window: str | None = None,
    sender_name: str | None = None, sender_command: str | None = None,
) -> Profile:
    if profile.supervisor:
        return replace(profile, label=f"[Supervisor {time.strftime('%H:%M:%SZ', time.gmtime())}] ")
    info = find_node(sid, window)
    opposite = "splitForeground" if profile.pane == "left" else "foreground"
    foreground = info.get(opposite)
    if not isinstance(foreground, list):
        foreground = []
    if not foreground or (
        command_name(str(foreground[0])) in SHELL_COMMANDS | {"agent"}
        and not cursor_entrypoint(foreground)
    ):
        raise RuntimeError(
            "the opposite pane has no identifiable agent; nothing was typed"
        )
    if sender_command and not runs(foreground[:1], command_name(sender_command)):
        raise RuntimeError("sender command changed; nothing was typed")
    names = {"claude": "Claude", "cursor": "Cursor", "codex": "Codex", "grok": "Grok", "agy": "Agy"}
    senders = [
        key for key in PROFILES
        if runs(foreground[:1], target_profile(key, None).command)
    ]
    if cursor_entrypoint(foreground):
        senders = ["cursor"]
    if len(senders) > 1:
        raise RuntimeError("sender command matches multiple profiles; nothing was typed")
    name = sender_name or (
        names[senders[0]] if senders else command_name(str(foreground[0]))
    )
    if not re.fullmatch(r"[\w][\w .-]{0,63}", name):
        raise ValueError("sender name must be 1–64 letters, digits, spaces, dots, underscores or hyphens")
    return replace(profile, label=f"Chat from {name}: ")


def observed_harness(foreground: list) -> str:
    if cursor_entrypoint(foreground):
        return "Cursor"
    if not foreground or command_name(str(foreground[0])) in SHELL_COMMANDS | {"agent"}:
        raise RuntimeError("pane has no identifiable agent; nothing was typed")
    matches = [
        key for key in PROFILES
        if command_name(str(foreground[0])) == target_profile(key, None).command
    ]
    if len(matches) > 1:
        raise RuntimeError("pane command matches multiple profiles; nothing was typed")
    return matches[0].capitalize() if matches else command_name(str(foreground[0]))


def require_identity(identity: PaneIdentity) -> list:
    info = find_node(identity.session, identity.window)
    if str(info.get("id", "")).lower() != identity.session.lower():
        raise RuntimeError("pinned session changed; nothing was typed")
    surfaces = [
        surface for surface in info.get("surfaces", [])
        if str(surface.get("paneID", "")).lower() == identity.paneID.lower()
    ]
    if len(surfaces) != 1 or surfaces[0].get("kind") != identity.pane:
        raise RuntimeError("pinned pane identity or role changed; nothing was typed")
    if identity.pane == "right" and not info.get("hasSplit"):
        raise RuntimeError("pinned right pane is no longer split; nothing was typed")
    foreground = info.get("foreground" if identity.pane == "left" else "splitForeground")
    if not isinstance(foreground, list) or not (
        bool(foreground) and command_name(str(foreground[0])) == identity.command
        or identity.command == "cursor-agent" and cursor_entrypoint(foreground)
    ):
        raise RuntimeError("pinned foreground command changed; nothing was typed")
    harness = observed_harness(foreground)
    if identity.harness and harness != identity.harness:
        raise RuntimeError("pinned agent identity changed; nothing was typed")
    return foreground


def require_coordination(sid: str, profile: Profile, window: str | None) -> str:
    sender, target = profile.coordination_sender, profile.coordination_target
    if sender is None or target is None:
        raise RuntimeError("coordination requires both pinned identities; nothing was typed")
    if (
        sid.lower() != target.session.lower() or window is None
        or window.lower() != target.window.lower() or profile.pane != target.pane
    ):
        raise RuntimeError("coordination target changed; nothing was typed")
    if sender.paneID.lower() == target.paneID.lower() or (
        sender.session.lower() == target.session.lower() and sender.pane == target.pane
    ):
        raise RuntimeError("coordination cannot target its sender; nothing was typed")
    windows = {value.lower() for value in open_window_ids()}
    if not {sender.window.lower(), target.window.lower()} <= windows:
        raise RuntimeError("pinned window is no longer open; nothing was typed")
    require_identity(sender)
    require_identity(target)
    return target.session


def with_coordination(args: argparse.Namespace, profile: Profile) -> Profile:
    sender = PaneIdentity(
        args.sender_session, args.sender_window, args.sender_pane,
        args.sender_pane_id, args.sender_command,
    )
    target = PaneIdentity(
        args.session, args.window, args.pane, args.pane_id, args.target_command,
    )
    profile = replace(
        profile, pane=target.pane, coordination_sender=sender, coordination_target=target,
    )
    require_coordination(target.session, profile, target.window)
    sender = replace(sender, harness=observed_harness(require_identity(sender)))
    target = replace(target, harness=observed_harness(require_identity(target)))
    if target.harness.lower() in PROFILES and target.harness.lower() != profile.agent:
        raise RuntimeError("target protocol differs from its observed harness; nothing was typed")
    return replace(
        profile, coordination_sender=sender, coordination_target=target,
        label=f"Delivery coordination from {sender.harness} {sender.session[:8]}/{sender.pane}: ",
    )


def target_is_focused(sid: str, profile: Profile, window: str | None = None) -> bool:
    info = find_node(sid, window)
    if not info.get("active") or bool(info.get("splitFocused")) != (
        profile.pane == "right"
    ):
        return False
    windows = (
        json.loads(ctl("window", "list", "--json"))
        .get("result", {})
        .get("windows", [])
    )
    if not any(
        item.get("active") and (window is None or item.get("id") == window)
        for item in windows
    ):
        return False
    if sys.platform != "darwin":
        return True
    front = subprocess.run(
        ["/usr/bin/lsappinfo", "front"],
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    ).stdout.strip()
    if not re.fullmatch(r"ASN:0x[0-9a-f]+-0x[0-9a-f]+:", front, re.IGNORECASE):
        raise RuntimeError("cannot determine the foreground application")
    bundle = subprocess.run(
        ["/usr/bin/lsappinfo", "info", "-only", "bundleid", front],
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    ).stdout.strip()
    return bundle == '"CFBundleIdentifier"="com.umputun.agterm"'


def find_node(sid: str, window: str | None = None) -> dict[str, Any]:
    needle = sid.lower()
    matches = [
        info
        for info in walk(tree(window))
        if str(info.get("id", "")).lower().startswith(needle)
    ]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise RuntimeError(f"no such session: {sid}")
    raise RuntimeError(f"ambiguous session prefix {sid!r}")


def describe_pane_command(info: dict[str, Any], pane: str) -> str:
    fg_key, shell_key = (
        ("foreground", "foregroundShell")
        if pane == "left"
        else ("splitForeground", "splitForegroundShell")
    )
    fg = info.get(fg_key)
    if isinstance(fg, list) and fg:
        return repr(command_name(str(fg[0])))
    shell = info.get(shell_key)
    if isinstance(shell, str) and shell:
        return f"shell({shell})"
    return "none"


def invalid_pair_split_error(
    sid: str, info: dict[str, Any], profile: Profile
) -> RuntimeError:
    panes = (
        f"left={describe_pane_command(info, 'left')}, "
        f"right={describe_pane_command(info, 'right')}"
    )
    return RuntimeError(
        f"session {sid} is not a valid pair split for {profile.agent} "
        f"running {profile.command!r} on pane {profile.pane} ({panes}); "
        "check --pane left|right or pass --target-command NAME for a wrapper"
    )


def require_target(
    sid: str, profile: Profile, window: str | None = None
) -> str:
    if profile.coordination_target is not None or profile.coordination_sender is not None:
        return require_coordination(sid, profile, window)
    info = find_node(sid, window)
    if not info.get("hasSplit") and (not profile.supervisor or profile.pane != "left"):
        raise RuntimeError(f"session {sid} has no split")
    if not has_target(info, profile):
        raise invalid_pair_split_error(sid, info, profile)
    return str(info["id"])


def resolve_session(
    explicit: str | None, profile: Profile, window: str | None = None
) -> str:
    sid = configured_selector(explicit, "AGTERM_SESSION_ID", "session")
    if sid:
        return require_target(sid, profile, window)
    wanted = checkout_key(os.getcwd())
    matches = [
        str(info["id"])
        for info in walk(tree(window))
        if has_target(info, profile)
        and info.get("cwd")
        and checkout_key(str(info["cwd"])) == wanted
    ]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise RuntimeError(
            "this checkout maps to no session running the expected "
            f"{profile.agent}-{profile.pane} layout; "
            "for a wrapper, pass --target-command NAME"
        )
    raise RuntimeError(
        "more than one session shares this checkout; pass --session ID or launch "
        "Codex with shell_environment_policy.set.AGTERM_SESSION_ID"
    )


def resolve_target(
    explicit_session: str | None,
    explicit_window: str | None,
    profile: Profile,
) -> tuple[str, str]:
    """Resolve one session and pin its owning window before any pane read."""
    session = configured_selector(
        explicit_session, "AGTERM_SESSION_ID", "session"
    )
    if explicit_window is not None:
        window = resolve_window(explicit_window)
        return window, resolve_session(explicit_session, profile, window)
    if not session:
        window = resolve_window(None)
        return window, resolve_session(None, profile, window)

    needle = session.lower()
    matches: list[tuple[str, dict[str, Any]]] = []
    for window in open_window_ids():
        matches.extend(
            (window, info)
            for info in walk(tree(window))
            if str(info.get("id", "")).lower().startswith(needle)
        )
    if len(matches) > 1:
        raise RuntimeError(f"ambiguous session prefix {session!r}")
    if not matches:
        if explicit_session is None:
            raise RuntimeError(
                f"no such session: {session}; AGTERM_SESSION_ID is stale; "
                "no message was read or typed. Inspect agtermctl window list "
                "--json and tree --json --window ID, then retry with --session ID"
            )
        raise RuntimeError(f"no such session: {session}")
    window, info = matches[0]
    sid = str(info["id"])
    if not info.get("hasSplit") and (not profile.supervisor or profile.pane != "left"):
        raise RuntimeError(f"session {sid} has no split")
    if not has_target(info, profile):
        raise invalid_pair_split_error(sid, info, profile)
    return window, sid


def pane_text(
    sid: str, profile: Profile, window: str | None = None
) -> str:
    require_target(sid, profile, window)
    return _pane_text_unchecked(sid, profile, window)


def pane_option(profile: Profile) -> tuple[str, str]:
    if profile.coordination_target is not None:
        return "--pane-id", profile.coordination_target.paneID
    return "--pane", profile.pane


def _pane_text_unchecked(
    sid: str, profile: Profile, window: str | None = None
) -> str:
    return ctl(
        "session",
        "text",
        *pane_option(profile),
        "--target",
        sid,
        "--lines",
        str(BOX_LINES),
        *window_option(window),
    )




def cursor_column(
    sid: str, profile: Profile, window: str | None = None
) -> int:
    require_target(sid, profile, window)
    return _cursor_column_unchecked(sid, profile, window)


def _cursor_column_unchecked(
    sid: str, profile: Profile, window: str | None = None
) -> int:
    value = ctl(
        "surface",
        "cursor",
        "--target",
        sid if profile.coordination_target is not None else f"surface:{sid}:{profile.pane}",
        *(("--pane-id", profile.coordination_target.paneID) if profile.coordination_target else ()),
        *window_option(window),
    ).strip()
    try:
        return int(value)
    except ValueError as err:
        raise RuntimeError(f"surface cursor returned {value!r}") from err


def type_text(
    sid: str, profile: Profile, text: str, window: str | None = None
) -> None:
    require_target(sid, profile, window)
    ctl(
        "session",
        "type",
        "--stdin",
        *pane_option(profile),
        "--target",
        sid,
        *window_option(window),
        input_text=text,
    )


def backspace(sid: str, profile: Profile, count: int, window: str | None = None) -> None:
    if profile.agent != "cursor":
        type_text(sid, profile, "\x7f" * count, window)
        return
    for _ in range(count):
        type_text(sid, profile, "\x7f", window)
        time.sleep(PROBE_INTERVAL)


def text_chunks(text: str, max_bytes: int = TYPE_CHUNK_BYTES) -> list[str]:
    """Split normalised text into independently observable input events."""
    max_bytes = max(4, min(TYPE_CHUNK_BYTES, max_bytes))
    chunks: list[str] = []
    current = ""
    tokens = re.findall(r" ?[^ ]+", text)
    for token in tokens:
        if len((current + token).encode("utf-8")) <= max_bytes:
            current += token
            continue
        if current:
            chunks.append(current)
            current = ""
        if len(token.encode("utf-8")) <= max_bytes:
            current = token
            continue

        piece: list[str] = []
        piece_bytes = 0
        for char in token:
            char_bytes = len(char.encode("utf-8"))
            if piece and piece_bytes + char_bytes > max_bytes:
                chunks.append("".join(piece))
                piece = []
                piece_bytes = 0
            piece.append(char)
            piece_bytes += char_bytes
        if piece:
            chunks.append("".join(piece))
    if current:
        chunks.append(current)
    return chunks


def composer_probe_marker(text: str, profile: Profile | None = None) -> str:
    """Choose a short visible marker that cannot occur in this message."""
    index = 0
    while True:
        prefix = "" if profile is not None and profile.agent == "cursor" else " "
        marker = f"{prefix}[peer-check:{index:x}]"
        if marker not in text:
            return marker
        index += 1


def codex_row_is_blank(line: str) -> bool:
    """A row holding nothing but whitespace and idle-animation particles."""
    return not CODEX_PARTICLE_RE.sub(" ", line).strip()


def codex_block_above(lines: list[str], end: int) -> list[str]:
    while end and codex_row_is_blank(lines[end - 1]):
        end -= 1
    start = end
    while start and not codex_row_is_blank(lines[start - 1]):
        start -= 1
    return lines[start:end]


def trailing_input_block(text: str) -> list[str]:
    lines = text.splitlines()[-BOX_LINES:]
    while lines and codex_row_is_blank(lines[-1]):
        lines.pop()
    end = len(lines) - CODEX_FOOTER_ROWS
    if (
        end > 0
        and codex_row_is_blank(lines[end - 1])
        and all(
            CODEX_FOOTER_RE.match(row) and not CODEX_CHOICE_RE.match(row.strip())
            for row in lines[end:]
        )
    ):
        block = codex_block_above(lines, end)
        if block and CODEX_PROMPT_RE.match(block[0]):
            return block
    footer = codex_block_above(lines, len(lines))
    if (
        len(footer) > CODEX_FOOTER_ROWS
        and CODEX_CONTEXT_STATUS_RE.fullmatch(footer[0])
        and all(CODEX_STATUS_CONTINUATION_RE.fullmatch(row) for row in footer[1:-1])
        and CODEX_HINT_STATUS_RE.fullmatch(footer[-1])
    ):
        return codex_block_above(lines, len(lines) - len(footer))
    if lines and CODEX_FOOTER_RE.match(lines[-1]):
        return codex_block_above(lines, len(lines) - 1)
    return codex_block_above(lines, len(lines))


def codex_live_prompt_text(text: str) -> str | None:
    block = trailing_input_block(text)
    if not block or any(CODEX_SHELL_PROMPT_RE.match(line) for line in block):
        return None
    block = [line for line in block if not codex_row_is_blank(line)]
    if not block:
        return None
    match = CODEX_PROMPT_RE.match(block[0])
    if (
        not match
        or CODEX_CHOICE_RE.match(match.group(1))
        or any(
            not (line[:1].isspace() or CODEX_PARTICLE_RE.match(line[:1]))
            for line in block[1:]
        )
    ):
        return None
    # Wrapped rows carry a two-cell indent, and whatever the animation drew there is
    # decoration. A particle on the first text cell may cover a character, so it stays
    # for row_matches to judge, and trailing particles stay for the same reason. A row
    # whose only character is covered looks like an animation row and is dropped, so
    # such a send fails closed until the particle moves; nothing tells the two apart.
    first_row = [] if re.search(r" {2,}↑$", block[0]) else [match.group(1)]
    content = [
        *first_row,
        *(CODEX_INDENT_RE.sub("", line).strip() for line in block[1:]),
    ]
    return "\n".join(part for part in content if part)


def claude_live_prompt_text(text: str) -> str | None:
    lines = text.splitlines()[-BOX_LINES:]
    for index in range(len(lines) - 1, -1, -1):
        match = CLAUDE_PROMPT_RE.match(lines[index])
        if not match:
            continue
        content = [match.group(1)]
        for offset, line in enumerate(lines[index + 1 :], start=index + 1):
            if RULE_RE.match(line):
                trailing = [item for item in lines[offset + 1 :] if item.strip()]
                if any(
                    not CLAUDE_FOOTER_RE.match(item)
                    or CODEX_CHOICE_RE.match(item.strip())
                    for item in trailing
                ):
                    return None
                return "\n".join(part for part in content if part)
            content.append(line.strip())
        if index == len(lines) - 1:
            return match.group(1)
        return None
    return None


def cursor_live_prompt_text(text: str) -> str | None:
    lines = text.splitlines()[-BOX_LINES:]
    while lines and not lines[-1].strip():
        lines.pop()
    if len(lines) < 4:
        return None
    model = lines[-1]
    bottom = len(lines) - 2
    if CURSOR_PATH_RE.fullmatch(model):
        if len(lines) < 5:
            return None
        model = lines[-2]
        bottom -= 1
    elif not CURSOR_MODEL_STATUS_RE.fullmatch(model):
        return None
    if re.fullmatch(r"  \d+ tasks?\s*", lines[bottom]):
        bottom -= 1
    if CURSOR_MODE_RE.fullmatch(lines[bottom]):
        bottom -= 1
    if (
        not re.fullmatch(r"  \S.*", model)
        or CODEX_CHOICE_RE.match(model.strip())
        or not CURSOR_BOTTOM_RULE_RE.fullmatch(lines[bottom])
    ):
        return None
    top = bottom - 2
    while top >= 0 and not CURSOR_TOP_RULE_RE.fullmatch(lines[top]):
        top -= 1
    if top < 0:
        return None
    body = lines[top + 1 : bottom]
    if not body:
        return None
    match = CURSOR_PROMPT_RE.fullmatch(body[0])
    if not match or any(not line.startswith("    ") for line in body[1:]):
        return None
    first = CURSOR_BUSY_HINT_RE.sub("", match.group(1)).rstrip()
    return "\n".join([first, *(line[4:].rstrip() for line in body[1:])])


def grok_live_prompt_text(text: str) -> str | None:
    lines = text.splitlines()[-BOX_LINES:]
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines or not GROK_HINTS_RE.fullmatch(lines.pop()):
        return None
    while lines and not lines[-1].strip():
        lines.pop()
    if lines and GROK_STATUS_RE.fullmatch(lines[-1]):
        lines.pop()
    if not lines:
        return None
    bottom = GROK_BOTTOM_RULE_RE.fullmatch(lines.pop())
    if bottom is None:
        return None
    body = []
    while lines and not GROK_TOP_RULE_RE.fullmatch(lines[-1]):
        body.append(lines.pop())
    if not lines or not body:
        return None
    top = GROK_TOP_RULE_RE.fullmatch(lines.pop())
    if top is None or len(top.group(1)) != len(bottom.group(1)):
        return None
    body.reverse()
    first = re.fullmatch(r"  │ ❯ (.*?)│\s*", body[0])
    rest = [re.fullmatch(r"  │   (.*?)│\s*", row) for row in body[1:]]
    if first is None or any(row is None for row in rest):
        return None
    return "\n".join([first.group(1).rstrip(), *(row.group(1).rstrip() for row in rest)])


def agy_is_bg_task_strip(rows: list[str]) -> bool:
    nonempty = [row for row in rows if row.strip()]
    if not nonempty:
        return False
    task_rows = nonempty[:-1] if len(nonempty) > 1 and AGY_BG_OVERFLOW_RE.fullmatch(nonempty[-1]) else nonempty
    if not task_rows:
        return False
    for row in task_rows:
        match = AGY_BG_TASK_RE.fullmatch(row)
        if match is None:
            return False
        payload = match.group(1).strip()
        if not payload or AGY_TRAILING_BLOCK_RE.match(payload):
            return False
    return True


def agy_live_prompt_text(text: str) -> str | None:
    lines = text.splitlines()[-BOX_LINES:]
    while lines and not lines[-1].strip():
        lines.pop()
    if len(lines) < 3:
        return None
    bottom = None
    for index in range(len(lines) - 1, -1, -1):
        if RULE_RE.match(lines[index]):
            bottom = index
            break
    if bottom is None:
        return None
    trailing = [item for item in lines[bottom + 1 :] if item.strip()]
    if len(trailing) > 2 or any(AGY_TRAILING_BLOCK_RE.match(item.strip()) for item in trailing):
        return None
    top = None
    for index in range(bottom - 1, -1, -1):
        if RULE_RE.match(lines[index]):
            top = index
            break
    if top is None:
        return None
    body = lines[top + 1 : bottom]
    if not body:
        return None
    if agy_is_bg_task_strip(body):
        bottom = top
        top = None
        for index in range(bottom - 1, -1, -1):
            if RULE_RE.match(lines[index]):
                top = index
                break
        if top is None:
            return None
        body = lines[top + 1 : bottom]
        if not body:
            return None
    first = AGY_PROMPT_RE.fullmatch(body[0])
    if first is None:
        return None
    rows = [first.group(1).rstrip(), *(row.strip() for row in body[1:])]
    return "\n".join(part for part in rows if part)


def live_prompt_text(profile: Profile, text: str) -> str | None:
    if profile.agent == "codex":
        return codex_live_prompt_text(text)
    if profile.agent == "cursor":
        return cursor_live_prompt_text(text)
    if profile.agent == "grok":
        return grok_live_prompt_text(text)
    if profile.agent == "agy":
        return agy_live_prompt_text(text)
    return claude_live_prompt_text(text)


def codex_placeholder_shown(content: str) -> bool:
    """The empty-composer placeholder, read through the idle animation.

    Rows are joined with the space that wrapping consumed. A particle may stand for
    the placeholder character under it or for an empty cell beside the text, so the
    walk lets every particle take either role and every other cell must match.
    """
    shown = " ".join(row.strip() for row in content.splitlines())
    expected = CODEX_EMPTY_PROMPT
    reached = {0}
    for char in shown:
        advanced = set()
        for index in reached:
            if CODEX_PARTICLE_RE.match(char):
                advanced.add(index)
                if index < len(expected):
                    advanced.add(index + 1)
            elif index < len(expected) and expected[index] == char:
                advanced.add(index + 1)
            elif index == len(expected) and char == " ":
                # Spaces between the particles that trail the placeholder.
                advanced.add(index)
        reached = advanced
        if not reached:
            return False
    return len(expected) in reached


def composer_is_empty(profile: Profile, content: str) -> bool:
    """Recognise known empty-input content for cleanup, acceptance and preflight."""
    if profile.agent == "codex":
        return codex_placeholder_shown(content)
    if profile.agent == "cursor":
        return " ".join(content.splitlines()) in CURSOR_EMPTY_PROMPTS
    if profile.agent == "grok":
        return content == ""
    if profile.agent == "agy":
        return " ".join(content.splitlines()) in AGY_EMPTY_PROMPTS
    joined = " ".join(content.splitlines())
    return joined in CLAUDE_EMPTY_PROMPTS or bool(
        CLAUDE_STARTUP_HINT_RE.fullmatch(joined)
    )


def composer_state(
    sid: str, profile: Profile, window: str | None = None
) -> tuple[str, int] | None:
    resolved = require_target(sid, profile, window)
    content = live_prompt_text(
        profile, _pane_text_unchecked(resolved, profile, window)
    )
    if content is None:
        return None
    return content, _cursor_column_unchecked(resolved, profile, window)


def wait_for_composer_change(
    sid: str,
    profile: Profile,
    previous: tuple[str, int],
    settle_delay: float,
    window: str | None = None,
    matches: Callable[[str], bool] | None = None,
) -> tuple[str, int] | None:
    """Wait for a changed composer state to remain stable.

    With ``matches`` the composer counts as settled once the predicate has held
    for ``settle_delay``, whatever the idle animation does to the text meanwhile.
    Without it, a state that differs from ``previous`` has to stay the same for
    that long, a particle on either side standing for the cell it covers.
    """
    deadline = time.monotonic() + PROBE_TIMEOUT
    tolerant = profile.agent == "codex"
    stable_state: tuple[str, int] | None = None
    stable_since: float | None = None
    while True:
        state = composer_state(sid, profile, window)
        now = time.monotonic()
        if matches is not None:
            good = state is not None and matches(state[0])
        else:
            good = state is not None and not same_composer_state(
                state, previous, tolerant
            )
        if good:
            if stable_since is None or (
                matches is None
                and not same_composer_state(state, stable_state, tolerant)
            ):
                stable_state = state
                stable_since = now
            elif now - stable_since >= settle_delay:
                return state
        else:
            stable_state = None
            stable_since = None
        if now >= deadline:
            return None
        time.sleep(PROBE_INTERVAL)


def type_body(
    sid: str,
    profile: Profile,
    text: str,
    initial: tuple[str, int],
    window: str | None = None,
    progress: BodyProgress | None = None,
) -> tuple[str, int]:
    """Type bounded marked chunks, removing each marker before continuing."""
    if progress is None:
        progress = BodyProgress()
    marker = composer_probe_marker(text, profile)
    tolerant = profile.agent == "codex"
    chunks = text_chunks(text, TYPE_CHUNK_BYTES - len(marker.encode("utf-8")))
    state = initial
    expected = ""
    for index, chunk in enumerate(chunks):
        attempted = expected + chunk
        marked = attempted + marker
        progress.owned_text = marked
        try:
            try:
                type_text(sid, profile, chunk + marker, window)
                changed = wait_for_composer_change(
                    sid,
                    profile,
                    state,
                    CHUNK_SETTLE_DELAY,
                    window,
                    matches=partial(
                        chunk_is_visible,
                        expected=marked,
                        chunk=chunk + marker,
                        tolerant=tolerant,
                    ),
                )
                if changed is None:
                    raise ComposerDirty(
                        f"message chunk {index + 1}/{len(chunks)} was typed but the "
                        "target composer did not confirm it; submit withheld",
                        marked,
                    )
                if not composer_has_expected_tail(
                    changed[0], marked, chunk + marker, tolerant
                ):
                    raise ComposerDirty(
                        f"message chunk {index + 1}/{len(chunks)} is incomplete in "
                        "the target composer; submit withheld",
                        marked,
                    )
                backspace(sid, profile, len(marker), window)
                settle_delay = (
                    COMPOSER_SETTLE_DELAY
                    if index == len(chunks) - 1
                    else CHUNK_SETTLE_DELAY
                )
                unmarked = wait_for_composer_change(
                    sid,
                    profile,
                    changed,
                    settle_delay,
                    window,
                    matches=partial(
                        chunk_is_visible,
                        expected=attempted,
                        chunk=chunk,
                        tolerant=tolerant,
                        marker=marker,
                    ),
                )
                if unmarked is None or marker in unmarked[0]:
                    raise ComposerDirty(
                        f"message marker after chunk {index + 1}/{len(chunks)} was "
                        "not confirmably removed; submit withheld",
                        marked,
                    )
                if not composer_has_expected_tail(
                    unmarked[0], attempted, chunk, tolerant
                ):
                    raise ComposerDirty(
                        f"message chunk {index + 1}/{len(chunks)} changed during "
                        "marker removal; submit withheld",
                        marked,
                    )
                progress.owned_text = attempted
            except ComposerDirty:
                raise
            except (
                OSError,
                subprocess.SubprocessError,
                ValueError,
                RuntimeError,
            ) as err:
                raise ComposerDirty(
                    f"message chunk {index + 1}/{len(chunks)} failed after its body "
                    f"write started: {err}; submit withheld",
                    marked,
                ) from err
        except KeyboardInterrupt as err:
            raise ComposerDirty(
                f"interrupted during message chunk {index + 1}/{len(chunks)}; "
                "submit withheld",
                marked,
                interrupted=True,
            ) from err
        expected = attempted
        state = unmarked
    return state


def trailing_particle_variants(row: str) -> list[str]:
    """The row as shown, then with one more trailing particle removed each time.

    A trailing particle may cover the last typed character or an empty cell beside
    the text, and only the source text tells which, so every reading is offered.
    """
    row = row.rstrip()
    variants = [row]
    while row and CODEX_PARTICLE_RE.match(row[-1]):
        # Particles drawn beyond the text sit after the spaces of empty cells.
        row = row[:-1].rstrip()
        variants.append(row)
    return variants


def row_readings(row: str, tolerant: bool) -> list[str]:
    return trailing_particle_variants(row) if tolerant else [row]


def row_matches(expected: str, row: str, tolerant: bool = False) -> bool:
    """Compare one screen row with source text of the same length.

    Codex draws its idle animation over the composer, so with ``tolerant`` a braille
    particle stands for the one cell it covers; every other cell must match exactly,
    and a row of the wrong length never matches. Claude's composer shows no
    animation, so its rows are compared verbatim.
    """
    if not tolerant:
        return expected == row
    if len(expected) != len(row):
        return False
    return all(
        wanted == seen or CODEX_PARTICLE_RE.match(seen) is not None
        for wanted, seen in zip(expected, row)
    )


def same_composer_text(first: str, second: str, tolerant: bool = False) -> bool:
    """Equal composer text; with ``tolerant`` a particle on either side is its cell."""
    if not tolerant:
        return first == second
    rows_first = first.splitlines() or [first]
    rows_second = second.splitlines() or [second]
    if len(rows_first) != len(rows_second):
        return False
    return all(
        any(
            len(one) == len(other)
            and all(
                left == right
                or CODEX_PARTICLE_RE.match(left) is not None
                or CODEX_PARTICLE_RE.match(right) is not None
                for left, right in zip(one, other)
            )
            for one in trailing_particle_variants(row_one)
            for other in trailing_particle_variants(row_other)
        )
        for row_one, row_other in zip(rows_first, rows_second)
    )


def same_composer_state(
    first: tuple[str, int] | None,
    second: tuple[str, int] | None,
    tolerant: bool = False,
) -> bool:
    if first is None or second is None:
        return first is second
    return first[1] == second[1] and same_composer_text(first[0], second[0], tolerant)


def chunk_is_visible(
    content: str,
    expected: str,
    chunk: str,
    tolerant: bool = False,
    marker: str = "",
) -> bool:
    """The typed chunk shows in the composer, without a marker that should be gone."""
    if marker and marker in content:
        return False
    return composer_has_expected_tail(content, expected, chunk, tolerant)


def composer_has_expected_tail(
    content: str,
    expected: str,
    chunk: str,
    tolerant: bool = False,
) -> bool:
    """Match a source suffix while allowing visual line wrapping."""
    positions = {len(expected)}
    rows = content.splitlines() or [content]
    for index in range(len(rows) - 1, -1, -1):
        readings = row_readings(rows[index], tolerant)
        matched = {
            end - len(row)
            for end in positions
            for row in readings
            if end >= len(row)
            and row_matches(expected[end - len(row) : end], row, tolerant)
        }
        if not matched:
            return False
        if index:
            # Plain screen text omits a source space consumed by visual wrapping.
            positions = matched | {
                start - 1
                for start in matched
                if start and expected[start - 1] == " "
            }
        else:
            positions = matched
    probe_start = max(0, len(expected) - len(chunk) - CHUNK_VERIFY_OVERLAP)
    matching_starts = {start for start in positions if start <= probe_start}
    if not matching_starts:
        return False
    if 0 in matching_starts:
        return True
    return not chunk_tail_is_ambiguous(expected, chunk)


def chunk_tail_is_ambiguous(expected: str, chunk: str) -> bool:
    """Reject a clipped tail that could hide a deletion from this chunk."""
    if not chunk:
        return False
    expected_length = len(expected)
    chunk_length = len(chunk)
    visible_length = min(
        expected_length, chunk_length + CHUNK_VERIFY_OVERLAP
    )
    chunk_start = expected_length - chunk_length
    for missing_start in range(chunk_start, expected_length):
        for missing_end in range(missing_start + 1, expected_length + 1):
            missing_length = missing_end - missing_start
            earlier_start = expected_length - missing_length - visible_length
            if earlier_start < 0:
                continue
            if (
                expected[earlier_start:missing_start]
                == expected[expected_length - visible_length : missing_end]
            ):
                return True
    return False


def composer_owned_spans(
    content: str,
    owned_text: str,
    allowed_ends: set[int],
    tolerant: bool = False,
) -> set[tuple[int, int]]:
    """Locate visible contiguous owned text ending at an allowed prefix boundary."""
    if not content:
        return {
            (end - 1, end)
            for end in allowed_ends
            if end == 1 and owned_text[:end] == " "
        }
    valid_ends = {end for end in allowed_ends if 0 < end <= len(owned_text)}
    positions = {(end, end) for end in valid_ends}
    positions.update(
        (end - 1, end) for end in valid_ends if owned_text[end - 1] == " "
    )
    rows = content.splitlines() or [content]
    for index in range(len(rows) - 1, -1, -1):
        readings = row_readings(rows[index], tolerant)
        matched = {
            (position - len(row), end)
            for position, end in positions
            for row in readings
            if position >= len(row)
            and row_matches(owned_text[position - len(row) : position], row, tolerant)
        }
        if not matched:
            return set()
        if index:
            positions = matched | {
                (start - 1, end)
                for start, end in matched
                if start and owned_text[start - 1] == " "
            }
        else:
            positions = matched
    return positions


def wait_for_cleanup_state(
    sid: str,
    profile: Profile,
    previous: tuple[str, int] | None,
    owned_text: str,
    allowed_ends: set[int],
    window: str | None = None,
    accept_empty: bool = True,
) -> tuple[tuple[str, int], set[tuple[int, int]]] | None:
    """Wait for a backspace batch to reach a stable observable state."""
    deadline = time.monotonic() + PROBE_TIMEOUT
    tolerant = profile.agent == "codex"
    stable: tuple[int | None, frozenset[tuple[int, int]]] | None = None
    stable_since: float | None = None
    while True:
        state = composer_state(sid, profile, window)
        now = time.monotonic()
        is_empty = state is not None and (
            state[1] == profile.empty_cursor_column
            and composer_is_empty(profile, state[0])
        )
        if is_empty and accept_empty:
            return state, set()
        spans = (
            composer_owned_spans(state[0], owned_text, allowed_ends, tolerant)
            if state is not None
            else set()
        )
        if same_composer_state(state, previous, tolerant) or (
            is_empty and not accept_empty
        ):
            stable = None
            stable_since = None
        else:
            candidate = (state[1] if state is not None else None), frozenset(spans)
            if candidate != stable:
                stable = candidate
                stable_since = now
            elif (
                stable_since is not None
                and now - stable_since >= CHUNK_SETTLE_DELAY
            ):
                if state is None:
                    return None
                return state, spans
        if now >= deadline:
            return None
        time.sleep(PROBE_INTERVAL)


def clear_composer(
    sid: str,
    profile: Profile,
    initial: tuple[str, int],
    owned_text: str,
    window: str | None = None,
) -> bool:
    """Backspace text owned by this send without interrupting an active turn."""
    allowed_ends = set(range(1, len(owned_text) + 1))
    settled = wait_for_cleanup_state(
        sid,
        profile,
        initial,
        owned_text,
        allowed_ends,
        window,
        accept_empty=False,
    )
    if settled is None:
        return False
    state, spans = settled
    while True:
        if state == initial or (
            state[1] == profile.empty_cursor_column
            and composer_is_empty(profile, state[0])
        ):
            return True
        if not spans:
            return False
        previous_end = max(end for _, end in spans)
        delete_count = min(
            TYPE_CHUNK_BYTES, min(end - start for start, end in spans)
        )
        if not delete_count:
            return False
        backspace(sid, profile, delete_count, window)
        next_ends = {
            candidate
            for _, end in spans
            for candidate in range(end - delete_count, end)
        }
        settled = wait_for_cleanup_state(
            sid, profile, state, owned_text, next_ends, window
        )
        if settled is None:
            return False
        state, spans = settled
        if (
            state[1] == profile.empty_cursor_column
            and composer_is_empty(profile, state[0])
        ):
            return True
        if not spans:
            return False
        if max(end for _, end in spans) >= previous_end:
            return False
        allowed_ends = {end for _, end in spans}


def cursor_followup_state(text: str) -> tuple[tuple[str, ...], str] | None:
    lines = text.splitlines()
    composers = [i for i, row in enumerate(lines) if CURSOR_TOP_RULE_RE.fullmatch(row)]
    if not composers or cursor_live_prompt_text(text) is None:
        return None
    above = lines[:composers[-1]]
    headers = [i for i, row in enumerate(above) if re.fullmatch(r"\s*┌─ follow-ups ─+┐\s*", row)]
    if not headers:
        if any(re.match(r"\s*│ (?:○ |.*↑ select/edit)", row) for row in above):
            return None
        return (), ""
    entries: list[str] = []
    action = ""
    for row in above[headers[-1] + 1:]:
        if re.fullmatch(r"\s*└─+┘\s*", row):
            return (tuple(entries), action) if entries else None
        match = re.fullmatch(r"\s*│ (.*) │\s*", row)
        if match is None:
            return None
        content = match[1].rstrip()
        hint = re.fullmatch(
            r"(?:\+\d+ more lines? · )?enter (steer|interrupt and send|send now) · ↑ select/edit · esc cancel",
            content,
        )
        if hint:
            action = hint[1]
        elif content == "↑ to edit":
            pass
        elif content.startswith("○ ") and not action:
            entries.append(content[2:])
        elif content.startswith("  ") and entries and not action:
            entries[-1] += " " + content.strip()
        else:
            return None
    return None


CURSOR_MSG_ID_RE = re.compile(r"\[(?:msg|event):[0-9a-zA-Z_-]{4,24}\]")


def cursor_owns_followup(entries: tuple[str, ...], typed: str) -> bool:
    if len(entries) != 1:
        return False
    shown = entries[0].removesuffix(" · steering")
    expected = "".join(typed.split())
    msg_id = CURSOR_MSG_ID_RE.search(typed)
    if msg_id is not None and msg_id.group(0) not in shown:
        return False
    if shown.endswith("…"):
        prefix = "".join(shown[:-1].split())
        return len(prefix) >= 32 and expected.startswith(prefix)
    return "".join(shown.split()) == expected


def require_cursor_queue_empty(text: str) -> None:
    state = cursor_followup_state(text)
    if state is None or state[0]:
        raise PromptBlocked(
            "Cursor follow-up queue is occupied or unreadable; steering could send "
            "another message; use --queue for an informational note; nothing was typed"
        )


def finish_cursor_delivery(
    sid: str, profile: Profile, typed: str, was_busy: bool,
    window: str | None, delivery: DeliveryProgress,
) -> None:
    deadline = time.monotonic() + PROBE_TIMEOUT
    promoted = False
    while True:
        pane = pane_text(sid, profile, window)
        state = cursor_followup_state(pane)
        content = cursor_live_prompt_text(pane)
        empty = (
            content is not None and composer_is_empty(profile, content)
            and cursor_column(sid, profile, window) == profile.empty_cursor_column
        )
        if state is not None and empty:
            entries, action = state
            if not was_busy and not entries:
                delivery.outcome = "submitted"
                return
            if profile.delivery == "queue" and entries and cursor_owns_followup((entries[-1],), typed):
                delivery.outcome = "queued"
                return
            if profile.delivery == "steer" and cursor_owns_followup(entries, typed):
                if promoted and action == "interrupt and send":
                    delivery.outcome = "steering"
                    return
                if not promoted and action == "steer":
                    check = pane_text(sid, profile, window)
                    if (
                        cursor_followup_state(check) != state
                        or cursor_live_prompt_text(check) != content
                        or cursor_column(sid, profile, window) != profile.empty_cursor_column
                    ):
                        raise DeliveryAmbiguous(
                            "Cursor queue or draft changed before steering; delivery is ambiguous; do not resend"
                        )
                    promoted = True
                    type_text(sid, profile, "\n", window)
            elif profile.delivery == "steer" and entries:
                raise DeliveryAmbiguous(
                    "Cursor queue does not uniquely identify this message; delivery is ambiguous; do not resend"
                )
        if time.monotonic() >= deadline:
            raise DeliveryAmbiguous(
                "Cursor did not confirm the requested delivery state; delivery is ambiguous; do not resend"
            )
        time.sleep(PROBE_INTERVAL)


def wait_for_accepted(
    sid: str,
    profile: Profile,
    composed: tuple[str, int],
    window: str | None = None,
) -> bool:
    """Wait until submission clears the composed state and restores the idle caret column."""
    deadline = time.monotonic() + PROBE_TIMEOUT
    stable_since: float | None = None
    while True:
        state = composer_state(sid, profile, window)
        now = time.monotonic()
        accepted = (
            state is not None
            and state[1] == profile.empty_cursor_column
            and state[0] != composed[0]
            and composer_is_empty(profile, state[0])
        )
        if accepted:
            if stable_since is None:
                stable_since = now
            elif now - stable_since >= CHUNK_SETTLE_DELAY:
                return True
        else:
            stable_since = None
        if now >= deadline:
            return False
        time.sleep(PROBE_INTERVAL)


def normalize(profile: Profile, message: str) -> str:
    line = " ".join(message.split())
    if any(unicodedata.category(char) == "Cc" for char in line):
        raise ValueError("chat message contains a control character")
    prefix = profile.label.strip()
    while line.lower().startswith(prefix.lower()):
        line = line[len(prefix) :].lstrip(": ").strip()
    if not line:
        raise ValueError("chat message is empty")
    leading_id = ""
    if profile.agent == "cursor":
        match = re.match(r"^(\[msg:[0-9a-zA-Z_-]{4,24}\])\s+(.*)$", line)
        if match:
            leading_id, line = match.group(1), match.group(2)
    if profile.agent in {"cursor", "grok", "agy"} and (
        line.startswith(CURSOR_JSON_PREFIX)
        or any(char in line for char in "/@")
        or any(
            ord(char) > 0xFFFF
            or unicodedata.east_asian_width(char) in {"W", "F"}
            or unicodedata.category(char) in {"Mn", "Me", "Cf"}
            for char in line
        )
    ):
        envelope = json.dumps({"message": line}, ensure_ascii=True)
        line = CURSOR_JSON_PREFIX + envelope.replace("/", r"\u002f").replace("@", r"\u0040")
    if leading_id:
        line = f"{leading_id} {line}"
    units = len((profile.label + line).encode("utf-16-le")) // 2
    if profile.agent == "claude" and units > CLAUDE_MAX_MESSAGE_UNITS:
        raise ValueError(
            f"chat message is {units} characters; Claude's composer truncates past 10000, "
            f"so the limit is {CLAUDE_MAX_MESSAGE_UNITS}: put the detail in a file and send "
            "its path; nothing was typed"
        )
    return profile.label + line


def raise_after_composer_dirty(
    sid: str,
    profile: Profile,
    initial: tuple[str, int],
    dirty: ComposerDirty,
    window: str | None = None,
) -> None:
    """Attempt guarded cleanup, retrying while agterm is unreachable, then raise."""
    cleared = False
    for attempt in range(CLEANUP_RETRY_ATTEMPTS):
        try:
            if attempt:
                time.sleep(CLEANUP_RETRY_DELAY)
            cleared = clear_composer(
                sid, profile, initial, dirty.owned_text, window
            )
            break
        except KeyboardInterrupt as cleanup_err:
            raise KeyboardInterrupt(
                f"{dirty}; composer cleanup interrupted"
            ) from cleanup_err
        except (OSError, subprocess.SubprocessError, ValueError, RuntimeError):
            continue
    detail = "composer cleared" if cleared else "composer cleanup failed"
    if dirty.interrupted:
        raise KeyboardInterrupt(f"{dirty}; {detail}") from dirty
    raise ComposerDirty(f"{dirty}; {detail}", dirty.owned_text) from dirty


def send(
    sid: str,
    profile: Profile,
    message: str,
    window: str | None = None,
    prepared: str | None = None,
    delivery: DeliveryProgress | None = None,
    deadline: float | None = None,
) -> int:
    if delivery is None:
        delivery = DeliveryProgress()
    if prepared is None:
        try:
            typed = normalize(profile, message)
        except KeyboardInterrupt as err:
            raise KeyboardInterrupt(
                "interrupted during message normalisation; nothing was typed"
            ) from err
    else:
        typed = prepared
    try:
        pane = pane_text(sid, profile, window)
        empty_text = live_prompt_text(profile, pane)
        if empty_text is None:
            raise PromptBlocked(
                "target composer prompt is not recognisable (shell mode, disabled "
                "input, a trailing modal or status row, or an unknown prompt glyph); "
                "nothing was typed"
            )
        if profile.agent == "grok" and any(
            GROK_HINTS_RE.fullmatch(row) and any(hint in row for hint in ("Ctrl+c:cancel", "Enter:queue"))
            for row in pane.splitlines()[-BOX_LINES:]
        ):
            raise PromptBlocked("Grok is busy; wait for its current turn to finish; nothing was typed")
        # Claude's free-form suggestions look like drafts in plain screen text.
        if profile.agent in {"codex", "cursor", "grok", "agy"} and not composer_is_empty(
            profile, empty_text
        ):
            raise PromptBlocked(
                "target composer contains text; nothing was typed"
            )
        if cursor_column(sid, profile, window) != profile.empty_cursor_column:
            raise PromptBlocked(
                "target composer is not confirmably empty; nothing was typed"
            )
        if profile.agent == "cursor":
            if profile.delivery == "steer":
                require_cursor_queue_empty(pane)
            state = wait_for_composer_change(
                sid,
                profile,
                (empty_text, profile.empty_cursor_column),
                COMPOSER_SETTLE_DELAY,
                window,
                matches=partial(composer_is_empty, profile),
            )
            if state is None or state[1] != profile.empty_cursor_column:
                raise PromptBlocked(
                    "target composer did not remain empty; nothing was typed"
                )
            empty_text = state[0]
            if profile.delivery == "steer":
                require_cursor_queue_empty(pane_text(sid, profile, window))
        was_busy = profile.agent == "cursor" and any(
            CURSOR_PROMPT_RE.fullmatch(row) and CURSOR_BUSY_HINT_RE.search(row)
            for row in pane.splitlines()
        )
    except PromptBlocked:
        raise
    except KeyboardInterrupt as err:
        raise KeyboardInterrupt(
            "interrupted during pre-write checks; nothing was typed"
        ) from err
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError) as err:
        raise RuntimeError(
            f"pre-write check failed; nothing was typed: {err}"
        ) from err

    if deadline is not None and time.monotonic() >= deadline:
        raise PromptBlocked("pre-write deadline exceeded; nothing was typed")
    initial = (empty_text, profile.empty_cursor_column)
    if delivery is not None:
        delivery.phase = "started"
    phase = "body"
    progress = BodyProgress()
    try:
        try:
            if profile.agent == "cursor":
                type_text(sid, profile, "\x1b[I", window)
            composed = type_body(
                sid, profile, typed, initial, window, progress
            )
            # A particle can hide a wrong character until it moves, so the visible
            # body is verified against the intended text once more with the latest
            # reading. A long body may have scrolled its beginning out of the
            # composer, so the check asks for the visible suffix the final chunk
            # needed, no more.
            before_submit = composer_state(sid, profile, window)
            tolerant = profile.agent == "codex"
            final_chunk = text_chunks(
                typed,
                TYPE_CHUNK_BYTES
                - len(composer_probe_marker(typed, profile).encode("utf-8")),
            )[-1]
            if before_submit is None or not (
                same_composer_state(before_submit, composed, tolerant)
                and composer_has_expected_tail(
                    before_submit[0], typed, final_chunk, tolerant
                )
            ):
                raise ComposerDirty(
                    "target composer changed before submit; submit withheld",
                    typed,
                )
            if profile.agent == "cursor" and profile.delivery == "steer":
                queue_check = pane_text(sid, profile, window)
                try:
                    require_cursor_queue_empty(queue_check)
                except PromptBlocked as err:
                    raise ComposerDirty(
                        "Cursor follow-up queue changed before submit; submit withheld", typed
                    ) from err
                if (
                    cursor_live_prompt_text(queue_check) != before_submit[0]
                    or cursor_column(sid, profile, window) != before_submit[1]
                ):
                    raise ComposerDirty(
                        "Cursor composer changed during the queue check; submit withheld", typed
                    )
            # Enter the ambiguous phase before Return, so an interrupt at either call
            # boundary cannot be mistaken for a safe pre-submit failure.
            phase = "submit"
            type_text(sid, profile, profile.submit, window)
            phase = "accept"
            accepted = wait_for_accepted(sid, profile, composed, window)
            if not accepted:
                raise DeliveryAmbiguous(
                    "target did not confirm submission; delivery is ambiguous; "
                    "do not resend"
                )
            if profile.agent == "cursor":
                finish_cursor_delivery(sid, profile, typed, was_busy, window, delivery)
            elif profile.agent == "codex" and profile.delivery == "queue":
                delivery.outcome = "queued"
            return len(message)
        except ComposerDirty as err:
            raise_after_composer_dirty(sid, profile, initial, err, window)
        except DeliveryAmbiguous:
            raise
        except (OSError, subprocess.SubprocessError, ValueError, RuntimeError) as err:
            if phase == "body":
                dirty = ComposerDirty(
                    f"final composer check failed: {err}; submit withheld",
                    progress.owned_text,
                )
                raise_after_composer_dirty(
                    sid, profile, initial, dirty, window
                )
            if phase == "submit":
                detail = "submit request failed"
            else:
                detail = "submission confirmation failed"
            raise DeliveryAmbiguous(
                f"{detail}; delivery is ambiguous; do not resend: {err}"
            ) from err
    except KeyboardInterrupt as err:
        if phase == "body":
            if "; composer " in str(err):
                raise
            dirty = ComposerDirty(
                "interrupted after the message body transaction started; "
                "submit withheld",
                progress.owned_text,
                interrupted=True,
            )
            raise_after_composer_dirty(sid, profile, initial, dirty, window)
        if phase == "submit":
            detail = "submit request was interrupted"
        else:
            detail = "submission confirmation was interrupted"
        raise KeyboardInterrupt(
            f"{detail}; delivery is ambiguous; do not resend"
        ) from err
    finally:
        if profile.agent == "cursor":
            try:
                focused = target_is_focused(sid, profile, window)
                type_text(sid, profile, "\x1b[I" if focused else "\x1b[O", window)
            except (OSError, subprocess.SubprocessError, ValueError, RuntimeError) as err:
                print(
                    f"peer-chat: Cursor focus report could not be restored: {err}",
                    file=sys.stderr,
                )


def canonical_pane_key(sid: str, profile: Profile, window: str | None = None) -> str:
    if profile.coordination_target is not None:
        return profile.coordination_target.paneID.lower()
    try:
        node = find_node(sid, window)
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError) as err:
        raise PromptBlocked(
            f"unable to resolve canonical pane ID for recipient lock; nothing was typed: {err}"
        ) from err
    if isinstance(node, dict):
        for surface in node.get("surfaces") or []:
            if isinstance(surface, dict) and surface.get("kind") == profile.pane and surface.get("paneID"):
                return str(surface["paneID"]).lower()
    return f"{sid.lower()}-{profile.pane}"


def recipient_lock_path(sid: str, profile: Profile, window: str | None = None) -> Path:
    fd = private_spool_fd(create=True)
    os.close(fd)
    key = canonical_pane_key(sid, profile, window)
    safe = re.sub(r"[^0-9A-Za-z._-]", "_", key)
    return MESSAGE_SPOOL / f"lock-{safe}.lock"


def acquire_recipient_lock(lock_fd: int, deadline: float | None) -> None:
    while True:
        if deadline is not None and time.monotonic() >= deadline:
            raise PromptBlocked("recipient lock busy; nothing was typed")
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if deadline is not None and time.monotonic() >= deadline:
                raise PromptBlocked("recipient lock busy; nothing was typed") from None
            sleep_for = 0.05 if deadline is None else min(0.05, max(0.0, deadline - time.monotonic()))
            if sleep_for <= 0:
                raise PromptBlocked("recipient lock busy; nothing was typed") from None
            time.sleep(sleep_for)


def send_with_retry(
    sid: str,
    profile: Profile,
    message: str,
    window: str | None = None,
    progress: DeliveryProgress | None = None,
    max_wait: float | None = None,
) -> int:
    """Retry only a pre-write occupied-composer refusal."""
    delivery = progress if progress is not None else DeliveryProgress()
    if (
        profile.coordination_target is not None
        and profile.agent == "cursor"
        and profile.delivery == "steer"
        and not message.lstrip().startswith("[msg:")
    ):
        message = f"[msg:{uuid.uuid4().hex[:8]}] {message}"
    try:
        prepared = normalize(profile, message)
    except KeyboardInterrupt as err:
        raise KeyboardInterrupt(
            "interrupted during message normalisation; nothing was typed"
        ) from err
    deadline = (time.monotonic() + max_wait) if max_wait is not None else None
    lock_file = recipient_lock_path(sid, profile, window)
    try:
        with open(lock_file, "a", encoding="utf-8") as lock:
            acquire_recipient_lock(lock.fileno(), deadline)
            for attempt in range(1, RETRY_ATTEMPTS + 1):
                if deadline is not None and time.monotonic() >= deadline:
                    raise PromptBlocked(
                        f"pre-write deadline exceeded after {attempt - 1} attempts; nothing was typed"
                    )
                try:
                    return send(sid, profile, message, window, prepared, delivery, deadline=deadline)
                except PromptBlocked as err:
                    unit = "attempt" if attempt == 1 else "attempts"
                    if attempt == RETRY_ATTEMPTS or (deadline is not None and time.monotonic() >= deadline):
                        raise PromptBlocked(
                            f"{err} after {attempt} {unit}"
                        ) from err
                    sleep_for = RETRY_DELAY if deadline is None else min(RETRY_DELAY, max(0.0, deadline - time.monotonic()))
                    if sleep_for <= 0:
                        raise PromptBlocked(
                            f"{err} after {attempt} {unit}"
                        ) from err
                    print(
                        f"peer-chat: attempt {attempt}/{RETRY_ATTEMPTS} blocked; "
                        f"retrying in {sleep_for:g}s: {err}",
                        file=sys.stderr,
                        flush=True,
                    )
                    time.sleep(sleep_for)
            raise AssertionError("unreachable")
    except KeyboardInterrupt as wait_err:
        if delivery.phase == "not_started":
            raise KeyboardInterrupt(
                "interrupted while handling a pre-write refusal; "
                "nothing was typed"
            ) from wait_err
        raise


def message_name(value: str) -> str:
    if not MESSAGE_NAME_RE.fullmatch(value):
        raise argparse.ArgumentTypeError(
            "message name must match peer-chat-<sender>-<suffix>.txt"
        )
    return value


def message_file_argument(value: str) -> str:
    if MESSAGE_NAME_RE.fullmatch(value):
        return value
    spool_prefix = str(MESSAGE_SPOOL) + os.sep
    if value.startswith(spool_prefix):
        name = value[len(spool_prefix):]
        if os.sep not in name and (os.altsep is None or os.altsep not in name) and MESSAGE_NAME_RE.fullmatch(name):
            return name
    raise argparse.ArgumentTypeError(
        "message name must match peer-chat-<sender>-<suffix>.txt"
    )


def selector_argument(value: str) -> str:
    selector = value.strip()
    if not selector:
        raise argparse.ArgumentTypeError("selector must not be empty")
    return selector


def private_spool_fd(create: bool) -> int:
    if create:
        try:
            MESSAGE_SPOOL.mkdir(mode=0o700)
        except FileExistsError:
            pass
    spool_fd = os.open(
        MESSAGE_SPOOL,
        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
    )
    info = os.fstat(spool_fd)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        os.close(spool_fd)
        raise ValueError("message spool must be a private directory owned by this user")
    if stat.S_IMODE(info.st_mode) & 0o077:
        os.close(spool_fd)
        raise ValueError(
            f"message spool is accessible by other users; run chmod 700 {MESSAGE_SPOOL}"
        )
    return spool_fd


def prepare_message(name: str) -> Path:
    spool_fd = private_spool_fd(create=True)
    try:
        message_fd = os.open(
            name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            0o600,
            dir_fd=spool_fd,
        )
        os.fchmod(message_fd, 0o600)
        os.close(message_fd)
    finally:
        os.close(spool_fd)
    return MESSAGE_SPOOL / name


def read_message(use_stdin: bool, message_file: str | None) -> str:
    if use_stdin:
        binary = getattr(sys.stdin, "buffer", None)
        if binary is not None:
            body = binary.read(MAX_MESSAGE_BYTES + 1)
            if len(body) > MAX_MESSAGE_BYTES:
                raise ValueError(f"stdin message exceeds {MAX_MESSAGE_BYTES} bytes")
            return body.decode("utf-8")

        message = sys.stdin.read(MAX_MESSAGE_BYTES + 1)
        if len(message.encode("utf-8")) > MAX_MESSAGE_BYTES:
            raise ValueError(f"stdin message exceeds {MAX_MESSAGE_BYTES} bytes")
        return message
    if message_file is None:
        raise ValueError("provide --stdin or --message-file NAME")

    spool_fd = private_spool_fd(create=False)
    message_fd = -1
    try:
        message_fd = os.open(
            message_file,
            os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC,
            dir_fd=spool_fd,
        )
        info = os.fstat(message_fd)
        entry = os.stat(message_file, dir_fd=spool_fd, follow_symlinks=False)
        same_entry = (entry.st_dev, entry.st_ino) == (info.st_dev, info.st_ino)
        is_owned_regular = (
            same_entry
            and stat.S_ISREG(info.st_mode)
            and info.st_uid == os.getuid()
            and info.st_nlink == 1
        )
        if is_owned_regular:
            os.unlink(message_file, dir_fd=spool_fd)
        if not is_owned_regular:
            raise ValueError("message file must be an owned regular file with one link")
        if stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError(
                "message file is accessible by other users and was consumed; "
                "run --prepare-message again"
            )
        if info.st_size > MAX_MESSAGE_BYTES:
            raise ValueError(
                f"message file exceeds {MAX_MESSAGE_BYTES} bytes and was consumed; "
                "run --prepare-message again"
            )

        with os.fdopen(message_fd, encoding="utf-8") as stream:
            message_fd = -1
            message = stream.read(MAX_MESSAGE_BYTES + 1)
        if len(message.encode("utf-8")) > MAX_MESSAGE_BYTES:
            raise ValueError(
                f"message file exceeds {MAX_MESSAGE_BYTES} bytes and was consumed; "
                "run --prepare-message again"
            )
        return message
    finally:
        if message_fd >= 0:
            os.close(message_fd)
        os.close(spool_fd)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--to", choices=PROFILES)
    parser.add_argument(
        "--pane", choices=("left", "right"),
        help="target pane; defaults to the UI profile's legacy layout",
    )
    parser.add_argument(
        "--sender", type=selector_argument,
        help="sender label; foreground identity is still checked",
    )
    parser.add_argument(
        "--sender-command", type=command_name,
        help="pin the opposite pane's executable or wrapper",
    )
    parser.add_argument(
        "--supervisor", action="store_true",
        help="tag a direction to an explicitly selected session/pane",
    )
    parser.add_argument(
        "--coordination", action="store_true",
        help="deliver between pinned agents under an already-authorized delivery workflow",
    )
    parser.add_argument("--pane-id", type=selector_argument)
    parser.add_argument("--sender-session", type=selector_argument)
    parser.add_argument("--sender-window", type=selector_argument)
    parser.add_argument("--sender-pane", choices=("left", "right"))
    parser.add_argument("--sender-pane-id", type=selector_argument)
    parser.add_argument("--session", type=selector_argument)
    parser.add_argument(
        "--window",
        type=selector_argument,
        help="agterm window id or prefix (defaults to AGTERM_WINDOW_ID)",
    )
    parser.add_argument(
        "--max-wait",
        type=float,
        default=None,
        help="optional total pre-write retry budget in seconds",
    )
    parser.add_argument(
        "--target-command", "--command",
        type=command_name,
        metavar="NAME",
        help="target agent executable or wrapper name",
    )
    delivery_mode = parser.add_mutually_exclusive_group()
    delivery_mode.add_argument(
        "--steer", action="store_true",
        help="steer the active Codex or Cursor turn (default); verify Cursor queue ownership",
    )
    delivery_mode.add_argument(
        "--queue",
        action="store_true",
        help="leave a Codex or Cursor message queued for the next turn",
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--stdin", action="store_true")
    source.add_argument(
        "--message-file",
        type=message_file_argument,
        metavar="NAME",
        help="consume a prepared UTF-8 message from the private spool (name or returned spool path)",
    )
    source.add_argument(
        "--prepare-message",
        type=message_name,
        metavar="NAME",
        help="create a private one-shot message file and print its path",
    )
    args = parser.parse_args(argv)
    if args.prepare_message:
        if any((
            args.to, args.session, args.window, args.target_command, args.queue, args.steer,
            args.pane, args.sender, args.sender_command, args.supervisor,
            args.coordination, args.pane_id, args.sender_session, args.sender_window,
            args.sender_pane, args.sender_pane_id,
        )):
            parser.error("--prepare-message does not accept target options")
    elif not args.to:
        parser.error("--to is required when sending")
    elif (args.queue or args.steer) and args.to not in {"codex", "cursor"}:
        parser.error("--steer and --queue are available only with --to codex|cursor")
    elif args.supervisor and (
        not args.session or not args.pane or args.sender or args.sender_command
    ):
        parser.error("--supervisor requires --session and --pane, without sender options")
    if args.coordination:
        if args.supervisor or args.sender:
            parser.error("--coordination cannot use --supervisor or --sender")
        if not all((args.session, args.window, args.pane, args.pane_id, args.target_command,
                    args.sender_session, args.sender_window, args.sender_pane,
                    args.sender_pane_id, args.sender_command)):
            parser.error("--coordination requires explicit sender and target session, window, pane, pane-id and command")
        for value in (args.session, args.window, args.pane_id, args.sender_session,
                      args.sender_window, args.sender_pane_id):
            if not re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", value):
                parser.error("--coordination requires full UUIDs for session, window and pane-id")
    elif any((args.pane_id, args.sender_session, args.sender_window, args.sender_pane, args.sender_pane_id)):
        parser.error("pinned sender and pane-id options require --coordination")
    return args


def report_success(sent: int, outcome: str, profile: Profile | None = None) -> None:
    """Emit the machine-readable receipt after delivery was confirmed."""
    receipt = {"sent": sent, "delivery": outcome}
    if profile is not None and profile.coordination_sender is not None and profile.coordination_target is not None:
        receipt.update(
            coordination=True, sender=asdict(profile.coordination_sender),
            target=asdict(profile.coordination_target),
        )
    print(json.dumps(receipt), flush=True)


def run_main(progress: DeliveryProgress) -> int:
    """Run one CLI operation inside main's outer signal boundary."""
    args = parse_args()
    if args.prepare_message:
        path = prepare_message(args.prepare_message)
        print(json.dumps({"messageFile": str(path)}))
        return 0
    profile = target_profile(args.to, args.target_command, args.queue, args.pane, args.supervisor)
    if args.coordination:
        profile = with_coordination(args, profile)
        window, sid = args.window, args.session
    else:
        window, sid = resolve_target(args.session, args.window, profile)
        profile = with_sender_label(sid, profile, window, args.sender, args.sender_command)
    message = read_message(args.stdin, args.message_file)
    if args.max_wait is not None:
        sent = send_with_retry(sid, profile, message, window, progress, max_wait=args.max_wait)
    else:
        sent = send_with_retry(sid, profile, message, window, progress)
    progress.phase = "confirmed"
    report_success(sent, progress.outcome, profile)
    return 0


def main() -> int:
    progress = DeliveryProgress()
    try:
        return run_main(progress)
    except KeyboardInterrupt as err:
        detail_text = str(err)
        if not detail_text and progress.phase == "confirmed":
            detail_text = (
                "delivery was confirmed; do not resend; success report interrupted"
            )
        elif not detail_text and progress.phase == "started":
            detail_text = "delivery status is unavailable; do not resend"
        elif not detail_text and progress.phase == "not_started":
            detail_text = "nothing was typed"
        detail = f": {detail_text}" if detail_text else ""
        print(f"peer-chat: interrupted{detail}", file=sys.stderr)
        return 130
    except PromptBlocked as err:
        print(json.dumps({"delivery": "blocked_before_write"}), flush=True)
        print(f"peer-chat: {err}", file=sys.stderr)
        return 1
    except ComposerDirty as err:
        print(json.dumps({"delivery": "body_dirty"}), flush=True)
        print(f"peer-chat: {err}", file=sys.stderr)
        return 1
    except DeliveryAmbiguous as err:
        print(json.dumps({"delivery": "ambiguous"}), flush=True)
        print(f"peer-chat: {err}", file=sys.stderr)
        return 1
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError) as err:
        if progress.phase == "confirmed":
            print(
                "peer-chat: delivery was confirmed; do not resend; "
                f"success report failed: {err}",
                file=sys.stderr,
            )
            return 1
        print(f"peer-chat: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
