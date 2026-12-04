# MCP tools and evidence

The MCP server answers questions about captured work. It reads local storage and
a private runtime snapshot published by the daemon. Workstream write tools append
caller marks to a separate local store. They never change captured evidence, send
commands to a harness, or change a repository. HTTP and stdio expose the same tools.

## Set up the server

### Local stdio

An external agent can read the pet's captured work through `bin/pet-mcp`, a stdio
MCP server. Configure your agent to launch the executable using its absolute path:

```json
{
  "mcpServers": {
    "devling": {
      "command": "/absolute/path/to/devling-assistant/bin/pet-mcp"
    }
  }
}
```

The server reads the configured local memory database. Keep the daemon running to collect
agent hooks, reports, and repository observations.

Use `--config /path/to/pet.config.json` to select another configuration, or
`--memory-file /path/to/pet-memory.sqlite3 --pet manifest-name` to select stored
records directly.

### Streamable HTTP

Stdio is the default transport. Start Streamable HTTP explicitly:

```sh
bin/pet-mcp --http --host 127.0.0.1 --port 18765
```

The endpoint is `http://127.0.0.1:18765/mcp`. The server accepts only loopback bind
addresses and exposes the same evidence and workstream mark tools. Every MCP request requires
an `Authorization: Bearer <token>` header. Missing or invalid credentials return
401. This uses a shared bearer credential, with no interactive OAuth login.

HTTP startup creates `state/pet-mcp.token` with mode `600` if it is missing.
Existing token files must belong to your user and have exactly those permissions.
Use `--token-file /private/path/token` to select another file. The default HTTP
credential grants reads. To enable writes, supply a separate private token file
with `--write-token-file /private/path/write-token`. The write credential can read
and write. The server never
prints the token and disables HTTP access logs. Keep the token in your remote
client's protected credential field, separate from its endpoint URL. To transfer
it through the macOS clipboard without printing it:

```sh
pbcopy < state/pet-mcp.token
```

To run the HTTP server at login and restart it after failures:

```sh
make install-mcp-agent
```

To enable HTTP writes for the LaunchAgent, pass
`ARGS='--write-token-file /private/path/write-token'` when installing.

The user LaunchAgent is `dev.devling.mcp`. It defaults to `127.0.0.1:18765`.
Its logs are `~/Library/Logs/Devling/mcp-stdout.log` and `mcp-stderr.log`.
Use `make restart-mcp-agent`, `make status-mcp-agent`, and
`make uninstall-mcp-agent` to manage it. Stop a foreground HTTP server before
installing the agent. To rotate the credential, remove the token file and restart
the service, then update your remote client's credential.

### Remote access through ngrok

