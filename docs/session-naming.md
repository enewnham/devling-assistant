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

Devling names a top-level conversation from its first recorded intent.
With a session lookup command, naming waits for a hook with a live binding
or work assignment. Conversations that end without a match get no proposal.
Devling sends up to 4,000 characters of the cleaned request, the work statement
from the conversation's latest story, and the available child ticket and PR
subjects to the configured model. The ticket comes from the request, the
work assignment or the branch. The PR subjects cover every observed PR the
conversation's requests pointed at, the rest of each PR's stack, and the
ticket's open PRs. The
notification redactor runs before generation. The model receives no separate
directory or branch.

## Renaming

Devling renames a conversation when its story says the work changed. Each
story update keeps a `work` statement: the overall task the conversation
serves, which follow-ups, reviews, commits and side discussions leave alone.
The story model sets `work_changed` when the developer moves to different work
or changes what the work covers, measured against the earlier work statement.
A story without an earlier work statement cannot mark a change.

A change triggers a rename if at least 30 minutes have passed since the last
attempt. Otherwise Devling checks again on the next user request.
The model receives the current name and keeps it when it still fits. Devling
then sends nothing. A drift rename carries `replaces` with the name Devling
last delivered. A receiver that finds another title there keeps that title.

Ask for a fresh name with `bin/pet-notify rename --harness <harness>
--session <thread> --request-id <id>`. The request runs the
same naming rules at once without the current name. Its callback echoes
`request_id`. An overlapping request gets an immediate `Busy` callback.
A conversation without a recorded intent gets
`error: "MissingIntent"`.

Aim for a few plain words, such as **Hold monitors**.
If the first answer contains an identifier or path, Devling gives that feedback
to the model once. A second identifier or path fails the attempt. Devling retries a timeout,
connection error, rate limit or server error once after one second. Authentication
errors require a working key and a daemon restart.

Each proposal replaces the stored name for that harness and thread.
The callback receives a JSON object on stdin with a stable proposal ID.

```json
{
  "proposal_id": "84c788a926a143059b06c40f97c19c71",
  "prompt_version": 4,
  "harness": "codex",
  "session": "native-session-id",
  "reason": "first",
  "cwd": "/path/to/checkout",
  "ticket": "WM-701",
  "first": "wm 701",
  "feedback": "an identifier",
  "name": "Hold monitors"
}
```

`reason` is `first`, `drift` or `request`. The optional `first` and
`feedback` fields describe a second request.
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
the stored first intent. A title supplied at launch is a placeholder: it stays
visible until the first proposal replaces it. The [session command](session-contract.md) supplies live conversations for startup recovery.
Removing the naming block disables naming.

## Current ticket titles

Ticket collection is optional and disabled by default. Add this block to
`pet.config.json` and restart Devling. Use a private file readable only by you
containing a `LINEAR_API_KEY=...` assignment. Relative paths start at the config
directory and `~` expands to your home directory.

```json
{
  "tickets": {
    "provider": "linear",
    "key_file": "~/.config/devling/linear.env",
    "refresh_seconds": 1800
  }
}
```

Devling looks for uppercase keys in user requests, Linear issue links, assigned
tickets and work IDs, branches and bracketed PR labels. It sends only the key
as a variable in a Linear issue query for identifier, title, URL and immediate
parent identifier. It shares requests across live sessions. New keys are due
immediately. Devling checks live targets every 30 seconds and refreshes each
ticket every 30 minutes by default. Explicit renames request a fresh lookup.

The private ticket cache beside the memory database stores the last successful
observation and the result of the latest check. Clearing memory clears this cache.
Naming waits up to six seconds for a lookup and uses a successful title before
a pasted link's subject. On failure it uses the available session, PR and link
evidence. A title edit alone does not trigger renaming or commentary.
