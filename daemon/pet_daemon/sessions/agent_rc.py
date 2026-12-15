"""Read local conversation bindings from agent-rc."""

import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from ..domain import SessionSource
from ..identity import LocalSession, SessionIdentity
from ..logging import get_logger
from ..runtime import HookEvent

log = get_logger("pet-daemon")


def sessions_path() -> Path:
    if override := os.environ.get("AGENT_RC_SESSIONS_DB"):
        return Path(override)
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    return state / "agent-rc/sessions.db"


@dataclass(frozen=True)
class LiveSession:
    session: SessionIdentity
    terminal: str
    has_title: bool
    needs_group: bool


def live_sessions(path: Path) -> list[LiveSession]:
    if not path.is_file():
        return []
    try:
        with closing(
            sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.05)
        ) as db:
            rows = db.execute(
                """SELECT harness,harness_thread_id,zmx_name,canonical_name,group_name
                   FROM sessions WHERE status!='ended'
                   AND harness_thread_id IS NOT NULL AND zmx_name IS NOT NULL
                   AND zmx_id IS NOT NULL"""
            ).fetchall()
    except sqlite3.Error as error:
        log.warning("agent_rc.unavailable", error=type(error).__name__)
        return []
    return [
        LiveSession(
            SessionIdentity(source=SessionSource(source), native_id=thread),
            terminal,
            bool(title) and title != "Naming…",
            group == "Naming…",
        )
        for source, thread, terminal, title, group in rows
    ]


def capture(hook: HookEvent, path: Path) -> LocalSession | None:
    if not hook.zmx_session or hook.parent or not path.is_file():
        return None
    try:
        with closing(
            sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.05)
        ) as db:
            rows = db.execute(
                """SELECT id,zmx_id FROM sessions
                   WHERE harness=? AND harness_thread_id=? AND zmx_name=? AND status!='ended'
                   AND zmx_id IS NOT NULL""",
                (hook.source, hook.session, hook.zmx_session),
            ).fetchall()
            if len(rows) != 1:
                return None
            session_id, instance = rows[0]
            work = assignment(db, path.with_name("links.db"), session_id)
            return LocalSession(session_id=session_id, zmx_id=instance, **work)
    except sqlite3.Error as error:
        log.warning("agent_rc.unavailable", error=type(error).__name__)
        return None


def assignment(
    db: sqlite3.Connection, path: Path, session_id: str
) -> dict[str, str | None]:
    if not path.is_file():
        return {}
    db.execute("ATTACH DATABASE ? AS links", (path.as_uri() + "?mode=ro",))
    if not db.execute(
        "SELECT 1 FROM links.sqlite_master WHERE name='assignments'"
    ).fetchone():
        return {}
    row = db.execute(
        "SELECT work_id,ticket,pr,branch FROM links.assignments WHERE session_id=?",
        (session_id,),
    ).fetchone()
    if not row:
        return {}
    return dict(zip(("work_id", "ticket", "pr", "branch"), row, strict=True))
