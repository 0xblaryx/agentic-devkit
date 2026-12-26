#!/usr/bin/env python3
"""Bridge `agterm-server` message events to `mailbox-chat.py agterm-hook` on Linux.

agterm-server does not serve hooks.conf, so this lightweight daemon subscribes to
`agtermctl events --kind message --json`, reconciles pending mailboxes on startup/reconnect,
and dispatches one validated JSON event per EOF-terminated invocation of `agterm-hook`.
"""

from __future__ import annotations

import argparse
import json
import os
import pwd
import subprocess
import sys
import time
from typing import Any


def default_socket() -> str:
    pw_dir = pwd.getpwuid(os.getuid()).pw_dir
    return os.path.join(pw_dir, ".local", "state", "agterm", "agterm.sock")


def dispatch_event(event: dict[str, Any], *, mailbox_chat: str, codex: str, socket: str) -> int:
    payload = event.get("payload")
    sid = event.get("session")
    pane = payload.get("paneID") if isinstance(payload, dict) else None
    if not isinstance(sid, str) or not sid or not isinstance(pane, str) or not pane:
        return 0
    # Strip any unexpected fields; never log message bodies or credentials.
    clean_event = {"kind": "message", "session": sid, "payload": {"paneID": pane}}
    env = dict(os.environ, AGT_SOCKET=socket)
    res = subprocess.run(
        [sys.executable, mailbox_chat, "agterm-hook", "--codex", codex],
        input=json.dumps(clean_event) + "\n",
        capture_output=True, text=True, timeout=65, env=env,
    )
    if res.returncode != 0 and res.stderr.strip():
        sys.stderr.write(f"bridge dispatch failed for pane {pane}: {res.stderr.strip()[:200]}\n")
        sys.stderr.flush()
    return res.returncode


def reconcile_pending(*, agtermctl: str, mailbox_chat: str, codex: str, socket: str) -> int:
    res = subprocess.run(
        [agtermctl, "tree", "--json", "--socket", socket],
        capture_output=True, text=True, timeout=10,
    )
    if res.returncode != 0:
        return 0
    try:
        tree = json.loads(res.stdout)["result"]["tree"]
    except (ValueError, KeyError, TypeError):
        return 0
    dispatched = 0
    for ws in tree.get("workspaces") or []:
        for row in ws.get("sessions") or []:
            sid = row.get("id")
            if not isinstance(sid, str) or not sid:
                continue
            for surface in row.get("surfaces") or []:
                pane = surface.get("paneID") if isinstance(surface, dict) else None
                pending = surface.get("pendingMessages") if isinstance(surface, dict) else 0
                if isinstance(pane, str) and pane and isinstance(pending, int) and pending > 0:
                    dispatch_event(
                        {"kind": "message", "session": sid, "payload": {"paneID": pane}},
                        mailbox_chat=mailbox_chat, codex=codex, socket=socket,
                    )
                    dispatched += 1
    return dispatched


def serve_once(*, agtermctl: str, mailbox_chat: str, codex: str, socket: str) -> None:
    proc = subprocess.Popen(
        [agtermctl, "events", "--kind", "message", "--json", "--socket", socket],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, bufsize=1,
    )
    try:
        reconcile_pending(agtermctl=agtermctl, mailbox_chat=mailbox_chat, codex=codex, socket=socket)
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                dispatch_event(event, mailbox_chat=mailbox_chat, codex=codex, socket=socket)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def main(argv: list[str] | None = None) -> int:
    pw_dir = pwd.getpwuid(os.getuid()).pw_dir
    parser = argparse.ArgumentParser(description="Bridge agterm-server message events to mailbox-chat.py")
    parser.add_argument("--agtermctl", default=os.path.join(pw_dir, ".local/bin/agtermctl"))
    parser.add_argument("--mailbox-chat", default=os.path.join(pw_dir, ".local/bin/mailbox-chat.py"))
    parser.add_argument("--codex", default=os.path.join(pw_dir, ".local/bin/codex"))
    parser.add_argument("--socket", default=default_socket())
    parser.add_argument("--once", action="store_true", help="Reconcile pending mail once and exit")
    args = parser.parse_args(argv)
    if args.once:
        reconcile_pending(agtermctl=args.agtermctl, mailbox_chat=args.mailbox_chat,
                          codex=args.codex, socket=args.socket)
        return 0
    while True:
        try:
            serve_once(agtermctl=args.agtermctl, mailbox_chat=args.mailbox_chat,
                       codex=args.codex, socket=args.socket)
        except Exception as exc:  # noqa: BLE001
            sys.stderr.write(f"bridge stream error: {exc}\n")
            sys.stderr.flush()
        time.sleep(2)


if __name__ == "__main__":
    sys.exit(main())
