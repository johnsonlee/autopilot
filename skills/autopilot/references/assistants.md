# Delegating work while supervising

Each open task dispatched under shared supervision has one primary worker and two
read-only assistant slots by default. The worker and supervisor share that limit.
A slot starts a session on its first assignment. An unused slot costs no model
turns. Separate slots can investigate independent questions at the same time.

The worker owns implementation. The supervisor owns priorities, user replies,
cross-task decisions and final acceptance. Delegate work that would delay a reply
and return to `AP --json supervisor inbox --timeout 45`. Verify findings independently.

## Worker access

Use the `assistant` tool on `autopilot_messaging` with the assigned `task` ID.
For example, one assistant can check the acceptance criteria against test evidence
while another looks for overlooked failure cases.

| Action | Additional inputs | Result |
| --- | --- | --- |
| `list` | None | Task limit and slot summaries |
| `submit` | `slot`, `brief` | Start an assistant or give it a follow-up in the same session |
| `status` | `slot` | Inspect your assistant's result |
| `request` | `count`, `brief` | Ask the supervisor for a higher total limit and explain why |

Use a free slot or one you already own. Worker and supervisor briefs have separate
histories. Include the question, permitted source paths, constraints and evidence
needed. Keep credentials, personal data and unrelated task details out of requests.
Continue other work while the assistant runs. The supervisor receives completion
events and can notify you through the task inbox.

## Supervisor controls

```
AP supervisor assistant list TASK
AP supervisor assistant start TASK --slot 2 --file brief.md
AP supervisor assistant status TASK --slot 2
AP supervisor ack TASK TOKEN
AP supervisor assistant send TASK --slot 2 --file follow-up.md
AP supervisor assistant stop TASK --slot 2
AP supervisor assistant expand TASK --count 3
```

A worker's `[assistant-request]` arrives in the supervisor inbox. Consider the
independent work remaining, the user's constraints and available capacity. Only the
supervisor or local operator can raise the limit. Both `count` values mean the new
total. For example, increasing from two slots to three adds one slot. Raising the
limit starts no sessions. Tell the worker the decision and any constraints.

- `start`, `send`, `status` and `stop` default to slot 1. Use `--file -` for stdin.
  A paused supervisor, unavailable session inventory or insufficient capacity defers
  new assignments, even when a slot is free.
- An `assistant` event identifies the slot, owner and outcome (`ready`, `failed` or
  `exited`). Inspect the result, verify the evidence and acknowledge the event
  token for that slot. Tell the worker when its findings are available. An outstanding
  event replays until acknowledged or superseded. Another slot can continue working.
- After acknowledgement, retry a failed turn with `send` or replace an exited session
  with `start`. Retries require a new brief. Stopping one slot cancels its active
  turn and clears its record. Closing the task stops all its assistants. Restarting
  the supervisor leaves assistants running.

The watchdog restores supervisor-owned sessions after confirmed exits, keeping
their history and any unread result. When Codex has recorded the pending brief
in that slot's thread, the assistant resumes the same goal without submitting
another copy. An interruption without a matching pending turn produces one
`failed` event. Verify the result before issuing a new brief.
The first recovery attempt is immediate. Repeated attempts start 30 seconds apart
and double up to five minutes. A new brief resets the delay. Recovery waits for
available capacity and respects `supervisor pause`, `assistant stop` and task
closure. Worker-owned slots still report exits for manual review.

## Session boundaries

A detached tmux session uses the supervisor's configured CLI in its own directory.
Supervisor-owned Codex assistants keep an independent read-only goal per slot.
The goal waits between briefs. Claude and Devin receive the service goal with each
brief. Worker-owned assistants use one-shot turns. Each brief includes the latest
16,000 characters of redacted briefs and successful findings. The brief and answer
are each limited to 16,000 characters. Each turn times out at 30 minutes.
Idle sessions wait locally without model requests.

The launcher removes the Autopilot messaging token and parent session variables,
disables nested delegation and keeps the brief off the command line. Codex uses
read-only mode, Claude receives Read, Grep and Glob, and Devin uses normal permission
mode. Local CLI settings and account permissions still apply. Assistants share the
OS account. Use only trusted local CLIs and assume no filesystem isolation.

Native subagents are separate. The supervisor may use one for a short independent
check if the CLI supports it. Native subagents can inherit its tools and permissions.
Respect the user's delegation limits. Native worker subagents require explicit user
authorization and `task new --allow-subagents`.
