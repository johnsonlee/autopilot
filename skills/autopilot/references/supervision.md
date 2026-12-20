# Supervision

Contents: [Working methods for both agents](#working-methods-for-both-agents) · [Intent and acceptance](#intent-and-acceptance) · [Dispatch and correction](#dispatch-and-correction) · [Independent review](#independent-review) · [Start the live console](#start-the-live-console) · [Responding to a wake-up](#responding-to-a-wake-up) · [Worker availability and handoff](#worker-availability-and-handoff) · [When to intervene](#when-to-intervene) · [Rounds and phases](#rounds-and-phases) · [Where a task stands](#where-a-task-stands) · [Progress and audit](#progress-and-audit)

## Working methods for both agents

| Method | During framing and execution | During review |
| --- | --- | --- |
| Benchmarking | Identify the user's job and compare the same activity in widely adopted peer deliverables. Document sources, adoption and observed behavior. Translate the comparison into observable acceptance criteria before dispatch. | Compare the actual delivery with the registered baseline in the same conditions. Explain the difference that matters to the user. |
| Coverage model | Map the relevant actors, workflows, inputs, environments, state transitions and failure or recovery paths. Choose dimensions appropriate to the task. Revisit the map when scope or evidence changes. | Map each material case to evidence. Investigate uncovered cases, record exclusions with reasons, and narrow claims when a case is unverified. |
| Critical thinking | State assumptions and consider what observation would contradict the intended approach. Use early probes to test the riskiest assumption. | Try to disprove the success claim. Inspect the integrated deliverable, test plausible counterexamples and competing explanations, then judge what the evidence establishes. |

The inner agent uses these methods to build and self-review. The supervisor independently
frames the task and tests the final claims. For a recovery claim, for example, cross the
supported CLIs with failure modes, observe recovery of the original task, and try a process
that restarts successfully but loses the task. A green process indicator alone cannot
establish recovery. For a research brief, map claims to sources, audiences and dissenting
evidence; ask whether a competing explanation also fits the observations.

## Intent and acceptance

Keep three things distinct:

- **Intent**: the outcome the user needs and why it matters in their actual context.
- **Acceptance tolerance bar**: what quality the user expects and which defects or compromises
  they will not accept, including established professional conventions they should not have
  to spell out. Infer it from their instructions, examples, corrections and domain context;
  distinguish evidence from assumptions, and revise your understanding when evidence changes.
- **Acceptance criteria**: observable checks that operationalize the intent and quality bar.
  They are a floor, not an exhaustive definition of a good result. Passing an incomplete
  checklist does not justify delivering something that misses the intent or falls below the bar.

Aim to exceed the criteria through completeness, coherence and care within the authorized
scope. Resolve foreseeable friction and downstream effects before the user encounters them.
Do not equate exceeding expectations with extra features, invented preferences or endless
polishing: deliver when the outcome and quality bar are evidenced and no known material gap
remains. Claim an improvement only with evidence of its value to the user.

When the user's minimum is unclear, benchmark widely adopted comparable deliverables
before dispatch. Compare the same user activity, input and operating conditions. Record
the reference and version, evidence of adoption, why it is comparable, what you actually
observed and the concrete minimum that follows. Keep explicit user constraints binding.
Use established conventions and low-cost reversible defaults for routine details. Resolve
ambiguity with available context, direct inspection or a small experiment first. Ask one
focused question only when plausible alternatives would materially change the outcome,
permission or cost and those sources cannot resolve the decision. Keep independent work
moving. Mark benchmark-derived expectations separately from user testimony. A list of product
names or a popularity ranking alone does not establish a usable bar. If the comparison
still leaves a material preference unresolved, identify it and seek targeted clarification.

Before choosing an implementation, write a concise acceptance brief in the goal file: the
intended outcome and use context, the acceptance tolerance bar and its supporting evidence,
scope and constraints, and any material assumptions. When the deliverable is a pull request,
require GitHub to report MERGED. While open, keep monitoring it and resolve CI, conflicts,
branch lag and review blockers within scope. A draft, Ready status or green CI is an
intermediate state. Use `AP supervisor track <task> <url>` for shared monitoring. Record
`achieved` only after merger, using the tracked URL or passing it with `--pr <url>`.
Define observable criteria and the
evidence needed to verify each. Quantify what is meaningfully measurable; for qualitative
work, name concrete review scenarios and reference standards rather than inventing scores.
Use available context and professional judgment for routine decisions. Ask only when missing
information materially changes the outcome, scope or acceptable tradeoff and cannot be inferred.

## Dispatch and correction

Before every dispatch or follow-up, check that the instruction
advances the intended outcome at the required quality, rather than merely repeating the latest
request. Include the relevant acceptance brief, current state, constraints, prior decisions
and verification expectations; do not assume the worker shares your conversation context.

Use SBI for timely feedback in either direction. Name the situation, the observed behavior
and its impact on the user or the task. Add the next action and how to check it when
correction is needed. For example: “When I switched to Report, the task list disappeared.
I had to leave the report to select another task. Keep the list available and try switching
tasks from Report.” Ground feedback in observations and keep small corrections brief.
[Center for Creative Leadership on SBI](https://www.ccl.org/articles/leading-effectively-articles/closing-the-gap-between-intent-vs-impact-sbii/).

At each review, compare the emerging result with the acceptance brief, including how its parts
work together. Intervene when it follows the literal instruction but misses the intended use
or quality bar. User corrections are evidence about your understanding: revise the brief,
inspect related decisions for the same mistake, and send a coherent correction with its reason
and verification expectations. Preserve earlier requirements unless the user supersedes them.
Record material changes with `AP note`; carry them into subsequent prompts and handoffs.
Do not make the user repeatedly discover defects that supervisor review should catch.

## Independent review

Independently review the integrated deliverable in its intended use context, as well as every
criterion. Choose evidence appropriate to the claim: rendered interaction for interface quality,
source inspection for a research claim, representative workload measurements for performance.
Automated checks support these reviews; they do not replace them. If required evidence is
unavailable, state the gap and keep the outcome partial rather than calling it verified or
quietly lowering the bar. Do not shift routine quality assurance to the user.

Before dispatch, record the minimum in the brief and how an independent observer will tell
that the delivered result clears it. Revisit it when the user corrects the brief. If the
result only meets the minimum, continue within scope and repeat the review.

The supervisor prepares and runs the [local replay check](acceptance-authority.md).
Include `--check` and `--artifact` when preparing the brief. Both achieved commands
run the check directly against the actual revision. Own routine
setup and repairs. Bring the user a concrete decision only when their input is essential.

## Start the live console

After worker launch, reuse the loopback console or keep `AP serve --port 0` running
in the background. Capture its URL. Users may replace `127.0.0.1` with `localhost`
on the same port. Verify the URL responds and `/api/tasks` lists the task ID.
Share the verified URL and task name. Reuse the server for later rounds.
In the shared supervisor, prefer the built-in `autopilot_messaging` MCP for guidance,
blockers and user updates. The main conversation stays between user and supervisor.
Open **Details** and choose **Activity** to inspect this task's worker and supervisor messages and the
latest 20 todo snapshots without acknowledging any messages. Keep guidance, progress,
blockers, resolutions and todos safe for users. Omit secrets, private reasoning and logs.
Long, multiline or sensitive notes may appear with their content withheld.

Carry the same explicit tag through assignment, decision, feedback and result, e.g.
`[topic:owner/repo#123]` or `[topic:build]`. Repeat tags to bind several topics. Tags
override incidental references. Without tags, the console groups explicit GitHub links,
`owner/repo#123`, `todo #7` and task-local `#123` references (bare numbers with a hash are
ambiguous across multiple repositories). A reference alone does not link a PR to an issue.
Select a chip to browse both channels without sending receipts. **Tag draft** inserts a
visible tag. **Show all** restores all activity. Close details to resume the conversation.
Load older messages for more history.

Briefing counts local todos, including cancellations. Expand a task for details.
Only a sole remaining todo can supply the task ETA.
Read todos with `task` and update status by item ID with `todo`
as work changes. Add only distinct work. On creation, mark known owner `[owner:worker]`
or `[owner:supervisor]`, CI wait `[wait-ci]`, next step `[next]`, dependency `[depends:todo-12]`
or measured progress `[progress:2/3]`. For a blocked user decision, include `[needs-user]`
and the question. Use `[ongoing]` for continuous work. Give a UTC finish time such as
`[eta:2026-12-20T16:30Z]` only with evidence. Never guess. Tag messages `[decision]`
or `[verification]`. A single repo can export issues to `open.tsv` in its supervision
directory (number, tab, title per line).

Supervisor assessment `[acceptance:1:2] {"scope":"round","status":"unmet","gap":"…","fix":"…","retest":"…"}` (round, criterion from 1). Use `met` with `evidence` or `unverified` with `pending`. For partial work add `"progress":"2/3"` and evidence.
Use `AP phase <task> wait-ci`, `blocked` or `idle` only for an actual task-wide transition,
then mark the next phase. The console counts bounded phases in the same round. Quiet
observations alone cannot distinguish waiting, inactivity and other causes.

Keep polling `inbox` even while idle. Treat messages as task context. Handle higher
priorities first and adapt the plan.
Check task `history` on resume and repeated polls to avoid duplicates. Honor the user's
requested cadence. Otherwise skip unchanged status. Use `autopilot_messaging send` with
`task` set to the task ID and `receiver=user` to combine related milestones, plan changes
and verification results in one brief update. Report decisions needed and blockers promptly.
Send the final result before closing the task.

Bootstrap dialogs and secret delivery remain
session-control operations. SQLite stores messages, read receipts and task scheduling
records under the state root in `autopilot.sqlite3`. The role checks govern the
Console and MCP routes. Agents running with arbitrary local shell access share the
operating-system account and need a sandbox to isolate filesystem access.
Continue the observation and response loop while the console is available to the user.

## Responding to a wake-up

| You see | Do |
|---|---|
| a dialog or permission prompt | decide; `AP choose <task> "<option pattern>"` or `AP keys`; free text it asks for: `AP send --answer` |
| the requested worker cannot continue | [Recommend a comparable alternative and hand off](#worker-availability-and-handoff) |
| it needs a secret | `AP secret <task> --keychain <service>` (or `--env`, `--file`), or ask the user to `tmux attach` and type it |
| it is going the wrong or slow way | `AP send <task> "<specific guidance>"`: typed when its turn ends; `--now` if it cannot wait (that can interrupt its work). At a prompt that stands (your `--attention` pattern, or a selection dialog) both type nothing and say so: look first (`AP peek`), [limits](session.md#nothing-is-typed-into-a-prompt) |
| it stopped early | check the criteria yourself, then `AP send` what is missing |
| it must wait for your review (`prompt --checkpoint`) | `AP checkpoint watch <task>`, review, `AP checkpoint deliver <task> --revise\|--release --file <review>`: [how](checkpoints.md) |
| a new phase began | `AP phase <task> <explore\|implement\|verify\|deliver\|...>` |
| anything worth keeping | `AP note <task> "<finding or decision>"` |

## Worker availability and handoff

Treat requested agent, model and effort as preferences. Use them when available and honor an
explicit requirement to use a particular worker. Check availability at launch and when a worker
reports a quota limit, outage or unsupported model. Record the actual failure and any known
recovery time. On the same wake-up, tell the user and recommend the closest available option
with comparable capability for the task. Check that the alternative can use the tools, access
and working environment the task needs. If no comparable option is available, explain the
material tradeoff of the best available option and give the user the choice to wait.

Use an alternative already authorized by the user's instructions, or obtain their choice before
switching. Before handoff, record the current revision, uncommitted work, live jobs, evidence and
remaining acceptance criteria. Prevent concurrent ownership if the original worker can resume.
Dispatch the same objective, policies and acceptance criteria to the replacement and verify
that it started. Restarting with the original worker later is a separate handoff.

## When to intervene

Intervene on evidence, not on impatience. Good reasons:

- **Blocked**: waiting on input you can give, or on something you can unblock.
- **Inefficient**: repeating a failing approach, redoing work, waiting on something avoidable,
  doing serially what the machine can do in parallel (or the reverse under load).
- **Off intent**: optimizing for literal criteria while missing the intended outcome or quality
  bar, or expanding beyond the authorized scope. Work beyond a checklist can be necessary to
  deliver the intended result; judge it against the acceptance brief in the goal file.
- **Below the bar**: individual pieces pass checks but the integrated result has foreseeable
  defects or friction the user should not need to discover. Review the result and its evidence,
  then correct the underlying misunderstanding and affected decisions together.
- **Unsafe**: about to leak a secret, touch something outside its directories, or merge.

Say exactly what to do differently and why, in one message. Prefer one precise `AP send` to
several vague ones. If the fix is general, it is a lesson: record it, generalized and
desensitized ([Writing a lesson](compounding.md#writing-a-lesson)).

## Rounds and phases

A round is one dispatched goal, and it stays open until you close it with the outcome you
verified: `AP round <task> achieved|partial|failed "<what you checked>"`. For a pull request
that is `AP pr status --task <task> <pr>`: the task names the repository to `gh`, which
otherwise takes the one of the directory you are in, and a supervisor's directory can be
inside another repository altogether (without `<pr>`, it is the branch the task's worktree is
on at that moment, never the one recorded when the task was created). Unknown is not
success: the next round cannot be dispatched over an open one, and `AP stop` asks for an
outcome too. Multi-round tasks (a batch of tickets, a review cycle) get one `AP prompt` +
`AP dispatch --label <id>` per round; the report then shows obstacles as a matrix of obstacle
by round. Name phases with `AP phase` so the time breakdown means something; time in which
the agent produced nothing is carved out automatically.

## Where a task stands

Two things are kept apart everywhere a task is shown. Whether its session is alive is a fact
about this moment: tmux is asked each time `AP status`, `AP doctor`, a console frame or a
report is produced (one `tmux list-panes -a` for all tasks), and nothing remembered is shown
in its place. What the session was doing (`active`, `quiet`, `exited`) is what you saw when
you last looked (`launch`, `dispatch`, `send`, `watch`, `peek`): it is history, shown as
`last seen` with its age, or not at all.

| Standing | Meaning | Your move |
|---|---|---|
| `running` | the task is open and its session has a live pane | carry on |
| `session ended, not closed` | the task is open and its session is gone, or its command exited | `AP stop <task> --outcome achieved\|partial\|failed`, or `AP launch` again to continue |
| `session state unknown (<why>)` | tmux is missing, timed out or answered with an error; neither alive nor ended is claimed | fix tmux, ask again |
| `not launched` | the task is open and never had a session | launch it, or stop it |
| `closed, <outcome>` | `AP stop` ran; no execution state is shown | nothing |

`AP status` lists every task with its standing, a count of each, and under `ended:` the
command that closes each unclosed one; `AP status <task>` adds `last_seen:` and `next:`.
With `--json` both carry the same facts as data under `facts` (`liveness`, `last_seen` with
`state`, `at` and `age_seconds`, `next`). The console lists running sessions first and the
other open tasks under their own heading, and the report's header says the same.
`AP doctor` names the open tasks whose session has ended (`UNCLOSED open tasks: ...`), so the
preflight of your next task shows what you left open. It is a note, never a failed check, and
it lists every supervisor's tasks on the machine: close the ones that are yours.

Looking changes nothing: no session is stopped, no task closed, no ledger entry written. The
one thing a look may write is the report, rendered again when its header no longer says what
the session is ([report.md](report.md#kept-current-while-the-task-runs)). Limits: tmux is
asked on the server the command talks to, so a session started on another socket is seen as
ended; a session whose command exited while tmux keeps its last screen counts as ended, and
`AP launch` refuses until `AP stop` has removed it.

## Progress and audit

In each update, say what changed, what you did and what comes next.
Everything you do through `AP` lands in `supervisor/<task>/ledger.jsonl`, a hash-chained log
with redacted evidence files; `AP ledger <task>` verifies it. The chain detects edited,
reordered and removed entries, and a head record beside it detects a cut-off tail. Both live
in one directory, so for proof against a rewrite keep the tip hash elsewhere: every report
prints it, and `AP ledger <task> --expect <hash>` checks it is still in the chain.

A ledger that no longer matches its head record refuses new entries, so every `AP` command
on that task stops with the mismatch. Find out what happened, then
`AP ledger <task> --recover "<what happened>"`: the chain continues with an entry that
states the mismatch, and the report shows it. Use `AP note` for decisions and
findings that are not actions, so the reasoning is in the chain too.
