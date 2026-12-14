import hashlib
import json
import re
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field

from ..domain import Activity, SpeechSituation
from ..identity import SessionIdentity

OCCASION_SECONDS = 300
STRUGGLE_SECONDS = 1800

_DIRECTION_CHANGE = re.compile(
    r"^(?:actually[, ]+)?(?:change (?:of )?(?:plan|direction)\b|"
    r"(?:let['’]s |we should )?(?:switch|pivot) (?:to|from)\b|"
    r"(?:abandon|discard|drop|cancel|stop) (?:that|this|the|our) (?:plan|approach|work)\b)",
    re.IGNORECASE,
)


def occasion_fingerprint(*parts: object) -> str:
    payload = json.dumps(
        parts,
        ensure_ascii=False,
        sort_keys=True,
        default=lambda value: (
            value.model_dump(mode="json")
            if isinstance(value, BaseModel)
            else str(value)
        ),
    )
    return hashlib.sha256(payload.encode()).hexdigest()


class Occasion(BaseModel):
    model_config = ConfigDict(frozen=True)
    fingerprint: str
    fact: str | None
    situation: SpeechSituation
    expires_at: float
    sources: tuple[str, ...] = ()
    completion_report: str | None = Field(default=None, exclude=True, repr=False)


@dataclass(frozen=True)
class OccasionTone:
    instruction: str
    feeling: str | None = None
    more_effort: bool = False


OCCASION_TONE = {
    SpeechSituation.ROUTINE: OccasionTone("Respond to what changed in the work."),
    SpeechSituation.PROMPT: OccasionTone(
        "Take an interest in what the developer wants to do."
    ),
    SpeechSituation.COMPLETION: OccasionTone(
        "React to one detail that matters for what the developer wanted."
    ),
    SpeechSituation.FAILURE: OccasionTone("Acknowledge what went wrong."),
    SpeechSituation.STRUGGLE: OccasionTone(
        "Keep the developer company through the repeated difficulty."
    ),
    SpeechSituation.RECOVERY: OccasionTone(
        "Enjoy the part that is working again.", "relieved", True
    ),
    SpeechSituation.INTERRUPTED: OccasionTone(
        "Acknowledge where the work stopped.", "a little disappointed"
    ),
    SpeechSituation.CHECK_IN_WAITING: OccasionTone(
        "Keep the developer company while the work waits for input."
    ),
    SpeechSituation.CHECK_IN_RUNNING: OccasionTone(
        "Keep the developer company while the operation runs.", "a little bored"
    ),
    SpeechSituation.CHECK_IN_QUIET: OccasionTone(
        "Keep the developer company during the lull in work."
    ),
    SpeechSituation.CARE_EXERCISE: OccasionTone(
        "Invite the developer to take a short break."
    ),
    SpeechSituation.CARE_ATTENTION: OccasionTone("Say hello to the developer."),
    SpeechSituation.CARE_CONSTERNATION: OccasionTone(
        "Offer a little company during the quiet."
    ),
    SpeechSituation.COMPANY: OccasionTone("Keep the developer company."),
    SpeechSituation.RETURNED: OccasionTone(
        "Welcome the developer back.", "pleased to have company", True
    ),
    SpeechSituation.HANDOFF: OccasionTone(
        "Notice who has picked up the work.", more_effort=True
    ),
    SpeechSituation.CONTRIBUTOR: OccasionTone(
        "Welcome the new contributor to the work."
    ),
    SpeechSituation.EXTERNAL_WAIT: OccasionTone(
        "Acknowledge what the work is waiting on."
    ),
    SpeechSituation.SHARED_SUCCESS: OccasionTone(
        "Share in the success the agents reported.",
        "pleased with the shared result",
        True,
    ),
    SpeechSituation.DIRECTION_CHANGE: OccasionTone(
        "Take an interest in the new direction.", "curious about the new direction"
    ),
}


def direction_changed(text: str) -> bool:
    return _DIRECTION_CHANGE.match(text.strip()) is not None


class Struggle(BaseModel):
    model_config = ConfigDict(frozen=True)
    session: SessionIdentity
    activity: Activity
    operation: str | None
    started_at: float
    failures: int = 1

    def matches(
        self,
        session: SessionIdentity,
        activity: Activity,
        operation: str | None,
        now: float,
    ) -> bool:
        return (
            self.session == session
            and self.activity == activity
            and self.operation == operation
            and self.started_at <= now < self.started_at + STRUGGLE_SECONDS
        )


class Timers(BaseModel):
    model_config = ConfigDict(frozen=True)
    struggle: Struggle | None = None

    def failed(
        self,
        session: SessionIdentity,
        activity: Activity,
        operation: str | None,
        now: float,
    ) -> Timers:
        previous = self.struggle
        if previous is not None and now < previous.started_at:
            return self
        if previous and previous.matches(session, activity, operation, now):
            struggle = previous.model_copy(
                update={"failures": min(2, previous.failures + 1)}
            )
        else:
            struggle = Struggle(
                session=session, activity=activity, operation=operation, started_at=now
            )
        return self.model_copy(update={"struggle": struggle})

    def recovered(
        self,
        session: SessionIdentity,
        activity: Activity,
        operation: str | None,
        now: float,
    ) -> tuple[Timers, Occasion | None]:
        struggle = self.struggle
        if struggle is None or not struggle.matches(session, activity, operation, now):
            return self, None
        timers = self.model_copy(update={"struggle": None})
        if struggle.failures < 2:
            return timers, None
        return timers, Occasion(
            fingerprint=occasion_fingerprint(
                SpeechSituation.RECOVERY, session, operation, struggle.started_at
            ),
            fact="An operation recovered after earlier failures.",
            situation=SpeechSituation.RECOVERY,
            expires_at=now + OCCASION_SECONDS,
        )

    def cancelled(self, session: SessionIdentity) -> Timers:
        if self.struggle is None or self.struggle.session != session:
            return self
        return self.model_copy(update={"struggle": None})
