# The direct conversation

Choose the shared supervisor with `--agent` on `autopilot serve` or
`autopilot launch`. The choices are `codex` (default), `claude` and `devin`.
For example, `autopilot launch demo --agent codex -- claude` uses Codex as
supervisor and Claude as worker. Once the state directory has a configured
supervisor or a saved thread, omit the flag to reuse it. A different choice
is rejected to preserve the conversation.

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

Interpret the request in context. Answer questions and discuss proposals in
the chat. Follow up on an existing task in place. Ask one focused question
only when missing information affects delivery or permission to act.

“Fix the login bug” asks you to create the task, compose the prompt,
launch the worker and dispatch the work. “Create a task for the login bug”
asks you to record it only. Honor any timing, review or scope limits.
Follow [SKILL.md](../SKILL.md) and use
`AP task new --direct-request <user-message-id>` with the original request.
Retries return the same task. Check its state before dispatching.
Reply with the exact ID and confirmed state (created, launched or dispatched).
Report any failed step and the next option. Keep updates in the task conversation.
