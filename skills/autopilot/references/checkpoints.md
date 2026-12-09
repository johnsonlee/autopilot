# Review checkpoints

Use one when the inner agent must wait for you before it may take a step: a draft pull
request that you review before it is marked ready, a plan before it is carried out.

An agent whose goal is unfinished cannot simply stop and wait. A CLI that holds it to a goal
continues the turn each time it tries to end it, so the wait becomes a loop of model turns
that repeat one status line; while it loops the working text stands, so `AP send` (rightly)
refuses to type; and the CLI may pause the goal after a number of such endings. A checkpoint
makes the wait one blocking command, and the review a file that command picks up. Nothing
is typed into the session, so nothing can be interrupted.

| Step | Who | Command | What it does |
|---|---|---|---|
| enter | inner | `AP checkpoint enter --dir <task directory> --note-file <file>` | says "I wait here" and what to review; numbered 1, 2, 3 ... |
| wait | inner | `AP checkpoint wait --dir <task directory>` | blocks, looking at the task directory every 5 seconds; prints the review when it is there; ends with `waiting` (exit 4) after 540 seconds, and is then run again |
| watch | you | `AP checkpoint watch <task>` | blocks until the agent stands at a checkpoint (`entered`) or has acknowledged the review (`acknowledged`); a prompt, a quiet screen, an exit and the timeout return as `attention`, `quiet`, `exited`, `timeout` with exit 4 |
| deliver | you | `AP checkpoint deliver <task> --revise\|--release --file <review>` | gives the checkpoint its one review, then watches until the journal acknowledges it |
| acknowledge | inner | a journal line `CHECKPOINT <n> READ <id>: <what it asks>` | the wait prints the line to write; `<id>` identifies that review |
| status | you | `AP checkpoint status <task>` | every checkpoint and where it stands |

`AP prompt --checkpoint` puts the inner agent's three steps into its prompt, with the paths
filled in; without it the agent does not know the protocol. Your part is the loop
`checkpoint watch` → review what the note names → `checkpoint deliver`, repeated until you
deliver `--release`. `--revise` asks for changes: the agent makes them and enters the next
checkpoint. `--release` is the go-ahead for the step that was held back.

**A delivery is proven, not assumed.** A checkpoint is `entered`, then `delivered` (your
review file is there), then `consumed` (a wait wrote its receipt), then `acknowledged` (the
agent wrote the journal line with the review's id). The three prove different things.
`consumed` proves only that one wait took the review and wrote the receipt, which it does
before it prints: a wait that is cut off between the two leaves a receipt for a review
nobody saw. Only `acknowledged` shows that the agent read it, because the id in that line
comes from the review itself. `deliver` returns 0 only for `acknowledged`, and confirms the
checkpoint it delivered to, whatever the agent does next. When `status` stays at
`consumed`, look at the screen: the review cannot be delivered a second time, and the agent
prints it again with `AP checkpoint review --dir <task directory>`, which writes nothing and
changes no state. Tell it to with `AP send`.

**One review per checkpoint, and only for that checkpoint.** A review carries the id of the
checkpoint it was written for, which does not exist until the agent enters it. `deliver` is
refused when no checkpoint is entered, when the checkpoint already has its review, and when
another delivery won the same moment; a second wait at a consumed checkpoint is told so and
handed nothing. A file left where a review belongs (a copy of an earlier one, a note written
by hand) is ignored and reported by `status`, and moved aside by the next delivery.

**While it waits, keep watching the session.** `checkpoint watch` looks at the screen as
`watch` does, once per interval (2 seconds by default, `--interval` changes it), so an exit
is reported within one interval and a standing prompt within two looks; a script that only
reads the journal sees neither. `quiet` with nothing entered is an observation, not a
verdict: the words on screen stood still. Read the screen. If the agent stopped without
entering (it was interrupted, or its CLI paused the goal), `AP send` says what to do: `send`
still decides for itself whether the turn has ended (no working text, a still screen, no
prompt) and types nothing otherwise. `exited` and `timeout` are never a delivery: `deliver`
writes nothing for a session that is gone.

**Nothing is lost when the wait is interrupted.** The checkpoint is files
(`<task directory>/checkpoints/`), and so are the journal, the worktree, the draft and your
ledger; none of them is touched by a prompt, a pause, a timeout or an exit. A session that is
alive and idle (interrupted, or its goal paused by the CLI) takes an ordinary `AP send` and
goes on in the same context. A session that exited is launched again (`AP launch`; a new
conversation unless the CLI can resume the old one), told with its prompt or with `send` to
wait at its checkpoint, and you carry on from `checkpoint status`: entering again returns the
checkpoint that is still open. Seen live: the idle case. The relaunch is covered by tests
only.

Where it ends:

- The wait is as long as the CLI lets one command run. Past that the agent runs it again:
  one model request per wait, about every nine minutes, not zero. The recipe says what a CLI
  allows.
- It needs an agent that follows the protocol. One that ignores it loops as before; `watch`
  then shows `quiet` or a goal the CLI paused, and `send` is the way back in.
- The protocol assumes no goal-enforcement loop: it is the same two commands whether or not
  the prompt went in through a goal command. Tested live on Claude Code only, with `/goal`
  and with a plain message; not tested on Codex or any other CLI, and a CLI may run stop
  hooks of its own without a goal command.
- It decides nothing about a goal that names steps only you can take. Keep such steps out of
  the acceptance criteria: an agent kept running by them is not waiting for a review.
