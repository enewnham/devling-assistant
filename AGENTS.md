# Codebase guide

Devling is a macOS desktop companion for coding agents. A Python daemon tracks
agent activity and generates commentary with Claude Haiku. A Swift/AppKit overlay
renders the pet. They communicate over local Unix datagram sockets.

Start with [README.md](README.md) for setup, agent hooks, configuration, and development
checks. [Makefile](Makefile) defines the check and build commands.

Prefer `make` targets for local setup, builds, formatting, linting, and tests.
Run focused tests when they cover the change.

```sh
# All tests
make test
make test-python
make test-swift

# Run specific tests
make test-python ARGS='daemon/tests/test_notify.py'
make test-swift ARGS='--filter PetCoreTests'
```

## Code and prompting style

When writing, refactoring, or reviewing code, load the
[code-style skill](.agents/skills/code-style/SKILL.md) for repository conventions
that require judgment beyond formatting, linting, and type checks.

When changing model inputs, templates, examples, response contracts, or commentary
selection, load the [prompting-style skill](.agents/skills/prompting-style/SKILL.md).
It defines principles for spending model reasoning deliberately, selecting relevant
information, establishing meaning before persona expression, and preserving truth
through summarization.

## Follow the work

- **Agent input:** [scripts/pet-hook](scripts/pet-hook) adapts coding tool events.
  It builds wire packets from domain values without importing daemon models, so it
  returns within harness hook timeouts on a loaded machine.
  [bin/pet-notify](bin/pet-notify) sends commands. [examples/](examples/) contains
  coding tool hook configurations and a command wrapper.
  [daemon/pet_daemon/text/user_text.py](daemon/pet_daemon/text/user_text.py) extracts bounded user prose for sentiment scoring.
- **Application flow:** [daemon/pet_daemon/daemon.py](daemon/pet_daemon/daemon.py) owns sockets,
  process startup, shutdown, and wiring. [daemon/pet_daemon/application.py](daemon/pet_daemon/application.py)
  coordinates observation ingestion, collection targets, model tasks, and delivery outcomes.
  [daemon/pet_daemon/sessions/coordinator.py](daemon/pet_daemon/sessions/coordinator.py) coordinates accepted hooks,
  activity reactions, and commentary triggers.
  [daemon/pet_daemon/attention/selection.py](daemon/pet_daemon/attention/selection.py) owns request timing, subject selection,
  fairness, and consideration history. [daemon/pet_daemon/interaction/delivery.py](daemon/pet_daemon/interaction/delivery.py)
  owns message IDs, renderer acknowledgment, and bounded retries.
- **Activity and animation:** [daemon/pet_daemon/sessions/tracking.py](daemon/pet_daemon/sessions/tracking.py)
  tracks turns, tool calls, and runtime presence. [daemon/pet_daemon/sessions/processes.py](daemon/pet_daemon/sessions/processes.py)
  verifies process identities and liveness from the libproc reads in
  [daemon/pet_daemon/sessions/process_table.py](daemon/pet_daemon/sessions/process_table.py). [daemon/pet_daemon/behavior/controller.py](daemon/pet_daemon/behavior/controller.py)
  controls movement, gestures, and naps.
  [daemon/pet_daemon/sessions/sentiment.py](daemon/pet_daemon/sessions/sentiment.py) scores user prose with VADER using the
  [bundled lexicon](daemon/pet_daemon/sessions/data/README.md). The activity coordinator selects sentiment reactions and cooldowns.
- **Work and evidence:** [daemon/pet_daemon/work/](daemon/pet_daemon/work/) defines typed agent sessions,
  report contexts, checkout facts, and explicit PR, stack, and ticket links.
  Runtime session transitions supply accepted facts to [daemon/pet_daemon/work/ingest.py](daemon/pet_daemon/work/ingest.py).
  [daemon/pet_daemon/work/shared_work.py](daemon/pet_daemon/work/shared_work.py) joins stored sessions, reports,
  and repository observations into shared work stories with distinct session contributions.
  Report references can resolve later without
  using a checkout's later state to reinterpret the report.
  [daemon/pet_daemon/sources/](daemon/pet_daemon/sources/) collects hook, Git, and GitHub observations
  without assigning work to sessions or creating PR tasks.
  [daemon/pet_daemon/sessions/reactions.py](daemon/pet_daemon/sessions/reactions.py) tracks reactions to accepted session transitions.
