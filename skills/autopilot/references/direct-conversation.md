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

## Telegram

Pair a dedicated bot only if you want Telegram to receive new Supervisor
replies across **all tasks**, including task titles and pending RSI proposals.
The approved account can give the supervisor assignments with the same
authority as the console user. Keep both the account and bot token private.

1. Create a bot with `/newbot` in [BotFather](https://t.me/BotFather).
   Use one with no webhook or other polling client. Enable topics in private
   chats if you want a separate topic for each task.
2. In **Settings → Telegram**, paste the token and choose **Continue**.
   The console checks it with Telegram. Keep it out of chats and shell commands.
3. Choose **Open Telegram**, tap **Start** and return within five minutes.
   Check the account name and numeric ID before choosing **Approve account**.
   Cancel if either is unfamiliar.

Send plain text to the bot to reach Supervisor. When topics are enabled,
the first new reply for a task creates its topic. Otherwise, reply directly
to a task update. Only open tasks managed by this supervisor accept replies.
The bridge ignores groups, other accounts, forwarded messages and attachments.
It does not copy old conversations or mark messages read. A reply may repeat
if delivery succeeds just as the connection drops.

The bot uses outbound HTTPS from a dedicated tmux session. It needs macOS
Keychain or Linux Secret Service with `secret-tool`. The watchdog can restart
the session after an interruption. **Disconnect** stops delivery and removes
the saved token. If the token leaks, revoke it in BotFather too. Disconnecting
leaves messages already delivered to Telegram in that chat.
