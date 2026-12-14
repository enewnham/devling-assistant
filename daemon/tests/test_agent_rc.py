import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from pet_daemon.mcp.server import WorkContext
from pet_daemon.mcp.work import group_threads, thread_summary
from pet_daemon.runtime import HookEvent
from pet_daemon.sessions.agent_rc import capture
from pet_daemon.sessions.tracking import Sessions
from pet_daemon.storage import Memory


class LocalSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = root / "sessions.db"
        self.memory = root / "memory.db"
        self.db = self.enterContext(
            closing(sqlite3.connect(self.path, isolation_level=None))
        )
        self.db.executescript("""
            CREATE TABLE sessions(id,harness,harness_thread_id,zmx_name,zmx_id,status);
            INSERT INTO sessions VALUES('local','claude','thread','shared','55:10','working');
        """)
        self.db.execute("ATTACH DATABASE ? AS links", (str(root / "links.db"),))
        self.db.executescript("""
            CREATE TABLE links.assignments(session_id,work_id,ticket,pr,branch);
            INSERT INTO links.assignments VALUES('local','WM-695','WM-715','org/backend#7','actors');
        """)
        self.hook = HookEvent.model_validate(
            {
                "source": "claude",
                "session": "thread",
                "zmx_session": "shared",
                "repo": "/fixture/root",
                "event": "intent",
                "goal": "Fix actors",
                "branch": "dates",
            }
        )

    def test_reused_name_ambiguous_thread_and_child_do_not_claim_a_binding(
        self,
    ) -> None:
        for fields in (
            {"session": "other"},
            {"source": "codex"},
            {"parent": "parent"},
            {"zmx_session": "other"},
        ):
            self.assertIsNone(capture(self.hook.model_copy(update=fields), self.path))
        self.db.execute("INSERT INTO sessions SELECT * FROM sessions")
        self.assertIsNone(capture(self.hook, self.path))
        self.db.execute("UPDATE sessions SET status='ended'")
        self.assertIsNone(capture(self.hook, self.path))

    def test_root_report_keeps_the_observed_branch_and_separate_assignment(
        self,
    ) -> None:
        self.hook.agent_rc = capture(self.hook, self.path)
        sessions = Sessions(lambda: 1000.0)
        memory = Memory(self.memory, "fixture", clock=lambda: 1000)
        self.addCleanup(memory.close)
        result = sessions.apply(self.hook)
        assert result
        memory.work.record_session(result.observation)
        self.db.execute("UPDATE links.assignments SET pr='org/backend#8'")
        context = WorkContext(self.memory, "fixture", clock=lambda: 1000)
        with context.database() as db:
            reports = context.reports(db, 10)
        expected = {
            "session_id": "local",
            "zmx_id": "55:10",
            "work_id": "WM-695",
            "ticket": "WM-715",
            "pr": "org/backend#7",
            "branch": "actors",
        }
        self.assertEqual(reports[0].provenance["agent_rc"], expected)
        observed = reports[0].provenance["context"]
        assert isinstance(observed, dict)
        self.assertEqual(observed["branch"], "dates")
        self.assertEqual(observed["pull_request"], "")
        summary = thread_summary(group_threads(reports)[0], 10)
        self.assertEqual(
            summary["assignments"],
            [{"session": reports[0].provenance["session"], "agent_rc": expected}],
        )
