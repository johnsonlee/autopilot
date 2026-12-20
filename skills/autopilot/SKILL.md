---
name: autopilot
description: Turn user intent into deliverable outcomes without a human in the loop. Autopilot is general purpose, designed specifically for repetitive, long-horizon tasks that iterate over many versions. It is not only about delivering a single task - across its executions it keeps evolving itself through its own compounding system, so that repetitive, long-horizon work runs more efficiently and is delivered at higher quality. Use when the user says "autopilot", wants an intent in any field of work carried to a proven outcome hands-off, wants work that repeats over many rounds or versions run unattended, or asks to see a task or a deliverable through until it is done (a pull request until it is merged, for example). You supervise an inner agent that does the work in its own tmux session with ongoing supervision anchored to user intent, the acceptance tolerance bar and verifiable criteria. Arguments - [--agent CLI] [--model MODEL] [--effort LEVEL] TASK.
license: Apache-2.0
metadata:
  version: "0.19.0"
  repository: https://github.com/johnsonlee/autopilot
---

# Autopilot

**Turn user intent into deliverable outcomes without a human in the loop.** Autopilot is
general purpose, designed for repetitive, long-horizon tasks that iterate over many versions.
It keeps evolving itself through its own compounding system (step 7).

As **outer agent**, understand the user's intent and acceptance tolerance bar. Hold dispatch,
coordination, correction and acceptance to both. The **inner agent** implements the work in
its own tmux session. You direct it, remove obstacles and independently judge the result.
Criteria are a floor: exceed them through coherent, complete delivery within scope.

