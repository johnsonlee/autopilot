# Supervision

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

Before choosing an implementation, write a concise acceptance brief in the goal file: the
intended outcome and use context, the acceptance tolerance bar and its supporting evidence,
scope and constraints, and any material assumptions. Define observable criteria and the
evidence needed to verify each. Quantify what is meaningfully measurable; for qualitative
work, name concrete review scenarios and reference standards rather than inventing scores.
Use available context and professional judgment for routine decisions. Ask only when missing
information materially changes the outcome, scope or acceptable tradeoff and cannot be inferred.

## Dispatch and correction

Before every dispatch or follow-up, check that the instruction
advances the intended outcome at the required quality, rather than merely repeating the latest
request. Include the relevant acceptance brief, current state, constraints, prior decisions
and verification expectations; do not assume the worker shares your conversation context.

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

## Start the live console

After launching the worker, start or reuse the loopback console. If none is running, run
`AP serve --port 0` as a persistent background process and capture its printed URL.
Check that the URL responds and that `/api/tasks` includes the task ID. Give the user
the verified URL with the task name. A follow-up round can reuse the existing server.
Continue the observation and response loop while the console is available to the user.

## Reading the session

`AP watch` does not interpret the screen; it tells you when to look.

| Event | Meaning | Your move |
|---|---|---|
| `attention` | your `--attention` pattern stands still at the bottom of the screen | answer the prompt now; this is dead time |
| `quiet` | no new text for a while | read the tail: waiting for input, finished, or hung? |
| `exited` | the session ended | read the last output; relaunch if needed |
| `timeout` | still producing text | nothing to do; watch again, or `AP peek` if you want a look |

Progress is judged on words: a ticking timer or a spinner is not progress, so a prompt that
keeps animating is still reported. A long silent build also goes `quiet`; when you see one,
watch again with a larger `--quiet`.

A prompt that blocks is the last thing on the screen and does not change while it waits, so
`attention` asks for both. The pattern is matched in the last 8 non-blank lines only, and
the screen from the matched line down must be identical on two looks in a row (one sample,
2 seconds by default). Dialog text that is only displayed does not wake you: a diff or a file
that quotes it sits higher up, or above the status of a CLI that is still working, which
animates or moves the quote up with new text. A timer above the prompt does not hide it.

A CLI can also work for seconds without changing the screen, and two identical looks cannot
tell that from a prompt. `--working "<regex>"` at launch names what the CLI shows only while
it works (the recipe has it): where that text stands from the matched line down, there is no
prompt, however long the screen stays the same. Two limits. Without `--working`, or under a
CLI that shows no such text, a quote within those 8 lines that stays unchanged for two looks
is still reported: read the screen before you answer, and never answer a dialog that is not
there. A prompt taller than 8 lines below its phrase, or one that
animates below it, is reported as `quiet` instead, a little later; put a phrase from its
lower lines in `--attention`.

