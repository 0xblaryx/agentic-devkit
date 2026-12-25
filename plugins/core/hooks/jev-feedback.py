#!/usr/bin/env python3

from __future__ import annotations

import argparse
import hashlib
import fcntl
import importlib.util
import json
import os
import re
import stat
import sys
import time
from datetime import date
from pathlib import Path
from urllib.parse import quote


ROOT = Path(__file__).resolve().parents[3]
STATE = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "devkit/feedback"
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "devkit"
CONSENT_FILE = CONFIG / "feedback-consent.json"
DEFAULT_JEV_BASE_URL = "https://api.typesafe.ai"
TICKETS = STATE / "tickets"
QUEUE = ROOT / "docs/feedback-queue"
SECRET = re.compile(r"(?i)\b(api[_-]?key|password|secret|token)\s*([:=])\s*([^\s,;]+)")
WTF = re.compile(r"(?i)\bwtf\b")
PRIVATE_KEY = re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----")
AREAS = {
    "skill": "The coding assistant's reusable skill, workflow, or supporting script caused the complaint",
    "guidance": "Coding-agent instructions or preferences: CLAUDE.md, AGENTS.md, branch/worktree handling, approvals, or communication",
    "hook": "The coding assistant's harness hook, installer, or automation caused it",
    "memory": "A remembered user preference or fact was wrong or missing",
    "other": "The complaint is about a one-off task, project code, or an unknown cause",
}
HINTS = {
    "skill": "plugins/core/skills/ and other plugins/*/skills/",
    "guidance": "~/.claude/CLAUDE.md, ~/.codex/AGENTS.md, or their source in bin/devkit-install",
    "hook": "plugins/core/hooks/ or bin/devkit-install",
    "memory": "personal agent memory; inspect its actual storage before changing it",
    "other": "inspect evidence before choosing a file",
}
TITLES = {
    "skill": "Review agent skill feedback",
    "guidance": "Review agent guidance feedback",
    "hook": "Review agent hook feedback",
    "memory": "Review agent memory feedback",
    "other": "Review agent workflow feedback",
}


def private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.chmod(0o700)


def save_ticket(path: Path, ticket: dict) -> None:
    private_dir(path.parent)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    with open(temporary, "w", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)) as file:
        json.dump(ticket, file, ensure_ascii=False, indent=2)
        file.write("\n")
    temporary.replace(path)


def save_queue_entry(ticket: dict, ticket_path: Path) -> Path | None:
    if ticket.get("status") != "untriaged":
        return None
    item = QUEUE / f"agent-feedback-{ticket['repair_area']}-{ticket['id']}.md"
    if ticket.get("source") == "explicit":
        source_line = "Explicit operator feedback submitted locally."
    else:
        source = "WTF cue" if ticket.get("wtf_signal") else "Jev"
        source_line = (
            f"{source} flagged possible agent-workflow feedback "
            f"(feedback {ticket['feedback_probability']:.2f}, reusable {ticket['reusable_probability']:.2f})."
        )
    body = (
        f"---\nstatus: untriaged\nadded: {date.today().isoformat()}\n---\n"
        f"# {TITLES[ticket['repair_area']]} {ticket['id']}\n\n"
        f"{source_line} "
        f"Candidate location: `{ticket['candidate_location']}`.\n\n"
        f"Private evidence: `{ticket_path}`. Verify the session context, then triage this item.\n"
    )
    try:
        QUEUE.mkdir(parents=True, exist_ok=True)
        with open(item, "x", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)) as file:
            file.write(body)
        return item
    except FileExistsError:
        return item
    except OSError as error:
        print(f"jev-feedback: cannot write queue entry {item}: {error}", file=sys.stderr)
        return None


def jev_module():
    path = ROOT / "plugins/core/skills/jev/scripts/jev.py"
    spec = importlib.util.spec_from_file_location("devkit_jev", path)
    module = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(module)
    module.TIMEOUT = 6
    module.ATTEMPTS = 1
    return module


def clean_prompt(prompt: str) -> str:
    return SECRET.sub(lambda match: f"{match[1]}{match[2]}[REDACTED]", prompt[:5000])


