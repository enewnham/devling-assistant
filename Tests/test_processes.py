import asyncio
import contextlib
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from pet_daemon.domain import ProcessStatus, SessionSource
from pet_daemon.identity import SessionIdentity
from pet_daemon.sessions.processes import (
    ProcessIdentity,
    ProcessRecord,
    ProcessTracker,
    discover_owner,
    probe,
    process_identity,
)
from pet_daemon.sessions.tracking import Sessions, SessionUpdate


class ProcessTests(unittest.IsolatedAsyncioTestCase):
    def test_other_users_processes_are_unobservable_and_rejected_as_owners(
        self,
    ) -> None:
        self.assertIsNone(process_identity(1))
        system = ProcessIdentity(pid=1, started="0.000000")
        self.assertIsNone(ProcessIdentity.parse(system.packet()))
        self.assertEqual(probe(system), "replaced")

    async def test_zombie_owner_counts_as_exited(self) -> None:
        child = await asyncio.create_subprocess_exec(sys.executable, "-c", "pass")
        owner = process_identity(child.pid)
        assert owner is not None
        try:
            for _ in range(100):
                if probe(owner) == "exited":
                    break
                await asyncio.sleep(0.05)
            self.assertEqual(probe(owner), "exited")
            self.assertIsNone(process_identity(child.pid))
        finally:
            await child.wait()

    async def test_exited_owner_retires_work_without_an_exit_hook(self) -> None:
        child = await asyncio.create_subprocess_exec(
            sys.executable, "-c", "import time; time.sleep(30)"
        )
        try:
            owner = process_identity(child.pid)
            assert owner is not None
            sessions = Sessions(lambda: 1000)
            sessions.handle(
                {
                    "event": "intent",
                    "source": "claude",
                    "session": "main",
                    "owner": owner.packet(),
                }
            )
            tracker = ProcessTracker(interval=0)
            sessions.apply_process_status(
                await tracker.refresh(sessions.process_owners())
            )
            self.assertTrue(sessions.is_active)
            self.assertEqual(sessions.activity().sessions[0].presence, "alive")
            child.terminate()
            await child.wait()
            sessions.apply_process_status(
                await tracker.refresh(sessions.process_owners())
            )
            self.assertFalse(sessions.is_active)
            self.assertIsNone(
                sessions.by_id[
                    SessionIdentity(source=SessionSource.CLAUDE, native_id="main")
                ].outcome
            )
        finally:
            if child.returncode is None:
                child.kill()
                await child.wait()

    async def test_replaced_identity_retires_only_its_associated_session(self) -> None:
        owner = process_identity(os.getpid())
        assert owner is not None
        replaced = ProcessIdentity(pid=owner.pid, started="another-start")
        self.assertEqual(await asyncio.to_thread(probe, replaced), "replaced")
        sessions = Sessions(lambda: 1000)
        for name, identity in (("current", owner), ("old", replaced)):
            sessions.handle(
                {
                    "event": "intent",
                    "source": "claude",
                    "session": name,
                    "owner": identity.packet(),
                }
            )
        tracker = ProcessTracker()
        sessions.apply_process_status(await tracker.refresh(sessions.process_owners()))
        self.assertTrue(
            sessions.by_id[
                SessionIdentity(source=SessionSource.CLAUDE, native_id="current")
            ].active
        )
        self.assertFalse(
            sessions.by_id[
                SessionIdentity(source=SessionSource.CLAUDE, native_id="old")
            ].active
        )
        self.assertEqual(await tracker.refresh(sessions.process_owners()), {})

    async def test_failed_probe_leaves_a_session_active_with_unknown_presence(
        self,
    ) -> None:
        owner = process_identity(os.getpid())
        assert owner is not None
        sessions = Sessions(lambda: 1000)
        sessions.handle(
            {
                "event": "intent",
                "source": "claude",
                "session": "main",
                "owner": owner.packet(),
            }
        )
        with patch(
            "pet_daemon.sessions.processes._process",
            side_effect=OSError("process query failed"),
        ):
            results = await ProcessTracker().refresh(sessions.process_owners())
        sessions.apply_process_status(results)
        self.assertTrue(sessions.is_active)
        self.assertEqual(
            sessions.by_id[
                SessionIdentity(source=SessionSource.CLAUDE, native_id="main")
            ].presence,
            "unknown",
        )

    def test_ancestry_crosses_shells_and_ignores_shared_hosts(self) -> None:
        rows = {
            30: record(30, 20, "sh", "-c", "pet-hook"),
            20: record(20, 10, "/usr/bin/claude"),
            10: record(10, 1, "/bin/zsh"),
        }
        with ancestry(rows):
            self.assertEqual(
                discover_owner(SessionSource.CLAUDE, pid=30), rows[20].identity
            )
            self.assertIsNone(discover_owner(SessionSource.GROK, pid=30))
            rows[20] = record(20, 10, "/usr/bin/codex", "app-server")
            self.assertIsNone(discover_owner(SessionSource.CODEX, pid=30))
            rows[20] = record(20, 10, "/usr/bin/codex", "exec", "task")
            self.assertEqual(
                discover_owner(SessionSource.CODEX, pid=30), rows[20].identity
            )

    def test_grok_owner_is_the_closest_interactive_grok_above_its_host_server(
        self,
    ) -> None:
        for name in ("grok", "agent"):
            with self.subTest(argv0=name):
                rows = {
                    40: record(40, 30, "/bin/bash", "pet-hook"),
                    30: record(
                        30,
                        25,
                        f"/Users/me/.local/bin/{name}",
                        "host-server",
                        binary=GROK,
                    ),
                    25: record(25, 20, NODE, "xai-grok-agent-host.cjs", binary=NODE),
                    20: record(
                        20, 15, f"/Users/me/.local/bin/{name}", "--trust", binary=GROK
                    ),
                    15: record(15, 1, f"/Users/me/.local/bin/{name}", binary=GROK),
                }
                with ancestry(rows):
                    self.assertEqual(
                        discover_owner(SessionSource.GROK, pid=40), rows[20].identity
                    )
                    self.assertIsNone(discover_owner(SessionSource.CLAUDE, pid=40))

    def test_grok_owner_rejects_shared_hosts_other_binaries_and_zombies(self) -> None:
        for row in (
            record(20, 1, "grok", "host-server", binary=GROK),
            record(20, 1, "grok", "agent-host", "run", binary=GROK),
            record(20, 1, "grok", "leader", binary=GROK),
            record(
                20, 1, "/opt/homebrew/bin/grok", binary=Path("/opt/homebrew/bin/grok")
            ),
            record(20, 1, NODE, "xai-grok-agent-host.cjs", binary=NODE),
            record(20, 1, "grok", binary=GROK, is_zombie=True),
        ):
            with self.subTest(row=row):
                rows = {30: record(30, 20, "python", "pet-hook"), 20: row}
                with ancestry(rows):
                    self.assertIsNone(discover_owner(SessionSource.GROK, pid=30))

    def test_explicit_wrapper_must_match_a_live_ancestor_identity(self) -> None:
        rows = {
            30: record(30, 20, "python", "hook"),
            20: record(20, 1, "bash", "examples/pet-run"),
        }
        owner = rows[20].identity
        with ancestry(rows):
            with patch.dict(
                os.environ, {"PET_OWNER_PID": "20", "PET_OWNER_STARTED": owner.started}
            ):
                self.assertEqual(discover_owner(SessionSource.COMMAND, pid=30), owner)
            with patch.dict(
                os.environ, {"PET_OWNER_PID": "20", "PET_OWNER_STARTED": "wrong"}
            ):
                self.assertIsNone(discover_owner(SessionSource.COMMAND, pid=30))
            with patch.dict(
                os.environ, {"PET_OWNER_PID": "40", "PET_OWNER_STARTED": owner.started}
            ):
                self.assertIsNone(discover_owner(SessionSource.COMMAND, pid=30))


