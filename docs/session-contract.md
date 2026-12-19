# Session integration

Set `sessions.command` to an argv array naming a local executable. Devling keeps it running with the same restricted PATH as notifications. Exchange one JSON object per line on stdin and stdout, in order. Flush after each reply.

```json
{"operation":"resolve","harness":"claude","session":"thread","terminal":"tab"}
{"binding":{"session_id":"stable-id","instance_id":"terminal-incarnation"},"assignment":{"work_id":"WM-807","ticket":"WM-807","pr":"org/repo#42","branch":"WM-807"}}
```

Return {} for no unique live match. Both binding IDs are required. Assignment fields are optional. A hook event can supply these same objects and a terminal directly. A configured resolver supersedes supplied facts. Children inherit neither. The hook adapter accepts ZMX_SESSION as a terminal hint except from the shared Codex server, where it looks up the thread in Kitty.

For `{"operation":"list"}` reply with `{"sessions":[]}`. Each entry supplies harness, session, terminal, needs_name (boolean), binding and any assignment. Devling uses live sessions for recovery. No prompt or title is needed.

Notifications carry terminal and captured facts unchanged across retries. Receivers verify both IDs and conversation before routing. Naming callbacks identify the harness, session and terminal and carry a proposal ID, reason and name or error. Both commands receive JSON on stdin and acknowledge by exiting zero.

Send `{"kind":"rename_session","harness":"claude","session":"thread","terminal":"tab","request_id":"unique"}` as a UTF-8 Unix datagram to the daemon socket (default /tmp/pet-daemon.sock). The naming callback echoes request_id.

## Desktop routing

When desktop notifications are enabled, a separate instance of the session
command handles these JSON-lines operations.

- `desktop` returns `{"title":"Caliper"}` for a personal, unseen event in a
  uniquely verified session. Return `{}` to skip or withdraw it. Check whether
  permissions and questions are still pending. Asynchronous question tools can
  return while the question is still on screen.
- `focus` revalidates the captured conversation and terminal instance, then
  focuses the matching session. Return `{}`. Never reopen a missing session.
- `desktop_ready` carries no arguments and returns `{}`. It signals availability
  every five seconds while macOS alerts are authorized. Let terminal alerts
  through when the signal expires.

Both desktop checks and focus requests include the following fields.

```json
{"operation":"desktop","harness":"claude","session":"thread","terminal":"tab","session_id":"stable-id","instance_id":"terminal-incarnation","captured":"1797712584.25","event":"completion","tool":""}
```

The capture time is in Unix seconds. Event values are `completion`, `error`,
`permission` and `question`. The tool name can be empty.
