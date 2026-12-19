import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

from pet_daemon.cli.hook import update
from pet_daemon.desktop import Desktop, DesktopConfig
from pet_daemon.runtime import HookEvent
from pet_daemon.sessions.resolver import Reply, SessionConfig
from pet_daemon.sessions.tracking import AgentSession


class DesktopTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.sent: list[dict[str, object]] = []
        self.client = AsyncMock()
        self.client.complete.return_value = {
            "body": "May I publish the repo?",
            "needs_input": True,
        }
        self.desktop = Desktop(
            DesktopConfig(),
            SessionConfig(command=("unused",)),
            self.client,
            Mock(return_value={}),
            Mock(side_effect=self.emit),
        )
        self.lookup = AsyncMock(
            side_effect=[Reply(title="Caliper"), Reply(title="Caliper"), Reply()]
        )
        self.enterContext(patch.object(self.desktop.resolver, "ask", self.lookup))
        self.enterContext(patch("pet_daemon.desktop.asyncio.sleep", new=AsyncMock()))
        self.addAsyncCleanup(self.desktop.close)
        self.session = AgentSession(self.hook().subject, 0, 0, goal="Check release")

    def hook(self, event: str = "turn_done", **fields: object) -> HookEvent:
        return HookEvent.model_validate(
            dict(
                source="codex",
                session="thread",
                event=event,
                progress="Review passed",
                binding={"session_id": "id", "instance_id": "instance"},
                **fields,
            )
        )

    def emit(self, packet: dict[str, dict[str, object]]) -> bool:
        alert = packet["desktop"]
        self.sent.append(alert)
        self.desktop.receive({"id": alert["id"], "status": "accepted"})
        return True

    async def drain(self) -> None:
        await asyncio.gather(*self.desktop.tasks, return_exceptions=True)

    async def test_summary_then_seen(self) -> None:
        self.desktop.ingest(self.hook(), self.session)
        self.desktop.ingest(self.hook(), self.session)
        await self.drain()
        posted, removed = self.sent
        self.assertEqual(posted["body"], "May I publish the repo?")
        self.assertEqual(posted["title"], "Caliper · Needs your input")
        self.assertEqual(posted["sound"], "Ping")
        self.assertTrue(removed["remove"])
        self.assertEqual(removed["id"], posted["id"])

    async def test_timeout(self) -> None:
        self.client.complete.side_effect = TimeoutError
        self.desktop.ingest(self.hook("turn_error"), self.session)
        await self.drain()
        self.assertEqual(self.sent[0]["sound"], "Glass")
        self.assertEqual(self.sent[0]["body"], "Review passed")

    async def test_seen_during_summary(self) -> None:
        self.lookup.side_effect = [Reply(title="Caliper"), Reply()]
        self.desktop.ingest(self.hook(), self.session)
        await self.drain()
        self.assertFalse(self.sent)

    async def test_answered_permission(self) -> None:
        self.desktop.ingest(
            self.hook("waiting", waiting_kind="permission", call="one"), self.session
        )
        self.desktop.ingest(self.hook("tool_done", call="one"), self.session)
        await self.drain()
        self.assertFalse(self.sent)

    async def test_async_question_survives_return(self) -> None:
        packet = update(
            "codex",
            "PreToolUse",
            {
                "session_id": "thread",
                "tool_name": "request_user_input_async",
                "tool_input": {"questions": [{"title": "Which one?"}]},
                "binding": {"session_id": "id", "instance_id": "instance"},
            },
        )
        self.desktop.ingest(HookEvent.model_validate(packet), self.session)
        self.desktop.ingest(self.hook("tool_done"), self.session)
        await self.drain()
        self.assertEqual(self.sent[0]["body"], "Which one?")
        self.assertEqual(self.sent[0]["sound"], "Tink")
        self.client.complete.assert_not_called()

    async def test_rejected_delivery_retries_same_request(self) -> None:
        def acknowledge(packet: dict[str, dict[str, object]]) -> bool:
            alert = packet["desktop"]
            self.sent.append(alert)
            self.desktop.receive(
                {
                    "id": alert["id"],
                    "status": "failed" if len(self.sent) == 1 else "accepted",
                }
            )
            return True

        self.lookup.side_effect = [Reply(title="Caliper")] * 3 + [Reply()]
        self.desktop.emit = Mock(side_effect=acknowledge)
        self.desktop.ingest(self.hook(), self.session)
        await self.drain()
        first, retry, clear = self.sent
        self.assertEqual(first, retry)
        self.assertTrue(clear["remove"])

    async def test_new_turn_supersedes_summary(self) -> None:
        started = asyncio.Event()

        async def slow(*args: object, **kwargs: object) -> None:
            started.set()
            await asyncio.Event().wait()

        self.client.complete.side_effect = slow
        self.desktop.ingest(self.hook(), self.session)
        await started.wait()
        self.desktop.ingest(self.hook("intent"), self.session)
        await self.drain()
        self.assertFalse(self.sent)

    async def test_harness_stops_across_rapid_turns(self) -> None:
        self.lookup.side_effect = [
            Reply(title="Release"),
            Reply(title="Release"),
            Reply(),
        ] * 3
        for source in ("claude", "codex", "grok"):
            packet = update(
                source,
                "Stop",
                {
                    "session_id": "thread",
                    "reason": "end_turn",
                    "last_assistant_message": "Ready",
                    "binding": {"session_id": "id", "instance_id": "instance"},
                },
            )
            hook = HookEvent.model_validate(packet)
            self.desktop.ingest(hook, AgentSession(hook.subject, 0, 0))
            await self.drain()
        self.assertEqual(len({a["id"] for a in self.sent if not a["remove"]}), 3)

    async def test_dispatch_click_only_for_active_alert(self) -> None:
        focused = asyncio.Event()

        async def respond(**fields: str) -> Reply:
            if fields["operation"] == "focus":
                self.assertEqual(fields["instance_id"], "instance")
                focused.set()
                return Reply()
            if self.sent:
                await focused.wait()
                return Reply()
            return Reply(title="Caliper")

        self.lookup.side_effect = respond

        def click(packet: dict[str, dict[str, object]]) -> bool:
            self.emit(packet)
            if not packet["desktop"]["remove"]:
                self.desktop.receive(
                    {"id": packet["desktop"]["id"], "status": "activated"}
                )
            return True

        self.desktop.emit = Mock(side_effect=click)
        self.desktop.ingest(self.hook(), self.session)
        await asyncio.wait_for(self.drain(), 2)
        self.assertTrue(focused.is_set())

    async def test_transient_lookup_failure_preserves_binding(self) -> None:
        self.lookup.side_effect = [
            Reply(error="unavailable"),
            Reply(title="Caliper"),
            Reply(title="Caliper"),
            Reply(),
        ]
        self.desktop.ingest(self.hook(), self.session)
        await self.drain()
        self.assertEqual(self.lookup.call_args_list[0], self.lookup.call_args_list[1])
        self.assertEqual(self.sent[0]["sound"], "Ping")
