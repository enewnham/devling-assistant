import asyncio
import errno
import json
import os
import random
import signal
import socket
import stat
import time
import uuid
from collections.abc import Callable, Mapping
from contextlib import AsyncExitStack, ExitStack
from typing import Never, cast

from anthropic import AsyncAnthropic

from .application import Application
from .attention.selection import Attention
from .behavior.controller import Behavior
from .behavior.sprites import Pack
from .commentary import AnthropicModelClient, Cognition
from .config import Config
from .desktop import Desktop
from .domain import ProcessStatus, WaitingKind
from .logging import get_logger
from .mcp.sessions import SessionPublisher
from .notifications import Notifications
from .runtime import HookEvent, RandomSource
from .sessions.naming import RenameRequest, SessionNaming, session_ticket_keys
from .sessions.processes import ProcessTracker
from .sessions.reactions import SessionReactions
from .sessions.resolver import Resolver
from .sessions.tracking import Sessions
from .sources import RepositoryTracker
from .sources.hooks import normalize_hook
from .sources.linear import Linear
from .sources.tickets import TicketTracker
from .storage import Memory
from .storage.tickets import TicketCache
from .storage.workstream_marks import MarkStore, thread_id
from .transport import MAX_DATAGRAM_BYTES, SOCKET_BUFFER_BYTES
from .work.observations import RepositoryObservation
from .work.tickets import assignment_keys

log = get_logger("pet-daemon")


def reject_constant(value: str) -> Never:
    raise ValueError(f"Invalid JSON constant: {value}")


def bind_socket(path: str) -> tuple[socket.socket, tuple[int, int]]:
    try:
        existing = os.lstat(path)
    except FileNotFoundError:
        existing = None
    if existing:
        if not stat.S_ISSOCK(existing.st_mode) or existing.st_uid != os.getuid():
            raise ValueError(
                "Refusing to replace a non-socket or another user's socket"
            )
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as probe:
            try:
                probe.connect(path)
            except OSError as error:
                if error.errno not in (errno.ECONNREFUSED, errno.ENOENT):
                    raise
            else:
                raise ValueError(f"A daemon is already listening at {path}")
        os.unlink(path)
    receiver = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    with ExitStack() as cleanup:
        cleanup.callback(receiver.close)
        receiver.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, SOCKET_BUFFER_BYTES)
        receiver.setblocking(False)
        receiver.bind(path)
        metadata = os.lstat(path)
        identity = metadata.st_dev, metadata.st_ino
        cleanup.callback(unlink_owned, path, identity)
        os.chmod(path, 0o600)
        cleanup.pop_all()
        return receiver, identity


def unlink_owned(path: str, identity: tuple[int, int]) -> None:
    try:
        current = os.lstat(path)
        if (current.st_dev, current.st_ino) == identity:
            os.unlink(path)
    except FileNotFoundError:
        pass


class Receiver(asyncio.DatagramProtocol):
    def __init__(self, daemon: Daemon) -> None:
        self.daemon = daemon

    def datagram_received(
        self, data: bytes, addr: tuple[str, int] | str | None
    ) -> None:
        self.daemon.receive(data)

    def error_received(self, exc: Exception) -> None:
        log.error("hook.socket_failed", error=str(exc), exc_info=exc)


