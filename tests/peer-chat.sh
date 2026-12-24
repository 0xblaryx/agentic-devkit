#!/usr/bin/env bash

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

PYTHONDONTWRITEBYTECODE=1 python3 - "$ROOT/plugins/core/skills/pair/scripts/peer-chat.py" <<'PY'
import importlib.util
import contextlib
import io
import json
import os
import sys
import tempfile
from pathlib import Path

spec = importlib.util.spec_from_file_location("peer_chat", sys.argv[1])
chat = importlib.util.module_from_spec(spec)
sys.modules["peer_chat"] = chat
spec.loader.exec_module(chat)
claude, codex = chat.PROFILES["claude"], chat.PROFILES["codex"]
original_clear_composer = chat.clear_composer

original_run = chat.subprocess.run
original_socket = os.environ.get("AGTERM_SOCKET")
transport_calls = []
def record_transport(command, **kwargs):
    transport_calls.append((command, kwargs))
    return chat.subprocess.CompletedProcess(command, 0, stdout="ok", stderr="")
chat.subprocess.run = record_transport
try:
    for socket in ("/tmp/peer-chat-test.sock", "", None):
        if socket is None:
            os.environ.pop("AGTERM_SOCKET", None)
        else:
            os.environ["AGTERM_SOCKET"] = socket
        for rpc, body in ((["tree", "--json"], None), (["session", "text"], None), (["session", "type", "--stdin"], "message body"), (["session", "type", "--stdin"], "")):
            assert chat.ctl(*rpc, input_text=body) == "ok"
            command, options = transport_calls[-1]
            expected = [os.environ.get("AGTERMCTL", "agtermctl"), *rpc]
            if socket:
                expected += ["--socket", socket]
            assert command == expected, "each RPC must use the selected agterm socket"
            if body is None:
                assert options.get("stdin") == chat.subprocess.DEVNULL, "read-only RPCs must not consume the message source"
            else:
                assert "stdin" not in options and options["input"] == body
finally:
    chat.subprocess.run = original_run
    if original_socket is None:
        os.environ.pop("AGTERM_SOCKET", None)
    else:
        os.environ["AGTERM_SOCKET"] = original_socket


room = chat.CLAUDE_MAX_MESSAGE_UNITS - len(claude.label)
assert chat.normalize(claude, "x" * room).endswith("x")
try:
    chat.normalize(claude, "x" * (room + 1))
except ValueError as err:
    assert "nothing was typed" in str(err), err
else:
    raise AssertionError("a message past Claude's truncation limit was accepted")