Install and authenticate the [ngrok agent](https://ngrok.com/docs/gateway/endpoints/agent-cli-quickstart),
then install the persistent tunnel with your ngrok domain:

```sh
make install-tunnel-agent ARGS='--domain your-domain.ngrok.app'
```

The user LaunchAgent is `dev.devling.tunnel`. It forwards the configured HTTPS
endpoint to `http://127.0.0.1:18765`. The domain is stored in its plist and can be
changed by reinstalling with another `--domain`. The MCP agent runs separately.
Use `make restart-tunnel-agent`, `make status-tunnel-agent`, and
`make uninstall-tunnel-agent` to manage the tunnel. Uninstalling retains credentials.

Installation creates `state/pet-mcp-tunnel.secret` and renders
`state/pet-mcp-ngrok.yml` from [the policy template](../examples/pet-mcp-ngrok.yml).
Both private files have mode `600` and stay outside version control. The secret
survives reinstall and restart. Restarting renders the template again. To rotate
the tunnel secret, remove its file and restart, then update the remote client.

The traffic policy denies requests unless `x-pet-tunnel-key` contains exactly the
shared secret. It permits only GET, POST, and DELETE on `/mcp` and rewrites the
upstream Host to `127.0.0.1:18765`. The local MCP server also requires its separate
bearer token. These rules use ngrok's
[header variables](https://ngrok.com/docs/gateway/traffic-policy/variables/req),
[request rules](https://ngrok.com/docs/gateway/traffic-policy/examples/block-unwanted-requests),
and [Host header override](https://ngrok.com/docs/gateway/traffic-policy/actions/add-headers).

The endpoint can also carry other local MCP servers on their own paths. Each server
runs its own ngrok agent with an [internal endpoint](https://ngrok.com/docs/universal-gateway/internal-endpoints/)
such as `https://agent-rc.internal`. List the routes in `state/pet-tunnel-routes.json`, in
the shape of [the example](../examples/pet-tunnel-routes.json):

```json
[{"path": "/agent-rc/mcp", "forward": "https://agent-rc.internal"}]
```

Each route forwards GET, POST, and DELETE on exactly that path with
[forward-internal](https://ngrok.com/docs/traffic-policy/actions/forward-internal), after the
`x-pet-tunnel-key` check, so routed requests need the same header. The internal endpoint's
own policy sets its Host header and path, and its server checks its own bearer token. Paths
must differ from `/mcp`, and targets must be `https://<name>.internal`. Restart the tunnel
after changing routes.

Configure your remote MCP client for Streamable HTTP at
`https://your-domain.ngrok.app/mcp` with these protected
credentials:

| Header | Private source |
| --- | --- |
| `Authorization` | `Bearer ` followed by the value in `state/pet-mcp.token` |
| `x-pet-tunnel-key` | Value in `state/pet-mcp-tunnel.secret` |

To copy the tunnel secret without printing it:

```sh
pbcopy < state/pet-mcp-tunnel.secret
```

The public endpoint returns 403 without the tunnel header and 401 with that header
but no bearer token. Both credentials permit MCP initialization and `tools/list`.
Clients should omit the browser `Origin` header because the MCP server accepts
loopback origins only.

Tunnel lifecycle logs are `~/Library/Logs/Devling/tunnel-stdout.log` and
`tunnel-stderr.log`. The launcher suppresses ngrok's raw output so policy errors
cannot print the embedded secret. Ngrok request inspection is disabled. Keep the
account's [Traffic Inspector Full Capture](https://ngrok.com/docs/obs/traffic-inspection/http-requests)
disabled and exclude headers and bodies from log exports. Full Capture stores
unredacted credentials and work evidence.

## Find a thread

Call `workstreams()` for recent checkout and session threads. Each entry has a
stable opaque `id`, checkout, sessions, last agent activity, an extractive one-line
summary, and branch, PR, and ticket claims with their source passages. Pass that ID
to `workstream(id)` for detail.

Reports group by captured checkout. Reports without a checkout group by harness
session identity. No directory root or workbench layout is assumed. A branch
observation joins a checkout when its repository and branch identify one checkout.
Ambiguous branch observations remain separate. Explicit captured PR references can
join PR observations to a thread when the association identifies one thread.

The list includes threads with captured agent activity in the last seven days.
Observation-only threads qualify with a recent available checkout or open PR.
Repository refreshes do not extend a report thread's agent activity. This is a
recent-work list, not proof that every listed session is running. Use `sessions`
for process-verified sessions. A known thread ID remains readable after it leaves
the recent-work list.

`workstream(id)` returns the effective goal as `goal`, the first retained intent as `captured_goal`, the first intent for
each contributing session as `session_goals`, recent turns, decision/correction
candidates, question candidates, and current retained repository observations.
Checkout reuse can place several session goals in one thread. The first retained
intent may predate the latest task. Unknown goals remain null.

Branch, PR, and ticket claims retain their individual sources. A reported branch
is the branch captured with that report. Repository state remains a separate
observation with its collection time. A later checkout observation never rewrites
what an earlier report said.

## Mark a workstream

`mark_workstream(id, author, reason, ...)` appends caller judgments. Supply a caller
label in `author` and a nonblank explanation in `reason`. Optional fields are:

| Field | Values |
| --- | --- |
| `status` | `active`, `paused`, `blocked`, `waiting-review`, `done`, `abandoned` |
| `priority` | `focus`, `normal`, `background` |
| `tags` | A replacement list of free-form tags |
| `note` | A note of up to 2,048 characters |
| `goal` | A nonblank one-line goal, up to 240 characters |
| `title` | A nonblank one-line title, up to 160 characters |
| `blocked_on` | A description of the blocker, up to 512 characters |
| `snooze_until` | A Unix timestamp |
| `notes` | A replacement list of up to 16 typed work notes for the calling principal |

Omitted or null fields stay unchanged. An empty list clears shared tags or the
calling principal's typed notes. To clear fields, call
`unmark_workstream(id, author, reason, fields)`. Omitting `fields` clears the
shared fields and the calling principal's notes. A clear appends a history event.
`workstream_mark_history(id, limit, before)` reads events newest first. Follow
`next_before` for older events. Each event records author, authenticated principal,
timestamp, reason, operation, and changed fields. Field-level provenance retains
who last changed that field, even when another caller changes a different field.

Titles use a source-backed extractive label generated by Devling. Reads return
`title`, `title_provenance`, and `generated_title`. A caller title overrides the
effective title. Clearing it restores the generated title and Devling
attribution. A goal mark changes `goal` and `effective_goal`; `captured_goal` and
`session_goals` preserve the original intents.

`workstreams`, `current_work_context`, and `attention` exclude done, abandoned,
and future-snoozed threads. Blocked or focus threads rank ahead of normal threads.
Paused or background threads rank lower. Explicit active, blocked, waiting-review,
or focus marks can keep an older captured thread in `workstreams`. A blocked mark
also creates an attention item. Direct `workstream(id)`, source reads, search, and
evidence change queries remain available for hidden threads.

Marks have `basis: marked`, separately from `reported` and `observed` evidence.
They live in `<memory filename>.marks.sqlite3`, with mode `0600` and append-only
history. Write tools advertise `read_only_hint: false`. Stdio writes use the
local principal. HTTP uses the read bearer by default. Start the server with
`--write-token-file /private/path/token` to grant reads and writes to a separate
bearer. Its file has the same ownership and permission requirements as the read
token. History records the authenticated principal and the supplied `author`.
Any authorized writer can replace or clear shared fields. The earlier action
stays in history.

Notification rules can filter on effective marks. [Command notifications](notifications.md)

### Add typed notes about the work

Pass `notes` to `mark_workstream` with the ID from `workstreams`. Each entry has a
`kind` and the fields below. Actor values have `name` and optional `description`.
Session values have the harness `source` and `session_id`.

| Kind | Fields |
| --- | --- |
| `assignment` | `session`, `actor`, optional `acting_for` |
| `launch` | Child `session`, `by` |
| `wait` | `actor`, `on`, `detail` |
| `handoff` | `sender`, `to`, `work` |

The notes list replaces the caller's list for that workstream. Calls using the
same writer credential or local stdio share a principal. The supplied `author`
label appears in provenance. Read `mark.fields.notes.entries` for all current notes
with their individual provenance. Each entry has a `value` and a `provenance`
record containing the principal and author. Notes can give the pet something to
react to while the work is visible. Captured hooks and repository observations
still determine session activity and work evidence.

### Report human presence

Call `record_presence(status, author, reason)` with `available` or `away` when an
integration observes a change. Session and turn can identify an observed human
prompt. Include `renderer_event_id` if the observation describes a click the app
also reports. The renderer handles that click and updates the engagement clock
once. An `away` observation leaves the last engagement time intact. The server
records the time it receives the report.

## Catch up

Call `since(ts)` with a Unix timestamp. It returns retained sources changed strictly
after that time, grouped into the same threads. Caller mark changes are returned
separately. Reports use ingestion time when
available. Repository observations use collection time. Grouping uses all retained
context, including reports older than `ts`, while returned sources respect `ts`.

The result is a bounded snapshot. Repeated repository refreshes can appear as
changes. Overwritten observations and deletions are unavailable. Use source IDs
and revisions to recognize repeated evidence. This tool does not provide a durable
change-log cursor.

## See live sessions and attention

`sessions()` returns verified harness sessions with `working`, `idle`, or
`waiting_on_permission` state, joined to captured reports and repository context.
Each record includes a workstream ID, last activity, process-check time, waiting
kind/prompt, and `activity_uncertain`. State reflects the daemon's accepted hooks.
An uncertain activity flag qualifies that state.

The daemon publishes `<memory filename>.sessions.json` beside the configured
memory database every five seconds. The file is atomically replaced with mode
`0600`. Both the snapshot and each process observation expire after 15 seconds.
Sessions without verified live processes are excluded. Suspension publishes an
empty session list. Shutdown removes the publishing daemon's snapshot.

`live_available: false` means the snapshot is missing, stale, unreadable, or belongs
to another pet. An empty list in that case cannot establish that no harness is
running. Runtime source IDs begin with `session:` and remain readable through
`read_passage` while the matching session has fresh evidence. Their revisions can
change on each heartbeat. Runtime snapshots are not retained in `since`.

`attention()` returns these evidence-backed items:

| Kind | Meaning |
| --- | --- |
| `permission_pending` | A fresh live session is waiting for permission |
| `failed_turn` | The latest retained report for a session reports a failed turn |
| `unanswered_question` | A live idle session is waiting for an answer, or its latest assistant report contains a question |
| `stalled_pr` | An observed open PR's thread has no captured agent activity for at least 24 hours |

Failure, lexical question, and stalled PR items have `candidate: true`. A new
intent or later report supersedes a failure or lexical question. An explicit
runtime question wait has `candidate: false`. A stalled candidate does not establish
that the PR lacks GitHub activity. Verify live state before treating it as blocked.
Missing live evidence does not suppress retained failure and stalled PR candidates.

## Inspect decisions and original text

`decisions(query)` returns exact report excerpts containing explicit decision or
correction wording, such as “decided,” “we chose,” or “correction:”. Query words
must all occur in the excerpt, ignoring case. An empty query returns recent
candidates. Each result includes its thread, captured location/context, observation
time, and original source passage. These lexical candidates can include quoted,
negated, or superseded decisions. They are not a complete semantic decision log.

`workstream` uses the same decision extraction. Its open questions are lines with
question marks from the latest assistant report in each session. A later user
intent removes that session's earlier question candidates.

Use `context_search(query)` for broad report word searches and literal repository
observation searches. Use `read_passage(source_id, offset, length)` for original
text. Follow `next_offset` to continue a longer passage.

Identical progress and execution reports from one agent observation use one result
slot. The execution report supplies the result ID and provenance. Other stored
report IDs remain readable. Distinct turns and sessions keep separate results.

## Provenance and limits

Every summary, claim, excerpt, turn, and attention item carries supporting source
passages. Passages retain `basis: reported` or `basis: observed`, source timestamps,
revision, and a readable source ID. Report passages include observed, capture, and
ingestion times. Repository passages include `checked_at`. Runtime passages include
`observed_at` and the daemon runtime basis. Envelope `checked_at` records query time,
not a fresh collection of repository state.

Tools accept `limit` from 1 to 50. Thread lists and per-thread detail lists are
bounded separately. Inspect envelope `truncated` and per-thread truncation fields,
including `sessions_truncated` and `metadata_truncated`. Passage text defaults to
1,200 characters. `read_passage` accepts up to 12,000 characters at a time.

`current_work_context` retains the flat source selection API with checkout balance,
seven-day freshness ranking, and closed PR observations ranked last.
`relevant_changes(after)` retains the flat change API. Prefer `workstreams` and
`since` when exploring threads.

Restart the daemon with `make restart-agent` to publish live session snapshots.
Restart the HTTP MCP agent with `make restart-mcp-agent` to load tool changes.
Reconnect a stdio client to launch a fresh MCP process. The tunnel needs no restart.
