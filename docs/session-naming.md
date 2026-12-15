# Session naming

Naming is disabled by default. Enable it with a `naming` block in
`pet.config.json`, then restart the daemon with `make restart-agent`:

```json
{
  "naming": {
    "command": ["/absolute/path/to/naming-command"],
    "timeout_seconds": 10
  }
}
```

Devling uses the first recorded intent of a top-level conversation in zmx.
It sends up to 4,000 characters of cleaned user prose and the available child
ticket and PR subjects to the configured model. The subjects come from the
ticket link and the PR observed for the request. The notification redactor
runs before generation. The model receives no separate directory or branch.

Aim for a few plain words that fit a phone slot, such as **Hold monitors**.
If the first answer contains an identifier or path, Devling gives that feedback
to the model once. A second identifier or path fails the attempt. Devling retries a timeout,
connection error, rate limit or server error once after one second. Authentication
errors require a working key and a daemon restart.

Each proposal replaces the stored name for that harness and thread.
The callback receives a JSON object on stdin with a stable proposal ID.

```json
{
  "proposal_id": "84c788a926a143059b06c40f97c19c71",
  "prompt_version": 2,
  "harness": "codex",
  "session": "native-session-id",
  "thread_id": "native-session-id",
  "zmx_session": "terminal-session",
  "cwd": "/path/to/checkout",
  "ticket": "WM-701",
  "first": "wm 701",
  "feedback": "an identifier",
  "name": "Hold monitors"
}
```

The optional `first` and `feedback` fields describe a second request.
The nullable `ticket` field supplies the ticket badge. PR subjects help name
the session. The callback never assigns a PR.
A generation failure supplies the exception class in `error` and omits `name`.
The receiver records the failure and leaves the displayed name alone.

A failed callback gets two retries
with the same bytes after one and two seconds. The command uses the same fixed
system PATH and process timeout as [notifications](notifications.md).
Devling records a name only after the callback succeeds. If generation or delivery
fails, the next user request can trigger naming from the original intent.
At startup, Devling retries missing live titles and unfinished attempts from
the stored first intent. A title supplied at launch stays visible until a
proposal succeeds. If only the workstream group still shows `Naming…`, Devling
sends `group_only: true` with the conversation identifiers. Agent-rc uses the
current title for the pending group without editing the session or its badges.
Removing the naming block disables naming.
