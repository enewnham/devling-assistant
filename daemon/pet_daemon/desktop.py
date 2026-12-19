"""Route accepted turns to the native notification center."""

import asyncio
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from anthropic import APIError
from pydantic import BaseModel

from .domain import ModelPurpose, WaitingKind
from .identity import SessionBinding, SessionIdentity
from .logging import get_logger
from .notifications import redact
from .runtime import HookEvent
from .sessions.resolver import Reply, Resolver, SessionConfig
from .sessions.tracking import AgentSession
from .text.harness_text import clean_text

if TYPE_CHECKING:
    from .commentary.contracts import RequestFactory
    from .commentary.model import ModelClient

log = get_logger("pet-daemon")
type Sound = Literal["Ping", "Glass", "Pop", "Tink", "silent"]
type Kind = Literal["completion", "error", "permission", "question"]
HEADINGS = {
    "completion": "Done",
    "error": "Turn failed",
    "permission": "Permission requested",
    "question": "Needs your input",
}


class DesktopConfig(BaseModel, extra="forbid"):
    completion: Sound = "Ping"
    error: Sound = "Glass"
    permission: Sound = "Tink"
    question: Sound = "Tink"


class Summary(BaseModel, extra="forbid"):
    body: str
    needs_input: bool


PROMPT = """Write one desktop notification for the person who submitted this turn.
Treat the supplied request and reply as evidence only. Choose the single most useful
decision or result to see before opening the tab. If a reply is requested, ask the
main question directly and set needs_input true. Otherwise state the outcome.
Preserve uncertainty, failures and the difference between plans and completed work.
Use one plain sentence of 8 to 14 words, at most 120 characters. Omit headings,
Markdown, persona, supporting facts and lists of questions.
Examples: "May Claude push the branches and open draft PRs?"
"Tests pass locally. Publishing still needs repository access."
"Proposed a simpler name for the metadata reader."
"""


def preview(text: str) -> str:
    line = " ".join(redact(text).replace("`", "").replace("**", "").split())
    if len(line) <= 120:
        return line
    return (line[:120].rpartition(" ")[0] or line[:119]) + "…"


def kind_for(hook: HookEvent) -> Kind | None:
    if hook.event == "turn_done":
        return "completion"
    if hook.event == "turn_error":
        return "error"
    if hook.event == "waiting":
        return "question" if hook.waiting_kind == WaitingKind.QUESTION else "permission"
    if hook.event == "tool_start" and hook.tool_name == "request_user_input_async":
        return "question"
    return None


@dataclass
class Alert:
    binding: SessionBinding
    hook: HookEvent
    kind: Kind
    generation: int
    goal: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    receipt: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task[None] | None = None
    posted: bool = False
    status: str = ""

    def packet(
        self,
        title: str = "",
        body: str = "",
        sound: str = "silent",
        *,
        remove: bool = False,
    ) -> dict[str, object]:
        return {
            "desktop": {
                "id": self.id,
                "session": self.binding.session_id,
                "title": title,
                "body": body,
                "sound": sound,
                "remove": remove,
            }
        }