class Daemon:
    def __init__(
        self,
        config: Config,
        client: AsyncAnthropic,
        clock: Callable[[], float] = time.monotonic,
        rng: RandomSource | None = None,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self.resolver = Resolver(config.sessions) if config.sessions else None
        self.hooks: asyncio.Queue[HookEvent] = asyncio.Queue()
        self.config = config
        self.clock = clock
        self.wall_clock = wall_clock
        self.rng = rng or random.Random()
        self.pack = Pack(config.pet_dir)
        self.workstream_marks = MarkStore(config.memory_file, self.pack.pet, wall_clock)
        sessions = Sessions(
            clock,
            config.stale_seconds,
            config.completed_retention_seconds,
            config.activity_fresh_seconds,
            wall_clock=wall_clock,
        )
        reactions = SessionReactions()
        attention = Attention(config, clock, self.rng, wall_clock=wall_clock)
        processes = ProcessTracker(clock=clock, interval=config.process_probe_seconds)
        behavior = Behavior(self.pack, config.behavior, clock, self.rng, self.emit)
        memory = Memory(
            config.memory_file,
            self.pack.pet,
            wall_clock,
            config.memory_retention_days,
            config.memory_max_events,
            speech_history_seconds=config.speech_history_seconds,
        )
        with ExitStack() as cleanup:
            cleanup.callback(memory.close)
            cognition = Cognition(
                AnthropicModelClient(client), config, memory=memory, clock=wall_clock
            )
            self.naming = (
                SessionNaming(
                    config.naming,
                    memory,
                    cognition.client,
                    cognition.request,
                    clock=clock,
                )
                if config.naming is not None
                else None
            )
            if self.naming is not None:
                cognition.work_changed = self.naming.mark_work_changed
            repositories = RepositoryTracker(
                self.repository_observed,
                local_interval=config.repository_refresh_seconds,
                github_interval=config.github_refresh_seconds,
                checkpoints=memory.load_repositories(),
                targets=memory.collection_targets(),
            )
            self.tickets = None
            if config.tickets:
                cache = TicketCache(
                    config.memory_file.with_name(
                        config.memory_file.name + ".tickets.sqlite3"
                    )
                )
                cleanup.callback(cache.close)
                self.tickets = TicketTracker(
                    Linear(config.tickets.key_file),
                    cache,
                    self.ticket_targets,
                    config.tickets.refresh_seconds,
                    wall_clock,
                )
                if self.naming:
                    self.naming.tickets = self.tickets
            self.application = Application(
                config,
                sessions=sessions,
                reactions=reactions,
                attention=attention,
                behavior=behavior,
                cognition=cognition,
                providers=(repositories, self.tickets)
                if self.tickets
                else (repositories,),
                processes=processes,
                memory=memory,
                emit=self.emit,
                clock=clock,
                rng=self.rng,
                checkout_target=lambda path, refresh: repositories.track_checkout(
                    path, refresh=refresh
                ),
                reconcile_work=lambda: repositories.reconcile_targets(
                    memory.collection_targets()
                ),
            )
            self.session_publisher = SessionPublisher(
                config.memory_file, self.pack.pet, clock, wall_clock
            )
            self.wakeup = asyncio.Event()
            self.sender: socket.socket | None = None
            self.child: asyncio.subprocess.Process | None = None
            self.loop_task: asyncio.Task[None] | None = None
            self.stopping = asyncio.Event()
            self.notifications = (
                Notifications(
                    config.notify,
                    config.memory_file.with_name("pet-notify.sqlite3"),
                    wall_clock,
                    mark_lookup=self.notification_marks,
                    permission_pending=self.is_permission_pending,
                )
                if config.notify is not None
                else None
            )
            self.desktop = (
                Desktop(
                    config.desktop_notifications,
                    config.sessions,
                    cognition.client,
                    cognition.request,
                    self.emit,
                )
                if config.desktop_notifications and config.sessions
                else None
            )
            self._cleanup = AsyncExitStack()
            self._cleanup.callback(memory.close)
            cleanup.pop_all()
        self._cleanup.callback(self.session_publisher.close)
        self._cleanup.push_async_callback(self.application.close)
        if self.naming is not None:
            self._cleanup.push_async_callback(self.naming.close)
        if self.notifications is not None:
            self._cleanup.push_async_callback(self.notifications.close)

    async def start(self) -> None:
        try:
            await self._start()
        except BaseException:
            await self.close()
            raise

    async def _start(self) -> None:
        receiver, identity = bind_socket(self.config.daemon_socket)
        self._cleanup.callback(unlink_owned, self.config.daemon_socket, identity)
        try:
            transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
                lambda: Receiver(self), sock=receiver
            )
        except BaseException:
            receiver.close()
            raise
        self._cleanup.push_async_callback(asyncio.sleep, 0)
        self._cleanup.callback(transport.close)
        self.sender = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self._cleanup.callback(self.sender.close)
        self.sender.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 131072)
        self.sender.setblocking(False)
        if self.desktop:
            self._cleanup.push_async_callback(self.desktop.close)
        if self.notifications is not None:
            self.notifications.schedule()
        if self.resolver:
            self._cleanup.push_async_callback(self.resolver.close)
            worker = asyncio.create_task(self.consume_hooks(self.resolver))
            self._cleanup.push_async_callback(self.stop_hooks, worker)
            if self.naming:
                inventory = await self.resolver.ask(operation="list")
                for live in inventory.sessions:
                    self.naming.resume(live)
        self.loop_task = asyncio.create_task(self.loop())
        self._cleanup.push_async_callback(self._stop_loop, self.loop_task)
        log.debug(
            "daemon.started",
            detail="payload",
            config=self.config.model_dump(),
            pet=self.pack.pet,
            clips={key: clip.model_dump() for key, clip in self.pack.clips.items()},
            next_observation=self.application.attention.next_observation,
        )
        log.info(
            "daemon.listening",
            socket=self.config.daemon_socket,
            pet=self.pack.pet,
            model=self.config.model,
            stale_seconds=self.config.stale_seconds,
            retention_seconds=self.config.completed_retention_seconds,
        )

    def emit(self, packet: Mapping[str, object]) -> bool:
        if self.sender is None:
            return False
        try:
            data = json.dumps(
                packet, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            ).encode()
            self.sender.sendto(data, self.config.overlay_socket)
            if "delivery_id" in packet:
                self.wakeup.set()
            if "desktop" not in packet:
                log.debug("renderer.command", detail="payload", packet=packet)
            return True
        except (OSError, ValueError) as error:
            log.exception(
                "renderer.delivery_failed", fields=list(packet), error=str(error)
            )
            return False

    def receive(self, data: bytes) -> None:
        if not data:
            return
        if len(data) > MAX_DATAGRAM_BYTES:
            log.warning("input.rejected", reason="message_too_large", bytes=len(data))
            return
        try:
            packet = json.loads(data.decode("utf-8"), parse_constant=reject_constant)
        except (ValueError, UnicodeError) as error:
            log.debug("input.rejected", error=str(error))
            return
        if not isinstance(packet, dict):
            return
        if packet.get("kind") == "event":
            hook = normalize_hook(packet)
            if hook is not None:
                if self.resolver:
                    self.hooks.put_nowait(hook)
                else:
                    self.ingest_hook(hook)
        elif packet.get("kind") == "desktop_test":
            sound = packet.get("sound")
            if sound in ("Ping", "Glass", "Tink", "Pop", "silent"):
                self.emit(
                    {
                        "desktop": {
                            "id": uuid.uuid4().hex,
                            "session": "preview",
                            "title": f"Caliper · Needs your input · {sound}",
                            "body": "Can Claude open draft PRs? Who should create the Plotline embed repo?",
                            "sound": sound,
                            "remove": False,
                        }
                    }
                )
        elif packet.get("kind") == "desktop_ready":
            if self.desktop:
                self.desktop.ready()
        elif packet.get("kind") == "desktop":
            if self.desktop:
                self.desktop.receive(packet)
            log.info(
                "desktop.result", status=packet.get("status"), identity=packet.get("id")
            )
        elif packet.get("kind") == "rename_session":
            request = RenameRequest.parse(packet)
            if request is None or self.naming is None:
                log.warning(
                    "naming.request_rejected", configured=self.naming is not None
                )
                return
            self.naming.request_name(request)
        else:
            self.application.receive(packet)
        self.wakeup.set()

    async def stop_hooks(self, worker: asyncio.Task[None]) -> None:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)

    async def consume_hooks(self, resolver: Resolver) -> None:
        while True:
            hook = await self.hooks.get()
            try:
                await resolver.resolve(hook)
                self.ingest_hook(hook)
                self.wakeup.set()
            except Exception:
                log.exception("hook.ingestion_failed")

    def ingest_hook(self, hook: HookEvent) -> None:
        accepted = self.application.ingest_hook(hook)
        if accepted and self.desktop:
            self.desktop.ingest(hook, self.application.sessions.by_id[accepted.session])
        if self.tickets and hook.event == "intent":
            self.tickets.invalidate_targets()
        if self.naming:
            self.naming.ingest(hook)
        if self.notifications:
            self.notifications.ingest(hook)
            self.notifications.schedule()

    async def loop(self) -> None:
        commentary: asyncio.Task[None] | None = None
        while True:
            self.wakeup.clear()
            self.application.tick()
            self.publish_sessions()
            if self.application.task is not commentary:
                commentary = self.application.task
                if commentary is not None:
                    commentary.add_done_callback(lambda _: self.wakeup.set())
            deadline = min(
                self.session_publisher.next_publish_at, self.application.next_deadline()
            )
            try:
                async with asyncio.timeout(max(0, deadline - self.clock())):
                    await self.wakeup.wait()
            except TimeoutError:
                pass

    async def ticket_targets(self) -> set[str]:
        keys: set[str] = set()
        sessions = {
            identity
            for identity, status in self.application.sessions.by_id.items()
            if not status.retired
            and (status.active or status.presence == ProcessStatus.ALIVE)
        }
        if self.resolver:
            inventory = await self.resolver.ask(operation="list")
            for live in inventory.sessions:
                sessions.add(live.subject)
                keys.update(assignment_keys(live.assignment))
        for session in sessions:
            keys.update(session_ticket_keys(self.application.memory, session))
        return keys

    def repository_observed(self, observation: RepositoryObservation) -> None:
        self.application.ingest(observation)
        self.wakeup.set()

    def notification_marks(self, hook: HookEvent) -> dict[str, object]:
        checkout = (
            self.application.memory._work_repository.get_checkout(
                hook.repo, enclosing=True
            )
            if hook.repo
            else None
        )
        key = checkout.worktree if checkout else hook.repo
        if not key:
            identity = self.application.sessions.aliases.get(hook.subject, hook.subject)
            key = json.dumps(identity.model_dump(mode="json"), sort_keys=True)
        mark = self.workstream_marks.effective(thread_id(key))
        return cast(dict[str, object], mark.get("values", {}))

    def is_permission_pending(self, hook: HookEvent) -> bool:
        sessions = self.application.sessions
        identity = sessions.aliases.get(hook.subject, hook.subject)
        session = sessions.by_id.get(identity)
        return bool(
            session is not None
            and not session.finished
            and session.waiting
            and session.waiting_kind
            in (WaitingKind.PERMISSION, WaitingKind.PERMISSION_CHECK)
            and session.waiting_call == hook.call
            and (hook.turn is None or session.turn == hook.turn)
        )

    def publish_sessions(self) -> None:
        if not self.session_publisher.is_due():
            return
        try:
            self.session_publisher.publish(
                self.application.sessions.activity().sessions,
                suspended=self.application.suspended,
            )
        except OSError as error:
            log.exception("mcp.sessions_publish_failed", error=str(error))

    async def _stop_loop(self, task: asyncio.Task[None]) -> None:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def _stop_renderer(self) -> None:
        if self.child and self.child.returncode is None:
            self.child.terminate()
            try:
                await asyncio.wait_for(self.child.wait(), timeout=2)
            except TimeoutError:
                self.child.kill()
                await self.child.wait()

    async def close(self) -> None:
        try:
            log.info(
                "daemon.stopping",
                snapshot=self.application.sessions.activity().model_dump(),
                sessions=len(self.application.sessions.by_id),
            )
        finally:
            self.sender = None
            await self._cleanup.aclose()

    async def run(self) -> None:
        with ExitStack() as signals:
            try:
                await self._run(signals)
            finally:
                await self.close()

    async def _run(self, signals: ExitStack) -> None:
        if not self.config.overlay_binary.is_file() or not os.access(
            self.config.overlay_binary, os.X_OK
        ):
            raise ValueError(
                "Build the renderer with make build before starting the daemon"
            )
        loop = asyncio.get_running_loop()
        for number in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(number, self.stopping.set)
            signals.callback(loop.remove_signal_handler, number)
        child_wait = stop_wait = None
        try:
            self._cleanup.push_async_callback(self._stop_renderer)
            await self._start()
            self.child = await asyncio.create_subprocess_exec(
                str(self.config.overlay_binary),
                "--assets",
                str(self.pack.directory),
                "--socket",
                self.config.overlay_socket,
                "--daemon-socket",
                self.config.daemon_socket,
                "--pointer-radius",
                str(self.config.behavior.pointer_radius),
            )
            child_wait = asyncio.create_task(self.child.wait())
            stop_wait = asyncio.create_task(self.stopping.wait())
            loop_task = self.loop_task
            assert loop_task is not None
            finished, _ = await asyncio.wait(
                (child_wait, stop_wait, loop_task),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if loop_task in finished:
                loop_task.result()
            if child_wait in finished and child_wait.result() != 0:
                raise RuntimeError(f"Renderer exited with status {child_wait.result()}")
        finally:
            for task in (child_wait, stop_wait):
                if task and not task.done():
                    task.cancel()
            await asyncio.gather(
                *(task for task in (child_wait, stop_wait) if task),
                return_exceptions=True,
            )
