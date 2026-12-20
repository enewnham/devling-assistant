import asyncio
import unittest
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

from pet_daemon.cli.hook import update
from pet_daemon.desktop import Desktop, DesktopConfig
from pet_daemon.runtime import HookEvent
from pet_daemon.sessions.resolver import Reply, SessionConfig
from pet_daemon.sessions.tracking import AgentSession


class DesktopTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.log = self.enterContext(patch("pet_daemon.desktop.log"))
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
            side_effect=[Reply(title="Release"), Reply(title="Release"), Reply()]
        )
        self.enterContext(patch.object(self.desktop.resolver, "ask", self.lookup))
        self.enterContext(patch("pet_daemon.desktop.asyncio.sleep", new=AsyncMock()))
        self.addAsyncCleanup(self.desktop.close)
        self.session = AgentSession(self.hook().subject, 0, 0, goal="Check release")

    def outcome(self, event: str) -> dict[str, Any]:
        calls = self.log.info.call_args_list
        (row,) = [call.kwargs for call in calls if call.args == (event,)]
        self.assertEqual(row["session_id"], "id")
        self.assertEqual(row["harness"], "codex")
        self.assertNotIn("Review passed", str(calls))
        self.assertNotIn("Check release", str(calls))
        return row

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

    async def test_result_survives_next_intent(self) -> None:
        self.desktop.ingest(self.hook(), self.session)
        self.desktop.ingest(self.hook(), self.session)
        await self.drain()
        self.desktop.ingest(self.hook("intent"), self.session)
        (posted,) = self.sent
        self.assertEqual(posted["body"], "May I publish the repo?")
        self.assertEqual(posted["title"], "Release · Needs your input")
        self.assertEqual(posted["sound"], "Ping")
        self.assertFalse(posted["remove"])
        self.assertEqual(self.lookup.await_count, 2)
        shown = self.outcome("desktop.shown")
        self.assertEqual(shown["alert_id"], posted["id"])
        self.assertEqual(shown["content"], "summary")
        self.assertNotIn("May I publish", str(self.log.mock_calls))
        self.log.info.assert_called_once()

    async def test_timeout(self) -> None:
        self.client.complete.side_effect = TimeoutError
        self.desktop.ingest(self.hook("turn_error"), self.session)
        await self.drain()
        self.assertEqual(self.outcome("desktop.shown")["content"], "preview")
        self.assertEqual(self.sent[0]["sound"], "Glass")
        self.assertEqual(self.sent[0]["body"], "Review passed")

    async def test_seen_during_summary(self) -> None:
        self.lookup.side_effect = [Reply(title="Release"), Reply()]
        self.desktop.ingest(self.hook(), self.session)
        await self.drain()
        self.assertFalse(self.sent)
        self.assertEqual(self.outcome("desktop.skipped")["reason"], "ineligible")

    async def test_answered_permission(self) -> None:
        self.desktop.ingest(
            self.hook("waiting", waiting_kind="permission", call="one"), self.session
        )
        self.desktop.ingest(self.hook("tool_done", call="one"), self.session)
        await self.drain()
        self.assertFalse(self.sent)
        self.assertEqual(self.outcome("desktop.skipped")["reason"], "tool_done")
        self.log.info.assert_called_once()

    async def test_permission_withdrawn_when_tool_resumes(self) -> None:
        polling = asyncio.Event()

        async def lookup(**fields: str) -> Reply:
            if fields["operation"] == "pending":
                polling.set()
                await asyncio.Event().wait()
            return Reply(title="Release")

        self.lookup.side_effect = lookup
        self.desktop.ingest(
            self.hook("waiting", waiting_kind="permission", call="one"), self.session
        )
        await asyncio.wait_for(polling.wait(), 1)
        self.desktop.ingest(self.hook("tool_start", call="one"), self.session)
        await self.drain()
        withdrawn = self.outcome("desktop.withdrawn")
        self.assertEqual(withdrawn["reason"], "tool_start")
        self.assertEqual(
            withdrawn["alert_id"], self.outcome("desktop.shown")["alert_id"]
        )
        self.assertTrue(withdrawn["remove_sent"])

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
        shown = self.outcome("desktop.shown")
        self.assertEqual(shown["content"], "direct")
        withdrawn = self.outcome("desktop.withdrawn")
        self.assertEqual(withdrawn["reason"], "pending_check")
        self.assertEqual(withdrawn["kind"], "question")
        self.assertEqual(withdrawn["alert_id"], shown["alert_id"])
        self.assertEqual(
            withdrawn["alert_id"], self.lookup.call_args.kwargs["alert_id"]
        )
        self.assertGreaterEqual(withdrawn["elapsed_seconds"], 0)
        self.assertNotIn("Which one?", str(self.log.mock_calls))
        self.assertTrue(self.sent[1]["remove"])
        self.assertEqual(self.lookup.call_args.kwargs["operation"], "pending")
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

        self.lookup.side_effect = [Reply(title="Release")] * 3 + [Reply()]
        self.desktop.emit = Mock(side_effect=acknowledge)
        self.desktop.ingest(self.hook(), self.session)
        await self.drain()
        first, retry = self.sent
        self.assertEqual(first, retry)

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

    async def test_click_after_next_intent(self) -> None:
        self.desktop.ingest(self.hook(), self.session)
        await self.drain()
        self.desktop.ingest(self.hook("intent"), self.session)
        self.desktop.receive({"id": self.sent[0]["id"], "status": "activated"})
        await self.drain()
        self.assertEqual(self.lookup.call_args.kwargs["operation"], "focus")
        self.assertEqual(self.lookup.call_args.kwargs["instance_id"], "instance")

    async def test_transient_lookup_failure_preserves_binding(self) -> None:
        self.lookup.side_effect = [
            Reply(error="unavailable"),
            Reply(title="Release"),
            Reply(title="Release"),
            Reply(),
        ]
        self.desktop.ingest(self.hook(), self.session)
        await self.drain()
        self.assertEqual(self.lookup.call_args_list[0], self.lookup.call_args_list[1])
        self.assertEqual(self.sent[0]["sound"], "Ping")

    async def test_denied_permission_alert_is_never_shown_or_withdrawn(self) -> None:
        def deny(packet: dict[str, dict[str, object]]) -> bool:
            self.desktop.receive({"id": packet["desktop"]["id"], "status": "denied"})
            return True

        self.desktop.emit = Mock(side_effect=deny)
        self.desktop.ingest(
            self.hook("waiting", waiting_kind="permission"), self.session
        )
        await self.drain()
        self.assertEqual(self.lookup.await_count, 1)
        self.assertEqual(self.desktop.emit.call_count, 1)
        self.assertEqual(self.outcome("desktop.skipped")["reason"], "denied")
        self.log.info.assert_called_once()

    async def test_failed_prompt_leaves_previous_result_clickable(self) -> None:
        self.lookup.side_effect = None
        self.lookup.return_value = Reply(title="Review")
        self.desktop.ingest(self.hook(), self.session)
        await self.drain()
        (result,) = self.sent

        def fail(packet: dict[str, dict[str, object]]) -> bool:
            alert = packet["desktop"]
            self.sent.append(alert)
            self.desktop.receive({"id": alert["id"], "status": "failed"})
            return True

        self.desktop.emit = Mock(side_effect=fail)
        self.desktop.ingest(self.hook("waiting"), self.session)
        await self.drain()
        self.assertEqual(len(self.sent), 4)
        self.assertFalse(any(alert["remove"] for alert in self.sent))
        self.desktop.receive({"id": result["id"], "status": "activated"})
        await self.drain()
        self.lookup.assert_awaited_with(
            operation="focus",
            harness="codex",
            session="thread",
            session_id="id",
            instance_id="instance",
        )

    async def test_cancel_during_delivery_withdraws_only_the_outstanding_alert(
        self,
    ) -> None:
        sent = asyncio.Event()

        def post(packet: dict[str, dict[str, object]]) -> bool:
            self.sent.append(packet["desktop"])
            sent.set()
            return True

        self.desktop.emit = Mock(side_effect=post)
        self.desktop.ingest(self.hook("waiting"), self.session)
        await asyncio.wait_for(sent.wait(), 1)
        self.desktop.ingest(self.hook("intent"), self.session)
        await self.drain()
        posted, removed = self.sent
        self.assertTrue(removed["remove"])
        self.assertEqual(removed["id"], posted["id"])
        self.assertEqual((posted["harness"], posted["session"]), ("codex", "thread"))
