# <img src=".github/autopilot.svg" width="36" height="36" align="absmiddle" alt=""> autopilot

English · [简体中文](README.zh.md) · [日本語](README.ja.md) · [한국어](README.ko.md)

[![CI](https://github.com/johnsonlee/autopilot/actions/workflows/ci.yml/badge.svg)](https://github.com/johnsonlee/autopilot/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/johnsonlee/autopilot)](https://github.com/johnsonlee/autopilot/releases/latest)
[![License](https://img.shields.io/github/license/johnsonlee/autopilot)](LICENSE)

**Turn user intent into deliverable outcomes without a human in the loop**

autopilot is general purpose. State an intent in one line, in any field of work, and it
carries that intent to an outcome it has proven. It is designed specifically for repetitive,
long-horizon tasks that iterate over many versions.

autopilot records obstacles and their cost. For recurring work, the supervisor can save
tested scripts and guidance in the playbook. Later tasks can reuse them, and the report
shows when an obstacle recurs or is avoided.

You start it from an agent CLI in your terminal. The [quick start](#quick-start) takes you to
a first result; [How it works](#how-it-works) and [How it evolves](#how-it-evolves) explain
the mechanisms afterwards.

## Quick start

Two kinds of input appear below. A block marked **shell** is typed in your terminal. A block
marked **agent session** is typed inside your agent CLI, at its own prompt.

### 1. Check what you need

- A terminal on macOS or Linux (CI runs the tests on macOS and Ubuntu).
- **An agent CLI that is installed and signed in.** autopilot ships launch recipes recorded
  from supervised sessions for Claude Code (`claude`), Codex (`codex`) and Devin for Terminal
  (`devin`); see [Supported CLIs](#supported-clis) for how far each has been run, and for
  others. Start it once and make sure it answers a message before you go on.
- **Python 3.9 or later, tmux and git.** autopilot's own CLI uses only the Python standard
  library.
- **npx**, which comes with Node.js and npm. Only the installer in step 2 needs it.

Shell, to see what is there:

```sh
python3 --version
tmux -V
git --version
npx --version
```

A command that is not found names what to install. On macOS with Homebrew, for example,
`brew install tmux`.

### 2. Install the skill

Shell:

```sh
npx skills add johnsonlee/autopilot --skill autopilot -g -a claude-code
npx skills list -g
```

autopilot is a skill: a folder of instructions and a CLI that your agent CLI loads. The first
command puts it where your agent CLI looks for skills: `-g` installs it for your user account,
so it is there whatever directory you start the agent CLI in, and `-a claude-code` installs it
for Claude Code (name your own agent CLI instead). The second command lists what is installed
for your user account; go on when `autopilot` is in that list.

Without `-g`, the installer puts the skill into the project in the current directory, and only
an agent CLI started in that same directory has it; check that form with `npx skills list`.
Without `-a` or `-g`, it asks which agent CLIs and which scope. `npx skills --help` lists
every option. Update an installed copy later with `npx skills update autopilot`.

`--skill autopilot` installs this skill alone. The repository also holds `report`, a separate
skill for writing, revising and reviewing reports, which needs nothing from autopilot. Install
it with `npx skills add johnsonlee/autopilot --skill report -g -a claude-code`, then ask your
agent CLI for a report or for a review of one: it reads
[skills/report/SKILL.md](skills/report/SKILL.md) before it writes.

### 3. Run a first task

> **Before the first run:** by default the agent that does the work runs with its permission
> prompts bypassed, so it can do whatever your user account can do in that terminal. Details
> and the conservative alternative are under [Security](#security).

Shell, to start your agent CLI (Claude Code here; a session that was already open may need a
restart to see the new skill):

```sh
claude
```

Agent session, as one message:

```
/autopilot create the folder ~/autopilot-demo and write glossary.md in it: 20 terms a first-time sailor should know, in alphabetical order, each defined in one sentence of at most 25 words
```

This task needs no file, repository or data of yours: it creates its own folder and writes one
file into it. `/autopilot` is how Claude Code invokes an installed skill; in another CLI,
invoke the skill the way that CLI invokes skills.

### 4. Watch it and find the result

The session you entered the request in prepares and dispatches the task. The shared supervisor
takes over after dispatch.

1. It checks the machine (`autopilot doctor`) and tells you if something is missing. Your CLI
   may ask you to approve the supervisor's own `autopilot` commands; the supervisor offers one
   allow rule that ends those prompts
   ([details](skills/autopilot/references/agent-clis.md#running-the-cli-without-approvals)).
2. It turns your request into a goal with measurable acceptance criteria, and composes the
   prompt for the working agent from a fixed template: the goal, followed by the sections
   that have content, in the order Policy, Tips, Acceptance criteria. If a criterion cannot
   be made measurable, it asks you before it starts. For the request above, the message
   submitted to Claude Code looks like this. The block is an abridged illustration: not the
   capture of a run and not the complete standing policy, and `[...]` marks what is left out.

   ```
   /goal Create the folder ~/autopilot-demo and write glossary.md in it: 20 terms a first-time sailor should know, in alphabetical order, each defined in one sentence of at most 25 words.

   ## Policy
   - Do not start native subagents.
   - Never print, store, commit or send credentials or PII. [...]
   - Keep a journal in ~/.local/state/autopilot/tasks/TASK-ID/JOURNAL.md: append one line per milestone, obstacle (`OBSTACLE: ...`) and workaround as they happen.
   - [...]

   ## Tips
   - Run one plain command per call from the working directory: [...]
   - [...]

   ## Acceptance criteria
   - The folder ~/autopilot-demo exists and holds the file glossary.md.
   - glossary.md holds exactly 20 terms, each with its definition, and no term twice.
   - Every term is one a first-time sailor should know: parts of the boat, points of sail, basic manoeuvres or safety, not racing or celestial-navigation jargon.
   - The terms are in alphabetical order.
   - Each definition is exactly one sentence.
   - No definition is longer than 25 words.
   - Keep watching the deliverable until every criterion above holds; prove each one with evidence, not expectation.
   ```

   This is the message as it is submitted: the supervisor enters `/goal` itself and then
   pastes the composed text (the goal and the sections that have content). Another CLI uses
   the goal entry its launch recipe names
   ([the mechanics](skills/autopilot/references/agent-clis.md#what-the-mechanisms-need-from-you)).

   You only state the intent. You do not have to write acceptance criteria: when your request
   states none, the supervisor derives measurable ones from your intent, and asks you before
   it starts when it cannot. `autopilot prompt` only puts the goal, the policy, the tips and
   the criteria together; it does not think them up, and you do not run it or fill in any
   field. The tip shown is an example of playbook guidance that matched this task; when none
   matches, the prompt has no Tips section. Afterwards the supervisor checks each criterion
   itself, with its own commands.

3. It starts a second agent in its own tmux session and hands it the goal. The session's name
   starts with `autopilot-`. Shell, in another terminal, to list the sessions:

   ```sh
   tmux ls
   ```

   To watch that agent work, or to type into it, run `tmux attach -t SESSION-NAME` with the
   name from that list in place of `SESSION-NAME`. Detach again with `Ctrl-b d`.

4. The shared supervisor handles events for the worker. Open the task report to see
   interventions and progress.
5. It checks every criterion with its own commands and closes the task. The report has been
   there since the task was created and is kept current while the task runs, so you can open
   it at any moment. The command that renders it on request, `autopilot report`, prints the
   path of the file on a line that starts with `report:`.

You know it worked when the supervisor reports the task as achieved, and the deliverable and
the report are there. Shell, to read the deliverable and to list the tasks on this machine:

```sh
cat ~/autopilot-demo/glossary.md
ls ~/.local/state/autopilot/supervisor
```

The report is one HTML file per task, by default at
`~/.local/state/autopilot/supervisor/TASK-ID/reports/index.html`. `TASK-ID` stands for the id of your
task: do not type it as it is. Take the id, or the whole path, from what the supervisor
reports, or from the list the second command prints (every folder there other than `playbook`,
`retro` and `archive` is named after a task id). These are the default paths: if you have
set XDG variables of your own, use the paths the supervisor reports instead
(`autopilot doctor` prints the four roots). Open the file in a browser: `open` followed by
the path on macOS, `xdg-open` on Linux.

If it goes another way, see [Help](#help).

## Examples

A request is one line: `/autopilot`, optional choices for the agent that does the work, then
the task in your own words.

```
/autopilot [--agent <cli>] [--model <model>] [--effort <level>] <task>
```

Unless you say otherwise, the working agent runs in another agent CLI installed on your
machine: when there is exactly one it is used, and when there are several you are asked which.
When there is none, it uses the same CLI and model as the session you are in. Effort is `medium`.

These show the shape of requests in different fields. Each one names files or a repository
that you would have to have:

```
/autopilot translate each chapter in book/en/ into Japanese under book/ja/, keeping every heading, figure and link
/autopilot reconcile exports/2026-11.csv against ledger.csv and list every unmatched row in reports/2026-11.md
/autopilot migrate each service in services/ to the new logging API, one pull request per service
/autopilot --agent codex --effort high make the test suite pass on Python 3.13
```

### A batch of documents

Repetitive work often comes as a batch: many items, the same job for each. This example turns
a folder of meeting notes into one action list per meeting. It is complete: the commands below
create the input.

**The input** is every `.txt` file in one folder, one document per file. Use your own notes,
or create four small ones. The fourth is empty on purpose, so that you see a failure handled.
The folder `~/autopilot-batch` must not exist yet: only then does the batch hold exactly these
four files, each with the content shown. The block below is one chained command, to be pasted
whole: if the folder exists, its first step fails with "File exists" and nothing is written or
changed. Use another name then, here and in the request. Shell:

```sh
mkdir ~/autopilot-batch &&
mkdir ~/autopilot-batch/in &&
cd ~/autopilot-batch/in &&
printf 'Venue call, 3 March. Ana sends the signed venue contract by 7 March. Ben asks the venue for a second projector. The room holds 80 people.\n' > 01-venue.txt &&
printf 'Catering call, 4 March. The budget is 1200 euros. Chen collects dietary needs from attendees by 10 March. The coffee supplier is the same as last year.\n' > 02-catering.txt &&
printf 'Speaker call, 5 March. Dana confirms the three speakers by 12 March. Ana drafts the schedule. Slides are due one week before the event.\n' > 03-speakers.txt &&
touch 04-empty.txt
```

**The request.** Agent session, pasted as one message:

```
/autopilot Process every .txt file in ~/autopilot-batch/in/ in alphabetical order of file name, one file at a time.
Before the first file, write ~/autopilot-batch/out/status.md with one row per input file, each in the state remaining. That list is the inventory of the batch; it does not change afterwards.
For each file NAME.txt, write ~/autopilot-batch/out/NAME.md with two parts: a one-sentence summary of the meeting, then a list of its action items, each with its owner and its due date.
A file has succeeded when its output exists and has both parts, every action item in the source notes is in the list exactly once, the list holds no item that is not in the notes, and each owner and each due date is as the notes state it, with "none stated" written where the notes name no owner or no date.
If a file cannot be processed, an empty or unreadable one for example, do not stop and do not retry it: write no output for it, record it as failed with the reason, and go on to the next file.
After each file, update its row in status.md to succeeded or failed, with the reason for a failure.
The batch is complete when no file remains: every file in the inventory was attempted exactly once and is either succeeded or failed. End status.md with one summary line giving how many files succeeded, failed and remain; the three numbers must add up to the number of files in the inventory.
```

What each line of the request settles:

| Question | Answer in the request |
|---|---|
| Which items? | Every `.txt` file in `~/autopilot-batch/in/`, listed once at the start as the inventory: four identifiable items with the sample input. |
| In which order? | Alphabetical by file name, one at a time. |
| What is produced for each? | One Markdown file of the same name under `~/autopilot-batch/out/`: a summary and the action items. |
| How is each one checked? | In both directions: every action item of the source is in the output exactly once, and the output holds none that the source does not. Owner and date are as stated, and a missing one is marked "none stated". |
| What if one fails? | No output for it, a row saying `failed` with the reason, no retry, and the next file is processed. |
| How does it end? | No file remains: each one was attempted exactly once. The status file has one row per item and a count of succeeded, failed and remaining that adds up to the inventory. |

**The acceptance checklist.** From that request the supervisor derives the acceptance
criteria, and it verifies each of them itself. With the four sample files they come to the
checklist below. It is derived from the request; it is not the capture of a run:

- [ ] The inventory in `~/autopilot-batch/out/status.md` is the four input files, one row
  per file. Which file names it holds, and that each has exactly one row, does not change
  once the list is written; what is updated is the state and the reason of a row.
- [ ] Every file of the inventory was attempted exactly once, and the files were processed in
  alphabetical order of file name. The final counts prove neither: the supervisor checks both
  against what the run recorded, for example the working agent's journal and the order in
  which the rows of the status file changed.
- [ ] Each row ends as `succeeded` or `failed` and agrees with what is on disk: a succeeded
  row has its output, a failed row has a reason and no output.
- [ ] Each of the three files with notes has its output of the same name under
  `~/autopilot-batch/out/`: a one-sentence summary, then the list of action items.
- [ ] In each output, every action item of the source notes appears exactly once, and none is
  invented.
- [ ] Each owner and each due date is as the notes state it; a missing one is marked "none
  stated".
- [ ] The empty file, `~/autopilot-batch/in/04-empty.txt`, is `failed` with a reason and has
  no output: `~/autopilot-batch/out/04-empty.md` does not exist.
- [ ] The summary line gives 3 succeeded, 1 failed, 0 remaining, and the three numbers add up
  to the 4 files of the inventory.

**The result the request asks for.** These two blocks illustrate the request's own rules with
the four sample files. They are not the capture of a run, and the wording of a real output
will differ. A status file that meets the request:

```
| File            | State     | Reason            |
|-----------------|-----------|-------------------|
| 01-venue.txt    | succeeded |                   |
| 02-catering.txt | succeeded |                   |
| 03-speakers.txt | succeeded |                   |
| 04-empty.txt    | failed    | the file is empty |

4 files: 3 succeeded, 1 failed, 0 remaining
```

And a correct output for the third file. Its notes hold three action items: one with an owner
and a date, one with no date, one with no owner. All three are there once, and nothing else:

```
Summary: the speaker call of 5 March settled who confirms the speakers, who drafts the schedule and when slides are due.

Action items:
- Confirm the three speakers. Owner: Dana. Due: 12 March.
- Draft the schedule. Owner: Ana. Due: none stated.
- Deliver the slides. Owner: none stated. Due: one week before the event.
```

Shell, to read the real ones:

```sh
cat ~/autopilot-batch/out/status.md
cat ~/autopilot-batch/out/03-speakers.md
```

**What is your instruction and what is autopilot.** The inventory, the order, the rule for a
failed file, the status file and the final count are instructions you give in the request.
autopilot has no batch option, no automatic retry and no resume command; its CLI's help (`-h`)
lists none. What autopilot adds is what it does for any task: the supervisor turns those
instructions into acceptance criteria, checks them with its own commands instead of taking the
working agent's word, and keeps the working agent at it until they hold.

A run that ends early leaves rows in the state `remaining`. Continuing it is a new request
that you write, and it has to say what the first one settled: the inventory in
`~/autopilot-batch/out/status.md` stays as it is, the rows and outputs of files that already
succeeded or failed are kept, only the files still remaining are processed, and the final
count is still taken against the whole inventory.

## What you get

What a person would otherwise do during the run, and what does it instead:

| What a person would do | What does it instead |
|---|---|
| Decide what "done" means | Before any work starts, your request becomes a goal with quantified acceptance criteria. |
| Answer prompts, notice a stall, redirect | A supervising agent watches the working agent's terminal. It is woken by a blocking prompt or a screen that stopped producing text, answers the dialog, and sends specific guidance when the work is blocked or going the wrong way. |
| Check the work | The supervisor verifies each criterion with its own commands. The working agent's "done" is not accepted as evidence. |
| See the deliverable through | The supervisor keeps watching until every criterion holds. A pull request, for example, is watched until it is merged, and kept up to date with its base, free of conflicts and unresolved review comments, with every check green. |
| Account for what happened | Every action and observation goes into a hash-chained ledger, and each task has a report from its first command on, kept current while it runs. |

What is left on disk when a task ends:

- **The deliverable**, where your request put it.
- **An evolution report**: one self-contained HTML file per task, in Auto, Light and Dark
  themes. It is always in English, plus your locale's language. It loads nothing from outside,
  and its one inline script only remembers the language and theme you chose. Its sections:
  executive summary, obstacles (a matrix of obstacle by round for multi-round tasks), common
  versus transient causes, a compounding plan ranked by leverage, compounding realized, and an
  appendix with time per round, obstacle burn-down and the evidence chain. More:
  [references/report.md](skills/autopilot/references/report.md).
- **An evidence chain**: everything the supervisor did, in a hash-chained ledger with
  redacted evidence files. `autopilot ledger` verifies it: the chain detects edited, reordered
  and removed entries, and a head record detects a cut-off tail. Every report prints the
  chain's tip hash; keep it elsewhere and `autopilot ledger <task> --expect <hash>` proves
  later that the chain still contains it.
- **A cross-task report**: one self-contained HTML file over the latest 10 closed tasks, at
  `~/.local/state/autopilot/supervisor/retro/all/index.html` by default, with a dated snapshot beside it for every
  state it has shown. Closing a task refreshes it. It states computed facts (outcomes, an
  obstacle-by-task matrix, recorded costs, repeated and relapsed obstacles, unresolved
  actions) apart from the supervisor's own synthesis, and shows what it could not read as
  unknown, never as zero. More:
  [references/report.md](skills/autopilot/references/report.md#the-cross-task-report).
- **An archive**: the raw records of closed tasks that have left every window, compressed
  under `~/.local/state/autopilot/supervisor/archive/` (the default path) and removed as raw files only after every file was
  verified against its hash. `autopilot ledger` and `autopilot report` still work for an
  archived task, and `autopilot retro restore <task>` writes its records back.
- **Lessons** for the executions that follow; see [How it evolves](#how-it-evolves).

Nobody attends the run. These decisions stay yours:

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

## How it works

The agent you are talking to prepares the task and starts an **inner agent** in its own tmux
session. The inner agent works under a goal. The shared **outer supervisor** takes over
monitoring and verification after dispatch.

```mermaid
flowchart LR
    you(["You"])
    outer["Outer agent<br/>supervises and verifies"]
    inner["Inner agent<br/>does the work in tmux"]
    playbook[("Playbook<br/>lessons")]

    you -- "/autopilot TASK" --> outer
    outer -- "goal, guidance,<br/>answers to dialogs" --> inner
    inner -- "screen and journal" --> outer
    outer -- "progress, then the report" --> you
    outer -- "reusable remedies" --> playbook
    playbook -- "selected lessons" --> outer
```

The outer agent does all of this through the `autopilot` CLI, in six steps:

1. **Preflight.** `autopilot doctor` checks the tools, the `gh` sign-in and MCP servers;
   `autopilot playbook list` gives the supervisor the lessons and the launch recipe for the
   CLI.
2. **Define.** `autopilot task new` creates the task. A task that names repositories gets its
   own worktrees of shared clones.
3. **Launch.** `autopilot prompt` composes the goal: your goal, then Policy, Tips and
   Acceptance criteria, with the lessons selected for this round. `autopilot launch` starts the
   inner CLI in tmux, after checking with `autopilot resources` that the machine is not
   saturated, and `autopilot dispatch` hands it the goal, which starts a round.
4. **Supervise.** The first launch starts a shared supervisor. After dispatch, the
   supervisor attends to each task through a shared inbox. To observe a worker directly,
   use `autopilot watch`. It blocks until the inner agent needs attention: a blocking
   prompt, or a screen with no new words for a while (a timer or a spinner does not count as
   progress). The supervisor reads the screen and acts: `autopilot choose` for a dialog,
   `autopilot send` for guidance, `autopilot secret` when a secret is needed.
5. **Verify and report.** The supervisor checks each criterion, records the outcome with
   `autopilot round` and closes the task with `autopilot stop`. The report is rendered again
   after every command that changes the task's records, from its creation to its closure;
   `autopilot report` renders it on request. Closing a task also refreshes the cross-task report and archives the
   raw records of tasks that have left its window.
6. **Compound.** Obstacles and their remedies are recorded as they happen; the next section
   is about what becomes of them.

You do not type these commands; the outer agent does. The procedure it follows is
[skills/autopilot/SKILL.md](skills/autopilot/SKILL.md), how it reads the session is in
[references/session.md](skills/autopilot/references/session.md),
and how it decides to step in is in
[references/supervision.md](skills/autopilot/references/supervision.md).

## How it evolves

[Task evaluation](skills/autopilot/references/evaluation.md) tracks the goal and criteria,
failure conditions, and the quality, time and measured cost of delivery. Use
`autopilot eval search` to find prior evidence. Add `--golden` to retrieve reviewed
examples. Use `autopilot eval record` for details such as measured usage and actual
tools. Classify recurring work at creation with `--cohort FAMILY DIFFICULTY RUBRIC`.
`autopilot eval compare` compares first-check pass rates and median time, USD and tokens
across two windows of similar tasks, with sample counts.

Before writing a tool, search the playbook. By default, it searches active scripts by
keyword. For example, `autopilot playbook search gh json` finds the built-in tool for
extracting fields from GitHub CLI output. Add `--kind tip` to search tips. A search is
read-only and never counts as applying a lesson or avoiding an obstacle.

1. **Record the obstacle.** Use `autopilot obstacle` to record the delay and whether the
   problem could recur. Keep a one-off incident in the task record without creating a lesson.
2. **Save a reusable remedy.** For repeatable steps, prefer a Python script with a test.
   `autopilot lesson add <key> --title ... --body ... --script tool.py --test test_tool.py`
   infers the script type. Reserve `tip` for judgment calls and `policy` for constraints.
3. **Select guidance for the round.** `autopilot prompt` includes matching policies, built-in
   tips and tips specific to a CLI or tag. The prompt omits the script list by default.
   Agents can look up scripts and local candidate tips with no CLI or tag restrictions
   on demand. The supervisor can include a specific entry with `--lesson <key>`. Adding a
   script to the prompt never runs it automatically.
4. **Check the evidence.** The `--applies` screen pattern identifies the situation and
   `--detect` identifies the obstacle. Credit an avoidance only in an `achieved` round.
   For a script, verify that it ran and helped prevent the obstacle.
5. **Validate.** The current revision must have helped avoid the obstacle in at least two
   different tasks, with no recurrence after the first avoidance.
6. **Write it back.** `autopilot playbook promote` writes a validated lesson into the skill's
   [playbook](skills/autopilot/playbook/INDEX.md) on its own branch and, with push access to
   this repository, opens a pull request. Once merged, it ships in the next versioned release,
   recorded in the [changelog](skills/autopilot/CHANGELOG.md). Without push access it stays
   local and remains available for your tasks.

You can see it happen in the report. A task can run many rounds, such as one per chapter, per
ticket or per version; its report shows obstacles as a matrix of obstacle by round, the time
each round took and the obstacle burn-down, so you can see whether later rounds went better
than earlier ones.

The rules in full, including what counts as a hit and as an avoidance:
[references/compounding.md](skills/autopilot/references/compounding.md).

## Supported CLIs

autopilot has no per-CLI adapters. The supervisor works out how to launch a CLI from its
`--help`, and a command that has carried a task to the end is kept in the playbook as a launch
recipe. The playbook ships recipes for:

| CLI | Recipe | How far it has been run |
|---|---|---|
| Claude Code (`claude`) | [launch-claude](skills/autopilot/playbook/entries/launch-claude.md) | Carried tasks to the end |
| Codex (`codex`) | [launch-codex](skills/autopilot/playbook/entries/launch-codex.md) | Up to the ready prompt and the goal hand-off |
| Devin for Terminal (`devin`) | [launch-devin](skills/autopilot/playbook/entries/launch-devin.md) | A smoke task and a review checkpoint cycle in a throwaway home. A repository task reached PR readiness in the Devin session. The supervisor verified the merged release. |

The Devin recipe was first derived from the CLI's help and its documentation and then corrected
by live sessions. It marks each statement with where it comes from, and what no session has
shown stays marked as unverified.

For any other CLI, name it with `--agent`; the supervisor derives the launch command as
described in [references/agent-clis.md](skills/autopilot/references/agent-clis.md). The mechanisms
read the tmux screen and type keys, so nothing is tied to one CLI. A CLI without a goal
command receives the prompt as a plain message.

## Configuration

**Requirements.** `autopilot doctor --agent <cli>` checks all of them; with `--fix` it
installs a missing tmux with Homebrew.

- Python 3.9 or later. The CLI uses only the standard library.
- tmux and git.
- An agent CLI that runs in a terminal.
- `gh`, optional: it powers the pull-request gate (`autopilot pr status`) and contributing
  lessons back.

**Options of a request.** `--agent <cli>`, `--model <model>` and `--effort <level>` choose the
inner agent's CLI, model and effort. By default the CLI is the
only other agent CLI installed that has a launch recipe; with several you are asked to choose,
and with none it is the CLI and model of the session you are in. Effort defaults to `medium`.

**Where things are kept.** autopilot follows the XDG Base Directory layout: the records of
what it did are state, the code your tasks work on is data,
dictionaries you add are configuration, and what can be fetched again is cache.
`XDG_STATE_HOME`, `XDG_DATA_HOME`, `XDG_CONFIG_HOME` and `XDG_CACHE_HOME` each move one root
when set to an absolute path, and `autopilot doctor` prints all four. What a version ships (the CLI, the playbook, the report
template, the bundled dictionaries) is none of these: it is read from the installed skill
itself, and a clone is never used in its place: it is where lessons are contributed from.

```
~/.local/state/autopilot/
  supervisor/<task-id>/               the outer agent's state: task.json, ledger.jsonl, evidence/, prompts/
  supervisor/<task-id>/reports/index.html
  supervisor/retro/                   the cross-task report, its dated snapshots and its index
  supervisor/archive/                 compressed raw records of closed tasks, and their manifest
  supervisor/playbook/                candidate lessons on trial
  tasks/<task-id>/                    the inner agent's directory: JOURNAL.md, scripts/
~/.local/share/autopilot/             your code
  repositories/<owner>/<repository>/  shared clones of the repositories tasks work on; this repository's is where lessons are contributed from (autopilot origin sync)
  worktrees/<task-id>/<repository>/   per-task worktrees
~/.config/autopilot/locales/          report dictionaries you add
~/.cache/autopilot/                   shared cache
```

**Storage maintenance.** Use `autopilot --json maintenance --dry-run` to inspect eligible
storage and `autopilot --json maintenance` to run a sweep. A supervisor also starts a
background sweep when due, including while watching a quiet session. Defaults are 7 days for
managed cache entries, 30 for closed task worktrees, 60 for idle shared clones, and 180 for raw
task archives. The report URL and historical facts remain accessible after raw records expire.
A compact historical report can replace the original HTML when keeping it would prevent net
savings. If neither report saves space, the sweep preserves the archive and reports the reason.
See [the maintenance policy](skills/autopilot/references/layout.md#storage-maintenance)
for configuration, eligibility and preservation checks.

A task that names no repository runs in `~/.local/state/autopilot/tasks/<task-id>/` (these are
the default paths), which is why the
quick start's request names the folder to write to.

**Machine load.** `autopilot resources` reads load, memory, disk and network and reports a
level: `green`, `yellow` or `red`. `autopilot launch` checks it first and refuses to start
another inner agent on a saturated machine (the supervisor can override with `--force`). Under
load, stall detection waits longer and the running agent is told to serialize heavy work.

**Shared supervision.** Tasks launched under the same state root use one supervisor. Choose the supervisor with
`--agent codex|claude|devin` on `autopilot serve` or `autopilot launch`. The default is Codex.
Later sessions reuse the same choice. Worker arguments follow `--` on launch.
Use `autopilot supervisor status` for its tmux session, thread ID, assigned tasks and watchdog
log. For direct assignments the supervisor handles startup dialogs and the first dispatch. Afterwards, a detached
watchdog queues attention prompts, review checkpoints, quiet screens and worker exits.
When the supervisor pane dies or the session disappears, the watchdog reopens the original
CLI session and saved goal. Task records and unacknowledged events survive that restart.
The watchdog also restores supervisor-owned assistants. The supervisor starts with one global
[deputy](skills/autopilot/references/assistants.md) and one read-only [improvement reviewer](skills/autopilot/references/monitoring.md#dedicated-supervisor-review).
Use `autopilot supervisor deputy list` to see deputies. The supervisor can add more or promote
a live Codex worker or assistant at verified task closure, keeping the same thread.
Use `autopilot supervisor rsi stop` to disable reviews and `autopilot supervisor rsi start` to resume them.
The console checks for a missing watchdog every 15 seconds, even with no browser open.
`autopilot supervisor pause` stops supervision while leaving the workers running.
`autopilot supervisor resume` resumes the service. The selected supervisor CLI must be on PATH.
Register a delivery PR with
`autopilot supervisor track` to keep checking GitHub while its worker is idle. To record a PR
deliverable as achieved, provide its URL with `--pr` or register it first. GitHub must report merged.

The supervisor prepares a [local replay check](skills/autopilot/references/acceptance-authority.md) before dispatch and runs it against the final delivery. When the minimum is unclear, both agents benchmark comparable deliverables. They use a coverage model during framing, execution and review, and test plausible counterexamples before acceptance.

**Report languages.** English always, plus your locale's language; dictionaries for Chinese,
Japanese and Korean are bundled and others can be added
([references/report.md](skills/autopilot/references/report.md)).

**Approval prompts of the supervisor.** One allow rule for the `autopilot` executable ends
them; it trusts everything the CLI does. See
[references/agent-clis.md](skills/autopilot/references/agent-clis.md#running-the-cli-without-approvals).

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

## Help

Run `autopilot serve --open` to open the console at `http://127.0.0.1:8765/`.
It runs in a dedicated tmux session and returns the URL when ready. Repeating
the command reuses that session. Use `--port 0` for a temporary port.
`autopilot --json serve` reports both the URL and the session name. To stop
just the console, run `tmux kill-session -t =NAME` with that name. Use
`serve --foreground` for an attached server that stops on `Ctrl+C`.

A new tab opens **Briefing**. Progress alerts appear on the affected task. Expand the row to see the evidence and last sample time. If you see [Health collector not running](skills/autopilot/references/monitoring.md#missing-samples), check `autopilot version` and confirm that the supervisor polls `autopilot supervisor inbox`. With version 0.21 or later, the next inbox read can start sampling alongside an older watchdog. Refreshing the page cannot start it.

When a decision is pending, **Needs you** comes first. Choose **Reply** to open the conversation. Expand a task to see its work, blockers, causes and evidence.

Check the status of a tracked PR and how many acceptance criteria have passed with evidence. All open tasks appear in one column, with running tasks first. Each row shows progress, status and any estimate. You can see when a worker has yet to start or has exited. **Updated** shows the latest timestamp from a todo, blocker or tracked pull request. **Checked** shows the time of the latest health sample.

Select **Initial prompt** in an expanded **Briefing** row, under **Details → Overview**, or in a shared project conversation to view and copy the worker’s redacted first-round instructions. The view renders Markdown and lists the acceptance requirements. Select the code icon to inspect the source. Copy always uses the redacted original. For file-based prompts, the console shows the full brief. If the record is missing, the console says so.

Open **Supervisor** to chat privately without selecting a task. Questions and discussion don’t create tasks. “Fix the login bug” asks the supervisor to start work. “Just log a task for the login bug” creates the task without starting it. The supervisor asks for clarification only when missing details affect delivery. Once it creates a task, it replies with the task ID and status.

The console checks [direct messaging support](skills/autopilot/references/direct-conversation.md) in the current supervisor session or, if none is running, in the watchdog. If support is unavailable or unverified, **Draft only** lets you read saved messages and keep a draft. Sending is disabled.

The sidebar groups tasks by project. Each task lists its worker and assistants as peers. Search by project or task. If the sidebar is collapsed, use the search icon. On phones, open the navigation drawer to switch members.

Select a project name to expand it and open the first available worker’s shared conversation with the supervisor. The arrow only expands or collapses the list. The name does the same if no worker channel is available. Select a task name to discuss it privately with the supervisor.

If a task has no registered repository, the Console can group it under a standalone skill whose name matches both the current acceptance check and the task’s own skill manifest.

Select an assistant to see who assigned the work, the latest assignment and the result. Long or sensitive content stays hidden. The supervisor confirms receipt and verifies the result separately.

Select a worker to read its conversation with the supervisor without changing read receipts. **Join conversation** opens a draft. **Send to both** shares only that post under your name. Workers can receive shared posts if their messaging service supports them.

In any message box, press Enter to send or Shift+Enter to start a new line. Command+Enter and Ctrl+Enter also send.

Task conversations show replies and read receipts. Each worker has a separate inbox for its own task. Routine progress goes into todos. The supervisor notifies you about decisions, new blockers, key milestones and completion, and honors any reporting schedule you request.

Conversations group nearby updates by topic or event, with dividers for dates and long gaps. Expand long messages to read the full text.

Consecutive acceptance updates from the same round share a heading when they arrive less than 15 minutes apart. Each criterion shows its verdict and the evidence, gap or pending check. Expand **Details** for more context.

The segmented indicator in the task header tracks completion, excluding cancelled work and ongoing monitoring. **Acceptance** shows all criteria, with unmet and unverified items first. Expand an item for evidence and proposed fixes.

Closed tasks and ended sessions stay under their projects. Select **Show older tasks** to load more. To delete an inactive task, choose the trash icon and review the paths before confirming with the exact task ID. This permanently removes both conversations, todos, reports and task files, including worker scripts. The ID stays retired.

The same confirmation removes the listed worktrees. **Tracked edits, untracked files and ignored files are permanently deleted without a backup.** Local branches retain their commits. The shared clone retains commits referenced only by `FETCH_HEAD`. [Safety checks](skills/autopilot/references/layout.md#deleting-an-inactive-task) block removal of busy worktrees or unverified history. Automatic maintenance still requires a clean worktree.

Press `/` outside a text field to find a project or task. The Console opens in dark mode unless you saved another theme. A ring of squares shows the percentage of completed steps, excluding cancelled steps and ongoing monitoring. Acceptance is tracked separately.

On a desktop, expand or collapse the sidebar with the button at its top right, next to the divider. The Autopilot logo stays visible. On a phone, open navigation from the upper-right menu. Switch between **Conversation** and **Report** to read the selected task’s chat or sandboxed report. Drag a divider or focus it and use the arrow keys, Home, or End to resize a panel. Polling preserves report scroll until the report changes. **Settings** saves the theme and layout in this browser. A notice appears in the conversation if the message connection drops.

Expand **System resources** in the sidebar to see CPU, memory and disk usage. Upload (↑) and download (↓) rates share one row and exclude loopback traffic. **Briefing** shows when a task is waiting for resources. Expand the logical core count to see each CPU core’s utilization. Linux reports available memory through `MemAvailable`. On macOS, the estimate uses free, inactive and speculative pages. CPU and network rates need two samples.

Questions and problems go to the repository's
[issues](https://github.com/johnsonlee/autopilot/issues): search them first, then open one
with the request you typed, your agent CLI and its version, and what you saw. Leave out
credentials and personal data.

Common questions:

**Does it work with my agent CLI?**
It is built to: see [Supported CLIs](#supported-clis). The first task with a CLI that has no
recipe derives one from its `--help`.

**Can I see what the inner agent is doing, or step in?**
Yes. `tmux ls` lists the session, whose name starts with `autopilot-`, and
`tmux attach -t SESSION-NAME` with that name shows it live and accepts your input.

**Can a worker get help?**
Each task dispatched under shared supervision has [two read-only assistants](skills/autopilot/references/assistants.md) by default. The worker and supervisor share them. Each assistant starts on its first assignment. Any worker can request more assistants for its own task with the `assistant` tool. The supervisor decides whether to raise that task’s limit.

**Does the inner agent start native subagents?**
Not by default. See [Security](#security).

**What happens when the inner agent says it is done but is not?**
The supervisor checks every criterion itself. If one does not hold, it tells the inner agent
what is missing, or closes the round as `partial` or `failed`. Only a round closed as
`achieved` counts as an avoidance of the obstacle for its lesson.

**Do my lessons leave my machine?**
Only as a pull request to this repository, and only if the signed-in GitHub user has push
access to it. Otherwise a promoted lesson stays in the local clone. Nothing is pushed to the
default branch, and there is no fork fallback. A lesson is written for a class of situations,
never for the one task it came from: it names no person, project, path or id, and what a rule
can recognize as one is masked when the lesson is recorded.

**Where is everything kept?**
autopilot's own state is under `~/.local/state/autopilot` by default; see [Configuration](#configuration). A task
that names a repository works in its own worktree of a shared clone under
`~/.local/share/autopilot`.

## Contributing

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

## License

autopilot is licensed under the [Apache License, Version 2.0](LICENSE) (`Apache-2.0`).

## Changelog

[skills/autopilot/CHANGELOG.md](skills/autopilot/CHANGELOG.md) has one section per version,
newest first. Releases are listed at
[github.com/johnsonlee/autopilot/releases](https://github.com/johnsonlee/autopilot/releases).