def feedback_prompt(prompt: str) -> str:
    stripped = prompt.lstrip()
    if re.match(r"(?:Chat from [\w][\w .-]{0,63}: |\[Supervisor \d{2}:\d{2}:\d{2}Z?\] )", stripped):
        return ""
    if re.match(r"Delivery coordination from [\w][\w .-]{0,63} [0-9A-Fa-f]{8}/(?:left|right): ", stripped):
        return ""
    if re.match(r"\[peer chat\](?:\s|:|$)", stripped):
        return ""
    if stripped.startswith(("[agterm mailbox,", "<task-notification>")):
        return ""
    if stripped.startswith("<send_user_message_question_reply>"):
        try:
            body = stripped.removeprefix("<send_user_message_question_reply>").removesuffix(
                "</send_user_message_question_reply>"
            )
            replies = json.loads(body)
            return "\n".join(
                reply["answer"] for reply in replies if isinstance(reply.get("answer"), str)
            )
        except (AttributeError, KeyError, TypeError, ValueError):
            return ""
    return prompt


def session_tickets(session: str) -> Path:
    return TICKETS / hashlib.sha256(session.encode()).hexdigest()[:20]


def classify(prompt: str) -> tuple[float, float, str, float]:
    jev = jev_module()
    answers, _, _ = jev.run({
        "state": {"user_prompt": prompt},
        "questions": {
            "intent": {
                "type": "choice",
                "instructions": (
                    "Classify this message itself, not complaints quoted inside it. A direct operator correction, "
                    "reusable preference about how the assistant should work, or request to fix its reported failure is direct_feedback. "
                    "A routine request to install, update, configure, or verify agent integrations is task_or_relay "
                    "when it identifies no defect or behavior to change. 'Check that the updated terminal's agent hooks "
                    "are installed' is task_or_relay; 'The terminal updater left the agent hooks pointing at missing scripts' "
                    "is direct_feedback. Fixing the merge conflict on a particular project branch is task_or_relay "
                    "even if the user quotes the assistant's diagnosis. 'When I ask you to open a protected page, sign in first' "
                    "is direct_feedback. A copied deployment status, coordination handoff, ordinary work assignment, "
                    "or delegated read-only investigator brief reporting what 'the user says' is task_or_relay. "
                    "'Investigate in parallel why devkit rules were not injected and fix that' is direct_feedback; "
                    "'Read-only investigation. The user says rules were not injected. Return findings; do not edit' "
                    "is task_or_relay. Operator-approved coordination instructions about deploy owners/runs are "
                    "task_or_relay, not feedback merely because they mention earlier failures."
                ),
                "criteria": {
                    "direct_feedback": "The operator directly corrects the coding assistant or states a reusable workflow preference",
                    "task_or_relay": "An ordinary task, delegated investigation brief, or relayed coordination/status message",
                },
            },
            "target": {
                "type": "choice",
                "instructions": (
                    "Classify the object the user wants corrected. The coding assistant and its development tools are assistant; "
                    "the application it develops is product. A coding-agent hook that blocks commands and an instruction "
                    "for the assistant to sign in when opening pages are assistant. A recruiter bot that forgets answers "
                    "or cannot reschedule is product, even if its prompt or memory needs fixing. A request to reconcile "
                    "the contents or history of specific project branches is other. A correction to how the assistant "
                    "chooses branches or handles merges across tasks is assistant. Asking a subagent to fix a product "
                    "does not change the target. Use other if unclear; frustration or WTF alone supplies no evidence."
                ),
                "criteria": {
                    "assistant": "Coding-assistant behavior or development tooling: skills, peer chat, git worktrees, authorization checks, harness hooks, or agent instructions",
                    "product": "Application runtime behavior: recruiter/candidate conversations, chatbot prompts or memory, business rules, UI, data, or integrations",
                    "other": "An external service, project-specific branch or merge work, ordinary task request, or unclear target",
                },
            },
            "feedback": {
                "type": "noul",
                "instructions": "Should this user message create a candidate to improve an AI coding agent workflow? Say yes when the user corrects, challenges, or complains about the coding assistant's work, or states a reusable preference for how it should work, and a change to its skills, conduct, hooks, project guidance, or agent memory could prevent recurrence. Branch/worktree handling and peer-update preferences count even when phrased as direct instructions. An indirect question can count when it identifies an omitted check or workflow flaw. Say no for ordinary progress/status questions, current-task product code or data fixes, one-off scope decisions, and external-service problems. Feedback about an application's chatbot or its prompts is product feedback, not feedback about the coding assistant. Do not assume the issue was already fixed after this message.",
            },
        },
    })
    feedback = float(answers["feedback"]["noul"])
    if answers["target"]["choice"] != "assistant" or answers["intent"]["choice"] != "direct_feedback":
        return feedback, 0.0, "other", 0.0
    if feedback < 0.5 and not WTF.search(prompt):
        return feedback, 0.0, "other", 0.0
    answers, _, _ = jev.run({
        "state": {"prompt": prompt},
        "questions": {
            "reusable": {
                "type": "noul",
                "instructions": (
                    "If this prompt is feedback about this AI assistant, could a reusable change to its personal "
                    "instructions, skills, hooks, or memory plausibly reduce recurrence across future sessions? "
                    "A defect in a shared agent hook or installer can recur even if reported once. "
                    "Task-specific code/data/content corrections are no. A recurring planning, completeness, "
                    "coordination, or scope-understanding failure is yes."
                ),
            },
            "repair_area": {
                "type": "choice",
                "instructions": (
                    "Which coding-assistant resource should be investigated for this reusable workflow feedback? "
                    "Branch/worktree, approval, communication, and browser handoff preferences belong to guidance. "
                    "An explicitly named skill belongs to skill; coding-agent harness hooks belong to hook. "
                    "Select the best investigation area without requiring proof of the root cause. "
                    "Choose other for product feedback or when no coding-assistant resource is implicated."
                ),
                "criteria": AREAS,
            },
        },
    })
    reusable = float(answers["reusable"]["noul"])
    area = answers["repair_area"]["choice"]
    confidence = float(answers["repair_area"].get("confidence", 0))
    return feedback, reusable, area, confidence


