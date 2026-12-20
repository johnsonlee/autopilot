# Delegating work while supervising

The shared supervisor owns priorities, user replies, cross-task decisions and final acceptance.
Read new user messages first. When a review, investigation or analysis would keep you from
responding, delegate the bounded work and return to `AP --json supervisor inbox --timeout 45`.
Do not wait synchronously for the helper. Keep control of approvals and verify findings yourself.

Use a native subagent for a short independent check when your CLI supports it. Respect explicit
user restrictions and the machine's capacity. Native subagents may inherit the supervisor's
tools and permissions. Give each only the task context it needs. The worker's own subagent
policy is unchanged.

## A persistent assistant for one task

For repeated investigations, use a separate session. Write a brief with the question, relevant
evidence or permitted source paths, constraints, and the result you need. Keep credentials,
personal data and unrelated task material out. The helper is for read-only analysis. Leave
changes to the assigned worker.

```
AP supervisor assistant start TASK --file brief.md
AP --json supervisor inbox --timeout 45
AP supervisor assistant status TASK
AP supervisor ack TASK TOKEN
AP supervisor assistant send TASK --file follow-up.md
AP supervisor assistant stop TASK
```

- `start` and `send` return after submitting a brief. Use `--file -` to read it from stdin.
  One assistant may serve each dispatched task. A paused supervisor, unavailable session
  inventory or insufficient capacity defers delegation. Leave room for ongoing work.
- An `assistant` event reports `ready`, `failed` or an unexpected `exited` session. It replays
  until acknowledged or superseded. Inspect `status`, validate the answer and acknowledge
  the current event before sending another brief. Retry a failed turn with `send`.
  After an exit, use `start` with a fresh brief. No automatic retry spends model time.
- `stop` retires just the helper, cancels any active turn and removes its current record.
  Closing the task also stops its assistant. Restarting the supervisor leaves helpers running.

## Session boundaries

The detached tmux session uses the supervisor's configured CLI in its own directory.
Codex, Claude and Devin run a new non-interactive model turn for each brief. Each receives
the latest 16,000 characters of redacted briefs and findings from successful turns in this
session. Failed turns leave that history intact. Supply older context again when needed.
The new brief and answer are limited to 16,000 characters each. Each turn times out at 30 minutes.
Idle helpers wait locally without sending model requests.

The launcher removes the Autopilot messaging token and parent session variables, disables
nested delegation in the helper CLI, and never places the brief on its command line.
Codex uses read-only mode, Claude only receives Read, Grep and Glob, and Devin runs in
normal permission mode. Local CLI configuration and account permissions still apply.
The helper runs as the same OS user. Use only trusted local CLIs and do not assume
filesystem or account isolation.
