"""Resolve session facts through a local JSON-lines command."""

import asyncio
import json
import socket
import time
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
    needs_name: bool

    @property
    def subject(self) -> SessionIdentity:
        return SessionIdentity(source=self.harness, native_id=self.session)


class Reply(Facts):
    title: str | None = None
    sessions: tuple[LiveSession, ...] = ()
    error: str | None = None


def exchange(channel: socket.socket, request: bytes, timeout: float) -> Reply:
    deadline = time.monotonic() + timeout
    channel.settimeout(timeout)
    channel.sendall(request)
    response = bytearray()
    while not response.endswith(b"\n"):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        channel.settimeout(remaining)
        chunk = channel.recv(65536)
        if not chunk or len(response) + len(chunk) > 1048576:
            raise ValueError("Expected a complete session reply within 1 MiB")
        response.extend(chunk)
    return Reply.model_validate_json(response)


class Resolver:
    def __init__(self, config: SessionConfig) -> None:
        self.config = config
        self.process: asyncio.subprocess.Process | None = None
        self.channel: socket.socket | None = None
        self.lock = asyncio.Lock()

    async def start(self) -> None:
        self.channel, child = socket.socketpair()
        with child:
            self.process = await asyncio.create_subprocess_exec(
                *self.config.command,
                stdin=child.fileno(),
                stdout=child.fileno(),
                stderr=asyncio.subprocess.DEVNULL,
                env={"PATH": "/usr/bin:/bin:/usr/sbin:/sbin"},
            )

    async def ask(self, **fields: str) -> Reply:
        async with self.lock:
            try:
                if self.process is None:
                    async with asyncio.timeout(self.config.timeout_seconds):
                        await self.start()
                assert self.channel is not None
                request = json.dumps(fields).encode() + b"\n"
                # Measure the command's response time independently of daemon event loop delays.
                reply = await asyncio.to_thread(
                    exchange, self.channel, request, self.config.timeout_seconds
                )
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
            )
            if not hook.parent
            else Facts()
        )
        hook.binding = facts.binding
        hook.assignment = facts.assignment

    async def close(self) -> None:
        if channel := self.channel:
            self.channel = None
            channel.close()
        if process := self.process:
            self.process = None
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()