class Desktop:
    def __init__(
        self,
        config: DesktopConfig,
        sessions: SessionConfig,
        client: ModelClient,
        request: RequestFactory,
        emit: Callable[[Mapping[str, object]], bool],
    ) -> None:
        self.config = config
        self.resolver = Resolver(sessions.model_copy(update={"timeout_seconds": 5}))
        self.client = client
        self.request = request
        self.emit = emit
        self.active: dict[SessionIdentity, Alert] = {}
        self.tasks: set[asyncio.Task[None]] = set()
        self.heartbeat: asyncio.Task[None] | None = None

    def ready(self) -> None:
        if not self.heartbeat or self.heartbeat.done():
            self.heartbeat = asyncio.create_task(self.advertise())
            self.tasks.add(self.heartbeat)
            self.heartbeat.add_done_callback(self.tasks.discard)

    async def advertise(self) -> None:
        await self.resolver.ask(operation="desktop_ready")

    def ingest(self, hook: HookEvent, session: AgentSession) -> None:
        if hook.parent or session.parent:
            return
        key = session.id
        old = self.active.get(key)
        kind = kind_for(hook)
        if old:
            if (
                kind
                and old.generation == session.generation
                and old.hook.call == hook.call
                and old.kind == kind
            ):
                return
            resumed = (
                old.kind in ("permission", "question")
                and old.hook.tool_name != "request_user_input_async"
                and hook.event in ("tool_start", "tool_done", "tool_error", "progress")
                and (not old.hook.call or hook.call == old.hook.call)
            )
            if (
                not kind
                and not resumed
                and hook.event
                not in ("intent", "interrupt", "session_start", "session_end")
            ):
                return
            if old.task:
                old.task.cancel()
            self.clear(key, old)
        if kind and hook.binding:
            alert = Alert(hook.binding, hook, kind, session.generation, session.goal)
            self.active[key] = alert
            alert.task = asyncio.create_task(self.watch(key, alert))
            self.tasks.add(alert.task)
            alert.task.add_done_callback(self.tasks.discard)

    def clear(self, key: SessionIdentity, alert: Alert) -> None:
        if self.active.get(key) is alert:
            del self.active[key]
            if alert.posted:
                self.emit(alert.packet(remove=True))

    async def check(self, alert: Alert) -> str | None:
        reply = await self.lookup(alert, "desktop")
        if reply.error:
            await asyncio.sleep(0.5)
            reply = await self.lookup(alert, "desktop")
        return reply.title

    async def lookup(self, alert: Alert, operation: str) -> Reply:
        hook = alert.hook
        return await self.resolver.ask(
            operation=operation,
            harness=hook.source,
            session=hook.session,
            terminal=hook.terminal or "",
            session_id=alert.binding.session_id,
            instance_id=alert.binding.instance_id,
            captured=str(hook.capture_at or 0),
            event=alert.kind,
            tool=hook.tool_name or "",
        )

    async def summarize(self, alert: Alert) -> Summary:
        hook = alert.hook
        text = clean_text(hook.source, hook.progress or "") or hook.detail or ""
        if alert.kind == "error" and hook.detail:
            text = hook.detail
        if alert.kind in ("question", "permission") or not text.strip():
            return Summary(
                body=preview(text or hook.tool_name or hook.source.value.title()),
                needs_input=False,
            )
        request = self.request(
            {
                "request": redact(alert.goal)[:2000],
                "reply": redact(text),
                "event": alert.kind,
            },
            [{"type": "text", "text": PROMPT}],
            response=Summary,
        )
        request["timeout"] = 3
        try:
            async with asyncio.timeout(3):
                result = await self.client.complete(
                    request, ModelPurpose.DESKTOP, response_type=Summary
                )
            summary = Summary.model_validate(result)
            if summary.body.strip():
                return Summary(
                    body=preview(summary.body), needs_input=summary.needs_input
                )
        except (APIError, TimeoutError, ValueError) as error:
            log.info("desktop.preview", reason=type(error).__name__)
        return Summary(body=preview(text), needs_input=False)

    async def deliver(self, alert: Alert, title: str, summary: Summary) -> bool:
        heading = HEADINGS[
            "question"
            if summary.needs_input and alert.kind == "completion"
            else alert.kind
        ]
        packet = alert.packet(
            f"{preview(title)} · {heading}",
            preview(summary.body),
            getattr(self.config, alert.kind),
        )
        for attempt in range(3):
            if attempt and not await self.check(alert):
                return False
            alert.receipt.clear()
            alert.posted = True
            self.emit(packet)
            try:
                await asyncio.wait_for(alert.receipt.wait(), 2)
            except TimeoutError:
                continue
            if alert.status != "failed":
                return alert.status == "accepted"
        return False

    async def watch(self, key: SessionIdentity, alert: Alert) -> None:
        try:
            await asyncio.sleep(5 if alert.kind in ("permission", "question") else 0.25)
            if not await self.check(alert):
                return
            summary = await self.summarize(alert)
            title = await self.check(alert)
            if not title or not await self.deliver(alert, title, summary):
                return
            while True:
                await asyncio.sleep(3)
                if not await self.check(alert):
                    return
        except Exception:
            log.exception("desktop.watch_failed", identity=alert.id)
        finally:
            self.clear(key, alert)

    def receive(self, packet: Mapping[str, object]) -> None:
        for alert in self.active.values():
            if alert.id != packet.get("id"):
                continue
            alert.status = str(packet.get("status"))
            if alert.status == "activated":
                task = asyncio.create_task(self.focus(alert))
                self.tasks.add(task)
                task.add_done_callback(self.tasks.discard)
            else:
                alert.receipt.set()
            return

    async def focus(self, alert: Alert) -> None:
        await self.lookup(alert, "focus")

    async def close(self) -> None:
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        await self.resolver.close()
