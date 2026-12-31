# Supervisor health

Keep an overview of all assigned tasks. Respond to the user first. Hand off substantial
investigations to [an assistant](assistants.md) and return to the inbox. The supervisor
owns prioritization, approvals, communication and acceptance.

```
AP --json supervisor health
AP --json supervisor inbox --timeout 45
AP supervisor follow SCOPE TOKEN --action "Check the change against the original inputs"
AP supervisor follow SCOPE TOKEN --action "Investigate the failing check" --assistant TASK:SLOT
AP supervisor resolve SCOPE TOKEN --evidence "Independent replay passed on unchanged inputs"
```

The console shows the same three signals at the top of **System status**. Expand a
signal for the evidence and last check time. Open a task from its progress row.
Opening the panel leaves the inbox untouched.

[Inbox events](#inbox-events) · [System](#system) · [Task progress](#task-progress) · [Compounding](#compounding)

## Inbox events

- Use the latest event's `task` as SCOPE and its `token` as TOKEN. Global scopes
  `@system` and `@compounding` are never message recipients. A health alert
  stays open across restarts. `supervisor ack` cannot dismiss it.
- Start work and record your action with `supervisor follow`. For a longer check,
  first start a supervisor-owned [assistant](assistants.md) on the affected task
  and pass its busy slot as `--assistant TASK:SLOT`. For a global alert pick a
  relevant dispatched task. Keep ownership of the decision and verify the result.
- Check assistant results and new evidence. If the helper fails, take over or
  reassign promptly. The inbox reminds you after five minutes even when the risk
  is unchanged. Reassess and record the next action until the problem is fixed.
  A risk change or escalation requires a fresh response with the new token.
- Reproduce the original failure and verify the fix independently. Close with
  `supervisor resolve` and specific evidence only after a fresh healthy sample
  taken **after** the follow-up. An expired or unknown sample cannot close it.
  Recovery alone still needs review. If recovery arrived before you took ownership,
  record the investigation and verify against the next sample. Resolve any progress
  alert before declaring its task successful. A failed or cancelled task can still stop.
- Tell the user about impact or a decision they need to make. Combine related
  changes. A signal grants no permission to approve, terminate or accept a task.
- Sampling runs under the existing watchdog. No console or model turn is needed.
  A pause suspends new checks. After three missed sampling intervals the console
  shows unknown. A stopped watchdog cannot report its own failure to the inbox.

An in-place upgrade can leave the previous watchdog active. On the next inbox
read a single monitor process supplements it, including PR polling. The original
watchdog keeps sole control of sessions until it exits. Verify fresh timestamps
with `AP --json supervisor health`. A console already running needs to load the
new assets and backend. New supervisor instructions and native subagent settings
take effect on the next supervisor launch.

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
Missing ledgers remain visible. Only a missing ledger for a started task can hide
an outcome. Prompt inclusion alone cannot establish that a tool ran.

Investigate if the last two measurable tasks had hits without benefit, an obstacle
affected multiple tasks or a previously avoided obstacle returned. Check
`AP retro status`, verify the relevant revisions and search for existing scripts.
Prefer fixing a reusable tool to adding advice. Confirm the effect in future tasks.

Check a suspected relapse against the original task ledger and independent evidence.
A successful frozen install, an update message or a file name alone cannot establish
dependency drift. Compare the original pins, sources and checksums. For a confirmed
false positive, use `AP dismiss TASK KEY --round N --evidence "what disproves this hit"`.
This preserves the detector event, appends a correction and refreshes the reports.
It gives no avoidance credit. For a real obstacle use `AP resolve TASK KEY --how TEXT`
after fixing it. That hit still counts. Verify the new totals and the next sample.
