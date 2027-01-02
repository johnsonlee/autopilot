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

**Briefing** puts pending user decisions first. Choose **Reply** to open the
matching conversation. Progress alerts appear on the affected task. Expand
the row to see the evidence and last sample time. Check the tracked PR and the
number of acceptance criteria met with evidence. Open **System resources** in
the sidebar for live meters. Resource waits appear on the affected tasks.
Viewing these summaries leaves the inbox untouched. The supervisor receives
compounding alerts in its inbox. Inspect them with `AP --json supervisor health`.

Expand a task for blockers and their causes, the work plan and evidence.
**Checked** records the latest health sample time. A task’s **Updated** column
shows the latest timestamp from its todos, acceptance reports, blockers or tracked PR. A dash
means there is no dated event. A worker heartbeat alone leaves this time unchanged.
The task header counts completed steps, excluding cancelled items and ongoing
monitors. **Details** lists current work and every acceptance criterion for the
round. Expand individual items to see supporting evidence. Past steps and
issues appear only when available. Conversations group updates by topic or
event. Adjacent supervisor assessments from one round share a heading.

[Inbox events](#inbox-events) · [Missing samples](#missing-samples) · [System](#system) · [Task progress](#task-progress) · [Compounding](#compounding) · [Dedicated supervisor review](#dedicated-supervisor-review)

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

## Missing samples

The supervisor watchdog runs outside tmux. It keeps the supervisor on standby,
recovers [supervisor assistants](assistants.md) and checks global deputies
and the RSI session every 30 seconds. While the console runs, it checks for a missing
watchdog every 15 seconds even when no browser is open. Use `AP supervisor
pause` to suspend recovery and `AP supervisor resume` to enable it again.
Closing the console leaves the watchdog running.

Codex uses the native goal API. A new task or a completed turn never ends
the service goal. On interruption the supervisor reopens the saved thread
and reactivates its original objective. A cleared goal, a block or an exhausted
budget suspends supervision for operator review.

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

The shared supervisor sends private capacity instructions to running, dispatched
workers with messaging. After two consecutive yellow samples one worker keeps
one serial heavy job and the others defer heavy starts. Red immediately asks
all workers to pause new heavy jobs. Keep doing light work. Let existing work
drain safely. Never kill a process or stop polling to enforce a limit. Network
and supervisor availability alone do not trigger these limits.

- Drain the worker inbox and apply the newest capacity instruction by message
  ID. Reply privately using its exact tag and actual concurrent heavy-job count,
  e.g. `[capacity:ID] applied jobs=0` or `[capacity:ID] blocked jobs=2 REASON`.
  If fully blocked, also register a resource wait below and reassess at expiry.
- Check the requested limits, pending and blocked replies in `supervisor health`.
  Follow up on blockers and on missing reports after three minutes. A read
  receipt tells you the message arrived. Verify the worker's report against
  actual load and available resources before resolving the incident.
- Two consecutive healthy local readings allow a gradual restart. Wait the
  individual delay in the release message, recheck the inbox and ramp up slowly.
  Clear any resource wait. A new restriction supersedes an older release.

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

For long jobs register expected results before starting work. Use the worker's
`autopilot_messaging` tool `progress` with `task` and an `outputs` array of `kind`
and `path` objects. The supervisor or an older worker can use the CLI.

```
AP progress TASK --file report.json --directory results --verified writer.log
AP progress TASK --wait build --seconds 300
AP progress TASK --wait none
AP progress TASK
```

- Paths are relative to the task directory. Supplying outputs replaces the
  current round's list. Omit them to retain it, pass `--clear-outputs` to clear
  it or just the task ID to inspect. Use up to eight paths with at most 16
  components and 1024 bytes each. Avoid links, journals and heartbeat files.
- Register a final or incremental deliverable as `file`. Use `directory` to
  count nonempty regular files directly inside a directory of at most 1024
  entries. A `verified` log up to 1 MiB counts distinct IDs from complete lines
  starting with `verified ID`. Existing results set a baseline. Only new evidence
  advances the clock. Counts and availability appear in health without names.
- Set `wait` and `seconds` (1–7200) when the entire task must wait for
  `resources`, a `build`, a `dependency` or an `external` service. Use
  `wait=none` on resumption. Expiry resumes active time. A fresh capacity
  release can end a resource wait sooner. Repeated waits without progress
  still trigger a two-hour check. Inspect failed checks and unresolved
  blockers even if the worker reports a wait.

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

## Dedicated supervisor review

The supervisor starts one self-improvement session per state directory by default.
An explicit stop persists until `AP supervisor rsi start`. It uses the supervisor's CLI and keeps its own bounded history across
restarts. Check `AP supervisor rsi status` or disable it with `AP supervisor rsi stop`.
Supervisor pause and resume also suspend and restore this session.

Open **Supervisor → RSI** (`#supervisor/rsi`) to see the last scan, active tasks
and the latest retrospective. The page uses the console's task poll. Opening
it leaves both inboxes untouched. Follow a task title to open its conversation.

Every minute RSI checks fresh watchdog samples and blocked steps for each open,
dispatched task. A second hit on the same obstacle, two failed rounds, a blocker,
an overdue wait or ten active minutes without new evidence can prompt immediate
advice. Ordinary waits for a decision, CI, a build or capacity pause stall checks.
Scanning continues during slow model turns.

When capacity allows, the configured agent reviews one task at a time, with
risks first. It receives anonymous counters from the current and prior samples.
New rounds and changes in risk can trigger a review immediately. Routine follow-up
requires changed measurements and at least ten minutes since the last review.
Live advice goes to the supervisor's local inbox. Check the named task and round
before intervening. Use `AP supervisor ack @rsi TOKEN` to acknowledge a finding.
The same issue stays acknowledged until it clears or the task moves on.

The cross-task retrospective separately checks recurring obstacles, relapses
and validated lessons. A new evidence ID and available capacity trigger that
review. An interrupted Codex
review resumes the same pending evidence ID on its private goal. Its inputs are
aggregate measurements, signal counts and redacted prior proposals. It has no
worker slot or messaging credential. The supervisor receives an `@rsi` event,
checks the proposal against the evidence and records a testable improvement
when justified. Acknowledge the review with `AP supervisor ack @rsi TOKEN`.
Completing the retrospective leaves a review for the same evidence available
until the supervisor acknowledges it. A new evidence ID supersedes that review.
Acknowledging it does not validate a lesson or authorize a release.