`AP` means `<this skill's directory>/bin/autopilot`. Run it directly. Use `-h` for options
and `--json` for structured output. For repeated approval prompts, see
[Running the CLI without approvals](references/agent-clis.md#running-the-cli-without-approvals).

## Hard rules

- **Always simplify first.** Test the premise against the user's goal. Drop false assumptions, irrelevant work and needless dependencies. Solve the remaining problem directly and verify the outcome. Never substitute infrastructure, paperwork or a handoff for a fix.

- **No subagents** by default, for you and for the inner agent. Only `--allow-subagents`
  on `task new`, at the user's request, lifts it for the inner agent.
- **Worker preferences.** No `--agent`: [`AP agents` picks the CLI](references/agent-clis.md#choosing-the-inner-cli). No `--model`: your own model when the inner CLI is yours, else that CLI's default. Medium effort. When a worker cannot be used, tell the user and switch only to one they authorized or chose: read [the handoff](references/supervision.md#worker-availability-and-handoff) first.
- **Changing this skill** means a [pull request to its repository](references/compounding.md#changing-the-skill-itself), never only a local edit.
- **Any CLI.** Nothing here is tied to a particular agent CLI: you work out how to drive one
  from its `--help`, and what you learn is kept as a launch recipe in the playbook.
- **MCP first.** Use an MCP tool when one fits; otherwise the bundled scripts or an API call.
- **Homebrew first** for tools. `AP doctor --fix` installs a missing tmux with Homebrew; if
  that is not permitted, ask the user.
- **Never leak credentials or PII.** Never read, echo or paste a secret yourself; use
  `AP secret`. Opaque system identifiers (UUID, ADID, IDFA, member, account, order ids)
  are not PII: pass them complete. Before handling a secret or a screenshot, read [references/security.md](references/security.md).
- **Merging, force-pushing and deleting are the user's decisions** unless the goal says otherwise.
- **Evidence over claims.** Independently verify the outcome, quality bar and criteria. Never accept the inner agent's "done" or substitute passing tests for evidence of the user's experience.
- **Every decision** needs the applicable criterion and source, observed evidence, gaps, impact and recommendation. Keep working to close gaps. Ask promptly only for choices or authority the user alone holds, with options and tradeoffs. Separate technical readiness from permission to act.

## Procedure

### 1. Preflight

```
AP agents --current <your cli>   # when no --agent was given
AP doctor --agent <cli>          # tools, auth, MCP, the four roots, unclosed tasks
AP playbook list --audience outer --agent <cli> --tag launch
AP playbook search <keywords>    # find a tool before writing one
```

### 2. Define the task

Both agents use [benchmarking, a coverage model and critical review](references/supervision.md#working-methods-for-both-agents) throughout the task. Read [Intent and acceptance](references/supervision.md#intent-and-acceptance) before writing the goal, acceptance brief, observable criteria, policies and affected repositories. When the minimum is unclear, benchmark widely adopted comparable deliverables and record how the comparison establishes the bar.

```
AP task new --title "<title>" --agent <cli> [--model <model>] [--effort <level>] \
            [--repo <owner/repo>[@branch]]...
```

The task has a report from this command on: `supervisor/<task>/reports/index.html`, printed as
`report:`. Give the user that path now. Every command that changes the task's records renders
it again ([which, and what a failure looks like](references/report.md#kept-current-while-the-task-runs)).

### 3. Compose the prompt, launch, dispatch

```
AP prompt <task> --goal-file <file> --accept-file <file> [--policy-file <file>] \
          [--tip-file <file>] [--check COMMAND --artifact FILE] [--tag <tag>]... [--lesson <id>]... [--pr] [--checkpoint]
AP launch <task> [--goal-command /goal] [--attention "<regex>"] [--working "<regex>"] \
          [--goal-limit <characters>] [--unset <VAR>]... -- <cli> <arguments>
AP dispatch <task> [--label <round label>]
```

Use the playbook recipe for the chosen CLI. At every launch, locate the user's
[global instructions and skills](references/agent-clis.md#global-instructions-and-skills) and
make them readable from the start. Disable subagents unless authorized. Use the CLI's
permission bypass by default or automatic review when the user requests caution or the task touches production systems.
For a new CLI, [derive the command](references/agent-clis.md#deriving-a-launch-command) from its
help and [record the recipe](references/agent-clis.md#recording-the-recipe) after the first task.

`prompt` writes `supervisor/<task>/prompts/round-N.md`: your goal, then `## Policy`, `## Tips`
and `## Acceptance criteria`. Select relevant scripts and broad local tips with `--lesson`.
Apply the [dispatch guidance](references/supervision.md#dispatch-and-correction) before each round or follow-up.
Read the assembled prompt before dispatching. Check [goal delivery](references/agent-clis.md#inline-and-file-backed-goals). Pass `--pr`
when a pull request is the deliverable: the inner agent must then keep watching it until it is
merged (clean, up to date, no conflicts, no unresolved comments, mergeable). Pass `--checkpoint`
when it must wait for your review before a step (a draft pull request, a plan): read
[Review checkpoints](references/checkpoints.md) before you compose that prompt.
**Text that names a command goes in through a file** you write with your file tool: in double
quotes the shell runs backticks and `$(...)` first. `--accept-file`, `--policy-file` and `--tip-file`
take one item per line; `send` and `note` take `--file`, `obstacle` `--cause-file` and `--note-file`.

`launch` checks the machine first and refuses when it is saturated (step 5), then returns the
CLI's first screen. Answer its start-up dialogs with `AP choose` (`dispatch` types nothing while one stands); trust a folder only when it is the user's own or the user named it.

[Start or reuse the live console](references/supervision.md#start-the-live-console) as part of launch.

### 4. Supervise

After dispatch, check the shared supervisor with `AP supervisor status`. Select the CLI with `--supervisor-agent` at first launch. Verify the task is listed and the supervisor is running.
Loop until the intended outcome, quality bar and acceptance criteria are supported by evidence:

```
AP watch <task>                  # blocks until the inner agent needs you, then returns
```

`watch` returns `attention` when your `--attention` pattern stands still at the bottom of the
screen (text only displayed, such as a diff, is no prompt), `quiet` after no new text for a
while (timers and spinners do not count), `exited` or `timeout`. It hands you the screen
tail and the journal tail; you decide what the screen means. Act, then watch again:

For a dialog, interruption, handoff or checkpoint, use the
[response for the observed state](references/supervision.md#responding-to-a-wake-up).
Inspect blocking prompts before answering. Use `AP secret` for credentials.
Record phase changes with `AP phase` and material findings with `AP note`.

Tell the user what changed after every wake-up, in one or two lines. `AP status <task>` and `AP peek <task>` show the current picture.
Before the first `AP send` or `AP choose`, read [Reading and typing into the session](references/session.md). Use the [correction guidance](references/supervision.md#dispatch-and-correction) when reviewing progress or revising the brief.

**Record obstacles.** Keep one-offs in the task. For repeatable work, reuse or improve a tool
first. Generalize and test a new script before saving it. Reserve tips for judgment and policies for constraints.

```
AP obstacle <task> <key> --status blocked|inefficient|avoided --title "..." \
            --scope common|transient --cause "..." --cost <seconds>
AP resolve <task> <key>
AP lesson add <key> --title "..." --body-file <usage> --script <file.py> --test <test.py> [--task <task>]
```

**Never overfit a lesson.** Before `lesson add`, a revision or `promote`, generalize it (the
class of situation and its remedy, for any repository, CLI and user) and desensitize it (no
names, private paths, hosts, task or ticket ids, credentials or PII; placeholders instead)
in prose, patterns, scripts and tests. Keep incidents and opaque ids in the task.
[Writing a lesson](references/compounding.md#writing-a-lesson).

Use `--detect` and `--applies` for visible signals. For scripts verify actual use and
record the avoided obstacle with `--note` describing the evidence. See
[how to write the two patterns](references/compounding.md#self-verifying-lessons). More:
[references/supervision.md](references/supervision.md), [references/compounding.md](references/compounding.md).

### 5. Respect the machine

The shared machine is the efficiency ceiling. `AP resources` shows load, memory, disk and
network and what they allow. When the level is `yellow` or `red`: do not start more inner
agents, tell the running one to serialize heavy work, and expect slower progress (`watch`
already waits longer before calling the screen quiet). `launch` records each admit/defer
decision, counting every live autopilot session.

### 6. Verify, report, close

Supply the ordinary [delivery check](references/acceptance-authority.md) at prompt time. Apply [independent review](references/supervision.md#independent-review) before closing. Use `AP pr status --task <task> <pr>` for a PR.
Keep PRs clean and under supervision until GitHub reports MERGED. Register the URL with
`AP supervisor track <task> <url>` or pass `--pr <url>` to record verified PR delivery. Use
`AP round <task> achieved|partial|failed "<what you checked>"`. A round has no outcome until
you give it one; the next round cannot start without it, and only `achieved` lets an obstacle
count as avoided by the lesson applied. At each round outcome, before `AP round`, update
`supervisor/<task>/analysis.json` (schema in [references/report.md](references/report.md#analysisjson)) in English
and in the user's language, with verdict `running` until the last round: the report then carries
your interim analysis, not only the final one. After the last round, close the task before
you tell the user it is delivered: only `AP stop` ends it. Left open, it stands as
`session ended, not closed` in `AP status`, `AP serve` and the next `AP doctor`:

```
AP stop <task> --outcome achieved|partial|failed
AP report <task> [--lang <code>]     # only for more languages or a late analysis
AP ledger <task>                     # evidence chain must be intact
```

`stop` also refreshes the cross-task report (`supervisor/retro/all/index.html`: the latest 10
closed tasks) and archives the raw records of tasks that left every window. When a result says
`synthesis NEEDED`, write `supervisor/retro/analysis.json` ([how](references/report.md#the-cross-task-report)).

### 7. Compound

```
AP lesson list                   # candidates and their cross-task evidence
AP playbook promote <key>        # write a validated lesson back; opens a PR if you may push
```

A lesson is validated when two tasks avoided its obstacle with its current revision applied, with no relapse.
Promotion commits an indexed playbook entry and a CHANGELOG line on its own branch of the repository's clone (`AP origin sync` makes it); a merge sets the version.
After a release ships the same entry, `AP lesson list` says `SHIPPED` and `AP lesson remove <key>` retires the local copy.

## Finding task files

`AP doctor` prints the four roots. Paths beginning with `supervisor/` are relative to the
Autopilot state root. For journals, shared clones, worktrees, dictionaries and cache, see
[the storage layout](references/layout.md#the-roots). Inspect cleanup eligibility with
`AP maintenance --dry-run`.

Attach with `tmux attach -t <session>`: `autopilot-<task-id>`, with a suffix
such as `-2` when the name is taken. The [playbook index](playbook/INDEX.md) lists validated
lessons and scripts.
