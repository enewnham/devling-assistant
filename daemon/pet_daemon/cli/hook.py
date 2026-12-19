"""Forward native agent hook metadata to the pet daemon.

Harnesses cap hook runtime, so this entrypoint builds the wire packet from domain
values and leaves validation to the daemon. It must not import daemon models.
"""

import argparse
import json
import os
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass

from ..domain import ExecutionOutcome, HookEventKind, SessionSource, WaitingKind
from ..sessions.process_table import discover_owner
from ..sessions.terminals import kitty_windows, thread_zmx_session
from .notify import send

COMMON_EVENTS = {
    "SessionStart": HookEventKind.SESSION_START,
    "SessionEnd": HookEventKind.SESSION_END,
    "UserPromptSubmit": HookEventKind.INTENT,
    "PreToolUse": HookEventKind.TOOL_START,
    "PostToolUse": HookEventKind.TOOL_DONE,
    "PostToolUseFailure": HookEventKind.TOOL_ERROR,
    "Stop": HookEventKind.TURN_DONE,
    "StopFailure": HookEventKind.TURN_ERROR,
    "Interrupt": HookEventKind.INTERRUPT,
    "SubagentStart": HookEventKind.SUBAGENT_START,
    "SubagentStop": HookEventKind.SUBAGENT_DONE,
    "PermissionRequest": HookEventKind.WAITING,
    "Elicitation": HookEventKind.WAITING,
    "Notification": HookEventKind.WAITING,
}
EVENTS = {
    "claude": {
        key: value for key, value in COMMON_EVENTS.items() if key != "Interrupt"
    },
    "codex": {
        key: value
        for key, value in COMMON_EVENTS.items()
        if key
        not in ("PostToolUseFailure", "StopFailure", "Elicitation", "Notification")
    },
    "grok": {
        **{
            key: value
            for key, value in COMMON_EVENTS.items()
            if key not in ("Interrupt", "PermissionRequest", "Elicitation")
        },
        "StopCancelled": HookEventKind.INTERRUPT,
    },
}
INPUT_TOOLS = (
    "AskUserQuestion",
    "ask_user_question",
    "request_user_input",
    "RequestUserInput",
)


def string(*values: object) -> str:
    return next((value for value in values if isinstance(value, str) and value), "")


def excerpt(*values: object, limit: int = 240) -> str:
    return " ".join(string(*values).split())[:limit]


