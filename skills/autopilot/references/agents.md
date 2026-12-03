# Driving any agent CLI

Autopilot has no per-CLI adapters. Its mechanisms are the same for every coding-agent CLI;
what differs between CLIs is knowledge, and knowledge lives in the playbook as a launch recipe
(`AP playbook list --audience outer --agent <cli>`). For a CLI with no recipe, derive one.

## What the mechanisms need from you

| You pass | Why |
|---|---|
| the command after `--` | autopilot runs exactly this in the tmux session |
| `--goal-command` | typed before each prompt so the CLI treats the prompt as a goal; a pasted `/goal` arrives as text, so it cannot be part of the prompt itself |
| `--goal-limit <characters>` | the longest goal the goal command accepts. A longer prompt is written to `goals/round-<n>.md` in the task's directory and the goal handed over is a pointer to that file. Without it, an over-long goal is rejected and nothing starts, while `dispatch` still reports `submitted`: that only means the screen changed |
| `--attention "<regex>"` | blocking prompts that must wake you at once (approval, trust, questions). Not text that stays on screen, such as a "goal achieved" line: it would keep waking you |
| `--prompt-identity "<regex>"` | optional: the text that tells one such prompt from another, for a CLI whose prompt screens are misjudged |
| `--unset <VAR>` | hides your own session's variables from the inner CLI |

Everything else is generic: `watch` judges progress by the words on screen, `choose` drives
any selection dialog by reading it. Nothing stops the inner agent from using this skill
itself: a nested supervisor's sessions are counted at `launch` like any other.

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
     other worktrees when there are several.
2. Does it have a goal command? Check its slash commands (`/help` in a throwaway session, or
   its docs). If not, leave `--goal-command` out. If it limits the goal's length (Claude
   Code: 4000 characters), pass `--goal-limit`; a prompt with `--pr` is longer than that.
3. `env | grep -i <your own cli>` gives the `--unset` list when the inner CLI is the same one
   you are running in. Session ids, sockets and "child session" flags are what matter; leave
   credentials and configuration variables alone.
4. Launch, read the first screen, answer start-up dialogs with `AP choose`.
5. Dispatch a trivial goal and note what the screen shows while working, when asking for
   approval and when done: those phrases are your `--attention` pattern.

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
  counters for that reason, and an `--attention` pattern removes the wait entirely.
- A prompt is reported once. Two prompts are the same when their whole screens match apart
  from clockwork (elapsed timers, clock times, token counters, spinner glyphs); a figure
  written as a value (`timeout: 30s`, `--replicas=9`) is part of the prompt. Known limit: a
  bare duration that is really a parameter (`sleep 30s`, with no `=` or `:`) is read as
  clockwork, so two prompts differing only in it look the same; the screen is still reported
  as `quiet` a little later. For such a CLI, or one that shows other changing text beside its
  prompts, name what identifies them with `--prompt-identity`.
- Bypassing permissions does not disable a user's own hard blocks (for example a read block
  outside the working directory): such prompts still appear and still need an answer.
