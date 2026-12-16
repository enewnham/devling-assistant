from dataclasses import dataclass
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

from ..domain import Activity, WaitingKind
from ..identity import SessionIdentity
from ..runtime import SessionActivity
from ..storage import Memory
from ..text.harness_text import clean_text
from ..text.prose import work_prose


class Response(BaseModel):
    model_config = ConfigDict(extra="forbid")
    speak: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)
    ]


@dataclass(frozen=True)
class Participant:
    session: SessionIdentity
    parent: SessionIdentity | None
    generation: int
    waiting: bool
    wait_kind: WaitingKind | None
    question: str
    operations: tuple[Activity, ...]
    goal: str
    progress: str


def participants(runtime: SessionActivity) -> tuple[Participant, ...]:
    return tuple(
        Participant(
            s.id,
            s.parent,
            s.generation,
            s.waiting_for_input,
            s.waiting_kind if s.waiting_for_input else None,
            (s.waiting_prompt or "") if s.waiting_for_input else "",
            tuple(sorted({tool.activity for tool in s.active_tools}))
            if not s.waiting_for_input
            else (),
            s.goal,
            "" if s.waiting_for_input else s.progress,
        )
        for s in sorted(
            runtime.sessions,
            key=lambda s: (
                not s.waiting_for_input,
                -s.input_wait_seconds if s.waiting_for_input else 0,
            ),
        )
        if s.waiting_for_input or (s.turn_active and not s.activity_uncertain)
    )


def greeting(active: tuple[Participant, ...]) -> str:
    if not active:
        return "Things just went quiet. Good timing."
    roots = {item.parent or item.session for item in active}
    if active[0].waiting:
        return "Oh, good, you're here. Someone needs your input."
    if len(roots) > 1:
        return f"Oh, hey. We've got {len(roots)} things on the go. I'm supervising, obviously."
    if any(Activity.TESTING in item.operations for item in active):
        return "Tests are running. I've got my fingers crossed."
    return "Hey, we're still at it. Pull up a pixel."


def observations(
    active: tuple[Participant, ...], memory: Memory, budget: int
) -> list[dict[str, object]]:
    groups: dict[SessionIdentity, list[dict[str, object]]] = {}
    limit = min(360, max(32, budget // (len(active) * 12)))
    for item in active:
        request = memory.check_in_topic(item.session) or item.goal
        facts: dict[str, object] = {
            "task": work_prose(request, limit),
            "state": "waiting" if item.waiting else "active",
        }
        if item.waiting:
            if item.wait_kind:
                facts["wait_kind"] = item.wait_kind.value
            facts["needs_input"] = (
                work_prose(clean_text(item.session.source, item.question), limit)
                or True
            )
        elif item.operations:
            facts["running"] = [op.value for op in item.operations]
        if item.progress:
            facts["reported"] = work_prose(
                clean_text(item.session.source, item.progress), limit
            )
        groups.setdefault(item.parent or item.session, []).append(facts)
    return [{"participants": group} for group in groups.values()]