def object_value(value: object) -> dict[str, object]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def is_failed(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    code = value.get("exit_code", value.get("exitCode"))
    return (
        value.get("isError") is True
        or value.get("is_error") is True
        or (type(code) is int and code != 0)
    )


@dataclass(frozen=True)
class HookSession:
    session: str
    parent: str


def hook_session(payload: Mapping[str, object]) -> HookSession:
    session = string(payload.get("session_id"))
    # Grok names a starting subagent beside its parent's session.
    agent = string(payload.get("agent_id"), payload.get("subagentId"))
    parent = ""
    if agent:
        parent, session = session, agent
    return HookSession(session, parent)


def execution_result(
    normalized: HookEventKind, payload: Mapping[str, object]
) -> tuple[HookEventKind, ExecutionOutcome | None]:
    normalized_event = normalized
    if normalized == HookEventKind.TOOL_DONE and is_failed(
        payload.get("tool_response")
    ):
        normalized_event = HookEventKind.TOOL_ERROR
    interrupted = (
        normalized == HookEventKind.TOOL_ERROR and payload.get("is_interrupt") is True
    )
    outcome = None
    if interrupted:
        normalized_event = HookEventKind.TOOL_DONE
        outcome = ExecutionOutcome.CANCELLED
    if normalized_event in (HookEventKind.TOOL_ERROR, HookEventKind.TURN_ERROR):
        outcome = ExecutionOutcome.ERROR
    elif normalized_event == HookEventKind.INTERRUPT:
        outcome = ExecutionOutcome.CANCELLED
    elif not interrupted and normalized in (
        HookEventKind.TOOL_DONE,
        HookEventKind.TURN_DONE,
        HookEventKind.SUBAGENT_DONE,
    ):
        outcome = ExecutionOutcome.SUCCESS
    return normalized_event, outcome


def question_text(tool_input: Mapping[str, object]) -> str | None:
    questions = tool_input.get("questions")
    if not isinstance(questions, list):
        return excerpt(tool_input.get("question")) or None
    text = " ".join(
        string(question.get("question"), question.get("title"))
        for question in questions
        if isinstance(question, dict)
    )
    return excerpt(text) or None


def update(
    source: str, event: str, payload: Mapping[str, object]
) -> dict[str, object] | None:
    # Grok also fires Stop when a session closes; only end_turn reports a turn.
    if source == "grok" and event == "Stop" and payload.get("reason") != "end_turn":
        return None
    if event == "Notification" and payload.get("notification_type") not in (
        "permission_prompt",
        "elicitation_dialog",
    ):
        return None
    normalized = EVENTS[source][event]
    source_kind = SessionSource(source)
    identity = hook_session(payload)
    session, parent = identity.session, identity.parent
    if not session:
        return None
    cwd = string(payload.get("cwd"))
    repo = os.path.normpath(cwd) if cwd else None
    turn = string(payload.get("turn_id"), payload.get("promptId"))
    if normalized in (HookEventKind.SUBAGENT_START, HookEventKind.SUBAGENT_DONE):
        turn = ""
    call = string(payload.get("tool_use_id"))
    if normalized not in (
        HookEventKind.TOOL_START,
        HookEventKind.TOOL_DONE,
        HookEventKind.TOOL_ERROR,
        HookEventKind.WAITING,
    ):
        call = ""
    tool_name = string(payload.get("tool_name"))
    tool_input = object_value(payload.get("tool_input"))
    command = string(
        tool_input.get("command"),
        tool_input.get("cmd"),
        tool_input.get("file_path"),
        tool_input.get("target_file"),
        tool_input.get("path"),
        tool_input.get("description"),
    )
    tool = excerpt(command, tool_name, limit=160)
    goal = None
    progress = None
    waiting_kind = None
    if normalized == HookEventKind.INTENT:
        goal = string(payload.get("prompt"))
    elif normalized == HookEventKind.SUBAGENT_START:
        goal = string(payload.get("description")) or None
    normalized_event, outcome = execution_result(normalized, payload)
    if normalized == HookEventKind.TOOL_START and tool_name in (
        *INPUT_TOOLS,
        "request_user_input_async",
    ):
        if tool_name in INPUT_TOOLS:
            normalized_event = HookEventKind.WAITING
            waiting_kind = WaitingKind.QUESTION
        progress = question_text(tool_input)
    elif event == "PermissionRequest":
        waiting_kind = WaitingKind.PERMISSION_CHECK
    elif (
        event == "Notification"
        and payload.get("notification_type") == "permission_prompt"
    ):
        waiting_kind = WaitingKind.PERMISSION
    elif normalized == HookEventKind.WAITING:
        waiting_kind = WaitingKind.QUESTION
    if normalized in (
        HookEventKind.TOOL_DONE,
        HookEventKind.TOOL_ERROR,
        HookEventKind.TURN_DONE,
        HookEventKind.TURN_ERROR,
        HookEventKind.SUBAGENT_DONE,
        HookEventKind.PROGRESS,
    ):
        reported = string(payload.get("last_assistant_message"))
        progress = reported or None
    detail = None
    if event == "StopFailure":
        detail = excerpt(payload.get("error_details"), payload.get("error"))
    elif waiting_kind:
        detail = excerpt(
            payload.get("message"),
            payload.get("prompt"),
            tool_input.get("description"),
        )
    fields = {
        "detail": detail or None,
        "terminal": string(
            payload.get("terminal"),
            payload.get("zmx_session"),
            os.environ.get("ZMX_SESSION"),
        )
        or None,
        "tab_title": string(payload.get("tab_title")) or None,
        "capture_at": time.time(),
        "repo": repo,
        "repository": string(payload.get("repository")) or None,
        "branch": string(payload.get("branch")) or None,
        "pull_request": string(payload.get("pull_request")) or None,
        "parent": parent if parent and parent != session else None,
        "turn": turn or None,
        "call": call or None,
        "tool_name": tool_name or None,
        "tool": tool or None,
        "goal": goal,
        "progress": progress,
        "waiting_kind": waiting_kind,
        "outcome": outcome,
    }
    packet: dict[str, object] = {
        "kind": "event",
        "source": source_kind,
        "session": session,
        "event": normalized_event,
        **{name: value for name, value in fields.items() if value is not None},
    }
    labels = {str(k): str(v) for k, v in object_value(payload.get("labels")).items()}
    if not packet.get("parent"):
        for key in ("binding", "assignment"):
            if isinstance(payload.get(key), dict):
                packet[key] = payload[key]
    if labels:
        packet["labels"] = labels
    return packet


def main() -> None:
    parser = argparse.ArgumentParser(prog="pet-hook", description=__doc__)
    parser.add_argument("source", choices=EVENTS)
    parser.add_argument("event")
    args = parser.parse_args()
    if args.event not in EVENTS[args.source]:
        parser.error("unsupported hook event")
    try:
        payload = json.load(sys.stdin)
    except ValueError, OSError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    hook = update(args.source, args.event, payload)
    if hook is not None:
        source = SessionSource(args.source)
        owner = discover_owner(source)
        if owner is not None:
            hook["owner"] = owner.identity_packet()
        elif source == SessionSource.CODEX:
            # Skip the daemon's inherited env; its ZMX_SESSION names whichever session launched it.
            thread = string(payload.get("session_id"))
            terminal = string(
                payload.get("terminal"), payload.get("zmx_session")
            ) or thread_zmx_session(thread, kitty_windows())
            hook.pop("terminal", None)
            if terminal:
                hook["terminal"] = terminal
        send(hook)
    print("{}")


if __name__ == "__main__":
    main()
