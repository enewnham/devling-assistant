import re
from collections.abc import Iterator

from pydantic import BaseModel, Field

from ..identity import WorkAssignment
from .history import report_prose
from .models import SessionReport


class Ticket(BaseModel, frozen=True):
    key: str = Field(min_length=1)
    title: str = Field(min_length=1)
    url: str = Field(min_length=1)
    parent: str | None = None


class TicketObservation(BaseModel, frozen=True):
    key: str
    ticket: Ticket | None
    checked_at: float
    last_success_at: float | None
    error: str | None = None


KEY = r"[A-Z][A-Z0-9]+-\d+"
TOKEN = re.compile(rf"\b{KEY}\b", re.IGNORECASE)
PROSE = re.compile(rf"(?i:https://linear\.app/[^/\s]+/issue/({KEY})\b)|\b({KEY})\b")
BADGE = re.compile(rf"\[({KEY})\]", re.IGNORECASE)


def assignment_keys(assignment: WorkAssignment | None) -> Iterator[str]:
    if assignment:
        for field in (assignment.ticket, assignment.work_id):
            if field and TOKEN.fullmatch(field):
                yield field.upper()
        yield from branch_keys(assignment.branch or "")


def branch_keys(branch: str) -> Iterator[str]:
    for match in TOKEN.finditer(branch):
        if not re.match(r"(?i)(gpt|claude|grok|opus|sonnet)-", match[0]):
            yield match[0].upper()


def report_keys(report: SessionReport) -> Iterator[str]:
    for match in PROSE.finditer(report_prose(report)):
        yield (match[1] or match[2]).upper()
    yield from assignment_keys(report.assignment)
    yield from branch_keys(report.context.branch)


def pr_keys(title: str) -> Iterator[str]:
    for match in BADGE.finditer(title):
        yield match[1].upper()
