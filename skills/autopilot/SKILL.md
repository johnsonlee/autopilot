---
name: autopilot
description: Turn user intent into deliverable outcomes without a human in the loop. Autopilot is general purpose, designed specifically for repetitive, long-horizon tasks that iterate over many versions. It is not only about delivering a single task - across its executions it keeps evolving itself through its own compounding system, so that repetitive, long-horizon work runs more efficiently and is delivered at higher quality. Use when the user says "autopilot", wants an intent in any field of work carried to a proven outcome hands-off, wants work that repeats over many rounds or versions run unattended, or asks to see a task or a deliverable through until it is done (a pull request until it is merged, for example). You supervise an inner agent that does the work in its own tmux session with ongoing supervision anchored to user intent, the acceptance tolerance bar and verifiable criteria. Arguments - [--agent CLI] [--model MODEL] [--effort LEVEL] TASK.
license: Apache-2.0
metadata:
  version: "0.11.2"
  repository: https://github.com/johnsonlee/autopilot
---

# Autopilot

**Turn user intent into deliverable outcomes without a human in the loop.** Autopilot is general purpose, designed specifically for repetitive, long-horizon tasks that iterate over many versions. It is not only about delivering a single task: across its executions it keeps evolving itself through its own compounding system (step 7), so that repetitive, long-horizon work runs more efficiently and is delivered at higher quality.

As **outer agent**, understand the user's intent and acceptance tolerance bar. Hold dispatch, coordination, correction and acceptance to both. The **inner agent** implements the work in its own tmux session. You direct it, remove obstacles and independently judge the result. Criteria are a floor: exceed them through coherent, complete delivery within scope.

`AP` below means the executable `<this skill's directory>/bin/autopilot`, run directly. Every
command prints a short result; add `--json` for JSON and `-h` for options. One allow rule ends
its approval prompts for good (Claude Code: `Bash(<skill directory>/bin/autopilot *)` in the project's or user's settings); it trusts all the CLI does: `launch` starts arbitrary commands in tmux.

## Hard rules

- **Nesting is allowed.** An inner agent may use this skill and supervise inner agents of
  its own. They share one machine: `launch` counts every running session (step 5).
- **No subagents** by default, for you and for the inner agent. Only `--allow-subagents`
  on `task new`, at the user's request, lifts it for the inner agent.
- **Same CLI, same model** as you by default (`--agent`, `--model` pick others); effort `medium`.
- **Any CLI.** Nothing here is tied to a particular agent CLI: you work out how to drive one
  from its `--help`, and what you learn is kept as a launch recipe in the playbook.
- **MCP first.** Use an MCP tool when one fits; otherwise the bundled scripts or an API call.
- **Homebrew first** for tools. `AP doctor --fix` installs a missing tmux with Homebrew; if
  that is not permitted, ask the user.
- **Never leak credentials or PII.** Never read, echo or paste a secret yourself; use
  `AP secret`. Opaque system identifiers (UUID, ADID, IDFA, member, account, order ids)
  are not PII: pass them complete. Details: [references/security.md](references/security.md).
- **Evidence over claims.** Independently verify the outcome, quality bar and criteria. Never accept the inner agent's "done" or substitute passing tests for evidence of the user's experience.

## Procedure

### 1. Preflight

```
AP doctor --agent <cli>          # tools, auth, MCP servers, the four roots
AP playbook list --audience outer --agent <cli>   # lessons and the launch recipe; read them now
```

### 2. Define the task

