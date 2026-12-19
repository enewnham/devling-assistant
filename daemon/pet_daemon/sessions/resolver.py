"""Resolve terminal bindings through a local JSON-lines command."""

import asyncio
import json
from contextlib import suppress

from pydantic import BaseModel, Field

from ..domain import SessionSource
from ..identity import SessionBinding, SessionIdentity, WorkAssignment
from ..logging import get_logger
from ..runtime import HookEvent

log = get_logger("pet-daemon")


class SessionConfig(BaseModel, extra="forbid"):
    command: tuple[str, ...] = Field(min_length=1)
    timeout_seconds: float = Field(default=1, gt=0, allow_inf_nan=False)


class Facts(BaseModel):
    binding: SessionBinding | None = None
    assignment: WorkAssignment | None = None


class LiveSession(Facts):
    harness: SessionSource
    session: str
    terminal: str
    needs_name: bool

    @property
    def subject(self) -> SessionIdentity:
        return SessionIdentity(source=self.harness, native_id=self.session)


class Reply(Facts):
    title: str | None = None
    sessions: tuple[LiveSession, ...] = ()
    error: str | None = None


class Resolver:
    def __init__(self, config: SessionConfig) -> None:
        self.config = config
        self.process: asyncio.subprocess.Process | None = None
        self.lock = asyncio.Lock()

    async def ask(self, **fields: str) -> Reply:
        async with self.lock:
            try:
                async with asyncio.timeout(self.config.timeout_seconds):
                    if self.process is None:
                        self.process = await asyncio.create_subprocess_exec(
                            *self.config.command,
                            stdin=asyncio.subprocess.PIPE,
                            stdout=asyncio.subprocess.PIPE,
                            stderr=asyncio.subprocess.DEVNULL,
                            env={"PATH": "/usr/bin:/bin:/usr/sbin:/sbin"},
                            limit=1048576,
                        )
                    reader, writer = self.process.stdout, self.process.stdin
                    assert reader and writer
                    writer.write(json.dumps(fields).encode() + b"\n")
                    await writer.drain()
                    reply = Reply.model_validate_json(await reader.readline())
                    if reply.error:
                        log.warning("sessions.unavailable")
                    return reply
            except (OSError, ValueError) as error:
                log.warning(
                    "sessions.failed",
                    operation=fields["operation"],
                    error=type(error).__name__,
                )
                await self.close()
                return Reply(error="unavailable")
            except asyncio.CancelledError:
                await self.close()
                raise

    async def resolve(self, hook: HookEvent) -> None:
        facts = (
            await self.ask(
                operation="resolve",
                harness=hook.source,
                session=hook.session,
                terminal=hook.terminal,
            )
            if hook.terminal and not hook.parent
            else Facts()
        )
        hook.binding = facts.binding
        hook.assignment = facts.assignment

    async def close(self) -> None:
        if process := self.process:
            self.process = None
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()