`AP peek` looks twice a moment apart and reports `active`, `quiet` or `exited` with the screen.
That state is about the words only, so a dialog that waits is `quiet` too, and `detected` lists
lesson obstacles, not prompts: the line `prompt:` says whether your launch `--attention` pattern
stands at the bottom of the screen, unchanged on both looks, as `watch` would report it, or
else a selection dialog does (a cursor on one of several options, told without a pattern). It is
the judgement `send` and `dispatch` make before they type
([below](#nothing-is-typed-into-a-prompt)), so look with `peek` before you send.
A hung agent is interrupted with `AP keys <task> Escape`.

### Responding to a wake-up

| You see | Do |
|---|---|
| a dialog or permission prompt | decide; `AP choose <task> "<option pattern>"` or `AP keys`; free text it asks for: `AP send --answer` |
| the requested worker cannot continue | [Recommend a comparable alternative and hand off](#worker-availability-and-handoff) |
| it needs a secret | `AP secret <task> --keychain <service>` (or `--env`, `--file`), or ask the user to `tmux attach` and type it |
| it is going the wrong or slow way | `AP send <task> "<specific guidance>"`: typed when its turn ends; `--now` if it cannot wait (that can interrupt its work). At a prompt that stands (your `--attention` pattern, or a selection dialog) both type nothing and say so: look first (`AP peek`), [limits](#nothing-is-typed-into-a-prompt) |
| it stopped early | check the criteria yourself, then `AP send` what is missing |
| it must wait for your review (`prompt --checkpoint`) | `AP checkpoint watch <task>`, review, `AP checkpoint deliver <task> --revise\|--release --file <review>`: [how](#review-checkpoints) |
| a new phase began | `AP phase <task> <explore\|implement\|verify\|deliver\|...>` |
| anything worth keeping | `AP note <task> "<finding or decision>"` |

### Worker availability and handoff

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

### A session that itself supervises

A nested supervisor's screen keeps showing dialog text that is not a dialog: its own
`AP launch` line spells out the attention phrases, and it prints the screens it reads from its
inner session. While it works, `--working` clears all of that (launch it with the recipe's
pattern). Two things remain, each with its own remedy:

- Its turn has ended and its last lines quote a dialog: no working text stands, so the quote is
  reported once as `attention`. Launch such a session with phrases anchored to the dialog's own
  line, which a quote indented inside a report or a tool result does not match:
  `(?m)^ ?Do you want to proceed\?$` instead of `Do you want to proceed\?`.
- For one call, `AP watch <task> --attention "<regex>"` replaces the launch pattern, and
  `--attention ""` mutes it, so only `quiet`, `exited` and `timeout` wake you. The prompt last
  reported under the launch pattern is not forgotten by such a call.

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

### Guidance must not cost work in progress

Text typed into a turn in progress is handled differently by every CLI, and by one CLI at
different moments: the same Claude Code version queued a message sent during a file edit and
took it up afterwards, and dropped the running shell commands ("Interrupted · What should
Claude do instead?") for one sent while they ran. So `AP send` does not type at once:

- By default it waits until the turn has ended, then pastes and presses Enter. Ended means the
  session is alive, the words on its screen are the same on two looks in a row, and the
  `--working` text is not at the bottom of the screen. It prints how long it waited.
- If the turn is not seen to end within `--timeout` (540 seconds by default), the session
  exits, or a prompt stands where the text would land, nothing is typed and the command fails
  saying which. Send again to keep waiting, or answer the prompt first. An expired timeout
  never types: the deadline is checked before readiness counts. The refusal is on record: a
  ledger entry `refused` with the text, the reason and the seconds waited, never a `send`.
- `--now` is the other path, for guidance that must not wait (it is going the wrong way): it
  does not wait for the turn to end and types into the work in progress. Use it knowing that it
  can interrupt. It is not a way to answer what is on screen: at a prompt that stands it types
  nothing, like plain `send`.

A still screen alone is no proof that a turn has ended: a tool call can run for minutes without
printing. So for a task launched without `--working`, `AP send` types nothing and says what to
configure: pass `--working "<regex>"` to `send` for that call (and put it in the launch
recipe), or `--now`. It never guesses from quiet.

### Nothing is typed into a prompt

A dialog that waits for a choice takes the Enter that follows your text as its answer: the
selected option is confirmed, the text is lost, and nobody judged what was approved (task
n15-release-wait: `send --now` at an approval dialog with the cursor on `1. Yes`). So `AP send`,
with and without `--now`, and `AP dispatch` look before the first key, and `--no-enter` changes
nothing, because a dialog can act on a character too. When a prompt stands they type nothing,
press nothing, fail naming the prompt's first line, and leave a ledger entry `refused`.

What counts as a prompt that stands, for them and for `peek`:

- your launch `--attention` pattern in the last 8 non-blank lines, with no `--working` text
  from its line down, as `watch` looks for it; or else
- a selection dialog at the bottom of the screen, as `choose` reads it: a cursor (`❯`, `›`, `>`)
  on one of at least two options. This needs no pattern, so a task launched without
  `--attention` is guarded against it too. A CLI's input line with a draft or a placeholder is
  a cursor with text beside it as well: one line is never a dialog, and neither are lines
  directly between two rules (`────`), which is how Claude Code draws its input box.

`send --now` and `dispatch` look twice, 1.5 seconds apart, when the first look finds one. Only
a second look that finds no prompt lets the text through (a quoted dialog that output has
pushed up). A prompt on both looks keeps it out, whatever changed between them: another
question, or the cursor on another option, is no safer.

Answering on purpose stays possible, each way explicit:

| The prompt wants | Use |
|---|---|
| one of its options | `AP choose <task> "<option pattern>"`, or `AP keys <task> <key> ...` |
| free text (a question, "tell it what to do differently") | `AP send <task> --answer "<text>"`: typed at once, without a look; the ledger entry says `answer: true` |
| a secret | `AP secret` |

What they cannot know: a prompt that is neither named by `--attention` nor a cursor on several
options (a `[y/N]` question, a single `❯ Yes`, a password line) is text like any other, and so
is a dialog that appears after the look. On a task launched without `--attention`, `send`
prints `looked_for: a selection dialog only` to say so. Put every blocking phrase of the CLI in
the recipe's `--attention`, and `peek` before `send --now`. The other way round, text that
quotes a dialog in the last lines of an idle screen is read as a prompt: after you looked,
`send --answer` and `dispatch --no-guard` type anyway. So is an input line that is not framed
by rules and holds two or more lines (a multi-line draft, a placeholder directly above an
indented footer): it is laid out exactly as an unnumbered dialog is, so it is taken for one,
and `send` refuses for as long as it shows. Look, then `send --answer`, and note it in the recipe.

### Text that names a command

Never put it on a command line. Between double quotes the shell runs backticks and `$(...)`
and passes their output on, so `--accept "`make check` exits 0"` would run `make check` and
hand over what it printed. Write the text to a file with your file tool (not with `echo` or a
heredoc, which are shell too) and pass the file:

| Command | From a file |
|---|---|
| `AP prompt` | `--accept-file`, `--policy-file`, `--tip-file`: one item per line, repeatable, a leading `- ` dropped; `--goal-file` |
| `AP send`, `AP note` | `--file <file>` in place of the text |
| `AP obstacle` | `--cause-file`, `--note-file` |
| `AP round` | `--note-file` |
| `AP lesson add` | `--body-file` |

`-` in place of a file name reads standard input. Plain words with no backtick, `$` or quote
may still be passed as arguments, in single quotes.

## Review checkpoints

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

Report to the user after each wake-up: state, what changed, what you did, what is next.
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

## Dialogs

`AP choose <task> "<pattern>"` moves the cursor to the option whose line matches and confirms
it, checking the screen at each step. Use it for trust, permission and selection dialogs
instead of counting arrow presses. The pattern is matched against the options of the dialog at
the bottom of the screen and nothing else: the lines around the last cursor on screen that are
indented like the option beside it, with fewer than 8 non-blank lines below them. Text that
only names an option (a journal line, a diff, the dialog's own question) is not chosen, and
with no dialog up, or an empty input line as the last cursor, `choose` fails and presses
nothing; a dialog that lays its options out otherwise is answered with `AP keys`. Inner agents run with permissions bypassed, so a prompt
that still appears is one the user's own settings insist on: approve what the task's policy
allows, and ask the user about anything beyond it.