Read [Intent and acceptance](references/supervision.md#intent-and-acceptance) before writing the goal, acceptance brief, observable criteria, policies and affected repositories.

```
AP task new --title "<title>" --agent <cli> [--model <model>] [--effort <level>] \
            [--repo <owner/repo>[@branch]]...
```

### 3. Compose the prompt, launch, dispatch

```
AP prompt <task> --goal-file <file> --accept-file <file> [--policy-file <file>] \
          [--tip-file <file>] [--tag <tag>]... [--pr] [--checkpoint]
AP launch <task> [--goal-command /goal] [--attention "<regex>"] [--working "<regex>"] \
          [--unset <VAR>]... -- <cli> <arguments>
AP dispatch <task> [--label <round label>]
```

**The launch command is yours to compose.** Use the CLI's launch recipe from the playbook when
there is one; otherwise read `<cli> --help` and build it, covering:

- the model, and effort `medium` unless told otherwise (no effort option: try `<model>-medium`)
- **permissions bypassed** (`--dangerously-skip-permissions` or the CLI's equivalent), so the
  inner agent never stops to ask; its automatic-review mode when the user asks for caution
- subagents disabled, where the CLI can switch them off or deny the tool
- **the user's global instructions and global skills readable from the start**, always: find
  where this CLI keeps them at launch, never from memory ([how](references/agents.md))
- `--goal-command`: the CLI's goal command if it has one (`/goal`), else the prompt is a plain
  message; `--goal-limit <characters>` if it limits a goal's length (longer goes as a file)
- `--attention`: text of its blocking prompts (approval, trust); `--working`: text it shows working
- `--unset`: your own CLI's session variables (`env | grep -i <cli>`), so the inner CLI does
  not behave as a child of your session

After the first task with a CLI that has no recipe, record one (`AP lesson add launch-<cli>
--audience outer --tag launch --only-agent <cli> ...`): the next task starts from it.

`prompt` writes `supervisor/<task>/prompts/round-N.md`: your goal, then `## Policy`, `## Tips`
and `## Acceptance criteria`, already carrying the standing rules and every playbook entry
matching the tags and the CLI. Apply the [dispatch guidance](references/supervision.md#dispatch-and-correction) before each round or follow-up.
Read the assembled prompt before dispatching and edit it if needed. Pass `--pr`
when a pull request is the deliverable: the inner agent must then keep watching it until it is
merged (clean, up to date, no conflicts, no unresolved comments, mergeable).
**Text that names a command goes in through a file** you write with your file tool: in double
quotes the shell runs backticks and `$(...)` first. `--accept-file`, `--policy-file` and `--tip-file`
take one item per line; `send` and `note` take `--file`, `obstacle` `--cause-file` and `--note-file`.

`launch` checks the machine first and refuses when it is saturated (step 5), then returns the
CLI's first screen. Answer its start-up dialogs with `AP choose` (`dispatch` types nothing while one stands); trust a folder only when it is the user's own or the user named it.

### 4. Supervise

Loop until the intended outcome, quality bar and acceptance criteria are supported by evidence:

```
AP watch <task>                  # blocks until the inner agent needs you, then returns
```

`watch` returns `attention` when your `--attention` pattern stands still at the bottom of the
screen (text only displayed, such as a diff, is no prompt), `quiet` after no new text for a
while (timers and spinners do not count), `exited` or `timeout`. It hands you the screen
tail and the journal tail; you decide what the screen means. Act, then watch again:

| You see | Do |
|---|---|
| a dialog or permission prompt | decide; `AP choose <task> "<option pattern>"` or `AP keys`; free text it asks for: `AP send --answer` |
| it needs a secret | `AP secret <task> --keychain <service>` (or `--env`, `--file`), or ask the user to `tmux attach` and type it |
| it is going the wrong or slow way | `AP send <task> "<specific guidance>"`: typed when its turn ends; `--now` if it cannot wait (that can interrupt its work). At a prompt that stands (your `--attention` pattern, or a selection dialog) both type nothing and say so: look first (`AP peek`), [limits](references/supervision.md#nothing-is-typed-into-a-prompt) |
| it stopped early | check the criteria yourself, then `AP send` what is missing |
| it must wait for your review (`prompt --checkpoint`) | `AP checkpoint watch <task>`, review, `AP checkpoint deliver <task> --revise\|--release --file <review>`: [how](references/supervision.md#review-checkpoints) |
| a new phase began | `AP phase <task> <explore\|implement\|verify\|deliver\|...>` |
| anything worth keeping | `AP note <task> "<finding or decision>"` |

Tell the user what changed after every wake-up, in one or two lines. `AP status <task>` and `AP peek <task>` give the current picture at any time.

Use the [correction guidance](references/supervision.md#dispatch-and-correction) when reviewing progress or revising the brief.

**Every obstacle becomes a record**, and its key is the id of the lesson that addresses it:

```
AP obstacle <task> <key> --status blocked|inefficient|avoided --title "..." \
            --scope common|transient --cause "..." --cost <seconds>
AP lesson add <key> --title "..." --body "<the remedy, one paragraph>" [--task <task>] \
          [--detect "<regex: the obstacle on screen>"] [--applies "<regex: its situation>"]
AP resolve <task> <key>
```

Give a lesson `--detect` and `--applies` patterns whenever they show on screen: such lessons
verify themselves (hits, and avoidances backed by evidence, are recorded automatically). More:
[references/supervision.md](references/supervision.md), [references/compounding.md](references/compounding.md).

### 5. Respect the machine

The shared machine is the efficiency ceiling. `AP resources` shows load, memory, disk and
network and what they allow. When the level is `yellow` or `red`: do not start more inner
agents, tell the running one to serialize heavy work, and expect slower progress (`watch`
already waits longer before calling the screen quiet). `launch` records each admit/defer
decision, counting every autopilot session alive, a nested supervisor's included.

### 6. Verify, report, close

Before closing, apply the [independent review](references/supervision.md#independent-review) to the integrated result and every criterion.
Use your own checks (`AP pr status --task <task> <pr>` for a pull request: the task names the
repository, wherever you run it). Record evidence, limitations and demonstrated improvements with
`AP round <task> achieved|partial|failed "<what you checked>"`. A round has no outcome until
you give it one; the next round cannot start without it, and only `achieved` lets an obstacle
count as avoided by the lesson applied. After the last round write `supervisor/<task>/analysis.json` (schema in
[references/report.md](references/report.md)) in English and in the user's language, and:

```
AP stop <task> --outcome achieved|partial|failed
AP report <task> [--lang <code>]     # supervisor/<task>/reports/index.html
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
Promotion adds an indexed playbook entry and a line under `[Unreleased]` in the CHANGELOG, on its own branch of the repository's clone (`AP origin sync` makes it: the shared clone of that repository); it never appends to this file and never sets a version (a merge does).
With push access it is contributed as a pull request. The clone is never used in place of this skill's own files: the candidate keeps applying until a release that ships it is installed; `AP lesson list` then says `SHIPPED` and `AP lesson remove <key>` retires it.

## Where things live

```
~/.local/state/autopilot/             $XDG_STATE_HOME/autopilot: `supervisor/...` in this file is below it
  supervisor/<task-id>/               your state: task.json, ledger.jsonl, evidence/, prompts/, reports/
  supervisor/retro/, archive/         the cross-task report; compressed records of closed tasks
  supervisor/playbook/                candidate lessons on trial: the one overlay on the built-in playbook
  tasks/<task-id>/                    the inner agent's directory (JOURNAL.md, scripts/, checkpoints/)
~/.local/share/autopilot/             $XDG_DATA_HOME/autopilot: the user's code
  repositories/<owner>/<repository>/  shared clones, each made once (the skill's own repository is one: write-backs); worktrees/<task-id>/<repository>/ per task
~/.config/autopilot/locales/          $XDG_CONFIG_HOME/autopilot: report dictionaries a person adds
~/.cache/autopilot/                   $XDG_CACHE_HOME/autopilot: shared cache
```

The session is `autopilot-<task-id>` (`-2`, `-3` ... when taken). Use `tmux attach -t <session>` to see it. `AP maintenance --dry-run` inspects automatic cleanup eligibility. See [references/layout.md](references/layout.md) for storage and retention.

## References

- [references/supervision.md](references/supervision.md): reading states, when and how to intervene
- [references/compounding.md](references/compounding.md): obstacles, lessons, validation, write-back
- [references/report.md](references/report.md): `analysis.json` schema, languages, the cross-task report, the archive
- [references/security.md](references/security.md): credentials, PII, secure input, screenshots
- [references/agents.md](references/agents.md): driving any agent CLI, its launch recipe, global instructions and skills, running `AP` without approvals
- [playbook/INDEX.md](playbook/INDEX.md): every validated lesson and script
