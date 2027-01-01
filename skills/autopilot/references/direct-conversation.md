# The direct conversation

**Supervisor** opens a private conversation even when there are no tasks.
The shared supervisor and its messaging service must both support `@supervisor`.
Check `direct` in `AP supervisor status`. If a legacy session or watchdog is
running, the console blocks new direct messages. Update the supervisor when
it is safe to do so. Updating the console alone cannot enable direct chat.
For a compatible but paused supervisor or a missing CLI, messages wait in
the inbox. Only a read receipt or a reply confirms the supervisor saw them.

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
