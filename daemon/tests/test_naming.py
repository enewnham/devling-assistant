import asyncio
import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx2 as httpx
import pytest
from anthropic import AsyncAnthropic, AuthenticationError
from pydantic import BaseModel, ValidationError

from pet_daemon.commentary.cognition import Cognition
from pet_daemon.commentary.contracts import ModelRequest
from pet_daemon.config import Config
from pet_daemon.daemon import Daemon
from pet_daemon.domain import (
    ArtifactKind,
    EvidenceSource,
    HookEventKind,
    LinkRelationship,
    ModelPurpose,
    PullRequestState,
    SpeechReason,
)
from pet_daemon.identity import SessionBinding, WorkAssignment
from pet_daemon.repository_identity import RemoteRepository
from pet_daemon.runtime import HookEvent
from pet_daemon.sessions.naming import (
    RENAME_INTERVAL_SECONDS,
    NamingConfig,
    RenameRequest,
    SessionName,
    SessionNaming,
)
from pet_daemon.sessions.resolver import SessionConfig
from pet_daemon.storage import Memory
from pet_daemon.work.models import IntentEvidence, RelatedLink
from pet_daemon.work.narrative import NarrativeStatement, WorkNarrative
from pet_daemon.work.observations import (
    PullRequest,
    PullRequestObservation,
    SessionObservation,
)
from pet_daemon.work.tickets import Ticket, TicketObservation
from tests.fixtures import require


class FakeModel:
    def __init__(self) -> None:
        self.calls: list[ModelRequest] = []
        self.responses = ["fix sockets"]
        self.error: Exception | None = None

    async def complete(
        self,
        request: ModelRequest,
        reason: SpeechReason | ModelPurpose,
        *,
        response_type: type[BaseModel],
    ) -> dict[str, object]:
        assert reason == ModelPurpose.NAME
        assert response_type is SessionName
        self.calls.append(request)
        if self.error is not None:
            raise self.error
        return {
            "name": self.responses[min(len(self.calls) - 1, len(self.responses) - 1)]
        }


def test_naming_configuration_and_name_schema(tmp_path: Path) -> None:
    assert Config(pet_dir=tmp_path).naming is None
    for command in ([], [""], ["bad\0command"]):
        with pytest.raises(ValidationError):
            NamingConfig(command=command)
    with pytest.raises(ValidationError):
        NamingConfig.model_validate({"command": ["callback"], "debounce_seconds": 0})
    for name in ("Fix sockets", "four plain lowercase words", "cache-fix", "WM-730"):
        assert SessionName(name=name).name == name


class NamingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.memory = Memory(self.root / "memory.sqlite3", "test")
        self.config = Config(pet_dir=self.root)
        self.model = FakeModel()
        self.payloads: list[dict[str, object]] = []
        self.callback_success = True
        self.callback_error: Exception | None = None
        self.now = 0.0
        self.naming = self.create_naming()
        self.hook = HookEvent(
            source="codex",
            session="thread",
            event="intent",
            goal="Fix socket timeout",
            repo="/repo",
            branch="fix-sockets",
            pull_request="https://github.com/example/repo/pull/7",
        )

    def record(self, hook: HookEvent) -> None:
        self.memory.work.record_session(
            SessionObservation(
                session=hook.subject,
                location=hook.repo,
                reports=(IntentEvidence(session=hook.subject, text=hook.goal or ""),),
                pull_request=hook.pull_request,
            )
        )

    def create_naming(self) -> SessionNaming:
        cognition = Cognition(self.model, self.config, memory=self.memory)
        return SessionNaming(
            NamingConfig(command=("callback",)),
            self.memory,
            self.model,
            cognition.request,
            runner=self.run_callback,
            clock=lambda: self.now,
        )

    async def run_callback(
        self, command: tuple[str, ...], payload: bytes, timeout: float
    ) -> bool:
        assert command == ("callback",)
        assert timeout == 10
        self.payloads.append(json.loads(payload))
        if self.callback_error is not None:
            raise self.callback_error
        return self.callback_success

    async def finish_naming(self) -> None:
        await asyncio.gather(*tuple(self.naming.tasks.values()))

    async def asyncTearDown(self) -> None:
        await self.naming.close()
        self.memory.close()
        self.temp.cleanup()

    async def test_first_intent_names_once_and_preserves_callback_identifiers(
        self,
    ) -> None:
        self.record(self.hook)
        self.naming.ingest(self.hook)
        self.naming.ingest(self.hook)
        await self.finish_naming()
        self.naming.ingest(self.hook)
        await self.finish_naming()
        assert len(self.model.calls) == 1
        (payload,) = self.payloads
        assert payload["name"] == "fix sockets"
        assert payload["harness"] == "codex"
        assert payload["session"] == "thread"
        assert "pr" not in payload
        assert payload["proposal_id"]

    async def test_names_the_specific_child_and_pr_from_first_intent(self) -> None:
        self.hook.goal = "Review https://linear.app/team/issue/WM-701/hold-monitors (see web PR 16617)"
        self.record(self.hook)
        self.hook.goal = "Another prompt"
        self.record(self.hook)
        url = "https://github.com/example/repo/pull/7"
        self.memory.work.observe(
            PullRequestObservation(
                ref=url,
                checked_at=1,
                pr=PullRequest(
                    number=7,
                    url=url,
                    state=PullRequestState.OPEN,
                    merged_at=None,
                    repository=RemoteRepository(value="github.com/example/repo"),
                    title="Hold monitors for deals",
                ),
            )
        )
        self.naming.ingest(self.hook)
        await self.finish_naming()
        facts = json.loads(self.model.calls[0]["messages"][0]["content"])
        assert facts["first_prompt"].startswith("Review")
        assert facts["pr_subjects"] == ["Hold monitors for deals"]
        assert "current_name" not in facts
        assert facts["ticket_subject"] == "hold monitors"
        assert self.payloads[0]["ticket"] == "WM-701"
        assert "pr" not in self.payloads[0]

    async def test_skill_command_names_the_assigned_ticket_work(self) -> None:
        self.memory.work.record_session(
            SessionObservation(
                session=self.hook.subject,
                location="/repo",
                reports=(
                    IntentEvidence(
                        session=self.hook.subject,
                        text="/review this PR stack, address CI",
                    ),
                ),
                assignment=WorkAssignment(work_id="WM-807"),
            )
        )
        self.observe_pr(8, "feat(ai): offer update_deal to Copilot [WM-807]")
        self.observe_pr(9, "fix: other work [WM-8070]")
        closed = self.observe_pr(10, "feat: old layer [WM-807]")
        observed = require(self.memory.pull_request(closed))
        self.memory.work.observe(
            PullRequestObservation(
                ref=closed,
                checked_at=2,
                pr=observed.model_copy(update={"state": PullRequestState.CLOSED}),
            )
        )
        tracker = AsyncMock()
        tracker.lookup.return_value = TicketObservation(
            key="WM-807",
            ticket=Ticket(
                key="WM-807",
                title="Give Copilot whole-deal update",
                url="https://linear.app/org/issue/WM-807",
            ),
            checked_at=1,
            last_success_at=1,
        )
        self.naming.tickets = tracker
        self.naming.ingest(self.hook)
        await self.finish_naming()
        facts = json.loads(self.model.calls[0]["messages"][0]["content"])
        assert facts["ticket_subject"] == "Give Copilot whole-deal update"
        tracker.lookup.assert_awaited_once_with("WM-807", force=False)
        assert facts["pr_subjects"] == [
            "feat(ai): offer update_deal to Copilot [WM-807]"
        ]
        assert self.payloads[0]["ticket"] == "WM-807"
        assert "skill name" in self.model.calls[0]["system"][0]["text"]

    async def test_rejects_identifiers_even_after_one_correction(
        self,
    ) -> None:
        for first, issue in (
            ("wm 695 retry", "identifier"),
            ("#20746", "identifier"),
            ("pr 20746 review", "identifier"),
            ("WM-695", "identifier"),
            ("~/sc/backend", "path"),
            ("src/agents.tsx", "path"),
        ):
            self.model.calls.clear()
            self.model.responses = [first, "WM-701 Hold monitors"]
            hook = self.hook.model_copy(update={"session": first})
            self.record(hook)
            self.naming.ingest(hook)
            await self.finish_naming()
            assert len(self.model.calls) == 2
            facts = json.loads(self.model.calls[1]["messages"][0]["content"])
            assert issue in facts["feedback"]
            assert facts["previous_name"] == first
            assert self.payloads[-1]["first"] == first
            assert self.payloads[-1]["error"] == "ValueError"
            assert "name" not in self.payloads[-1]

    async def test_later_proposals_replace_names_and_allow_duplicates(self) -> None:
        self.record(self.hook)
        self.model.responses = ["Hold monitors", "Hold monitors", "Deal monitor tests"]
        for _ in range(3):
            await self.naming.name(self.hook.subject)
        assert [payload["name"] for payload in self.payloads] == self.model.responses
        assert (
            self.memory.db.execute("SELECT name FROM session_names").fetchone()[0]
            == "Deal monitor tests"
        )

    def observe_pr(
        self, number: int, title: str, links: tuple[RelatedLink, ...] = ()
    ) -> str:
        url = f"https://github.com/Example/repo/pull/{number}"
        self.memory.work.observe(
            PullRequestObservation(
                ref=url,
                checked_at=1,
                pr=PullRequest(
                    number=number,
                    url=url,
                    state=PullRequestState.OPEN,
                    merged_at=None,
                    repository=RemoteRepository(value="github.com/example/repo"),
                    title=title,
                    related_links=links,
                ),
            )
        )
        return url

    async def prompt(self, goal: str, pull_request: str | None = None) -> None:
        hook = self.hook.model_copy(update={"goal": goal, "pull_request": pull_request})
        self.record(hook)
        self.naming.ingest(hook)
        await self.finish_naming()

    def save_work(self, text: str) -> None:
        self.memory.save_narrative(
            WorkNarrative(
                subject_id=self.hook.subject,
                revision="r",
                work=NarrativeStatement(text=text, sources=("s",)),
                intent=NarrativeStatement(text="Latest ask", sources=("s",)),
            )
        )

    async def test_work_change_renames_from_the_story_after_the_interval(
        self,
    ) -> None:
        self.model.responses = ["Hide archive tools"]
        await self.prompt("Stop exposing deal archive")
        stack = RelatedLink(
            kind=ArtifactKind.PULL_REQUEST,
            ref="https://github.com/example/repo/pull/9",
            relationship=LinkRelationship.STACK_ENTRY,
            source=EvidenceSource.GITHUB_STACK,
        )
        first = self.observe_pr(8, "offer update_deal to Copilot", (stack,))
        self.observe_pr(9, "run an approved delete_deal")
        await self.prompt("Open the stack", first)
        assert len(self.model.calls) == 1
        self.save_work("Give Copilot whole-deal update and approved delete")
        self.model.responses = ["Copilot deal edits"]
        self.naming.mark_work_changed(self.hook.subject)
        await self.finish_naming()
        assert len(self.model.calls) == 1
        self.now = RENAME_INTERVAL_SECONDS
        await self.prompt("checkin")
        assert len(self.model.calls) == 2
        facts = json.loads(self.model.calls[1]["messages"][0]["content"])
        assert facts["current_name"] == "Hide archive tools"
        assert facts["current_work"] == (
            "Give Copilot whole-deal update and approved delete"
        )
        assert facts["first_prompt"] == "Stop exposing deal archive"
        assert facts["pr_subjects"] == [
            "offer update_deal to Copilot",
            "run an approved delete_deal",
        ]
        payload = self.payloads[-1]
        assert payload["reason"] == "drift"
        assert payload["replaces"] == "Hide archive tools"
        assert payload["name"] == "Copilot deal edits"
        assert self.memory.session_name(self.hook.subject) == "Copilot deal edits"
        self.now = 3 * RENAME_INTERVAL_SECONDS
        await self.prompt("Address the bot review", first)
        assert len(self.model.calls) == 2

    async def test_work_change_renames_at_once_after_cooldown(
        self,
    ) -> None:
        self.model.responses = ["Edit deals", "Delete deals"]
        await self.prompt("Edit deals")
        self.now = RENAME_INTERVAL_SECONDS
        self.save_work("Delete deals after approval")
        self.naming.mark_work_changed(self.hook.subject)
        await self.finish_naming()
        assert [payload.get("name") for payload in self.payloads] == [
            "Edit deals",
            "Delete deals",
        ]

    async def test_drift_keeps_a_name_that_still_fits(self) -> None:
        self.model.responses = ["Deal edits"]
        await self.prompt("Edit deals")
        self.now = RENAME_INTERVAL_SECONDS
        self.naming.mark_work_changed(self.hook.subject)
        await self.finish_naming()
        assert len(self.model.calls) == 2
        assert len(self.payloads) == 1

    async def test_overlapping_requests_reply_busy_before_the_first_finishes(
        self,
    ) -> None:
        self.record(self.hook)
        session = self.hook.subject
        started = asyncio.Event()
        release = asyncio.Event()

        async def propose(payload: str) -> str:
            started.set()
            await release.wait()
            return "Socket fix"

        with patch.object(self.naming, "propose", propose):
            self.naming.request_name(RenameRequest(session, "first"))
            await started.wait()
            self.naming.request_name(RenameRequest(session, "second"))
            await asyncio.gather(*self.naming.callbacks)
            (busy,) = self.payloads
            assert busy == {
                "proposal_id": busy["proposal_id"],
                "prompt_version": 4,
                "harness": "codex",
                "session": "thread",
                "request_id": "second",
                "reason": "request",
                "error": "Busy",
            }
            release.set()
            await self.finish_naming()
        assert self.payloads[1]["request_id"] == "first"
        assert self.memory.session_name(session) == "Socket fix"

    async def test_requests_rename_now_without_the_current_name(self) -> None:
        self.model.responses = ["Hide archive tools", "Copilot deal edits"]
        await self.prompt("Stop exposing deal archive")
        request = RenameRequest.parse(
            {
                "kind": "rename_session",
                "harness": "codex",
                "session": "thread",
                "request_id": "r1",
            }
        )
        assert request is not None
        self.naming.request_name(request)
        await self.finish_naming()
        facts = json.loads(self.model.calls[1]["messages"][0]["content"])
        assert "current_name" not in facts
        payload = self.payloads[-1]
        assert (payload["reason"], payload["request_id"]) == ("request", "r1")
        assert payload["name"] == "Copilot deal edits"
        assert "replaces" not in payload
        missing = RenameRequest(
            request.session.model_copy(update={"native_id": "unknown"}), "r2"
        )
        self.naming.request_name(missing)
        await self.finish_naming()
        assert self.payloads[-1]["error"] == "MissingIntent"
        assert self.payloads[-1]["request_id"] == "r2"
        for invalid in (
            {"harness": "codex", "session": "thread"},
            {"harness": "other", "session": "t", "request_id": "r"},
            {"harness": "codex", "session": "", "request_id": "r"},
        ):
            assert RenameRequest.parse(invalid) is None

    async def test_subagents_and_non_intents_are_ignored(self) -> None:
        for changes in (
            {"parent": "parent"},
            {"event": "progress"},
        ):
            self.naming.ingest(self.hook.model_copy(update=changes))
        await self.finish_naming()
        assert self.model.calls == []
        assert self.payloads == []
        assert (
            self.memory.db.execute("SELECT count(*) FROM session_names").fetchone()[0]
            == 0
        )

    async def test_failed_generation_is_reported_and_does_not_consume_intent(
        self,
    ) -> None:
        self.record(self.hook)
        self.model.error = TimeoutError()
        self.naming.ingest(self.hook)
        await self.finish_naming()
        assert self.payloads[0]["error"] == "TimeoutError"
        assert not self.memory.has_session_name(self.hook.subject)
        self.model.error = None
        self.naming.ingest(self.hook)
        await self.finish_naming()
        assert self.payloads[1]["name"] == "fix sockets"

    async def test_timeout_retries_the_same_request_without_another_hook(self) -> None:
        self.record(self.hook)
        self.model.error = TimeoutError()

        async def recover(delay: float) -> None:
            self.model.error = None

        with patch("pet_daemon.sessions.naming.asyncio.sleep", recover):
            self.naming.ingest(self.hook)
            await self.finish_naming()
        first, second = self.model.calls
        assert first == second
        assert self.payloads[0]["name"] == "fix sockets"

    async def test_exhausted_callback_does_not_mark_the_session_named(self) -> None:
        self.record(self.hook)
        self.callback_success = False
        with patch("pet_daemon.sessions.naming.asyncio.sleep"):
            self.naming.ingest(self.hook)
            await self.finish_naming()
        assert self.payloads == [self.payloads[0]] * 3
        assert not self.memory.has_session_name(self.hook.subject)
        self.callback_success = True
        self.naming.ingest(self.hook)
        await self.finish_naming()
        assert self.memory.has_session_name(self.hook.subject)

    async def test_prompt_is_bounded_and_redacted(self) -> None:
        secret = "sk-abcdefghijklmnop"
        self.hook.goal = secret + " " + "x" * 5000
        self.record(self.hook)
        self.naming.ingest(self.hook)
        await self.finish_naming()
        content = self.model.calls[0]["messages"][0]["content"]
        assert secret not in content
        facts = json.loads(content)
        assert facts["first_prompt"].startswith("[REDACTED]")
        assert len(facts["first_prompt"]) == 4000 - len(secret) + len("[REDACTED]")
        assert "/repo" not in content

    async def test_failed_delivery_retries_identical_proposal(self) -> None:
        self.record(self.hook)
        self.callback_error = OSError("command unavailable")

        async def recover(delay: float) -> None:
            self.callback_error = None

        with patch("pet_daemon.sessions.naming.asyncio.sleep", recover):
            self.naming.ingest(self.hook)
            await self.finish_naming()
        assert len(self.model.calls) == 1
        assert len(self.payloads) == 2
        assert self.payloads[0] == self.payloads[1]

    async def test_harnesses_with_same_native_id_are_distinct(self) -> None:
        for source in ("claude", "codex"):
            hook = HookEvent(
                source=source,
                session="thread",
                event="intent",
                goal="Fix sockets",
            )
            self.record(hook)
            self.naming.ingest(hook)
        await self.finish_naming()
        assert {payload["harness"] for payload in self.payloads} == {"codex", "claude"}

    def daemon_config(self) -> Config:
        (self.root / "pixel.png").write_bytes(
            base64.b64decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII="
            )
        )
        (self.root / "manifest.json").write_text(
            json.dumps(
                {
                    "pet": "test",
                    "rest": "still",
                    "clips": {
                        "still": {"frames": ["pixel.png"], "fps": 1, "role": "rest"}
                    },
                }
            )
        )
        return Config(
            pet_dir=self.root,
            daemon_socket=str(self.root / "daemon.sock"),
            memory_file=self.root / "daemon.sqlite3",
            naming=NamingConfig(command=("callback",)),
        )

    async def test_restart_resumes_unnamed_live_sessions_after_model_failure(
        self,
    ) -> None:
        config = self.daemon_config()
        async with AsyncAnthropic(api_key="test") as client:
            daemon = Daemon(config, client)
            try:
                assert daemon.naming is not None
                daemon.naming.client = self.model
                daemon.naming.runner = self.run_callback
                request = httpx.Request("POST", "https://example.com")
                self.model.error = AuthenticationError(
                    "Unauthorized",
                    response=httpx.Response(401, request=request),
                    body=None,
                )
                missing = self.hook.model_copy(update={"session": "missing"})
                daemon.application.memory.save_session_name(
                    missing.subject, "Old title"
                )
                daemon.receive(json.dumps(missing.packet()).encode())
                daemon.receive(json.dumps(self.hook.packet()).encode())
                await asyncio.gather(*tuple(daemon.naming.tasks.values()))
                assert self.payloads[0]["error"] == "AuthenticationError"
                assert len(self.model.calls) == 1
            finally:
                await daemon.close()
            self.model.error = None
            daemon = Daemon(config, client)
            try:
                assert daemon.naming is not None
                daemon.naming.client = self.model
                daemon.naming.runner = self.run_callback
                from pet_daemon.sessions.resolver import Resolver

                inventory = {
                    "sessions": [
                        {
                            "harness": "codex",
                            "session": thread,
                            "needs_name": missing_title,
                        }
                        for thread, missing_title in [
                            ("thread", False),
                            ("missing", True),
                            ("other", False),
                        ]
                    ]
                }
                script = f"import sys; [print({json.dumps(inventory)!r},flush=True) for line in sys.stdin]"
                daemon.resolver = Resolver(
                    SessionConfig(command=(sys.executable, "-c", script))
                )
                await daemon.start()
                assert len(daemon.naming.tasks) == 2
                await asyncio.gather(*tuple(daemon.naming.tasks.values()))
                results = {item["session"]: item for item in self.payloads[1:]}
                assert results["thread"]["name"] == "fix sockets"
                assert results["missing"]["name"] == "fix sockets"
                assert len(self.model.calls) == 3
            finally:
                await daemon.close()

    async def test_configured_lookup_waits_for_a_live_naming_target(self) -> None:
        config = self.daemon_config()
        config.sessions = SessionConfig(command=("unused",))
        async with AsyncAnthropic(api_key="test") as client:
            daemon = Daemon(config, client)
            try:
                naming = require(daemon.naming)
                naming.client = self.model
                naming.runner = self.run_callback
                short = self.hook.model_copy(update={"session": "unmanaged"})
                daemon.ingest_hook(short)
                daemon.ingest_hook(
                    short.model_copy(update={"event": HookEventKind.SESSION_END})
                )
                daemon.ingest_hook(self.hook)
                await asyncio.gather(*tuple(naming.tasks.values()))
                assert not self.model.calls
                bound = self.hook.model_copy(
                    update={
                        "event": HookEventKind.PROGRESS,
                        "binding": SessionBinding(
                            session_id="local", instance_id="instance"
                        ),
                    }
                )
                daemon.ingest_hook(bound)
                await asyncio.gather(*tuple(naming.tasks.values()))
                assert [item["session"] for item in self.payloads] == ["thread"]
            finally:
                await daemon.close()

    async def test_daemon_wiring_preserves_name_across_restart(self) -> None:
        config = self.daemon_config()
        async with AsyncAnthropic(api_key="test") as client:
            for _ in range(2):
                daemon = Daemon(config, client)
                try:
                    assert daemon.naming is not None
                    assert daemon.naming.memory is daemon.application.memory
                    daemon.naming.client = self.model
                    daemon.naming.runner = self.run_callback
                    daemon.receive(json.dumps(self.hook.packet()).encode())
                    await asyncio.gather(*tuple(daemon.naming.tasks.values()))
                finally:
                    await daemon.close()
        assert len(self.model.calls) == 1
        assert len(self.payloads) == 1

    async def test_daemon_routes_rename_requests_to_naming(self) -> None:
        config = self.daemon_config()
        async with AsyncAnthropic(api_key="test") as client:
            daemon = Daemon(config, client)
            try:
                naming = daemon.naming
                assert naming is not None
                naming.client = self.model
                naming.runner = self.run_callback
                cognition = daemon.application.cognition
                assert cognition.work_changed == naming.mark_work_changed
                daemon.receive(json.dumps(self.hook.packet()).encode())
                await asyncio.gather(*tuple(naming.tasks.values()))
                packet = {
                    "kind": "rename_session",
                    "harness": "codex",
                    "session": "thread",
                    "request_id": "r1",
                }
                daemon.receive(json.dumps(packet).encode())
                await asyncio.gather(*tuple(naming.tasks.values()))
            finally:
                await daemon.close()
        assert [payload["reason"] for payload in self.payloads] == ["first", "request"]
        assert self.payloads[1]["request_id"] == "r1"