try:
    chat.normalize(claude, "\U0001F600" * (room // 2 + 1))
except ValueError:
    pass
else:
    raise AssertionError("the Claude limit must count UTF-16 units, as the composer does")
assert chat.normalize(codex, "x" * (room + 1))

calls = []
def flaky_clear(*_args):
    calls.append(1)
    if len(calls) < 3:
        raise RuntimeError("agterm.sock: Connection refused")
    return True
chat.clear_composer = flaky_clear
chat.time.sleep = lambda _seconds: None
dirty = chat.ComposerDirty("message chunk 7/13 failed", "owned")
try:
    chat.raise_after_composer_dirty("sid", codex, ("", 2), dirty)
except chat.ComposerDirty as err:
    assert str(err).endswith("composer cleared"), err
assert len(calls) == 3, calls

calls.clear()
def unrecognisable(*_args):
    calls.append(1)
    return False
chat.clear_composer = unrecognisable
try:
    chat.raise_after_composer_dirty("sid", codex, ("", 2), dirty)
except chat.ComposerDirty as err:
    assert str(err).endswith("composer cleanup failed"), err
assert len(calls) == 1, "an unrecognisable composer must not be retried"

status = "  Codex Sol high · Context 0% used · weekly 88% left …"
hints = "  ← for agents · ? for shor  ⚠ 1 warning · f2 to view"
def pane(*rows):
    return "\n".join(["  >_ OpenAI Codex (v0.158.0)", "", *rows])
assert chat.codex_live_prompt_text(pane("› Ask Codex to do anything", " ", hints)) == "Ask Codex to do anything"
assert chat.codex_live_prompt_text(pane("› Ask Codex to do anything", " ", status, hints)) == "Ask Codex to do anything"
assert chat.codex_live_prompt_text(pane("› first half", "  second half", " ", status, hints)) == "first half\nsecond half"
wrapped_status = "  Codex Sol high · Context 62% used · weekly 38% left · 623K used · 75.9M in"
wrapped_tokens = "  · 165K out"
wrapped_hints = "  ← for agents · ? for shortcuts                         ⚠ 2 warnings · f2 to view"
mode_tokens = "  · 173K out · Main [default]"
for footer_hints in (wrapped_hints, "  tab to queue message"):
    assert chat.codex_live_prompt_text(pane("› Ask Codex to do anything", " ", wrapped_status, mode_tokens, footer_hints)) == "Ask Codex to do anything", "wrapped mode field hid the Codex composer"
    assert chat.codex_live_prompt_text(pane("› marked draft [peer-check:0]", " ", wrapped_status, mode_tokens, footer_hints)) == "marked draft [peer-check:0]"
    assert chat.codex_live_prompt_text(pane("› Ask Codex to do anything", " ", wrapped_status, "  · Main [default]", footer_hints)) == "Ask Codex to do anything"
    assert chat.codex_live_prompt_text(pane("› Ask Codex to do anything", " ", wrapped_status, "  · 173K out · Press enter to confirm", footer_hints)) is None
for footer_hints in ("  ← for agents · ? for shortcuts", wrapped_hints, "  ⚠ 2 warnings · f2 to view", "  tab to queue message"):
    wrapped_footer = (wrapped_status, wrapped_tokens, footer_hints)
    for marker in ("›", "»"):
        assert chat.codex_live_prompt_text(pane(f"{marker} Ask Codex to do anything", " ", *wrapped_footer)) == "Ask Codex to do anything", "wrapped token counts hid the empty Codex composer"
        assert chat.codex_live_prompt_text(pane(f"{marker} first half", "  second half", " ", *wrapped_footer)) == "first half\nsecond half"
    for trailing in ("\n  1. Allow", "\n  Press enter to confirm", "\n  Unrecognised status"):
        assert chat.codex_live_prompt_text(pane("› Ask Codex to do anything", " ", *wrapped_footer) + trailing) is None
    assert chat.codex_live_prompt_text(pane("! echo unsafe", " ", *wrapped_footer)) is None
    assert chat.codex_live_prompt_text(pane("› 1. Yes, proceed", "  2. No", " ", *wrapped_footer)) is None
assert chat.codex_live_prompt_text(pane("› Ask Codex to do anything", " ", wrapped_status, "  623K used · 75.9M in", wrapped_tokens, wrapped_hints)) == "Ask Codex to do anything"
quotio_status = "  Codex Sol high · Context 0% used · Quotio · 5h 34% left · 7d 13% left ·"
assert chat.codex_live_prompt_text(pane("› Ask Codex to do anything", " ", quotio_status, "  Pro 7d 67% left", "  ← for agents · ? for shortcuts")) == "Ask Codex to do anything"
assert chat.codex_live_prompt_text(pane("› Ask Codex to do anything", " ", wrapped_status, "  Unrecognised status", wrapped_hints)) is None
assert chat.codex_live_prompt_text(pane("› Ask Codex to do anything", " ", wrapped_status, wrapped_tokens, "  Press enter to confirm")) is None
assert chat.codex_live_prompt_text(pane("› Ask Codex to do anything", " ", "  Unrecognised status", wrapped_tokens, wrapped_hints)) is None
typing = pane(
    "› Chat from Claude: Pair channel smoke test from the",
    "  Claude pane after fixing the two-row footer parser. No",
    "  task, nothing to change; please reply through peer-",
    "  chat.py with one line [peer-check:0]",
    " ",
    "  Codex Sol high · Context 0% used · weekly 88% left · 0…",
    "                                ⚠ 1 warning · f2 to view",
)
assert chat.codex_live_prompt_text(typing).endswith("chat.py with one line [peer-check:0]")
scrolled = pane(
    "› hidden material   ↑",
    "  prior confirmed context before this final segment",
    "  unique-end [peer-check:0]",
    " ",
    status,
    hints,
)
visible = chat.codex_live_prompt_text(scrolled)
assert visible == "prior confirmed context before this final segment\nunique-end [peer-check:0]"
assert chat.composer_has_expected_tail(
    visible,
    "old hidden material prior confirmed context before this final segment unique-end [peer-check:0]",
    "unique-end [peer-check:0]",
    True,
)
assert chat.codex_live_prompt_text(pane("› 1. Yes, proceed", "  2. No", " ", "  Press enter to confirm", "  or esc to cancel")) is None
assert chat.codex_live_prompt_text(pane("› Ask Codex to do anything", " ", "  / for commands", "  ! for shell", hints)) is None

grok = chat.PROFILES["grok"]
assert grok.pane == "right" and grok.command == "grok"
assert grok.empty_cursor_column == 6 and grok.submit == "\r"
assert chat.parse_args(["--to", "grok", "--stdin"]).to == "grok"

def grok_screen(draft="", busy=False, status=""):
    width = 73
    rows = draft.splitlines() or [""]
    model = " Grok 4.7 (high)" + (" · always-approve" if busy else "") + " ─"
    hints = "  Shift+Tab:mode  │  " + ("Ctrl+c:cancel  │  Ctrl+b:send to bg  │  " if busy else "") + "Ctrl+x:shortcuts"
    if draft:
        hints = "  Enter:" + ("queue" if busy else "send") + "  │  Shift+Enter/Opt+Enter:newline  │  Shift+Tab:mode"
        if status:
            hints += "  │  Ctrl+x:shortcuts"
    body = ["  │ ❯ " + rows[0].ljust(width - 3) + "│"]
    body += ["  │   " + row.ljust(width - 3) + "│" for row in rows[1:]]
    return "\n".join(["  ╭" + "─" * width + "╮", *body,
                      "  ╰" + "─" * (width - len(model)) + model + "╯", status, hints])

grok_status = "  grow-place │ dev │ Grok 4.7 │ 76% ctx │ week 69% left · resets Dec 10"
for busy in (False, True):
    for draft in ("", "a draft", "wrapped first\nwrapped second"):
        assert chat.live_prompt_text(grok, grok_screen(draft, busy)) == draft
        assert chat.live_prompt_text(grok, grok_screen(draft, busy, grok_status)) == draft
    assert chat.composer_is_empty(grok, "")
    assert not chat.composer_is_empty(grok, "user draft")
for screen in (
    grok_screen() + "\n  1. Allow\n  2. Deny",
    grok_screen() + "\n  Error: unavailable",
    grok_screen().replace("Shift+Tab:mode", "Press enter to confirm"),
    grok_screen().replace("│ ❯ ", "│ ! "),
    grok_screen().replace("╮", "┐"),
    grok_screen().replace("Grok 4.7 (high)", "Grok 4.7 (high) extra"),
    grok_screen("first\nsecond").replace("│   second", "│  second"),
    grok_screen(status="  Press enter to confirm"),
    grok_screen(status=grok_status + "\n  Error: unavailable"),
    grok_screen(status=grok_status + "\n" + grok_status),
):
    assert chat.live_prompt_text(grok, screen) is None, screen

agy = chat.PROFILES["agy"]
assert agy.pane == "right" and agy.command == "agy"
assert agy.empty_cursor_column == 2 and agy.submit == "\r"
assert chat.parse_args(["--to", "agy", "--stdin"]).to == "agy"

def agy_screen(
    draft="",
    footer="agentic-devkit (main) │ Gemini Neon (High) │ ctx 25% │ 5h: 97% (3h38m)",
    bg_tasks=(),
):
    rule = "─" * 78
    rows = draft.splitlines() or [""]
    body = ["> " + rows[0] if rows[0] else ">"] + ["  " + row for row in rows[1:]]
    lines = [rule, *body, rule]
    if bg_tasks:
        lines.extend(bg_tasks)
        lines.append(rule)
    if footer:
        lines.append(footer)
    return "\n".join(lines)

agy_bg_single = ("  ● [23:24:13] 10m timer running",)
agy_bg_multi = (
    "  ● [23:25:01] 6m timer running",
    "  ● [23:10:15] cd /private/tmp/gf6590-followup && gh run watch 51658819021 --interval 30 --exit-status",
)
agy_bg_more = (*agy_bg_multi, "  … +2 more")

for draft in ("", "a draft", "wrapped first\nwrapped second"):
    assert chat.live_prompt_text(agy, agy_screen(draft)) == draft
    for bg in (agy_bg_single, agy_bg_multi, agy_bg_more):
        assert chat.live_prompt_text(agy, agy_screen(draft, bg_tasks=bg)) == draft
assert chat.live_prompt_text(agy, agy_screen("", footer="")) == ""
assert chat.live_prompt_text(agy, agy_screen("", footer="", bg_tasks=agy_bg_single)) == ""
assert chat.composer_is_empty(agy, "")
assert chat.composer_is_empty(agy, "Auto mode: edits & safe commands auto-approved (shift+tab to cycle)")
assert chat.composer_is_empty(agy, "Accept-edits mode: file edits auto-approved (shift+tab to cycle)")
assert not chat.composer_is_empty(agy, "user draft")
for screen in (
    agy_screen() + "\n  1. Allow\n  2. Deny",
    agy_screen(bg_tasks=agy_bg_single) + "\n  1. Allow\n  2. Deny",
    agy_screen() + "\nError: unavailable",
    agy_screen(footer="1. Yes, allow\n2. No"),
    agy_screen(bg_tasks=("  1. Yes, allow", "  2. No")),
    agy_screen(bg_tasks=("  Unrecognised status row",)),
    agy_screen(bg_tasks=("  … +2 more",)),
    agy_screen(bg_tasks=("  … +2 more — Press enter to confirm",)),
    agy_screen(bg_tasks=(*agy_bg_single, "  … +2 more — Press enter to confirm")),
    agy_screen(bg_tasks=("  ✗ [12:34:56] Error: unavailable",)),
    agy_screen(bg_tasks=("  ● [12:34:56] Error: unavailable",)),
    agy_screen(bg_tasks=("  ● [12:34:56] Press enter to confirm",)),
    agy_screen().replace(">", "!", 1),
    "no rules at all\n> draft",
    agy_screen() + "\nline2\nline3",
):
    assert chat.live_prompt_text(agy, screen) is None, screen

cursor = chat.PROFILES["cursor"]
assert cursor.pane == "left" and cursor.command == "cursor-agent"
assert cursor.empty_cursor_column == 0
assert chat.parse_args(["--to", "cursor", "--stdin"]).to == "cursor"
assert chat.parse_args(["--to", "cursor", "--stdin", "--queue"]).queue
assert chat.parse_args(["--to", "cursor", "--stdin", "--steer"]).steer
for argv in (
    ["--to", "cursor", "--stdin", "--steer", "--queue"],
    ["--to", "claude", "--stdin", "--steer"],
    ["--to", "claude", "--stdin", "--queue"],
    ["--to", "grok", "--stdin", "--queue"],
    ["--to", "grok", "--stdin", "--steer"],
    ["--to", "agy", "--stdin", "--queue"],
    ["--to", "agy", "--stdin", "--steer"],
    ["--prepare-message", "peer-chat-codex-options.txt", "--steer"],
):
    with contextlib.redirect_stderr(io.StringIO()):
        try:
            chat.parse_args(argv)
        except SystemExit as err:
            assert err.code == 2
        else:
            raise AssertionError(f"invalid delivery options accepted: {argv}")
assert chat.target_profile("codex", None, queue=True).submit == "\t"
assert chat.target_profile("cursor", None, queue=True).submit == "\n"
assert chat.target_profile("codex", None, pane="left").pane == "left"
assert chat.parse_args(["--to", "codex", "--pane", "left", "--sender", "Gemini", "--command", "codex-wrapper", "--stdin"]).target_command == "codex-wrapper"
with contextlib.redirect_stderr(io.StringIO()):
    try:
        chat.parse_args(["--to", "codex", "--supervisor", "--stdin"])
    except SystemExit as err:
        assert err.code == 2
    else:
        raise AssertionError("supervisor delivery must pin a session and pane")

coordination_flags = [
    "--coordination", "--to", "cursor", "--stdin",
    "--session", "11111111-1111-1111-1111-111111111111",
    "--window", "22222222-2222-2222-2222-222222222222",
    "--pane", "left", "--pane-id", "33333333-3333-3333-3333-333333333333",
    "--target-command", "cursor-agent",
    "--sender-session", "44444444-4444-4444-4444-444444444444",
    "--sender-window", "55555555-5555-5555-5555-555555555555",
    "--sender-pane", "left", "--sender-pane-id", "66666666-6666-6666-6666-666666666666",
    "--sender-command", "codex",
]
try:
    assert chat.parse_args(coordination_flags).coordination
except SystemExit as err:
    raise AssertionError("explicitly pinned coordination must be accepted") from err
for flag in ("--session", "--window", "--pane-id", "--sender-session", "--sender-window", "--sender-pane-id"):
    shortened = coordination_flags.copy()
    shortened[shortened.index(flag) + 1] = "11111111"
    with contextlib.redirect_stderr(io.StringIO()):
        try:
            chat.parse_args(shortened)
        except SystemExit as err:
            assert err.code == 2
        else:
            raise AssertionError(f"coordination accepted an abbreviated {flag}")
for flag in ("--session", "--window", "--pane", "--pane-id", "--target-command", "--sender-session", "--sender-window", "--sender-pane", "--sender-pane-id", "--sender-command"):
    missing = coordination_flags.copy()
    index = missing.index(flag)
    del missing[index:index + 2]
    with contextlib.redirect_stderr(io.StringIO()):
        try:
            chat.parse_args(missing)
        except SystemExit as err:
            assert err.code == 2
        else:
            raise AssertionError(f"coordination accepted missing {flag}")
for extra in (["--sender", "Claude"], ["--supervisor"]):
    with contextlib.redirect_stderr(io.StringIO()):
        try:
            chat.parse_args(coordination_flags + extra)
        except SystemExit as err:
            assert err.code == 2
        else:
            raise AssertionError("coordination accepted a spoofed sender mode")

def cursor_screen(content, mode="Ask", busy=False):
    rows = content.splitlines() or [""]
    if busy:
        rows[0] += "    ctrl+c to stop"
    return "\n".join([
        "  Cursor Agent",
        " " + "▄" * 74,
        "  → " + rows[0],
        *("    " + row for row in rows[1:]),
        " " + "▀" * 78,
        *([f"  {mode} (shift+tab to cycle)"] if mode else []),
        "  Auto · 7.5%",
        "  /tmp/pair-qa",
    ])

for mode in (None, "Ask", "Plan", "Debug"):
    for placeholder in chat.CURSOR_EMPTY_PROMPTS:
        for busy in (False, True):
            screen = cursor_screen(placeholder, mode, busy)
            content = chat.live_prompt_text(cursor, screen)
            assert content == placeholder, (mode, busy, content)
            assert chat.composer_is_empty(cursor, content)
wrapped = "Chat from Codex: a wrapped message\nwith a second row"
assert chat.live_prompt_text(cursor, cursor_screen(wrapped)) == wrapped
idle_screen = cursor_screen("Add a follow-up")
assert chat.live_prompt_text(cursor, idle_screen + "\n\n  1. Allow\n  2. Deny") is None
assert chat.live_prompt_text(cursor, idle_screen + "\n  Error: model unavailable") is None
assert chat.live_prompt_text(cursor, idle_screen.rsplit("\n", 2)[0] + "\n     No matches") is None
assert chat.live_prompt_text(cursor, idle_screen.replace("  →", "  !")) is None
assert chat.live_prompt_text(cursor, idle_screen.replace("  Auto · 7.5%", "  1. Allow")) is None
assert chat.live_prompt_text(cursor, idle_screen.replace("shift+tab", "unknown+tab")) is None

for mode in (None, "Ask", "Plan", "Debug"):
    for busy in (False, True):
        for draft in ("Add a follow-up", wrapped):
            modern_screen = cursor_screen(draft, mode, busy).replace(
                "  Auto · 7.5%\n  /tmp/pair-qa",
                "  Grok 4.7 500K High  ctx 66%  weekly 88% left",
            )
            assert chat.live_prompt_text(cursor, modern_screen) == draft, "single-row Cursor footer rejected"
            for tasks in ("1 task", "2 tasks"):
                task_screen = modern_screen.replace("\n  Grok", f"\n  {tasks}\n  Grok")
                assert chat.live_prompt_text(cursor, task_screen) == draft, "Cursor background-task status rejected"
                assert chat.live_prompt_text(cursor, task_screen + "\n  1. Allow") is None
            for trailing in ("\n  1. Allow\n  2. Deny", "\n  Error: model unavailable"):
                assert chat.live_prompt_text(cursor, modern_screen + trailing) is None
            assert chat.live_prompt_text(cursor, modern_screen.replace("  →", "  !")) is None
            assert chat.live_prompt_text(cursor, modern_screen.replace("  Grok 4.7 500K High  ctx 66%  weekly 88% left", "  Unrecognised status")) is None

plain = "Русский текст пары"
assert chat.normalize(cursor, plain) == cursor.label + plain
for message in ("Emoji 😊 and текст", "中文", "Cafe\u0301", chat.CURSOR_JSON_PREFIX + "literal text", "Repros: /tmp/pair-review.md", "Ask @reviewer", r"Literal \u002f and /tmp/path.md", "See https://example.test/review"):
    encoded = chat.normalize(cursor, message)
    assert encoded.isascii()
    envelope = encoded.removeprefix(cursor.label + chat.CURSOR_JSON_PREFIX)
    assert json.loads(envelope)["message"] == message
    assert "/" not in encoded and "@" not in encoded
assert chat.normalize(codex, "Repros: /tmp/path.md @reviewer") == codex.label + "Repros: /tmp/path.md @reviewer"
assert chat.normalize(claude, "Emoji 😊").endswith("Emoji 😊")
assert not chat.composer_probe_marker("text", cursor).startswith(" ")
assert chat.composer_probe_marker("[peer-check:0]", cursor) == "[peer-check:1]"

def cursor_followups(messages, action="steer", steering=False):
    rows = [" ┌─ follow-ups " + "─" * 58 + "┐"]
    for message in messages:
        words = (message + (" · steering" if steering else "")).split()
        wrapped = [""]
        for word in words:
            if len(wrapped[-1]) + len(word) + 1 > 60:
                wrapped.append("")
            wrapped[-1] += (" " if wrapped[-1] else "") + word
        rows.extend(" │ " + ("○ " if i == 0 else "  ") + row + " │" for i, row in enumerate(wrapped))
    rows += [f" │ enter {action} · ↑ select/edit · esc cancel │", " └" + "─" * 72 + "┘"]
    return "\n".join(rows) + "\n"


class FakeAgterm:
    sid = "pair-session"
    window = "pair-window"

    def __init__(self, draft="", busy=False, truncate=False, delayed_draft=None):
        self.draft = draft
        self.busy = busy
        self.truncate = truncate
        self.events = []
        self.accepted = []
        self.delayed_draft = delayed_draft
        self.reads = 0
        self.queued = []
        self.steering = False
        self.action = "steer"
        self.confirm_steer = True
        self.after_queue_read = None
        self.queue_reads = 0
        self.palette_on_triggers = False
        self.node = {
            "id": self.sid, "hasSplit": True, "active": False,
            "foreground": ["/opt/bin/cursor-agent"], "splitForeground": ["codex"],
        }

    def ctl(self, *args, input_text=None):
        if args[:2] == ("tree", "--json"):
            return json.dumps({"sessions": [self.node]})
        if args[:2] == ("window", "list"):
            return json.dumps({"result": {"windows": [{
                "id": self.window, "open": True, "active": True,
            }]}})
        if args[:2] == ("session", "text"):
            self.reads += 1
            if self.queued and not self.draft:
                self.queue_reads += 1
                if self.after_queue_read:
                    self.after_queue_read(self)
            if self.reads == 2 and self.delayed_draft is not None:
                self.draft = self.delayed_draft
            tray = cursor_followups(self.queued, self.action, self.steering) if self.queued else ""
            screen = cursor_screen(self.draft or "Add a follow-up", mode=None, busy=self.busy and not self.draft)
            if self.palette_on_triggers and any(char in self.draft for char in "/@"):
                screen = screen.rsplit("\n", 2)[0] + "\n     No matches"
            return tray + screen
        if args[:2] == ("surface", "cursor"):
            return "0"
        if args[:2] != ("session", "type"):
            raise AssertionError(args)
        self.events.append(input_text)
        if input_text in {"\x1b[I", "\x1b[O"}:
            return "ok"
        if input_text == "\n":
            if self.draft:
                self.accepted.append(self.draft)
                if self.busy:
                    self.queued.append(self.draft)
                self.draft = ""
            elif self.queued and self.confirm_steer:
                assert self.action == "steer", "an empty Return would interrupt Cursor"
                self.steering = True
                self.action = "interrupt and send"
        elif input_text == "\x7f":
            self.draft = self.draft[:-1]
        elif self.truncate:
            self.truncate = False
            self.draft += input_text[:30]
        else:
            self.draft += input_text
        return "ok"

class CoordinationAgterm(FakeAgterm):
    def __init__(self, busy=False):
        super().__init__(busy=busy)
        self.sid = coordination_flags[coordination_flags.index("--session") + 1]
        self.window = coordination_flags[coordination_flags.index("--window") + 1]
        self.node.update(id=self.sid, hasSplit=False, splitForeground=[])
        self.node["surfaces"] = [{"kind": "left", "paneID": "33333333-3333-3333-3333-333333333333"}]
        self.sender_window = "55555555-5555-5555-5555-555555555555"
        self.sender_node = {
            "id": "44444444-4444-4444-4444-444444444444", "foreground": ["codex"],
            "surfaces": [{"kind": "left", "paneID": "66666666-6666-6666-6666-666666666666"}],
        }
        self.after_type = None
        self.protocol = "cursor"
        self.codex_footer = (status, hints)

    def ctl(self, *args, input_text=None):
        if args[:2] == ("tree", "--json"):
            window = args[args.index("--window") + 1]
            node = self.node if window == self.window else self.sender_node
            return json.dumps({"sessions": [node]})
        if args[:2] == ("window", "list"):
            return json.dumps({"result": {"windows": [
                {"id": window, "open": True} for window in (self.window, self.sender_window)
            ]}})
        if args[:2] in (("session", "type"), ("session", "text"), ("surface", "cursor")):
            assert args[args.index("--pane-id") + 1] == "33333333-3333-3333-3333-333333333333"
        if self.protocol != "cursor" and args[:2] == ("session", "type") and input_text and set(input_text) == {"\x7f"}:
            self.events.append(input_text)
            self.draft = self.draft[:-len(input_text)]
            return "ok"
        if self.protocol != "cursor" and args[:2] == ("session", "text"):
            if self.protocol == "codex":
                return pane("› " + (self.draft or chat.CODEX_EMPTY_PROMPT), " ", *self.codex_footer)
            return "❯ " + self.draft
        if self.protocol != "cursor" and args[:2] == ("surface", "cursor"):
            return "2"
        result = super().ctl(*args, input_text=input_text)
        if args[:2] == ("session", "type") and self.after_type:
            self.after_type(self)
        return result

class GrokAgterm(FakeAgterm):
    def __init__(self, draft="", busy=False, truncate=False):
        super().__init__(draft=draft, busy=busy, truncate=truncate)
        self.node.update(foreground=["codex"], splitForeground=["grok"])
        self.trailing = ""
        self.ignore_submit = False

    def ctl(self, *args, input_text=None):
        if args[:2] == ("session", "text"):
            return grok_screen(self.draft, self.busy, grok_status) + self.trailing
        if args[:2] == ("surface", "cursor"):
            return str(6 + len(self.draft.rsplit("\n", 1)[-1]))
        if args[:2] == ("session", "type"):
            if input_text == "\r":
                self.events.append(input_text)
                if not self.ignore_submit:
                    self.accepted.append(self.draft)
                    self.draft = ""
                return "ok"
            if input_text and set(input_text) == {"\x7f"}:
                self.events.append(input_text)
                self.draft = self.draft[:-len(input_text)]
                return "ok"
        return super().ctl(*args, input_text=input_text)

class AgyAgterm(FakeAgterm):
    def __init__(self, draft="", truncate=False, bg_tasks=()):
        super().__init__(draft=draft, truncate=truncate)
        self.node.update(foreground=["codex"], splitForeground=["agy"])
        self.trailing = ""
        self.bg_tasks = bg_tasks
        self.ignore_submit = False

    def ctl(self, *args, input_text=None):
        if args[:2] == ("session", "text"):
            return agy_screen(self.draft, bg_tasks=self.bg_tasks) + self.trailing
        if args[:2] == ("surface", "cursor"):
            return str(2 + len(self.draft.rsplit("\n", 1)[-1]))
        if args[:2] == ("session", "type"):
            if input_text == "\r":
                self.events.append(input_text)
                if not self.ignore_submit:
                    self.accepted.append(self.draft)
                    self.draft = ""
                return "ok"
            if input_text and set(input_text) == {"\x7f"}:
                self.events.append(input_text)
                self.draft = self.draft[:-len(input_text)]
                return "ok"
        return super().ctl(*args, input_text=input_text)

chat.clear_composer = original_clear_composer
chat.CHUNK_SETTLE_DELAY = 0
chat.COMPOSER_SETTLE_DELAY = 0
chat.PROBE_TIMEOUT = 0.01
saved_commands = {name: os.environ.pop(name, None) for name in (
    "PEER_CHAT_CLAUDE_COMMAND", "PEER_CHAT_CURSOR_COMMAND", "PEER_CHAT_CODEX_COMMAND", "PEER_CHAT_GROK_COMMAND", "PEER_CHAT_AGY_COMMAND",
)}
original_ctl = chat.ctl
try:
    fake = GrokAgterm()
    chat.ctl = fake.ctl
    assert chat.with_sender_label(fake.sid, grok, fake.window).label == "Chat from Codex: "
    assert chat.observed_harness(["/opt/bin/grok"]) == "Grok"
    fake.node["splitForeground"] = ["different-agent"]
    try:
        chat.send(fake.sid, grok, "wrong peer", fake.window)
    except RuntimeError:
        pass
    else:
        raise AssertionError("Grok send accepted changed foreground")
    assert not fake.events
    for message in ("hello", "first line\nsecond line", "review /tmp/notes.md @peer 😊", "word " * 90):
        fake = GrokAgterm()
        chat.ctl = fake.ctl
        assert chat.send(fake.sid, grok, message, fake.window)
        assert fake.accepted == [chat.normalize(grok, message)]
        assert fake.events.count("\r") == 1
        assert not fake.draft
    for draft, trailing, busy in (("user draft", "", False), ("", "\n  1. Allow", False), ("", "", True)):
        fake = GrokAgterm(draft=draft, busy=busy)
        fake.trailing = trailing
        chat.ctl = fake.ctl
        try:
            chat.send(fake.sid, grok, "must not type", fake.window)
        except chat.PromptBlocked:
            pass
        else:
            raise AssertionError("unsafe Grok composer accepted")
        assert not fake.events and not fake.accepted and fake.draft == draft
    fake = GrokAgterm(truncate=True)
    chat.ctl = fake.ctl
    try:
        chat.send(fake.sid, grok, "a truncated Grok transport message must never submit", fake.window)
    except chat.ComposerDirty as err:
        assert "composer cleared" in str(err), err
    else:
        raise AssertionError("truncated Grok message submitted")
    assert not fake.accepted and not fake.draft and "\r" not in fake.events
    fake = GrokAgterm()
    fake.ignore_submit = True
    chat.ctl = fake.ctl
    try:
        chat.send(fake.sid, grok, "ambiguous receipt", fake.window)
    except chat.DeliveryAmbiguous as err:
        assert "do not resend" in str(err)
    else:
        raise AssertionError("Grok submission without receipt accepted")
    assert fake.events.count("\r") == 1
    assert not fake.accepted and fake.draft
    fake = AgyAgterm()
    chat.ctl = fake.ctl
    assert chat.with_sender_label(fake.sid, agy, fake.window).label == "Chat from Codex: "
    assert chat.observed_harness(["/Users/me/.local/bin/agy"]) == "Agy"
    for bg in ((), agy_bg_multi):
        for message in ("hello", "first line\nsecond line", "review /tmp/notes.md @peer 😊"):
            fake = AgyAgterm(bg_tasks=bg)
            chat.ctl = fake.ctl
            assert chat.send(fake.sid, agy, message, fake.window)
            assert fake.accepted == [chat.normalize(agy, message)]
            assert fake.events.count("\r") == 1
            assert not fake.draft
    for bg in ((), agy_bg_multi):
        for draft, trailing in (("user draft", ""), ("", "\n  1. Allow")):
            fake = AgyAgterm(draft=draft, bg_tasks=bg)
            fake.trailing = trailing
            chat.ctl = fake.ctl
            try:
                chat.send(fake.sid, agy, "must not type", fake.window)
            except chat.PromptBlocked:
                pass
            else:
                raise AssertionError("unsafe Agy composer accepted")
            assert not fake.events and not fake.accepted and fake.draft == draft
    fake = AgyAgterm(truncate=True, bg_tasks=agy_bg_multi)
    chat.ctl = fake.ctl
    try:
        chat.send(fake.sid, agy, "a truncated Agy transport message must never submit", fake.window)
    except chat.ComposerDirty as err:
        assert "composer cleared" in str(err), err
    else:
        raise AssertionError("truncated Agy message submitted")
    assert not fake.accepted and not fake.draft and "\r" not in fake.events
    for target in ("cursor", "codex", "claude"):
        fake = CoordinationAgterm()
        chat.ctl = fake.ctl
        flags = coordination_flags.copy()
        flags[flags.index("--to") + 1] = target
        flags[flags.index("--target-command") + 1] = chat.PROFILES[target].command
        fake.node["foreground"] = [chat.PROFILES[target].command]
        for sender_command, sender_name in (("claude", "Claude"), ("codex", "Codex"), ("cursor-agent", "Cursor"), ("agent", "Cursor")):
            flags[flags.index("--sender-command") + 1] = sender_command
            fake.sender_node["foreground"] = [sender_command]
            if sender_command == "agent":
                fake.sender_node["foreground"] += ["/opt/cursor-agent/versions/current/index.js"]
            args = chat.parse_args(flags)
            profile = chat.with_coordination(args, chat.target_profile(target, args.target_command, pane="left"))
            assert profile.label == f"Delivery coordination from {sender_name} 44444444/left: "
            assert chat.require_target(fake.sid, profile, fake.window) == fake.sid
            assert not chat.has_target(fake.node, chat.target_profile(target, args.target_command, pane="left"))
        fake.protocol = target
        if target == "codex":
            fake.codex_footer = (wrapped_status, wrapped_tokens, wrapped_hints)
            fake.after_type = lambda pane: setattr(pane, "codex_footer", (wrapped_status, mode_tokens, "  tab to queue message")) if pane.draft else None
        assert chat.send(fake.sid, profile, "standalone coordination", fake.window)
        assert len(fake.accepted) == 1
        assert fake.accepted[0].startswith("Delivery coordination from Cursor 44444444/left: ")

    fake = CoordinationAgterm()
    fake.protocol = "codex"
    fake.node["foreground"] = ["codex"]
    fake.truncate = True
    fake.codex_footer = (wrapped_status, wrapped_tokens, wrapped_hints)
    fake.after_type = lambda pane: setattr(pane, "codex_footer", (wrapped_status, mode_tokens, "  tab to queue message")) if pane.draft else None
    chat.ctl = fake.ctl
    flags = coordination_flags.copy()
    flags[flags.index("--to") + 1] = "codex"
    flags[flags.index("--target-command") + 1] = "codex"
    profile = chat.with_coordination(chat.parse_args(flags), chat.target_profile("codex", None, pane="left"))
    try:
        chat.send(fake.sid, profile, "a truncated message must be removed while Codex is busy", fake.window)
    except chat.ComposerDirty as err:
        assert "composer cleared" in str(err), err
    else:
        raise AssertionError("a truncated Codex message was submitted")
    assert not fake.accepted and not fake.draft

    fake = CoordinationAgterm()
    fake.protocol = "codex"
    fake.node["foreground"] = ["codex"]
    fake.draft = "a pre-existing user draft"
    fake.codex_footer = (wrapped_status, wrapped_tokens, "  tab to queue message")
    chat.ctl = fake.ctl
    try:
        chat.send(fake.sid, profile, "must preserve an occupied busy composer", fake.window)
    except chat.PromptBlocked:
        pass
    else:
        raise AssertionError("an occupied busy Codex composer was accepted")
    assert not fake.events and fake.draft == "a pre-existing user draft"

    fake = CoordinationAgterm()
    chat.ctl = fake.ctl
    wrapper_flags = coordination_flags.copy()
    wrapper_flags[wrapper_flags.index("--target-command") + 1] = "agent"
    fake.node["foreground"] = ["/opt/bin/agent", "/opt/cursor-agent/versions/current/index.js"]
    assert chat.with_coordination(chat.parse_args(wrapper_flags), cursor).coordination_target.harness == "Cursor"
    fake.node["foreground"] = ["codex"]
    wrapper_flags[wrapper_flags.index("--target-command") + 1] = "codex"
    try:
        chat.with_coordination(chat.parse_args(wrapper_flags), cursor)
    except RuntimeError:
        pass
    else:
        raise AssertionError("coordination accepted the wrong target protocol")

    fake = CoordinationAgterm()
    fake.node["foreground"] = ["grok"]
    grok_terminal = GrokAgterm()
    grok_flags = coordination_flags.copy()
    grok_flags[grok_flags.index("--to") + 1] = "grok"
    grok_flags[grok_flags.index("--target-command") + 1] = "grok"

    def grok_coordination_ctl(*args, input_text=None):
        if args[0] in {"window", "tree"}:
            return fake.ctl(*args, input_text=input_text)
        assert args[args.index("--pane-id") + 1] == fake.node["surfaces"][0]["paneID"]
        assert args[args.index("--target") + 1] == fake.sid
        assert args[args.index("--window") + 1] == fake.window
        return grok_terminal.ctl(*args, input_text=input_text)

    chat.ctl = grok_coordination_ctl
    original_argv, original_stdin = sys.argv, sys.stdin
    try:
        message = "verify standalone Grok delivery " * 12
        sys.argv = [sys.argv[0], *grok_flags]
        sys.stdin = io.StringIO(message)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            assert chat.run_main(chat.DeliveryProgress()) == 0
        receipt = json.loads(output.getvalue())
        assert receipt["coordination"] and receipt["delivery"] == "submitted"
        assert receipt["sender"]["session"] == fake.sender_node["id"]
        assert receipt["target"]["session"] == fake.sid and receipt["target"]["harness"] == "Grok"
        assert grok_terminal.accepted == ["Delivery coordination from Codex 44444444/left: " + message.strip()]
        assert grok_terminal.events.count("\r") == 1 and not grok_terminal.draft
    finally:
        sys.argv, sys.stdin = original_argv, original_stdin

    fake = CoordinationAgterm(busy=True)
    chat.ctl = fake.ctl
    original_argv, original_stdin = sys.argv, sys.stdin
    try:
        sys.argv = [sys.argv[0], *coordination_flags, "--queue"]
        sys.stdin = io.StringIO("verify the coordinated receipt")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            assert chat.run_main(chat.DeliveryProgress()) == 0
        receipt = json.loads(output.getvalue())
        assert receipt["delivery"] == "queued" and receipt["coordination"] is True
        assert receipt["sent"] == len("verify the coordinated receipt")
        assert receipt["sender"] == {
            "session": fake.sender_node["id"], "window": fake.sender_window,
            "pane": "left", "paneID": fake.sender_node["surfaces"][0]["paneID"],
            "command": "codex", "harness": "Codex",
        }
        assert receipt["target"] == {
            "session": fake.sid, "window": fake.window, "pane": "left",
            "paneID": fake.node["surfaces"][0]["paneID"],
            "command": "cursor-agent", "harness": "Cursor",
        }
    finally:
        sys.argv, sys.stdin = original_argv, original_stdin

    for which in ("sender", "target"):
        for change in ("pane id", "pane role", "missing pane", "command", "parent directory", "missing session"):
            fake = CoordinationAgterm()
            chat.ctl = fake.ctl
            args = chat.parse_args(coordination_flags)
            profile = chat.with_coordination(args, cursor)
            node = fake.sender_node if which == "sender" else fake.node
            if change == "pane id":
                node["surfaces"][0]["paneID"] = "77777777-7777-7777-7777-777777777777"
            elif change == "pane role":
                node["surfaces"][0]["kind"] = "right"
            elif change == "missing pane":
                node["surfaces"] = []
            elif change == "command":
                node["foreground"] = ["zsh", "codex", "cursor-agent"]
            elif change == "parent directory":
                expected = "codex" if which == "sender" else "cursor-agent"
                node["foreground"] = [f"/opt/{expected}/different-agent"]
            else:
                node["id"] = "77777777-7777-7777-7777-777777777777"
            try:
                chat.send(fake.sid, profile, "must refuse stale identities", fake.window)
            except RuntimeError:
                pass
            else:
                raise AssertionError(f"coordination accepted changed {which} {change}")
            assert not fake.events and not fake.accepted

    for which in ("sender", "target"):
        fake = CoordinationAgterm()
        chat.ctl = fake.ctl
        profile = chat.with_coordination(chat.parse_args(coordination_flags), cursor)
        if which == "sender":
            fake.sender_window = "77777777-7777-7777-7777-777777777777"
        else:
            fake.window = "77777777-7777-7777-7777-777777777777"
        try:
            chat.send(profile.coordination_target.session, profile, "must not use a closed window", profile.coordination_target.window)
        except RuntimeError:
            pass
        else:
            raise AssertionError("coordination accepted a changed owning window")
        assert not fake.events

    fake = CoordinationAgterm()
    chat.ctl = fake.ctl
    self_flags = coordination_flags.copy()
    for flag, value in (("--sender-session", fake.sid), ("--sender-window", fake.window), ("--sender-pane-id", fake.node["surfaces"][0]["paneID"]), ("--sender-command", "cursor-agent")):
        self_flags[self_flags.index(flag) + 1] = value
    try:
        chat.with_coordination(chat.parse_args(self_flags), cursor)
    except RuntimeError:
        pass
    else:
        raise AssertionError("coordination accepted self delivery")
    assert not fake.events

    for queue in (False, True):
        fake = CoordinationAgterm(busy=True)
        chat.ctl = fake.ctl
        args = chat.parse_args(coordination_flags + (["--queue"] if queue else []))
        profile = chat.with_coordination(args, chat.target_profile("cursor", None, queue=queue))
        progress = chat.DeliveryProgress()
        assert chat.send(fake.sid, profile, "coordinate the authorized delivery", fake.window, delivery=progress)
        assert progress.outcome == ("queued" if queue else "steering")
        assert fake.accepted[0].startswith("Delivery coordination from Codex 44444444/left: ")

    for changed_side, after_body in (("sender", False), ("target", False), ("sender", True), ("target", True)):
        fake = CoordinationAgterm()
        chat.ctl = fake.ctl
        profile = chat.with_coordination(chat.parse_args(coordination_flags), cursor)
        def change_after_focus(transport):
            if after_body and not transport.draft:
                return
            node = transport.sender_node if changed_side == "sender" else transport.node
            node["foreground"] = ["zsh"]
        fake.after_type = change_after_focus
        with contextlib.redirect_stderr(io.StringIO()):
            try:
                chat.send(fake.sid, profile, "must not type after identity changed", fake.window)
            except RuntimeError:
                pass
            else:
                raise AssertionError("coordination ignored an identity change during delivery")
        assert "\n" not in fake.events and not fake.accepted
        if not after_body:
            assert fake.events == ["\x1b[I"]

    for busy in (False, True):
        fake = FakeAgterm(busy=busy)
        chat.ctl = fake.ctl
        message = "transport check " + " ".join(f"item-{i}" for i in range(50))
        if busy:
            message += " 😊"
        progress = chat.DeliveryProgress()
        assert chat.send(fake.sid, cursor, message, fake.window, delivery=progress) == len(message)
        assert fake.accepted == [chat.normalize(cursor, message)]
        assert fake.events.count("\n") == (2 if busy else 1), "busy Cursor messages must be steered out of the follow-up queue"
        assert fake.steering == busy
        assert progress.outcome == ("steering" if busy else "submitted")
        assert fake.events[0] == "\x1b[I" and fake.events[-1] == "\x1b[O"
        assert all(event == "\x7f" for event in fake.events if "\x7f" in event)

    for action in ("steer", "interrupt and send", "send now"):
        fake = FakeAgterm(busy=True)
        fake.queued = ["a user's earlier follow-up"]
        fake.action = action
        chat.ctl = fake.ctl
        try:
            chat.send(fake.sid, cursor, "must not steer another message", fake.window)
        except chat.PromptBlocked as err:
            assert "--queue" in str(err)
        else:
            raise AssertionError("an occupied Cursor follow-up queue was steered")
        assert not fake.events and fake.queued == ["a user's earlier follow-up"]

        queued = chat.target_profile("cursor", None, queue=True)
        progress = chat.DeliveryProgress()
        assert chat.send(fake.sid, queued, "an informational note", fake.window, delivery=progress)
        assert progress.outcome == "queued"
        assert fake.events.count("\n") == 1 and not fake.steering
        assert fake.queued[0] == "a user's earlier follow-up"

    for failure in ("no ack", "other message", "new draft", "send now", "already steering", "consumed"):
        fake = FakeAgterm(busy=True)
        fake.confirm_steer = failure != "no ack"
        def race(transport):
            if transport.queue_reads != 4:
                return
            if failure == "other message":
                transport.queued.insert(0, "an unrelated follow-up")
            elif failure == "new draft":
                transport.draft = "a new user draft"
            elif failure == "send now":
                transport.action = "send now"
            elif failure == "already steering":
                transport.action = "interrupt and send"
            elif failure == "consumed":
                transport.queued.clear()
        fake.after_queue_read = race
        chat.ctl = fake.ctl
        try:
            chat.send_with_retry(fake.sid, cursor, "one finding", fake.window)
        except chat.DeliveryAmbiguous as err:
            assert "do not resend" in str(err)
        else:
            raise AssertionError(f"unverified Cursor steering reported success: {failure}")
        assert fake.events.count("\n") == (2 if failure == "no ack" else 1), failure
        assert len(fake.accepted) == 1, "ambiguous delivery must not resend the message"
        if failure == "new draft":
            assert fake.draft == "a new user draft", "a raced user draft was changed"

    long_message = ("Chat from Codex: " + "a long finding " * 30).strip()
    preview = long_message[:100].rstrip() + "…"
    for shown in (long_message, preview, preview + " · steering"):
        screen = cursor_followups([shown]) + cursor_screen("Add a follow-up", busy=True)
        state = chat.cursor_followup_state(screen)
        assert state is not None and chat.cursor_owns_followup(state[0], long_message)
        assert chat.cursor_followup_state(screen.replace("│ enter", "│ +12 more lines · enter")) == state
        assert chat.cursor_followup_state(screen.split("\n", 1)[1]) is None, "clipped queues must fail closed"
    split_word = long_message.replace("finding", "find ing", 1)
    assert chat.cursor_owns_followup((split_word,), long_message), "terminal wrapping may split a word"
    assert not chat.cursor_owns_followup(("Chat…",), long_message)
    assert not chat.cursor_owns_followup((long_message, "another message"), long_message)
    assert not chat.cursor_owns_followup(("Chat from another agent: wrong message",), long_message)
    coord_with_id = "Delivery coordination from Codex 44444444/left: [msg:a1b2c3d4] own run 51663489064"
    clipped_label_only = "Delivery coordination from Codex 44444444/left:…"
    clipped_wrong_id = "Delivery coordination from Codex 44444444/left: [msg:deadbeef]…"
    clipped_same_id = "Delivery coordination from Codex 44444444/left: [msg:a1b2c3d4] own…"
    assert not chat.cursor_owns_followup((clipped_label_only,), coord_with_id)
    assert not chat.cursor_owns_followup((clipped_wrong_id,), coord_with_id)
    assert chat.cursor_owns_followup((clipped_same_id,), coord_with_id)
    assert chat.parse_args(["--to", "agy", "--max-wait", "15", "--stdin"]).max_wait == 15.0

    original_run_main = chat.run_main
    try:
        def ambiguous_main(_progress):
            raise chat.DeliveryAmbiguous("unconfirmed steering; do not resend")
        chat.run_main = ambiguous_main
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            assert chat.main() == 1
        assert json.loads(output.getvalue()) == {"delivery": "ambiguous"}
        assert "do not resend" in errors.getvalue()
    finally:
        chat.run_main = original_run_main

    for draft in ("a user draft", "Waiting for decision (y/n/p)..."):
        fake = FakeAgterm(draft=draft)
        chat.ctl = fake.ctl
        try:
            chat.send(fake.sid, cursor, "must not overwrite input", fake.window)
        except chat.PromptBlocked:
            pass
        else:
            raise AssertionError("occupied Cursor input was accepted")
        assert not fake.events and fake.draft == draft

    fake = FakeAgterm(delayed_draft="queued user keystrokes")
    chat.ctl = fake.ctl
    try:
        chat.send(fake.sid, cursor, "must not race pending input", fake.window)
    except chat.PromptBlocked:
        pass
    else:
        raise AssertionError("queued user input was overwritten")
    assert not fake.events and fake.draft == "queued user keystrokes"

    fake = FakeAgterm()
    fake.palette_on_triggers = True
    chat.ctl = fake.ctl
    path_message = "3 scoped findings: " + "review the pending findings; " * 8 + "Repros: /tmp/pair-review.md"
    assert chat.send(fake.sid, cursor, path_message, fake.window)
    assert len(fake.accepted) == 1
    envelope = fake.accepted[0].removeprefix(cursor.label + chat.CURSOR_JSON_PREFIX)
    assert json.loads(envelope)["message"] == path_message
    assert all("/" not in event and "@" not in event for event in fake.events)
    assert "[peer-check:" not in fake.accepted[0]

    fake = FakeAgterm(truncate=True)
    chat.ctl = fake.ctl
    try:
        chat.send(fake.sid, cursor, "a truncated transport message must never submit", fake.window)
    except chat.ComposerDirty as err:
        assert "composer cleared" in str(err), err
    else:
        raise AssertionError("a truncated message was submitted")
    assert not fake.accepted and not fake.draft
    assert fake.events[-1] == "\x1b[O"

    fake = FakeAgterm()
    chat.ctl = fake.ctl
    fake.node["hasSplit"] = False
    fake.node["splitForeground"] = []
    supervised = chat.target_profile("cursor", None, pane="left", supervisor=True)
    assert not chat.has_target(fake.node, cursor)
    assert chat.has_target(fake.node, supervised)
    supervised = chat.with_sender_label(fake.sid, supervised, fake.window)
    assert supervised.label.startswith("[Supervisor ")
    assert chat.send(fake.sid, supervised, "continue the selected task", fake.window)
    assert len(fake.accepted) == 1 and fake.accepted[0].startswith("[Supervisor ")
    fake = FakeAgterm()
    chat.ctl = fake.ctl
    for command, label in (("cursor-agent", "Cursor"), ("claude", "Claude")):
        fake.node["foreground"] = [command]
        assert chat.with_sender_label(fake.sid, codex, fake.window).label == f"Chat from {label}: "
    for command in ("codex", "grok", "gemini", "custom-agent"):
        fake.node["foreground"] = [command]
        expected = {"codex": "Codex", "grok": "Grok"}.get(command, command)
        assert chat.with_sender_label(fake.sid, codex, fake.window).label == f"Chat from {expected}: "
        assert chat.has_target(fake.node, codex)
    fake.node["foreground"] = ["codex"]
    fake.node["splitForeground"] = ["gemini-wrapper"]
    left_codex = chat.target_profile("codex", None, pane="left")
    assert chat.has_target(fake.node, left_codex)
    assert chat.with_sender_label(fake.sid, left_codex, fake.window, "Gemini", "gemini-wrapper").label == "Chat from Gemini: "
    try:
        chat.with_sender_label(fake.sid, left_codex, fake.window, "Gemini", "wrong-wrapper")
    except RuntimeError as err:
        assert "nothing was typed" in str(err)
    else:
        raise AssertionError("a changed sender foreground was accepted")
    fake.node["splitForeground"] = ["codex"]
    launched = [
        "/Users/me/.local/bin/agent",
        "--use-system-ca",
        "/Users/me/.local/share/cursor-agent/versions/2026.10.01/index.js",
    ]
    fake.node["foreground"] = launched
    assert chat.with_sender_label(fake.sid, codex, fake.window).label == "Chat from Cursor: "
    assert chat.has_target(fake.node, cursor)
    fake.node["foreground"] = ["agent"]
    assert not chat.has_target(fake.node, cursor)
    try:
        chat.with_sender_label(fake.sid, codex, fake.window)
    except RuntimeError as err:
        assert "nothing was typed" in str(err)
    else:
        raise AssertionError("a bare agent process was treated as Cursor")
    os.environ["PEER_CHAT_CURSOR_COMMAND"] = "cursor-wrapper"
    fake.node["foreground"] = ["cursor-wrapper"]
    assert chat.with_sender_label(fake.sid, codex, fake.window).label == "Chat from Cursor: "
    fake.node["foreground"] = ["cursor-wrapper", "--", "discuss claude and codex"]
    assert chat.with_sender_label(fake.sid, codex, fake.window).label == "Chat from Cursor: "
    fake.node["foreground"] = ["zsh"]
    try:
        chat.with_sender_label(fake.sid, codex, fake.window)
    except RuntimeError as err:
        assert "nothing was typed" in str(err)
    else:
        raise AssertionError("an unknown sender was labelled as Claude")

    fake.node["foreground"] = ["cursor-wrapper"]
    observed = []
    original_send_with_retry = chat.send_with_retry
    original_argv, original_stdin = sys.argv, sys.stdin
    try:
        def capture_send(sid, profile, message, window, progress):
            observed.append((sid, profile.label, message))
            return len(message)
        chat.send_with_retry = capture_send
        sys.argv = [sys.argv[0], "--to", "codex", "--stdin", "--session", fake.sid, "--window", fake.window]
        sys.stdin = io.StringIO("reply to Cursor")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            assert chat.run_main(chat.DeliveryProgress()) == 0
        assert observed == [(fake.sid, "Chat from Cursor: ", "reply to Cursor")]
        assert json.loads(output.getvalue()) == {"sent": len("reply to Cursor"), "delivery": "submitted"}
    finally:
        chat.send_with_retry = original_send_with_retry
        sys.argv, sys.stdin = original_argv, original_stdin

    fake.node["active"] = True
    original_platform, original_run = sys.platform, chat.subprocess.run
    try:
        sys.platform = "darwin"
        foreground_bundle = '"CFBundleIdentifier"="com.umputun.agterm"'
        def front_app(args, **kwargs):
            assert args[0] == "/usr/bin/lsappinfo", args
            output = "ASN:0x0-0x2002:" if args[1] == "front" else foreground_bundle
            return chat.subprocess.CompletedProcess(args, 0, stdout=output)
        chat.subprocess.run = front_app
        assert chat.target_is_focused(fake.sid, cursor, fake.window)
        foreground_bundle = '"CFBundleIdentifier"="com.apple.loginwindow"'
        assert not chat.target_is_focused(fake.sid, cursor, fake.window)
        foreground_bundle = '"CFBundleIdentifier"="com.umputun.agterm"'
        fake.node["splitFocused"] = True
        assert not chat.target_is_focused(fake.sid, cursor, fake.window)
    finally:
        sys.platform, chat.subprocess.run = original_platform, original_run

    class FakeResolver:
        def ctl(self, *args, input_text=None):
            if args[:2] == ("window", "list"):
                return json.dumps({"result": {"windows": [
                    {"id": "old-window", "open": True, "active": False},
                    {"id": "new-window", "open": True, "active": True},
                ]}})
            if args[:2] == ("tree", "--json"):
                window = args[args.index("--window") + 1]
                sessions = [{
                    "id": "live-session", "hasSplit": True,
                    "foreground": ["claude"], "splitForeground": ["codex"],
                }] if window == "new-window" else []
                return json.dumps({"sessions": sessions})
            raise AssertionError(args)

    saved_selectors = {name: os.environ.get(name) for name in (
        "AGTERM_SESSION_ID", "AGTERM_WINDOW_ID",
    )}
    original_spool = chat.MESSAGE_SPOOL
    original_send_with_retry = chat.send_with_retry
    original_argv = sys.argv
    try:
        chat.ctl = FakeResolver().ctl
        os.environ["AGTERM_SESSION_ID"] = "old-session"
        os.environ["AGTERM_WINDOW_ID"] = "old-window"
        with tempfile.TemporaryDirectory() as directory:
            chat.MESSAGE_SPOOL = Path(directory) / "spool"
            name = "peer-chat-codex-recovery.txt"
            path = chat.prepare_message(name)
            path.write_text("review findings", encoding="utf-8")
            sys.argv = [sys.argv[0], "--to", "claude", "--message-file", name]
            try:
                chat.run_main(chat.DeliveryProgress())
            except RuntimeError as err:
                assert "AGTERM_SESSION_ID is stale" in str(err), err
                assert "--session ID" in str(err), err
            else:
                raise AssertionError("a stale session was accepted")
            assert path.read_text(encoding="utf-8") == "review findings"

            os.environ["AGTERM_SESSION_ID"] = "live-session"
            assert chat.resolve_target(None, None, claude) == ("new-window", "live-session")
            try:
                chat.resolve_target(None, None, chat.target_profile("claude", None, pane="right"))
            except RuntimeError as err:
                msg = str(err)
                assert "on pane right" in msg, msg
                assert "left='claude'" in msg and "right='codex'" in msg, msg
            else:
                raise AssertionError("wrong target pane was accepted")

            os.environ["AGTERM_SESSION_ID"] = "old-session"
            delivered = []
            def capture_recovery(sid, profile, message, window, progress):
                delivered.append((sid, profile.agent, message, window))
                return len(message)
            chat.send_with_retry = capture_recovery
            sys.argv += ["--session", "live-session"]
            with contextlib.redirect_stdout(io.StringIO()):
                assert chat.run_main(chat.DeliveryProgress()) == 0
            assert delivered == [("live-session", "claude", "review findings", "new-window")]
            assert not path.exists()

            # --message-file accepts the exact private spool path printed by --prepare-message,
            # normalizing to the spool basename while still rejecting foreign paths and --prepare-message paths.
            spool_name = "peer-chat-codex-spoolpath.txt"
            spool_path = chat.prepare_message(spool_name)
            spool_path.write_text("prepared via full path", encoding="utf-8")
            parsed_spool = chat.parse_args(["--to", "claude", "--message-file", str(spool_path)])
            assert parsed_spool.message_file == spool_name, parsed_spool.message_file
            assert chat.read_message(False, parsed_spool.message_file) == "prepared via full path"
            assert not spool_path.exists()

            for bad_argv in (
                ["--to", "claude", "--message-file", f"/tmp/{spool_name}"],
                ["--to", "claude", "--message-file", f"../{spool_name}"],
                ["--to", "claude", "--message-file", str(chat.MESSAGE_SPOOL / ".." / spool_name)],
                ["--prepare-message", str(chat.MESSAGE_SPOOL / spool_name)],
            ):
                with contextlib.redirect_stderr(io.StringIO()):
                    try:
                        chat.parse_args(bad_argv)
                    except SystemExit as err:
                        assert err.code == 2
                    else:
                        raise AssertionError(f"unexpected path accepted: {bad_argv}")

        wrong_peer = {
            "hasSplit": True, "foreground": ["claude"],
            "splitForeground": ["cursor-agent"],
        }
        assert chat.has_target(wrong_peer, claude), "a known non-Codex peer must not invalidate the target"

        # Canonical pane lock shares one lock file across pair and coordination modes and bounds wait by --max-wait.
        import fcntl as _fcntl
        pane_uuid = "11111111-2222-3333-4444-555555555555"
        class LockTree:
            def ctl(self, *args, input_text=None):
                if args[:2] == ("tree", "--json"):
                    return json.dumps({"sessions": [{
                        "id": "lock-session",
                        "hasSplit": True,
                        "foreground": ["claude"],
                        "splitForeground": ["codex"],
                        "surfaces": [
                            {"kind": "left", "paneID": pane_uuid},
                            {"kind": "right", "paneID": "99999999-8888-7777-6666-555555555555"},
                        ],
                    }]})
                raise AssertionError(args)

        chat.ctl = LockTree().ctl
        with tempfile.TemporaryDirectory() as lock_dir:
            chat.MESSAGE_SPOOL = Path(lock_dir) / "spool"
            from dataclasses import replace as _replace
            pair_profile = chat.target_profile("claude", None, pane="left")
            coord_target = chat.PaneIdentity(session="lock-session", window="w1", pane="left", paneID=pane_uuid.upper(), command="claude")
            coord_profile = _replace(pair_profile, coordination_target=coord_target)
            pair_lock = chat.recipient_lock_path("lock-session", pair_profile, "w1")
            coord_lock = chat.recipient_lock_path("lock-session", coord_profile, "w1")
            assert pair_lock == coord_lock, (pair_lock, coord_lock)
            assert pane_uuid in pair_lock.name

            with open(pair_lock, "a", encoding="utf-8") as held:
                _fcntl.flock(held.fileno(), _fcntl.LOCK_EX | _fcntl.LOCK_NB)
                try:
                    chat.send_with_retry = original_send_with_retry
                    try:
                        chat.send_with_retry("lock-session", pair_profile, "hello", "w1", max_wait=0.1)
                    except chat.PromptBlocked as err:
                        assert "recipient lock busy" in str(err), err
                    else:
                        raise AssertionError("held recipient lock must time out under max_wait")
                finally:
                    _fcntl.flock(held.fileno(), _fcntl.LOCK_UN)

            # Already-expired deadline must fail before calling send().
            send_calls = []
            orig_send = chat.send
            try:
                def fail_if_called(*args, **kwargs):
                    send_calls.append(args)
                    return 1
                chat.send = fail_if_called
                try:
                    chat.send_with_retry("lock-session", pair_profile, "hello", "w1", max_wait=0.0)
                except chat.PromptBlocked:
                    pass
                else:
                    raise AssertionError("zero max_wait must refuse before send")
                assert not send_calls, send_calls

                # Cursor steering coordination keeps [msg:...] at the start of the normalized prepared text even for JSON-enveloped paths/mentions.
                captured_typed = []
                def capture_cursor_send(sid, profile, message, window, prepared, delivery, deadline=None):
                    captured_typed.append(prepared)
                    return len(message)
                chat.send = capture_cursor_send
                cursor_coord = _replace(
                    chat.target_profile("cursor", None, pane="left", queue=False),
                    coordination_target=chat.PaneIdentity(session="lock-session", window="w1", pane="left", paneID=pane_uuid, command="cursor-agent"),
                )
                long_body = ("check /tmp/deploy.log with @reviewer " * 4) + "[event:deadbeef]"
                chat.send_with_retry("lock-session", cursor_coord, long_body, "w1", max_wait=1.0)
                assert len(captured_typed) == 1
                typed = captured_typed[0]
                prefix_after_label = typed[len(cursor_coord.label):]
                assert prefix_after_label.startswith("[msg:"), prefix_after_label
                assert chat.CURSOR_JSON_PREFIX in typed, typed
                clipped = typed[:70] + "…"
                assert chat.cursor_owns_followup((clipped,), typed), clipped
                wrong_msg = typed.replace(prefix_after_label[:14], "[msg:00000000]")[:70] + "…"
                assert not chat.cursor_owns_followup((wrong_msg,), typed)
            finally:
                chat.send = orig_send
    finally:
        chat.MESSAGE_SPOOL = original_spool
        chat.send_with_retry = original_send_with_retry
        sys.argv = original_argv
        for name, value in saved_selectors.items():
            os.environ.pop(name, None)
            if value is not None:
                os.environ[name] = value
finally:
    chat.ctl = original_ctl
    for name, value in saved_commands.items():
        os.environ.pop(name, None)
        if value is not None:
            os.environ[name] = value
PY

echo "peer-chat tests passed"
