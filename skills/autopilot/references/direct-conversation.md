# The direct conversation

**Supervisor** opens a private conversation even when there are no tasks.
The console checks whether the current supervisor session supports
`@supervisor`. When no session is running, it checks the watchdog that
would wake the supervisor. See `direct` in `AP supervisor status`. If
`direct_capability` is `unavailable` or `unverified`, the console blocks
new direct messages. Saved messages remain readable.

A paused supervisor or a missing CLI can delay replies. When direct
messaging is supported, messages wait in the inbox. Only a read receipt
or a reply confirms the supervisor saw them.

The inbox reports `@supervisor` until you reply. It has no worker, task record or
todos. Use `autopilot_messaging` with `task=@supervisor` for `inbox`, `history`
and `send` with `receiver=user`. Check history on resume or when `awaiting_reply`
is set. Keep task updates in their own conversations.

Create a task only on explicit request. Clarify missing goals, repositories,
deliverables or acceptance criteria first. Follow steps 1 and 2 of [SKILL.md](../SKILL.md),
passing `AP task new --direct-request <user-message-id>` with the ID of the request.
Retries return the same task. Proceed to step 3 only when the user also asks
to start work. Reply with the exact task ID and the last confirmed state
(created, launched or dispatched). Report any failed step and what to do next.
