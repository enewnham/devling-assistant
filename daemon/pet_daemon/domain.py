from enum import StrEnum


class SessionSource(StrEnum):
    COMMAND = "cli"
    CLAUDE = "claude"
    CODEX = "codex"
    GROK = "grok"


class Activity(StrEnum):
    INVESTIGATING = "investigating"
    EDITING = "editing"
    TESTING = "testing"
    BUILDING = "building"
    CHECKING = "checking"
    COMMAND = "command"
    SOURCE = "source"


class ExecutionOutcome(StrEnum):
    SUCCESS = "success"
    ERROR = "error"
    CANCELLED = "cancelled"
    STALE = "stale"


class ProcessStatus(StrEnum):
    UNKNOWN = "unknown"
    EXITED = "exited"
    ALIVE = "alive"
    REPLACED = "replaced"


class PetState(StrEnum):
    IDLE = "idle"
    WORKING = "working"
    ERROR = "error"


class CareKind(StrEnum):
    EXERCISE = "exercise"
    ATTENTION = "attention"
    CONSTERNATION = "consternation"


class ExecutionPhase(StrEnum):
    IDLE = "idle"
    EXECUTING = "executing"
    SETTLING = "settling"
    SUSPENDED = "suspended"


class ExecutionTransition(StrEnum):
    START = "start"
    FINISH = "finish"
    READY = "ready"
    SUSPEND = "suspend"
    RESUME = "resume"


class ActionKind(StrEnum):
    FOCUS = "focus"
    WALK = "walk"
    NAP = "nap"
    REST = "rest"
    REACTION = "reaction"
    ERROR = "error"
    SUCCESS = "success"


class SpeechReason(StrEnum):
    PROMPT = "prompt"
    COMPLETION = "completion"
    FAILURE = "failure"
    CHECK_IN = "check_in"
    ROUTINE = "routine"
    EXPLICIT = "explicit"
    CLICK = "click"
    CARE = "care"

    @property
    def is_unsolicited(self) -> bool:
        return self not in (SpeechReason.CLICK, SpeechReason.EXPLICIT)


class SpeechSituation(StrEnum):
    PROMPT = "prompt"
    ROUTINE = "routine"
    COMPLETION = "completion"
    FAILURE = "failure"
    EXPLICIT = "explicit"
    CLICK_WAITING = "click_waiting"
    CLICK_WORKING = "click_working"
    CLICK_IDLE = "click_idle"
    CARE_EXERCISE = "care_exercise"
    CARE_ATTENTION = "care_attention"
    CARE_CONSTERNATION = "care_consternation"
    CHECK_IN_WAITING = "check_in_waiting"
    CHECK_IN_RUNNING = "check_in_running"
    CHECK_IN_QUIET = "check_in_quiet"
    IDLE_REFLECTION = "idle_reflection"
    STRUGGLE = "struggle"
    RECOVERY = "recovery"
    INTERRUPTED = "interrupted"
    COMPANY = "company"
    RETURNED = "returned"
    HANDOFF = "handoff"
    CONTRIBUTOR = "contributor"
    EXTERNAL_WAIT = "external_wait"
    SHARED_SUCCESS = "shared_success"
    DIRECTION_CHANGE = "direction_change"

    @property
    def is_conversation(self) -> bool:
        return self in {
            SpeechSituation.CLICK_WORKING,
            SpeechSituation.CLICK_WAITING,
            SpeechSituation.CLICK_IDLE,
            SpeechSituation.IDLE_REFLECTION,
            SpeechSituation.CARE_EXERCISE,
            SpeechSituation.CARE_ATTENTION,
            SpeechSituation.CARE_CONSTERNATION,
        }


class DeliveryStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    CANCELLED = "cancelled"
    FAILED = "failed"


class RepeatMethod(StrEnum):
    EXACT = "exact"
    SEMANTIC = "semantic"


class ModelPurpose(StrEnum):
    STORY = "story"
    NAME = "name"
    DESKTOP = "desktop"


class ArtifactKind(StrEnum):
    BRANCH = "branch"
    PULL_REQUEST = "pull_request"
    DOCUMENT = "document"
    TICKET = "ticket"
    PATCH = "patch"


class EvidenceSource(StrEnum):
    PR_REFERENCE = "pr_reference"
    USER = "user"
    SOURCE = "source"
    GIT = "git"
    GITHUB = "github"
    OBSERVER = "observer"
    AGENT_REFERENCE = "agent_reference"
    GITHUB_STACK = "github_stack"


class EvidenceKind(StrEnum):
    INTENT = "intent"
    PROGRESS = "progress"
    EXECUTION = "execution"
    OBSERVATION = "observation"
    AVAILABILITY = "availability"
    RELATIONSHIP = "relationship"


class WorkSubjectKind(StrEnum):
    WORK = "work"
    SESSION = "session"


class PullRequestState(StrEnum):
    OPEN = "OPEN"
    CLOSED = "CLOSED"
    MERGED = "MERGED"


class LinkRelationship(StrEnum):
    STACK_ENTRY = "stack_entry"


class CollectionKind(StrEnum):
    CHECKOUT = "checkout"
    BRANCH = "branch"
    PULL_REQUEST = "pull_request"


class HookEventKind(StrEnum):
    SESSION_START = "session_start"
    SESSION_END = "session_end"
    INTENT = "intent"
    TOOL_START = "tool_start"
    TOOL_DONE = "tool_done"
    TOOL_ERROR = "tool_error"
    TURN_DONE = "turn_done"
    TURN_ERROR = "turn_error"
    INTERRUPT = "interrupt"
    SUBAGENT_START = "subagent_start"
    SUBAGENT_DONE = "subagent_done"
    PROGRESS = "progress"
    WAITING = "waiting"


class WaitingKind(StrEnum):
    PERMISSION_CHECK = "permission_check"
    PERMISSION = "permission"
    QUESTION = "question"
