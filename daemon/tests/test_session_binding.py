import tempfile
import unittest
from pathlib import Path

from pet_daemon.mcp.server import WorkContext
from pet_daemon.mcp.work import group_threads, thread_summary
from pet_daemon.runtime import HookEvent
from pet_daemon.sessions.tracking import Sessions
from pet_daemon.storage import Memory


class LocalSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.memory = root / "memory.db"
        self.hook = HookEvent.model_validate(
            {
                "source": "claude",
                "session": "thread",
                "terminal": "shared",
                "repo": "/fixture/root",
                "event": "intent",
                "goal": "Fix actors",
                "binding": {"session_id": "local", "instance_id": "55:10"},
                "assignment": {
                    "work_id": "WM-695",
                    "ticket": "WM-715",
                    "pr": "org/backend#7",
                    "branch": "actors",
                },
                "branch": "dates",
            }
        )

    def test_root_report_keeps_the_observed_branch_and_separate_assignment(
        self,
    ) -> None:
        sessions = Sessions(lambda: 1000.0)
        memory = Memory(self.memory, "fixture", clock=lambda: 1000)
        self.addCleanup(memory.close)
        result = sessions.apply(self.hook)
        assert result
        memory.work.record_session(result.observation)
        self.hook.assignment = None
        context = WorkContext(self.memory, "fixture", clock=lambda: 1000)
        with context.database() as db:
            reports = context.reports(db, 10)
        expected = {
            "work_id": "WM-695",
            "ticket": "WM-715",
            "pr": "org/backend#7",
            "branch": "actors",
        }
        self.assertEqual(reports[0].provenance["assignment"], expected)
        binding = {"session_id": "local", "instance_id": "55:10"}
        self.assertEqual(reports[0].provenance["binding"], binding)
        observed = reports[0].provenance["context"]
        assert isinstance(observed, dict)
        self.assertEqual(observed["branch"], "dates")
        self.assertEqual(observed["pull_request"], "")
        summary = thread_summary(group_threads(reports)[0], 10)
        self.assertEqual(
            summary["assignments"],
            [
                {
                    "session": reports[0].provenance["session"],
                    "binding": binding,
                    "assignment": expected,
                }
            ],
        )