GROK = Path("/Users/me/.grok/downloads/agent-host-2.0.9-macos-aarch64")
NODE = Path("/Users/me/.grok/runtime/build/node/bin/node")


def record(
    pid: int,
    parent: int,
    *argv: str | Path,
    binary: Path | None = None,
    is_zombie: bool = False,
) -> ProcessRecord:
    arguments = tuple(str(argument) for argument in argv)
    return ProcessRecord(
        identity=ProcessIdentity(pid=pid, started=f"started-{pid}"),
        parent=parent,
        is_zombie=is_zombie,
        executable=binary or Path(arguments[0]),
        argv=arguments,
    )


def ancestry(rows: dict[int, ProcessRecord]) -> contextlib.ExitStack:
    stack = contextlib.ExitStack()
    stack.enter_context(
        patch("pet_daemon.sessions.processes._process", side_effect=rows.get)
    )
    stack.enter_context(patch.dict(os.environ, {}, clear=True))
    return stack


class FreshnessTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = 1000
        self.sessions = Sessions(lambda: self.now, wall_clock=lambda: self.now)

    def event(self, kind: str, **fields: object) -> SessionUpdate | None:
        return self.sessions.handle(
            {"event": kind, "source": "claude", "session": "main", **fields}
        )

    def test_verified_owner_keeps_quiet_work_live_through_stale_timeout(self) -> None:
        owner = process_identity(os.getpid())
        assert owner is not None
        self.event("intent", owner=owner.packet())
        self.event("tool_start", call="long", tool="build")
        self.sessions.apply_process_status({owner: ProcessStatus.ALIVE})
        self.now += 7200
        self.sessions.prune()
        self.assertTrue(self.sessions.is_working)
        self.assertTrue(self.sessions.is_engaged)
        self.assertTrue(self.sessions.is_active)
        self.assertFalse(self.sessions.activity().sessions[0].activity_uncertain)

    def test_ownerless_calls_and_waits_need_recent_hooks(self) -> None:
        self.event("intent")
        self.event("tool_start", call="long", tool="build")
        self.now += 299
        self.assertTrue(self.sessions.is_working)
        self.now += 1
        self.assertFalse(self.sessions.is_working)
        self.assertFalse(self.sessions.is_engaged)
        self.event("tool_done", call="long")
        self.event("waiting", call="answer")
        self.assertTrue(self.sessions.is_engaged)
        self.now += 300
        self.assertFalse(self.sessions.is_engaged)
        self.assertEqual(self.sessions.check_in_due(30), [])

    def test_owner_exit_preserves_result_and_closure_does_not_revive_it(self) -> None:
        owner = ProcessIdentity(pid=42, started="owner-start")
        self.event("intent", owner=owner.packet())
        self.event("turn_done", outcome="success")
        session = self.sessions.by_id[
            SessionIdentity(source=SessionSource.CLAUDE, native_id="main")
        ]
        original_time = session.changed_at
        self.now += 10
        self.sessions.apply_process_status({owner: ProcessStatus.EXITED})
        self.assertTrue(session.retired)
        self.assertEqual(session.outcome, "success")
        self.assertEqual(session.changed_at, original_time)
        self.event("session_end")
        self.assertTrue(session.retired)

    def test_wall_time_expiry_counts_system_sleep(self) -> None:
        wall = 1000.0
        self.sessions = Sessions(lambda: self.now, wall_clock=lambda: wall)
        self.event("intent")
        self.event("tool_start", call="long", tool="build")
        wall += 300
        self.assertFalse(self.sessions.is_engaged)
        self.assertTrue(self.sessions.is_active)

    def test_owner_exit_retires_an_inherited_child_without_claiming_success(
        self,
    ) -> None:
        owner = process_identity(os.getpid())
        assert owner is not None
        self.event("intent", owner=owner.packet())
        self.sessions.handle(
            {
                "event": "subagent_start",
                "source": "claude",
                "session": "child",
                "parent": "main",
            }
        )
        self.assertEqual(
            self.sessions.by_id[
                SessionIdentity(source=SessionSource.CLAUDE, native_id="child")
            ].owner,
            owner,
        )
        self.sessions.apply_process_status({owner: ProcessStatus.EXITED})
        self.assertFalse(self.sessions.is_active)
        self.assertFalse(self.sessions.has_successful_convergence)

    def test_ownerless_turn_still_expires_after_missing_terminal_signal(self) -> None:
        self.event("intent")
        self.now += 3600
        self.sessions.prune()
        self.assertFalse(self.sessions.is_active)
        self.assertIsNone(
            self.sessions.by_id[
                SessionIdentity(source=SessionSource.CLAUDE, native_id="main")
            ].outcome
        )
