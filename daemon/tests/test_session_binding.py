import asyncio
import sys
import tempfile
import time
import unittest
from pathlib import Path

from pet_daemon.mcp.server import WorkContext
from pet_daemon.mcp.work import group_threads, thread_summary
from pet_daemon.runtime import HookEvent
from pet_daemon.sessions.resolver import Resolver, SessionConfig
from pet_daemon.sessions.tracking import Sessions
from pet_daemon.storage import Memory


class LocalSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.memory = root / "memory.db"
        self.hook = HookEvent.model_validate(
            {
                "source": "claude",
                "session": "thread",
                "repo": "/fixture/root",
                "event": "intent",
                "goal": "Fix actors",
                "binding": {"session_id": "local", "instance_id": "55:10"},
                "assignment": {
                    "work_id": "WM-695",
                    "ticket": "WM-715",
                    "pr": "org/backend#7",
                    "branch": "actors",
                },
                "branch": "dates",
            }
        )

    def test_root_report_keeps_the_observed_branch_and_separate_assignment(
        self,
    ) -> None:
        sessions = Sessions(lambda: 1000.0)
        memory = Memory(self.memory, "fixture", clock=lambda: 1000)
        self.addCleanup(memory.close)
        result = sessions.apply(self.hook)
        assert result
        memory.work.record_session(result.observation)
        self.hook.assignment = None
        context = WorkContext(self.memory, "fixture", clock=lambda: 1000)
        with context.database() as db:
            reports = context.reports(db, 10)
        expected = {
            "work_id": "WM-695",
            "ticket": "WM-715",
            "pr": "org/backend#7",
            "branch": "actors",
        }
        self.assertEqual(reports[0].provenance["assignment"], expected)
        binding = {"session_id": "local", "instance_id": "55:10"}
        self.assertEqual(reports[0].provenance["binding"], binding)
        observed = reports[0].provenance["context"]
        assert isinstance(observed, dict)
        self.assertEqual(observed["branch"], "dates")
        self.assertEqual(observed["pull_request"], "")
        summary = thread_summary(group_threads(reports)[0], 10)
        self.assertEqual(
            summary["assignments"],
            [
                {
                    "session": reports[0].provenance["session"],
                    "binding": binding,
                    "assignment": expected,
                }
            ],
        )


class SessionContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_resolve_uses_only_conversation_identity(self) -> None:
        script = """
import json, sys
assert json.loads(input()) == {"operation":"resolve","harness":"claude","session":"thread"}
print('{"binding":{"session_id":"local","instance_id":"instance"},"assignment":{"branch":"fix"}}', flush=True)
"""
        resolver = Resolver(SessionConfig(command=(sys.executable, "-c", script)))
        self.addAsyncCleanup(resolver.close)
        hook = HookEvent(source="claude", session="thread", event="intent")
        await resolver.resolve(hook)
        assert hook.binding and hook.assignment
        self.assertEqual(hook.binding.session_id, "local")
        self.assertEqual(hook.assignment.branch, "fix")
        child = hook.model_copy(update={"parent": "parent"})
        await resolver.resolve(child)
        self.assertIsNone(child.binding)
        self.assertIsNone(child.assignment)

    async def test_ready_reply_survives_a_busy_daemon_loop(self) -> None:
        script = """import sys
for line in sys.stdin:
    print('{"title":"ready"}', flush=True)
"""
        resolver = Resolver(SessionConfig(command=(sys.executable, "-c", script)))
        self.addAsyncCleanup(resolver.close)
        assert (await resolver.ask(operation="desktop")).title == "ready"
        resolver.config.timeout_seconds = 0.1
        asyncio.get_running_loop().call_soon(time.sleep, 0.2)
        reply = await resolver.ask(operation="desktop")
        assert reply.title == "ready"

    async def test_silent_command_times_out_and_closes(self) -> None:
        resolver = Resolver(
            SessionConfig(
                command=(sys.executable, "-c", "import sys; sys.stdin.read()"),
                timeout_seconds=0.1,
            )
        )
        self.addAsyncCleanup(resolver.close)
        reply = await resolver.ask(operation="resolve")
        assert reply.error == "unavailable"
        assert resolver.process is None