- **Commentary and storage:** [daemon/pet_daemon/commentary/request.py](daemon/pet_daemon/commentary/request.py)
  builds bounded commentary prompts and captures their supporting facts.
  [daemon/pet_daemon/commentary/cognition.py](daemon/pet_daemon/commentary/cognition.py) runs model requests,
  summaries, and repetition checks against that selection.
  [daemon/pet_daemon/commentary/model.py](daemon/pet_daemon/commentary/model.py) adapts Anthropic responses.
  [daemon/pet_daemon/storage/](daemon/pet_daemon/storage/) owns SQLite persistence, transactions, and migrations.
  Session metadata, report context, and request history commit together.
  Reports retain captured text and provenance. [daemon/pet_daemon/work/history.py](daemon/pet_daemon/work/history.py)
  supplies report prose and derived references using the provider cleaners in
  [daemon/pet_daemon/text/harness_text.py](daemon/pet_daemon/text/harness_text.py).
  Reports retain their observed references; current checkout state remains separate. Accepted speech,
  message outcomes, and captured-subject consideration commit together.
  Schema changes always drop and recreate local storage. Never add data-preserving
  migrations. Newer schemas are rejected before writes.
  [Speech repetition checks](daemon/pet_daemon/commentary/repetition.py) use Apple's sentence embeddings through PyObjC.
- **Renderer:** [overlay/Sources/PetCore/](overlay/Sources/PetCore/) defines events and socket
  handling. [overlay/Sources/PetOverlay/](overlay/Sources/PetOverlay/) contains the AppKit app and view.
- **MCP:** [daemon/pet_daemon/mcp/server.py](daemon/pet_daemon/mcp/server.py) exposes bounded work context,
  report search, passage reads, and source changes to external agents. Its only writes
  are attributed workstream marks, which [daemon/pet_daemon/storage/workstream_marks.py](daemon/pet_daemon/storage/workstream_marks.py)
  stores as append-only events beside captured evidence.
  [bin/pet-mcp](bin/pet-mcp) starts the stdio server against local stored evidence.
  [daemon/pet_daemon/mcp/http.py](daemon/pet_daemon/mcp/http.py) supplies authenticated loopback
  HTTP transport and private token files. [scripts/pet-mcp-agent.py](scripts/pet-mcp-agent.py)
  manages its user LaunchAgent.
- **Notifications:** [daemon/pet_daemon/notifications.py](daemon/pet_daemon/notifications.py) runs a
  configured command for selected hook events through a durable, bounded outbox.
  See [docs/notifications.md](docs/notifications.md).
- **Configuration and sprites:** [daemon/pet_daemon/config.py](daemon/pet_daemon/config.py) and
  [daemon/pet_daemon/behavior/sprites.py](daemon/pet_daemon/behavior/sprites.py) load settings and packs.
  [pet.config.example.json](pet.config.example.json) lists settings.
  [scripts/fetch-assets.sh](scripts/fetch-assets.sh) starts asset import.

## Find verification

[daemon/tests/](daemon/tests/) contains Python unit and runtime checks.
[overlay/Tests/](overlay/Tests/) contains Swift core,
overlay, and asset checks. Start with `test_application.py` for a complete provider-to-acceptance example,
`test_architecture.py` for dependency boundaries, `test_work.py` for report attribution and observed associations,
`test_connected_work.py` for parent and subagent work across checkout layouts,
`test_work_runtime.py` for the intent-to-display path, or `test_runtime.py` for activity behavior
or the test named after the module you are changing. See the README's development
checks for automated checks, renderer builds, and desktop verification.
