import json
import os
import socket
import subprocess
import tempfile
import time
import unittest
from collections.abc import Mapping
from pathlib import Path

from pet_daemon.domain import SessionSource
from pet_daemon.identity import SessionIdentity
from pet_daemon.runtime import HookEvent
from pet_daemon.sessions.tracking import Sessions
from pet_daemon.sources.hooks import normalize_hook
from pet_daemon.storage import Memory
from pet_daemon.transport import MAX_DATAGRAM_BYTES, SOCKET_BUFFER_BYTES
from pet_daemon.work.models import IntentEvidence, ProgressEvidence
from Tests.fixtures import require

ROOT = Path(__file__).resolve().parents[1]
SESSION = "915ace78-5391-4660-986a-d6aa835bf99e"
CHILD = "35e8a3e8-be6b-47eb-a53b-f3c8537ba928"
TURN = "897ebb4b-331b-4a54-8f28-3419d48d243f"
CHILD_TURN = "da3a592d-17f5-4a03-8b68-8364cf8b7493"


def envelope(
    event: str, session: str, workspace: str, **fields: object
) -> dict[str, object]:
    """Build a payload in Grok 2.0.9's shape: camelCase keys with Claude's snake_case aliases."""
    payload: dict[str, object] = {
        "hookEventName": event.lower(),
        "hook_event_name": event,
        "sessionId": session,
        "session_id": session,
        "cwd": workspace,
        "workspaceRoot": workspace,
        "timestamp": "2026-12-04T14:09:23.568852+00:00",
        "permissionMode": "auto",
        "permission_mode": "auto",
        **fields,
    }
    for camel, snake in (
        ("toolName", "tool_name"),
        ("toolInput", "tool_input"),
        ("toolResult", "tool_response"),
        ("toolUseId", "tool_use_id"),
        ("lastAssistantMessage", "last_assistant_message"),
    ):
        if camel in payload:
            payload[snake] = payload[camel]
    return payload


class GrokHookTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory(prefix="pet-grok-", dir="/tmp")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.workspace = str(self.root / "workspace")
        self.socket_path = str(self.root / "daemon.sock")
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.addCleanup(self.listener.close)
        self.listener.setsockopt(
            socket.SOL_SOCKET, socket.SO_RCVBUF, SOCKET_BUFFER_BYTES
        )
        self.listener.bind(self.socket_path)
        self.listener.settimeout(5)
        self.environment = dict(os.environ, PET_DAEMON_SOCKET=self.socket_path)
        self.now = time.time()
        self.sessions = Sessions(lambda: self.now, wall_clock=lambda: self.now)
        self.memory = Memory(
            self.root / "memory.sqlite3", "grok", clock=lambda: self.now
        )
        self.addCleanup(lambda: self.memory.close())

    def hook(self, event: str, payload: Mapping[str, object]) -> HookEvent:
        result = subprocess.run(
            [str(ROOT / "scripts/pet-hook"), "grok", event],
            input=json.dumps(payload),
            env=self.environment,
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        self.assertEqual(json.loads(result.stdout), {})
        packet = json.loads(self.listener.recv(MAX_DATAGRAM_BYTES + 1))
        return require(normalize_hook(packet))

    def accept(self, hook: HookEvent) -> bool:
        self.now += 1
        result = self.sessions.apply(hook)
        if result is None:
            return False
        with self.memory.transaction():
            self.memory.work.record_session(result.observation)
            self.memory.observe_session_context(result.observation)
        return True

    def ingest(self, event: str, session: str, **fields: object) -> HookEvent:
        hook = self.hook(event, envelope(event, session, self.workspace, **fields))
        self.assertTrue(self.accept(hook))
        return hook

    def shell(self, session: str, call: str, command: str, code: int) -> HookEvent:
        tool = {"toolName": "run_terminal_command", "toolUseId": call}
        self.ingest("PreToolUse", session, toolInput={"command": command}, **tool)
        return self.ingest(
            "PostToolUse",
            session,
            toolInput={"command": command},
            toolResult={"type": "Bash", "command": command, "exit_code": code},
            **tool,
        )

    def test_session_reports_turn_tools_and_subagent(self) -> None:
        request = "Run the checks.\n\n```sh\nmake test\n```"
        self.ingest("SessionStart", SESSION, source="new")
        self.ingest("UserPromptSubmit", SESSION, promptId=TURN, prompt=request)
        self.assertEqual(
            self.shell(SESSION, "call-0\nfc_0", "ls -la", 0).event, "tool_done"
        )
        self.assertEqual(
            self.shell(SESSION, "call-1\nfc_1", "false", 1).event, "tool_error"
        )
        start = self.ingest(
            "SubagentStart",
            SESSION,
            promptId=TURN,
            subagentId=CHILD,
            subagentType="general-purpose",
            description="Read a.txt contents",
        )
        self.assertEqual((start.session, start.parent), (CHILD, SESSION))
        child_fields = {"subagentType": "general-purpose"}
        self.ingest(
            "UserPromptSubmit",
            CHILD,
            promptId=CHILD_TURN,
            prompt="Read a.txt",
            **child_fields,
        )
        read = {
            "toolName": "read_file",
            "toolUseId": "call-2",
            "toolInput": {"target_file": "a.txt"},
        }
        self.ingest("PreToolUse", CHILD, **read, **child_fields)
        self.ingest(
            "PostToolUse",
            CHILD,
            **read,
            toolResult={"type": "ReadFile"},
            **child_fields,
        )
        stop = self.ingest(
            "SubagentStop",
            CHILD,
            promptId=CHILD_TURN,
            subagentId=CHILD,
            lastAssistantMessage="hi",
            **child_fields,
        )
        self.assertEqual(
            (stop.event, stop.outcome, stop.parent), ("subagent_done", "success", None)
        )
        self.ingest("SessionEnd", CHILD, reason="shutdown", **child_fields)
        report = "`a.txt` contains: hi"
        done = self.ingest(
            "Stop",
            SESSION,
            promptId=TURN,
            reason="end_turn",
            lastAssistantMessage=report,
            backgroundTasks=[],
        )
        self.assertEqual(
            (done.event, done.outcome, done.turn), ("turn_done", "success", TURN)
        )
        main = SessionIdentity(source=SessionSource.GROK, native_id=SESSION)
        child = SessionIdentity(source=SessionSource.GROK, native_id=CHILD)
        self.assertEqual(set(self.sessions.by_id), {main, child})
        self.assertEqual(self.sessions.by_id[child].parent, main)
        session = self.sessions.by_id[main]
        self.assertEqual((session.turn, session.repo), (TURN, self.workspace))
        self.assertFalse(session.calls)
        reports = self.memory.narrative_reports((main,))
        intents = [
            item.payload.text
            for item in reports
            if isinstance(item.payload, IntentEvidence)
        ]
        progress = [
            item.payload.text
            for item in reports
            if isinstance(item.payload, ProgressEvidence)
        ]
        self.assertEqual(intents, [request])
        self.assertIn(report, progress)

    def test_parent_alias_merge_preserves_child_tool_routing(self) -> None:
        for packet in (
            {"event": "session_start", "session": "canonical"},
            {"event": "intent", "session": "temporary", "goal": "Parent task"},
            {
                "event": "subagent_start",
                "session": "child",
                "parent": "temporary",
                "parent_call": "spawn",
                "goal": "Child task",
            },
            {
                "event": "session_start",
                "session": "canonical",
                "aliases": ["temporary"],
            },
            {
                "event": "tool_start",
                "session": "temporary",
                "parent_call": "spawn",
                "call": "nested",
                "tool": "git status",
            },
        ):
            hook = require(normalize_hook({"source": "grok", **packet}))
            self.assertTrue(self.accept(hook))
        parent = SessionIdentity(source=SessionSource.GROK, native_id="canonical")
        child = SessionIdentity(source=SessionSource.GROK, native_id="child")
        self.assertEqual(tuple(self.sessions.by_id[child].calls), ("nested",))
        self.assertFalse(self.sessions.by_id[parent].calls)
        self.assertEqual(self.sessions.by_id[child].parent, parent)
