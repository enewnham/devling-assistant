import asyncio
import time
from collections.abc import Callable, Iterable

from ..domain import ProcessStatus
from ..runtime import ProcessIdentity
from .process_table import read_process


def process_identity(pid: int) -> ProcessIdentity | None:
    try:
        record = read_process(pid)
    except OSError:
        return None
    if record is None or record.is_zombie:
        return None
    return ProcessIdentity(pid=record.pid, started=record.started)


def probe(identity: ProcessIdentity) -> ProcessStatus:
    try:
        record = read_process(identity.pid)
    except PermissionError:
        return ProcessStatus.REPLACED
    except OSError:
        return ProcessStatus.UNKNOWN
    if record is None or record.is_zombie:
        return ProcessStatus.EXITED
    return (
        ProcessStatus.ALIVE
        if record.started == identity.started
        else ProcessStatus.REPLACED
    )


class ProcessTracker:
    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        interval: float = 10,
        concurrency: int = 4,
        probe_process: Callable[[ProcessIdentity], ProcessStatus] | None = None,
    ) -> None:
        self.clock = clock
        self.interval = interval
        self.semaphore = asyncio.Semaphore(concurrency)
        self.checked: dict[ProcessIdentity, float] = {}
        self.probe_process = probe_process

    def has_due(self, identities: set[ProcessIdentity]) -> bool:
        now = self.clock()
        for retired in self.checked.keys() - identities:
            del self.checked[retired]
        return any(
            now - self.checked.get(owner, float("-inf")) >= self.interval
            for owner in identities
        )

    async def refresh(
        self, identities: Iterable[ProcessIdentity]
    ) -> dict[ProcessIdentity, ProcessStatus]:
        identities = set(identities)
        self.checked = {
            identity: at
            for identity, at in self.checked.items()
            if identity in identities
        }
        due = [
            identity
            for identity in identities
            if self.clock() - self.checked.get(identity, float("-inf")) >= self.interval
        ]

        async def check(
            identity: ProcessIdentity,
        ) -> tuple[ProcessIdentity, ProcessStatus]:
            async with self.semaphore:
                probe_process = self.probe_process or probe
                status = await asyncio.to_thread(probe_process, identity)
            self.checked[identity] = self.clock()
            return identity, status

        return dict(await asyncio.gather(*(check(identity) for identity in due)))
