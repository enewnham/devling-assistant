import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Protocol

from ..logging import get_logger
from ..work.tickets import Ticket, TicketObservation

log = get_logger("pet-daemon")


class TicketProvider(Protocol):
    async def observe(self, key: str) -> Ticket: ...


class Cache(Protocol):
    def get(self, key: str) -> TicketObservation | None: ...
    def save(self, item: TicketObservation) -> None: ...
    def clear(self) -> None: ...
    def close(self) -> None: ...


class TicketTracker:
    def __init__(
        self,
        provider: TicketProvider,
        cache: Cache,
        targets: Callable[[], Awaitable[set[str]]],
        interval: float,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.provider = provider
        self.cache = cache
        self.targets = targets
        self.interval = interval
        self.clock = clock
        self.limit = asyncio.Semaphore(2)
        self.tasks: dict[str, asyncio.Task[TicketObservation]] = {}
        self.scan: asyncio.Task[None] | None = None
        self.next_scan = 0.0
        self.paused = False

    async def refresh(
        self, key: str, prior: TicketObservation | None
    ) -> TicketObservation:
        async with self.limit:
            try:
                async with asyncio.timeout(5):
                    ticket = await self.provider.observe(key)
                now = self.clock()
                item = TicketObservation(
                    key=key, ticket=ticket, checked_at=now, last_success_at=now
                )
            except (OSError, ValueError) as error:
                item = TicketObservation(
                    key=key,
                    ticket=prior.ticket if prior else None,
                    checked_at=self.clock(),
                    last_success_at=prior.last_success_at if prior else None,
                    error=type(error).__name__,
                )
                log.warning(
                    "ticket.refresh_failed",
                    key=key,
                    error=item.error,
                    last_success_at=item.last_success_at,
                )
            self.cache.save(item)
            return item

    async def lookup(self, key: str, force: bool = False) -> TicketObservation | None:
        prior = self.cache.get(key)
        if self.paused or (
            prior and not force and self.clock() - prior.checked_at < self.interval
        ):
            return prior
        if key not in self.tasks:
            task = asyncio.create_task(self.refresh(key, prior))
            self.tasks[key] = task
            task.add_done_callback(lambda _: self.tasks.pop(key, None))
        return await asyncio.shield(self.tasks[key])

    def invalidate_targets(self) -> None:
        self.next_scan = 0

    def tick(self) -> None:
        if (
            self.paused
            or self.clock() < self.next_scan
            or self.scan
            and not self.scan.done()
        ):
            return
        self.next_scan = self.clock() + min(30, self.interval)
        self.scan = asyncio.create_task(self.collect())

    async def collect(self) -> None:
        try:
            keys = await self.targets()
            await asyncio.gather(*(self.lookup(key) for key in sorted(keys)))
        except Exception as error:  # noqa: BLE001 - Isolate periodic collection failures.
            log.warning("ticket.collection_failed", error=type(error).__name__)

    def pause(self) -> None:
        self.paused = True
        if self.scan:
            self.scan.cancel()
        for task in self.tasks.values():
            task.cancel()

    def resume(self) -> None:
        self.paused = False
        self.next_scan = 0

    def clear(self) -> None:
        paused = self.paused
        self.pause()
        self.cache.clear()
        if not paused:
            self.resume()

    async def close(self) -> None:
        self.pause()
        await asyncio.gather(
            *self.tasks.values(),
            *([self.scan] if self.scan else []),
            return_exceptions=True,
        )
        self.cache.close()
