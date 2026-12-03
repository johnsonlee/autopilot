# Driving any agent CLI

Autopilot has no per-CLI adapters. Its mechanisms are the same for every agent CLI;
what differs between CLIs is knowledge, and knowledge lives in the playbook as a launch recipe
(`AP playbook list --audience outer --agent <cli>`: each filter narrows by itself, so the
recipe shows without naming its tag). For a CLI with no recipe, derive one.

## What the mechanisms need from you

| You pass | Why |
|---|---|
| the command after `--` | autopilot runs exactly this in the tmux session |
| `--goal-command` | typed before each prompt so the CLI treats the prompt as a goal; a pasted `/goal` arrives as text, so it cannot be part of the prompt itself. The prompt `AP prompt` composes therefore never contains the command: the message the CLI receives begins with it because `AP dispatch` types it and then pastes the composed text. A CLI with no goal command is launched without this option and receives the composed text as a plain message |
| `--goal-limit <characters>` | the longest goal the goal command accepts. A longer prompt is written to `goals/round-<n>.md` in the task's directory and the goal handed over is a pointer to that file. Without it, an over-long goal is rejected and nothing starts, while `dispatch` still reports `submitted`: that only means the screen changed |
| `--attention "<regex>"` | blocking prompts that must wake you at once (approval, trust, questions). It is matched where a prompt stands, in the last 8 non-blank lines of the screen, so choose a phrase from the dialog's last lines. Not text that stays at the bottom, such as a "goal achieved" line: it would keep waking you |
| `--working "<regex>"` | what the CLI shows only while it works (its interrupt hint, for example). Where it stands from the `--attention` match down, the match is displayed text, not a prompt. Without it, a quote near the bottom above a CLI that works without changing the screen wakes you. `send` needs it: while it stands in the last 8 non-blank lines the turn has not ended and guidance waits, and without it `send` types nothing unless given `--working` or `--now` |
| `--prompt-identity "<regex>"` | optional: the text that tells one such prompt from another, for a CLI whose prompt screens are misjudged |
| `--unset <VAR>` | hides your own session's variables from the inner CLI |

Everything else is generic: `watch` judges progress by the words on screen, `choose` drives
any selection dialog by reading it. Nothing stops the inner agent from using this skill
itself: a nested supervisor's sessions are counted at `launch` like any other.

## Running the CLI without approvals

`AP` is an executable (`#!/usr/bin/env python3`, mode 755, kept by git and by
`npx skills add`). Run it as a command, never as an argument to an interpreter: an agent CLI
treats `python3 <file>` as arbitrary code, asks every time, and cannot allow it without
allowing every Python script.

- **You (the outer agent).** The user stops the prompts for good with one allow rule for the
  executable. Claude Code: `Bash(<skill directory>/bin/autopilot *)` under `permissions.allow`
  in the project's or the user's settings file, with the path written the way you type it. That rule trusts everything the CLI does, and `launch`
  starts arbitrary commands in tmux: it is as broad as allowing the inner agent itself.
  Offer it to the user; do not add it yourself.
- **The inner agent.** Its prompt names the CLI that composed it (`pr status`, `pr body`):
  the `skill` path printed by `AP version`, with symbolic links resolved, whether that is an
  installed copy or a clone. Give the inner CLI that directory as an extra directory, so a
  session that may only read inside its working directories runs those commands unasked.
- **Fallback.** `python3 <skill directory>/bin/autopilot` is for a machine where the direct
  form cannot work: `env` finds no `python3` on the `PATH` (name the interpreter that exists,
  3.9 or later), or the copy lost its executable bit (`chmod +x` is the better fix). This is
  the only place that form belongs; the repository's Makefile and CI keep an explicit
  interpreter only to choose which Python version runs the tests.

## Global instructions and skills

**An inner session must be able to read its CLI's global instructions and global skills from
the start, whatever the task.** They are the user's standing orders: the instructions file,
the files it points to (conventions, style guides) and the skills with the files they ship.
A CLI may load the instructions by itself and still be unable to open a file they point to
when its reads are confined to its working directories; the inner agent then works without
the user's conventions, or stops for an approval each time.

Where they live is a fact about the CLI and about this machine. It is never written in this
skill, in a recipe or in a lesson, and never taken from memory. Find it at every launch:

1. **The CLI's override.** Its `--help` or documentation names the user-level configuration
   directory and the environment variable that moves it. If that variable is set (`env`),
   its value is the directory.
2. **Otherwise the CLI's default**, as its documentation states it. When the inner CLI is
   the one you run in, your own session shows it too: it is the directory of the user-level
   instructions file your session loaded.
3. **Skills may live elsewhere.** Some CLIs keep user skills in a directory of their own;
   look that up the same way. `ls` each directory: one that does not exist is left out.

Pass each directory on the launch command line with the CLI's extra-directory option, whole:
the instructions sit at its root and point to files beside them, and a skill is a folder of
files. A CLI whose bypass mode has no read boundary at all needs no option; say so in its
recipe. An added directory may bring a confirmation dialog of its own, sometimes more than
once: these directories are the user's own, so answer yes with `AP choose`, before
`AP dispatch`. A recipe records how the location is found and the dialog's wording, with a
placeholder such as `<the user's configuration directory>`, never the path that was found.
What this access covers: [security.md](security.md).

