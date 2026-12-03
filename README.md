# autopilot

[![CI](https://github.com/johnsonlee/autopilot/actions/workflows/ci.yml/badge.svg)](https://github.com/johnsonlee/autopilot/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/johnsonlee/autopilot)](https://github.com/johnsonlee/autopilot/releases/latest)
[![License](https://img.shields.io/github/license/johnsonlee/autopilot)](LICENSE)

**Turn user intent into deliverable outcomes without a human in the loop**

autopilot is general purpose. State an intent in one line, in any field of work, and it
carries that intent to an outcome it has proven. It is designed specifically for repetitive,
long-horizon tasks that iterate over many versions.

autopilot is not only about delivering a single task. Across its executions it keeps evolving
itself, so that repetitive, long-horizon work runs more efficiently and is delivered at
higher quality. That comes from its own compounding system: every obstacle an execution meets
is recorded with what it cost, its remedy becomes a lesson that later executions start with,
and a lesson that has proven itself is written back into autopilot and released as a new
version.

```
/autopilot translate each chapter in book/en/ into Japanese under book/ja/, keeping every heading, figure and link
/autopilot migrate each service in services/ to the new logging API, one pull request per service
```

You start it from an agent CLI in your terminal. [Install](#install) it, then see the
[quick start](#quick-start).

## Why

Work that repeats meets the same obstacles again: the same prompt, the same dead end, every
round and every version. Unless something changes between executions, each one pays for them
again.

autopilot changes itself between executions. It is built so that an obstacle costs time once;
after that, every execution starts with its remedy. That is where the more efficient
execution and the better delivery quality come from, and both accumulate as the executions
add up.

### How it evolves: the compounding system

- **Obstacles, with their cost.** Each obstacle is recorded when it is seen: whether it
  blocked the work or only wasted time, how many seconds it cost, and whether it will recur
  in other tasks.
- **Lessons.** The remedy is kept as a lesson: a tip, a policy or a tested script.
  `autopilot prompt` puts every matching lesson into the prompts of later rounds and later
  tasks, so they start with the remedy.
- **Evidence that collects itself.** A lesson with `--detect` and `--applies` screen patterns
  verifies itself: each round records from the screen whether the obstacle occurred or was
  avoided. Only a round whose outcome the supervisor verified counts as an avoidance.
- **Validation.** A lesson is validated when its current revision was avoided in two tasks
  with no relapse.
- **Write-back.** `autopilot playbook promote` writes a validated lesson into the skill's
  [playbook](skills/autopilot/playbook/INDEX.md) and, with push access to this repository,
  opens a pull request. Once merged, it ships in the next versioned release, recorded in the
  [changelog](skills/autopilot/CHANGELOG.md).
- **Launch recipes.** How to start a given agent CLI is worked out once and kept.
- **Reports that compare rounds.** A task can run many rounds, such as one per chapter, per
  ticket or per version. Its report shows obstacles as a matrix of obstacle by round, the
  time each round took and the obstacle burn-down, so you can see whether later rounds went
  better than earlier ones.

### What stands in for the human in each execution

| What a person would do | What does it instead |
|---|---|
| Decide what "done" means | Before any work starts, your request becomes a goal with quantified acceptance criteria. |
| Answer prompts, notice a stall, redirect | A supervising agent watches the working agent's terminal. It is woken by a blocking prompt or a screen that stopped producing text, answers the dialog, and sends specific guidance when the work is blocked or going the wrong way. |
| Check the work | The supervisor verifies each criterion with its own commands. The working agent's "done" is not accepted as evidence. |
| See the deliverable through | The supervisor keeps watching until every criterion holds. A pull request, for example, is watched until it is merged, and kept up to date with its base, free of conflicts and unresolved review comments, with every check green. |
| Account for what happened | Every action and observation goes into a hash-chained ledger, and each task ends with a report. |

### What you decide

Nobody attends the run. These decisions are yours:

- **The intent.** You state it. If an acceptance criterion cannot be made measurable, the
  supervisor asks you before it starts.
- **Secrets and logins.** The supervisor never reads a secret. It types one into the session
  from a keychain entry, an environment variable or a file, or asks you to attach to the
  session and complete the login yourself.
- **Trust beyond the task.** A CLI's trust-this-folder dialog is answered with yes only when
  the folder is yours or you named it. A prompt that goes beyond the task's policy is brought
  to you.
- **Merging, force-pushing and deleting.** They are yours unless your goal says otherwise.
  Until then a pull request is kept mergeable, for your repository's rules or for you.

Removing the approvals has a cost: the working agent runs with permissions bypassed by
default. Read [Security](#security) before the first run.

## How it works

autopilot runs a task with two agents. The agent you are talking to becomes the **outer
agent**: supervisor and mentor. It starts an **inner agent** in its own tmux session, which
does the work under a goal. What the outer agent learns is carried into the next task, and
what proves itself there becomes part of autopilot.

```mermaid
flowchart TB
    you(["You"])

    subgraph outer["Outer agent (the agent CLI session you are in)"]
        supervise["Supervises and mentors<br/>through the autopilot CLI"]
    end

    subgraph session["tmux session: autopilot-TASK-ID"]
        inner["Inner agent (same CLI and model by default)<br/>works under a goal with<br/>Policy, Tips and Acceptance criteria"]
    end

    ledger[("Ledger and evidence<br/>hash-chained, redacted")]
    report["Evolution report<br/>one HTML file per task"]
    playbook[("Playbook<br/>lessons and launch recipes")]

    you -- "/autopilot TASK" --> supervise
    supervise -- "launch, dispatch the goal,<br/>send guidance, answer dialogs" --> inner
    inner -- "screen and journal" --> supervise
    supervise -- "progress after each wake-up" --> you
    supervise -- "every action and observation" --> ledger
    ledger --> report
    supervise -- "obstacle and remedy<br/>become a lesson" --> playbook
    playbook -- "matching lessons go into<br/>the next task's prompt" --> supervise
```

1. **Preflight.** `autopilot doctor` checks the tools, `gh` sign-in and MCP servers;
   `autopilot playbook list` gives the supervisor the lessons and the launch recipe for the
   CLI.
2. **Define.** `autopilot task new` creates the task, clones the repositories it names once
   and gives the task its own worktrees.
3. **Launch.** `autopilot prompt` composes the goal (your goal, then Policy, Tips and
   Acceptance criteria, with matching playbook entries already in it). `autopilot launch`
   starts the inner CLI in tmux, and `autopilot dispatch` hands it the goal, which starts a
   round.
4. **Supervise.** `autopilot watch` blocks until the inner agent needs attention. The
   supervisor reads the screen and acts: `autopilot choose` for a dialog, `autopilot send`
   for guidance, `autopilot secret` when a secret is needed.
5. **Verify and report.** The supervisor checks each criterion, records the outcome with
   `autopilot round`, closes the task with `autopilot stop` and renders the report with
   `autopilot report`.
6. **Compound.** Obstacles (`autopilot obstacle`) and their remedies (`autopilot lesson add`)
   are recorded as they happen. A lesson that proves itself is written back into the skill
   with `autopilot playbook promote`.

You do not type these commands; the outer agent does. The full procedure it follows is
[skills/autopilot/SKILL.md](skills/autopilot/SKILL.md).

## Install

```sh
npx skills add johnsonlee/autopilot
```

Update an installed copy with `npx skills update autopilot`. See
[Requirements](#supported-clis-and-requirements) for what the machine needs.

## Quick start

In your agent CLI, type `/autopilot` and the task:

```
/autopilot [--agent <cli>] [--model <model>] [--effort <level>] <task>
```

The inner agent uses the same CLI and model as the one you are in, effort `medium`, unless
you say otherwise:

```
/autopilot reconcile exports/2026-11.csv against ledger.csv and list every unmatched row in reports/2026-11.md
/autopilot --agent codex --effort high make the test suite pass on Python 3.13
```

What you then see:

1. The outer agent runs its preflight and shows the goal and acceptance criteria it derived
   from your request.
2. A tmux session named `autopilot-<task-id>` starts with the inner agent in it. Watch it,
   or type into it, at any time:

   ```sh
   tmux attach -t autopilot-<task-id>
   ```

3. After every wake-up the outer agent tells you in one or two lines what changed and what it
   did about it.
4. When the criteria are verified, it closes the task and renders the report at
   `~/.autopilot/supervisor/<task-id>/reports/index.html`.

## What you get

### Supervision

`autopilot watch` returns one of four events: `attention` (a blocking prompt the supervisor
named stands still at the bottom of the screen; the same text only displayed higher up, in a
diff for example, is not one), `quiet` (no new text for a while; 15 seconds by default, longer
under load), `exited` or `timeout`. Progress is judged on words, so a ticking timer or a spinner
does not count as progress. `autopilot peek` and `autopilot status` show the current picture
at any time. More: [references/supervision.md](skills/autopilot/references/supervision.md).

### Resource awareness

`autopilot resources` reads load, memory, disk and network and reports a level: `green`,
`yellow` or `red`. `autopilot launch` checks it first and refuses to start another inner agent
on a saturated machine (the supervisor can override with `--force`). Under load, stall
detection waits longer and the running agent is told to serialize heavy work.

### Evidence chain

Everything the supervisor does through the CLI lands in a hash-chained ledger with redacted
evidence files. `autopilot ledger` verifies it: the chain detects edited, reordered and
removed entries, and a head record detects a cut-off tail. Every report prints the chain's tip
hash; keep it elsewhere and `autopilot ledger <task> --expect <hash>` proves later that the
chain still contains it.

### Evolution report

One self-contained HTML file per task, with no script, in Auto, Light and Dark themes. It is
always in English, plus your locale's language; dictionaries for Chinese, Japanese and Korean
are bundled and others can be added. Its sections: executive summary, obstacles (a matrix of
obstacle by round for multi-round tasks), common versus transient causes, a compounding plan
ranked by leverage, compounding realized, and an appendix with time per round, obstacle
burn-down and the evidence chain. More:
[references/report.md](skills/autopilot/references/report.md).

### Compounding playbook

Each obstacle is recorded with its cost and the lesson that addresses it. `autopilot prompt`
injects every matching lesson into later prompts. A lesson with `--detect` and `--applies` screen patterns
verifies itself: hits and avoidances are recorded from what the screen showed. A lesson is
validated when its current revision was avoided in two tasks with no relapse;
`autopilot playbook promote` then writes it into the skill's
[playbook](skills/autopilot/playbook/INDEX.md) on its own branch, and opens a pull request if
you have push access to this repository. Without push access it stays local and still applies
to your own tasks. More: [references/compounding.md](skills/autopilot/references/compounding.md).

## Autopilot Home

Runtime state lives in `~/.autopilot`; set `AUTOPILOT_HOME` to put it elsewhere.

```
~/.autopilot/
  cache/                              shared cache
  origin/<default-branch>/            clone of this repository (autopilot origin sync)
  repositories/<owner>/<repository>/  shared clones of the repositories tasks work on
  worktrees/<task-id>/<repository>/   per-task worktrees
  supervisor/<task-id>/               the outer agent's state: task.json, ledger.jsonl, evidence/, prompts/
  supervisor/<task-id>/reports/index.html
  supervisor/playbook/                candidate lessons on trial
  tasks/<task-id>/                    the inner agent's directory: JOURNAL.md, scripts/
```

## Supported CLIs and requirements

autopilot has no per-CLI adapters. The supervisor works out how to launch a CLI from its
`--help`, and a command that has carried a task to the end is kept in the playbook as a launch
recipe, so each CLI is figured out once. The playbook ships recipes for:

| CLI | Recipe |
|---|---|
| Claude Code (`claude`) | [launch-claude](skills/autopilot/playbook/entries/launch-claude.md) |
| Codex (`codex`) | [launch-codex](skills/autopilot/playbook/entries/launch-codex.md) |

For any other CLI, name it with `--agent`; the supervisor derives the launch command as
described in [references/agents.md](skills/autopilot/references/agents.md). A CLI without a
goal command receives the prompt as a plain message.

Requirements:

- Python 3.9 or later. The CLI uses only the standard library.
- tmux and git.
- An agent CLI that runs in a terminal.
- `gh`, optional: it powers the pull-request gate (`autopilot pr status`) and contributing
  lessons back.

`autopilot doctor --agent <cli>` checks all of this; with `--fix` it installs a missing tmux
with Homebrew. CI runs the tests on macOS and Ubuntu.

## Security

Read this before the first run.

- **The inner agent runs with permissions bypassed by default.** It does not stop to ask
  before running a command, so it can do whatever your user account can do in that terminal.
  This is deliberate: an unattended agent that stops to ask is waiting, not working. What
  contains it is the rest of the setup, not a sandbox: its own task directory and worktrees,
  the policy in its prompt, and a supervisor that watches and records everything. Ask for a
  conservative run and the supervisor uses the CLI's automatic-review mode instead; do that
  when a task touches production systems.
- **Your own hard blocks still apply.** Bypassing permissions does not disable restrictions
  in your CLI settings; such prompts still appear and the supervisor answers only what the
  task's policy allows.
- **Subagents are off by default** for the inner agent. `--allow-subagents` on
  `autopilot task new` lifts that, at your request.
- **Credentials and PII are redacted from what autopilot stores**: the ledger, evidence
  captures and the report. Redaction does not apply to what flows to the inner agent; prompts
  and guidance reach it unmodified. Opaque system identifiers (UUIDs, device, account and
  order ids) are not treated as PII and are never redacted.
- **Secrets are never read by the supervisor.** `autopilot secret` types one into the inner
  session from the keychain (`--keychain`), an environment variable (`--env`) or a file
  (`--file`); only the name of the source is logged. For an interactive login, attach to the
  tmux session and do it yourself.
- **Merging, force-pushing and deleting stay your decisions** unless the goal says otherwise.

Details: [references/security.md](skills/autopilot/references/security.md).

## FAQ

**Does it work with my agent CLI?**
It is built to: the mechanisms read the tmux screen and type keys, and nothing is tied to one
CLI. Recipes for Claude Code and Codex are in the playbook; the first task with another CLI
derives one from its `--help`.

**Can I see what the inner agent is doing, or step in?**
Yes. `tmux attach -t autopilot-<task-id>` shows the live session and accepts your input.

**Does the inner agent start subagents?**
Not by default. See [Security](#security).

**What happens when the inner agent says it is done but is not?**
The supervisor checks every criterion itself. If one does not hold, it tells the inner agent
what is missing, or closes the round as `partial` or `failed`. Only a round closed as
`achieved` lets a lesson count as avoided.

**Do my lessons leave my machine?**
Only as a pull request to this repository, and only if the signed-in GitHub user has push
access to it. Otherwise a promoted lesson stays in the local clone. Nothing is pushed to the
default branch, and there is no fork fallback.

**Where is everything kept?**
autopilot's own state is under [`~/.autopilot`](#autopilot-home). A task that names a
repository works in its own worktree of a shared clone there.

## Development and contributing

```sh
python3 -m venv .venv && .venv/bin/pip install coverage
make check     # tests with the coverage gate, then the skill lint; uses .venv when it exists
```

- **Tests** are in [tests/](tests) and run with `unittest`. The coverage gate is 100% line
  and branch coverage ([.coveragerc](.coveragerc)).
- **Pull requests** follow
  [.github/pull_request_template.md](.github/pull_request_template.md): problem, evidence,
  verification, generality, compounding leverage in numbers, and what produced the change. CI
  checks the description against the template.
- **Versions** are set by the release workflow, never by a pull request. Describe your change
  under `[Unreleased]` in the changelog and leave the version alone.

[CONTRIBUTING.md](CONTRIBUTING.md) has the details, including the repository layout, how
lessons are contributed back and the notes for maintainers.

## Changelog

[skills/autopilot/CHANGELOG.md](skills/autopilot/CHANGELOG.md) has one section per version,
newest first. Releases are listed at
[github.com/johnsonlee/autopilot/releases](https://github.com/johnsonlee/autopilot/releases).

## License

autopilot is licensed under the [Apache License, Version 2.0](LICENSE) (`Apache-2.0`).
