# autopilot

[![CI](https://github.com/johnsonlee/autopilot/actions/workflows/ci.yml/badge.svg)](https://github.com/johnsonlee/autopilot/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/johnsonlee/autopilot)](https://github.com/johnsonlee/autopilot/releases/latest)

A skill for coding-agent CLIs that runs a task with two agents: one does the work, the other
supervises it until the acceptance criteria are proven.

```
/autopilot fix the flaky test in tests/test_session.py and open a pull request
```

Your agent becomes the **outer agent**. It turns the request into a goal with measurable
acceptance criteria, starts an **inner agent** in its own tmux session, watches it, unblocks
it, checks the result itself, and writes down what happened. What it learns is carried into
the next task.

## Why

A coding agent left alone on a long task tends to fail in a few familiar ways: it stops at a
prompt nobody answers, repeats an approach that does not work, or says "done" before the work
is. Sitting next to it fixes that, and costs you the time you wanted back.

autopilot gives that seat to a second agent:

- It **waits for the moments that need attention** instead of polling: a blocking prompt, or a
  screen that stopped producing text.
- It **does not take "done" on trust**. Each acceptance criterion is checked with the
  supervisor's own commands before a round is closed as achieved.
- It **keeps a record**: every action and observation goes into a hash-chained ledger, and
  each task ends with a report.
- It **learns across tasks**. An obstacle is recorded once with its remedy; later tasks start
  with that remedy in their prompt.

## How it works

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

In your agent CLI, give it a task:

```
/autopilot fix the flaky test in tests/test_session.py and open a pull request
```

The inner agent uses the same CLI and model as the one you are in, effort `medium`. To choose
otherwise:

```
/autopilot [--agent <cli>] [--model <model>] [--effort <level>] <task>
```

What you then see:

1. The outer agent runs its preflight and turns your request into a goal with quantified
   acceptance criteria. It asks you only when a criterion cannot be made measurable.
2. A tmux session named `autopilot-<task-id>` starts with the inner agent in it. Watch it,
   or type into it, at any time:

   ```sh
   tmux attach -t autopilot-<task-id>
   ```

3. After every wake-up the outer agent tells you in one or two lines what changed and what it
   did about it.
4. When the criteria hold, it verifies them itself, closes the task and renders the report at
   `~/.autopilot/supervisor/<task-id>/reports/index.html`.

When a pull request is the deliverable, the inner agent is told to keep watching it until it
is merged: clean, up to date with its base, no conflicts, no unresolved review comments, every
check green. The inner agent does not merge it unless the goal says so.

## What you get

### Supervision

`autopilot watch` returns one of four events: `attention` (a blocking prompt the supervisor
named is on screen), `quiet` (no new text for a while; 15 seconds by default, longer under
load), `exited` or `timeout`. Progress is judged on words, so a ticking timer or a spinner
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

Each obstacle is recorded with the lesson that addresses it. `autopilot prompt` injects every
matching lesson into later prompts. A lesson with `--detect` and `--applies` screen patterns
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
- A coding-agent CLI.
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
make check PYTHON=.venv/bin/python     # tests with the coverage gate, then the skill lint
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
