# Session integration

Devling identifies a conversation by its harness and native session ID. The same
ID in two harnesses identifies two conversations. The three commands below are
optional. Configure each as an argv array. They run with a restricted system PATH.

## Session lookup

Devling keeps `sessions.command` running. Exchange one JSON object per line on
stdin and stdout, in order. Flush after each reply. For example, a lookup and
its reply can look like this.

```jsonl
{"operation":"resolve","harness":"claude","session":"thread"}
{"binding":{"session_id":"local","instance_id":"instance"},"assignment":{"branch":"fix"}}
```

Return `{}` without a unique live match. The optional binding contains two
opaque IDs supplied by the integration. Together they let a receiver detect a
changed destination before acting on a delayed event. An assignment may include
`work_id`, `ticket`, `pr` and `branch`. Devling keeps these separate from observed
checkout facts. A top-level hook may supply both objects directly. A configured
resolver supersedes hook values. Child sessions inherit neither.

For recovery, return live sessions with a boolean `needs_name` and any captured
facts. Omit prompts and titles.

```jsonl
{"operation":"list"}
{"sessions":[{"harness":"claude","session":"thread","needs_name":true,"binding":{"session_id":"local","instance_id":"instance"}}]}
```

## Callbacks

[Notifications](notifications.md) and [naming](session-naming.md) commands each
receive one JSON object on stdin and acknowledge it by exiting zero.
`notify.command` receives the conversation and captured facts unchanged across
retries. Verify the binding and conversation before routing.
`naming.command` receives the harness, session, proposal ID, prompt version,
reason and either a name or an error.

To request a fresh name, send this UTF-8 JSON datagram to the daemon socket
(default `/tmp/pet-daemon.sock`).

```json
{"kind":"rename_session","harness":"claude","session":"thread","request_id":"unique"}
```

The callback echoes `request_id`. If naming is in progress for that conversation,
the overlapping request gets an immediate callback with `"error":"Busy"`.
The original request continues.

## Desktop routing

A separate instance of `sessions.command` handles desktop notifications.
Devling echoes the captured binding IDs for each check and click.

```jsonl
{"operation":"desktop","harness":"claude","session":"thread","session_id":"local","instance_id":"instance","alert_id":"a","captured":"1797712584.25","event":"completion","tool":""}
{"operation":"focus","harness":"claude","session":"thread","session_id":"local","instance_id":"instance"}
```

- `desktop` returns a title such as `{"title":"Release"}` for an unseen event
  that belongs to the user. Return `{}` to skip it. Check that a permission
  request or question still needs an answer. An asynchronous question can
  outlast its tool call.
- `pending` takes the same fields and checks whether a prompt remains open,
  even if the user has seen it. Return `{}` to withdraw it.
- `focus` revalidates the conversation and binding, focuses the matching live
  session and returns `{}`. Never reopen a missing session.

Capture time is in Unix seconds. Events are `completion`, `error`, `permission`
and `question`. The tool name can be empty.
