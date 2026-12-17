import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx2 as httpx

from pet_daemon.sources.linear import Linear
from pet_daemon.sources.tickets import TicketTracker
from pet_daemon.storage.tickets import TicketCache
from pet_daemon.work.models import SessionReport
from pet_daemon.work.tickets import Ticket, branch_keys, pr_keys, report_keys


class TicketTests(unittest.IsolatedAsyncioTestCase):
    async def test_shared_refresh_failure_and_forced_lookup(self) -> None:
        now = 100.0
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        ticket = Ticket(key="WM-807", title="Deal tools", url="https://example.org")
        provider = AsyncMock()
        provider.observe.side_effect = [
            ticket,
            TimeoutError(),
            ticket.model_copy(update={"title": "New title"}),
        ]
        cache = TicketCache(root / "tickets")
        targets = AsyncMock(return_value={"WM-807"})
        tracker = TicketTracker(provider, cache, targets, 1800, lambda: now)
        self.addAsyncCleanup(tracker.close)
        await asyncio.gather(tracker.lookup(ticket.key), tracker.lookup(ticket.key))
        await tracker.collect()
        provider.observe.assert_awaited_once_with(ticket.key)
        now += 1800
        await tracker.collect()
        failed = cache.get(ticket.key)
        assert (
            failed
            and failed.ticket == ticket
            and failed.error
            and failed.last_success_at == 100
        )
        updated = await tracker.lookup(ticket.key, force=True)
        assert updated and updated.ticket and updated.ticket.title == "New title"
        targets.return_value = set()
        now += 1800
        await tracker.collect()
        assert provider.observe.await_count == 3
        tracker.clear()
        assert not cache.get(ticket.key)

    async def test_linear_sends_only_key_and_reads_parent(self) -> None:
        issue = {
            "identifier": "WM-807",
            "title": "Deal tools",
            "url": "https://linear.app/issue/WM-807",
            "parent": {"identifier": "WM-700"},
        }
        response = httpx.Response(
            200,
            json={"data": {"issue": issue}},
            request=httpx.Request("POST", "https://api.linear.app/graphql"),
        )
        with (
            patch("pet_daemon.sources.linear.read_key", return_value="fake"),
            patch.object(
                httpx.AsyncClient, "post", new_callable=AsyncMock, return_value=response
            ) as post,
        ):
            ticket = await Linear(Path("unused")).observe("WM-807")
            assert ticket.parent == "WM-700"
            assert post.await_args is not None
            assert post.await_args.kwargs["json"]["variables"] == {"id": "WM-807"}

    def test_key_sources_and_legacy_report(self) -> None:
        report = SessionReport.model_validate(
            {
                "agent_rc": {"session_id": "id", "zmx_id": "1", "work_id": "WM-807"},
                "context": {"branch": "fix/wm-811"},
                "observed_at": 1,
                "payload": {
                    "type": "IntentEvidence",
                    "session": {"source": "claude", "native_id": "thread"},
                    "text": "gpt-5 claude-4 WM-802 https://linear.app/org/issue/wm-803",
                },
            }
        )
        assert list(report_keys(report)) == ["WM-802", "WM-803", "WM-807", "WM-811"]
        assert list(pr_keys("Deal updates [WM-8070]")) == ["WM-8070"]
        assert list(branch_keys("fix/gpt-5")) == []