## Deriving a launch command

1. `<cli> --help` (and `<cli> <subcommand> --help` where needed). Find:
   - model selection, and effort or reasoning level. No effort option: try the model name
     with the effort appended (`<model>-medium`).
   - the permission bypass flag. This is the default for inner agents. Note the
     automatic-review mode as the conservative alternative.
   - how to disable subagents (a flag, a config key, or denying the tool).
   - extra directories. A task with worktrees runs in a worktree, so give the CLI the task
     directory (`work_dir`) too: the journal, the scripts and an over-long goal's file live
     there, and a CLI that only reads inside its working directory stops without it. Add the
     other worktrees when there are several, the skill directory the prompt names, and always
     the directories of the user's global instructions and global skills (both above).
2. Does it have a goal command? Check its slash commands (`/help` in a throwaway session, or
   its docs). If not, leave `--goal-command` out. If it limits the goal's length (Claude
   Code: 4000 characters), pass `--goal-limit`; a prompt with `--pr` is longer than that.
3. `env | grep -i <your own cli>` gives the `--unset` list when the inner CLI is the same one
   you are running in. Session ids, sockets and "child session" flags are what matter; leave
   credentials and configuration variables alone.
4. Launch, read the first screen, answer start-up dialogs with `AP choose`.
5. Dispatch a trivial goal and note what the screen shows while working, when asking for
   approval and when done: the approval phrases are your `--attention` pattern, and the
   text shown only while working is your `--working` pattern.

## Recording the recipe

```
AP lesson add launch-<cli> --audience outer --tag launch --only-agent <cli> \
   --title "Launch recipe for <cli>" --body "<the full AP launch line, then notes>"
```

Put the complete `AP launch ... -- <cli> ...` line in the first paragraph, then one bullet
per quirk (dialogs and the option to choose, the attention phrases, what failed). Promote it
with `AP playbook promote launch-<cli> --force "verified in <task>"` once it has carried a
task to the end.

## Known quirks worth checking on any CLI

- An inner CLI that inherits the outer session's variables may act as its child and ignore
  keys in its own dialogs.
- A long paste is shown collapsed (`[Pasted text +N lines]`); it is still submitted whole.
- A dialog may keep a timer animating, so the screen never looks still: `watch` ignores
  counters for that reason, and an `--attention` pattern removes the wait when the timer is
  above the matched line. One that animates below it is reported as `quiet` instead.
- Dialog text that is only displayed (a diff, a test fixture or a recipe that quotes it) is
  not a prompt: `attention` needs the match in the last 8 non-blank lines, unchanged from
  its line down on two looks in a row, with no `--working` text there. A CLI can work
  without changing the screen, so only `--working` clears a quote near the bottom for
  certain. Limits: [supervision.md](supervision.md).
- A prompt is reported once. The match is looked for at the bottom, but the identity is the
  whole screen: two prompts are the same when their whole screens match apart
  from clockwork (elapsed timers, clock times, token counters, spinner glyphs); a figure
  written as a value (`timeout: 30s`, `--replicas=9`) is part of the prompt. Known limit: a
  bare duration that is really a parameter (`sleep 30s`, with no `=` or `:`) is read as
  clockwork, so two prompts differing only in it look the same; the screen is still reported
  as `quiet` a little later. For such a CLI, or one that shows other changing text beside its
  prompts, name what identifies them with `--prompt-identity`.
- Bypassing permissions does not disable a user's own hard blocks (for example a read block
  outside the working directory): such prompts still appear and still need an answer. A read
  of the user's global instructions or skills must never be one of them (above).
- Such a read block may judge a command by its arguments before anything runs, links
  resolved. Claude Code 2.1.331 asked for `make -n check PYTHON=.venv/bin/python`, which
  executes nothing, and for `ls -l .venv/bin/python`: the interpreter of a virtual
  environment is a symbolic link to one outside the working directories, and the value of a
  `NAME=value` argument is checked as a path too. It did not ask when the value was `python3`
  or a regular file inside the worktree. A check a goal prescribes should therefore name no
  such path: let the build file choose the interpreter (this repository's `make check` does)
  rather than adding the interpreter's directory to the session.
- Text sent into a turn in progress is queued by some CLIs and interrupts the running tool
  call in others, or either, depending on the moment. `AP send` waits for the turn to end
  unless told `--now` ([supervision.md](supervision.md)); record in the recipe what the CLI
  shows for a queued message when you see it.
- An agent held to a goal cannot wait by ending its turn: the CLI's goal check continues the
  turn, the agent repeats a status line, and the CLI may pause the goal after a number of such
  endings while the session stays alive. Give a task that waits for your review
  `AP prompt --checkpoint` ([supervision.md](supervision.md#review-checkpoints)): the wait is
  then one command. Record in the recipe how long the CLI lets one command run, what it shows
  when it pauses a goal, and what resumes it.
- A file the inner agent writes with its file tools is not executable, so a script it keeps
  is run through its interpreter (`python3 <file>`); the prompt's standing policy says so.