def first_string(*values) -> str:
    for value in values:
        if isinstance(value, str) and value:
            return value
    return ""


def normalize_prompt_payload(payload: dict) -> dict:
    normalized = dict(payload)
    session = first_string(
        payload.get("conversation_id"),
        payload.get("session_id"),
        payload.get("sessionId"),
    )
    if session:
        normalized["session_id"] = session
    cwd = first_string(payload.get("cwd"))
    if not cwd:
        roots = payload.get("workspace_roots")
        if isinstance(roots, list):
            cwd = first_string(*(root for root in roots))
    if cwd:
        normalized["cwd"] = cwd
    transcript = first_string(payload.get("transcript_path"), payload.get("transcriptPath"))
    grok_event = first_string(payload.get("hookEventName"), os.environ.get("GROK_HOOK_EVENT"))
    if (not transcript and grok_event == "user_prompt_submit" and Path(cwd).is_absolute()
            and re.fullmatch(r"[A-Za-z0-9_-]+", session)):
        grok_home = Path(os.environ.get("GROK_HOME", Path.home() / ".grok")).expanduser()
        transcript = str(grok_home / "sessions" / quote(cwd, safe="") / session / "updates.jsonl")
    agy_event = first_string(payload.get("hook_event_name"), payload.get("hookEventName"))
    if not transcript and agy_event == "PreInvocation" and re.fullmatch(r"[A-Za-z0-9_-]+", session):
        agy_home = Path(os.environ.get("AGY_HOME", Path.home() / ".gemini/antigravity-cli")).expanduser()
        transcript = str(agy_home / "brain" / session / ".system_generated/logs/transcript.jsonl")
    if transcript:
        normalized["transcript_path"] = transcript
    return normalized


def target_endpoint() -> str:
    base = os.environ.get("JEV_BASE_URL", DEFAULT_JEV_BASE_URL).strip().rstrip("/")
    return base if base.endswith("/systemone") else f"{base}/v1/systemone"


def resolve_consent_path() -> Path:
    override = os.environ.get("DEVKIT_FEEDBACK_CONSENT_FILE", "").strip()
    return Path(override).expanduser() if override else CONSENT_FILE


