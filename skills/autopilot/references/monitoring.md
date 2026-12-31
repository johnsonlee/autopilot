# Supervisor health

Keep an overview of all assigned tasks. Respond to the user first. Hand off substantial
investigations to [an assistant](assistants.md) and return to the inbox. The supervisor
owns prioritization, approvals, communication and acceptance.

```
AP --json supervisor health
AP --json supervisor inbox --timeout 45
AP supervisor ack TASK TOKEN
```

In **Briefing**, **Supervisor health** summarizes system health, task progress
and compounding. Expand a signal for the evidence and last sample time. Open a task
from its progress row. Viewing the summaries leaves the inbox untouched. The
sidebar’s **System resources** panel shows only CPU, memory, disk and network usage.

## Inbox events

- `health` events include `monitor`, `level`, `change`, `since`, a summary and evidence.
  Use the exact `task` and `token` from the event to acknowledge it. For shared alerts
  the task field is `@system` or `@compounding`. These are scopes, never message recipients.
- Review the current evidence first. Acknowledge after handling or delegating.
  Until then the latest change per scope replays. A fresh incident, change of risk,
  escalation, recovery or loss of evidence supersedes the previous token. A repeat
  measurement of the same condition does not create a new incident.
- Tell the user about impact or a decision they need to make. Combine related
  changes. A signal grants no permission to approve, terminate or accept a task.
- Sampling runs under the existing watchdog. No console or model turn is needed.
  A pause suspends new checks. After three missed sampling intervals the console
  shows unknown. A stopped watchdog cannot report its own failure to the inbox.

## Missing samples

If you see **Health collector not running**, check `AP supervisor status`
to see which tasks are assigned and whether supervision is paused. Run
`AP version` with the same launcher the supervisor uses for its periodic
`AP --json supervisor inbox` call. Refreshing the console only reads samples.

After an in-place upgrade, the old watchdog may still be running. With active
assignments and supervision enabled, the next inbox read on 0.21 or later can
start a single monitor process alongside it, including PR polling. The original
watchdog keeps sole control of sessions until it exits. Verify fresh timestamps
with `AP --json supervisor health`. A running console needs the new backend and
assets. Updated instructions and native subagent settings take effect on the
next supervisor launch.

## System

While tasks are dispatched the watchdog checks load, available memory, free space
on the state volume, tmux and supervisor availability every 30 seconds. The same
capacity thresholds as `AP resources` apply. Defer new work under pressure and
serialize costly activity. Check `AP supervisor status` before intervention. The
watchdog already restores a confirmed dead supervisor. Never restart on uncertainty.

A TCP connection to github.com port 443 checks reachability. One failure warns,
two consecutive failures are critical. A failed endpoint does not establish a
machine-wide outage. Set `AUTOPILOT_MONITOR_HOST` in the environment that starts
the watchdog to choose another host. An empty string disables outbound probing.
The console shows latency or failure count without publishing custom hostnames.

## Task progress

Every 30 seconds the watchdog compares completed to-dos, achieved rounds, worktree
commits, deliverable revisions and PR checks or readiness. PR status is sampled
separately every 15 seconds. Small artifacts use a content digest, files over
1 MiB use size. A same-size rewrite of a large artifact needs other evidence.
A change is a reason to check the work. It cannot establish acceptance.

- Check after 15 active minutes without new evidence. Escalate after 45 minutes.
  Terminal chatter and phase changes alone do not reset elapsed time.
- Two consecutive failed rounds or three hits on the same unresolved obstacle
  in a round warrant earlier investigation. Check the cost recorded on obstacles.
- Mark explicit waits with `AP phase TASK wait-ci`, `wait-user` or `wait-review`.
  Record `AP phase TASK working` on resumption. Pending checks without actionable
  blockers also indicate a wait. Recheck waits at two hours. Verify the blocker
  before asking a worker to change course.

## Compounding

Every five minutes and when the assigned set changes, check the latest ten closed
non-fixture tasks in the retrospective. Count applicable lesson and round pairs,
coverage in prompts, confirmed avoidances, hits, unverified outcomes, recurring
obstacles, relapses, recorded time lost and script candidates. Missing evidence,
unstarted rounds and situations that never arose cannot establish a missed benefit.
Prompt inclusion alone cannot establish that a tool ran. No savings are estimated.

Investigate if the last two measurable tasks had hits without benefit, an obstacle
affected multiple tasks or a previously avoided obstacle returned. Check
`AP retro status`, verify the relevant revisions and search for existing scripts.
Prefer fixing a reusable tool to adding advice. Confirm the effect in future tasks.