def declared_workspace_roots(payload: dict) -> list[Path] | None:
    raw_roots: list[str] = []
    if "cwd" in payload and payload["cwd"] not in (None, ""):
        cwd_val = payload["cwd"]
        if not isinstance(cwd_val, str) or not cwd_val.strip():
            return None
        raw_roots.append(cwd_val)
    if "workspace_roots" in payload and payload["workspace_roots"] is not None:
        ws_roots = payload["workspace_roots"]
        if not isinstance(ws_roots, list) or not ws_roots:
            return None
        for entry in ws_roots:
            if not isinstance(entry, str) or not entry.strip():
                return None
            raw_roots.append(entry)
    if not raw_roots:
        return None
    resolved: list[Path] = []
    for item in raw_roots:
        p = Path(item)
        if not p.is_absolute():
            return None
        try:
            resolved.append(p.resolve())
        except OSError:
            return None
    return resolved


def validate_consent_file(consent_path: Path, workspace_roots: list[Path]) -> dict | None:
    if not consent_path.is_absolute():
        return None
    try:
        st = os.lstat(consent_path)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode):
        return None
    if hasattr(os, "getuid") and st.st_uid != os.getuid():
        return None
    if st.st_mode & 0o022:
        return None
    try:
        resolved_consent = consent_path.resolve(strict=True)
    except OSError:
        return None
    for root in workspace_roots:
        if resolved_consent == root or resolved_consent.is_relative_to(root):
            return None
    try:
        raw = json.loads(resolved_consent.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def workspace_has_consent(payload: dict | str, endpoint: str | None = None) -> bool:
    if isinstance(payload, str):
        roots = declared_workspace_roots({"cwd": payload})
    elif isinstance(payload, dict):
        roots = declared_workspace_roots(payload)
    else:
        return False
    if not roots:
        return False
    raw = validate_consent_file(resolve_consent_path(), roots)
    if not raw or raw.get("enabled") is not True:
        return False
    allowed_endpoints = raw.get("allowed_endpoints")
    if not isinstance(allowed_endpoints, list) or not allowed_endpoints:
        return False
    active_endpoint = (endpoint or target_endpoint()).rstrip("/")
    normalized_endpoints = {
        ep.strip().rstrip("/") for ep in allowed_endpoints if isinstance(ep, str) and ep.strip()
    }
    if active_endpoint not in normalized_endpoints:
        return False
    trusted = raw.get("trusted_workspaces")
    if not isinstance(trusted, list) or not trusted:
        return False
    trusted_paths: list[Path] = []
    for entry in trusted:
        if not isinstance(entry, str) or not entry.strip():
            continue
        ws_path = Path(entry).expanduser()
        if not ws_path.is_absolute() or len(ws_path.parts) <= 1:
            continue
        try:
            trusted_paths.append(ws_path.resolve())
        except OSError:
            continue
    if not trusted_paths:
        return False
    return all(
        any(root == ws or root.is_relative_to(ws) for ws in trusted_paths)
        for root in roots
    )


def submit_local_feedback(
    prompt: str,
    area: str = "other",
    cwd: str = "",
    session: str = "explicit",
    transcript_path: str = "",
) -> tuple[Path, Path | None]:
    if area not in HINTS:
        raise ValueError(f"unsupported repair area: {area}")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("feedback prompt must be non-empty")
    if PRIVATE_KEY.search(prompt):
        raise ValueError("refusing to store private key material in feedback ticket")
    cleaned = clean_prompt(prompt.strip())
    scoped_cwd = str(Path(cwd).resolve()) if cwd and Path(cwd).is_absolute() else cwd
    base_key = f"explicit\0{session}\0{area}\0{scoped_cwd}\0{cleaned}"
    ticket_id = hashlib.sha256(base_key.encode()).hexdigest()[:20]
    path = session_tickets(session) / f"{ticket_id}.json"
    if path.exists():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            existing = {}
        if existing.get("status") == "untriaged":
            queue_path = save_queue_entry(existing, path)
            return path, queue_path
        ticket_id = hashlib.sha256(f"{base_key}\0{time.time_ns()}".encode()).hexdigest()[:20]
        path = session_tickets(session) / f"{ticket_id}.json"
    ticket = {
        "id": ticket_id,
        "session_id": session,
        "source": "explicit",
        "status": "untriaged",
        "source_cwd": scoped_cwd,
        "transcript_path": transcript_path,
        "prompt": cleaned,
        "feedback_probability": 1.0,
        "wtf_signal": False,
        "reusable_probability": 1.0,
        "repair_area": area,
        "area_confidence": 1.0,
        "candidate_location": HINTS[area],
    }
    save_ticket(path, ticket)
    queue_path = save_queue_entry(ticket, path)
    return path, queue_path


def handle_prompt(payload: dict) -> None:
    if os.environ.get("DEVKIT_FEEDBACK_WORKER") == "1":
        return
    payload = normalize_prompt_payload(payload)
    prompt = payload.get("prompt")
    session = payload.get("session_id")
    if not isinstance(prompt, str) or not prompt.strip() or not isinstance(session, str) or not session:
        return
    if PRIVATE_KEY.search(prompt):
        return
    extracted = feedback_prompt(prompt)
    if not extracted.strip():
        return
    if not workspace_has_consent(payload):
        return
    cleaned = clean_prompt(extracted)
    wtf_signal = bool(WTF.search(cleaned))
    ticket_id = hashlib.sha256(f"{session}\0{prompt}".encode()).hexdigest()[:20]
    path = session_tickets(session) / f"{ticket_id}.json"
    private_dir(path.parent)
    checked_path = path.with_suffix(".checked")
    with open(checked_path, "a+", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)) as checked:
        fcntl.flock(checked, fcntl.LOCK_EX)
        if path.exists():
            save_queue_entry(json.loads(path.read_text()), path)
            return
        checked.seek(0)
        if checked.read() == "done" and time.time() - checked_path.stat().st_mtime < 60:
            return
        try:
            feedback, reusable, area, confidence = classify(cleaned)
        except Exception as error:
            print(f"jev-feedback: classification unavailable: {error}", file=sys.stderr)
            return
        checked.seek(0)
        checked.write("done")
        checked.truncate()
        checked.flush()
        if (feedback < 0.5 and not wtf_signal) or reusable < 0.45 or area not in HINTS or area == "other":
            return
        ticket = {
            "id": ticket_id,
            "session_id": session,
            "status": "untriaged",
            "source_cwd": payload.get("cwd", ""),
            "transcript_path": payload.get("transcript_path", ""),
            "prompt": cleaned,
            "feedback_probability": feedback,
            "wtf_signal": wtf_signal,
            "reusable_probability": reusable,
            "repair_area": area,
            "area_confidence": confidence,
            "candidate_location": HINTS[area],
        }
        save_ticket(path, ticket)
        save_queue_entry(ticket, path)


def main() -> None:
    if len(sys.argv) < 2:
        return
    command = sys.argv[1]
    if command == "prompt":
        payload = json.load(sys.stdin)
        handle_prompt(payload)
        if payload.get("hook_event_name") == "beforeSubmitPrompt":
            print(json.dumps({"continue": True}))
        return
    if command == "submit":
        parser = argparse.ArgumentParser(prog="jev-feedback.py submit")
        parser.add_argument("--prompt", default="")
        parser.add_argument("--stdin", action="store_true")
        parser.add_argument("--area", choices=sorted(HINTS), default="other")
        parser.add_argument("--cwd", default=os.getcwd())
        parser.add_argument("--session", default="explicit")
        parser.add_argument("--transcript", default="")
        args = parser.parse_args(sys.argv[2:])
        text = sys.stdin.read() if args.stdin else args.prompt
        ticket_path, queue_path = submit_local_feedback(
            text,
            area=args.area,
            cwd=args.cwd,
            session=args.session,
            transcript_path=args.transcript,
        )
        if queue_path is None:
            sys.exit(1)
        print(json.dumps({
            "id": ticket_path.stem,
            "ticket_path": str(ticket_path),
            "queue_path": str(queue_path),
        }))
        return


if __name__ == "__main__":
    main()
