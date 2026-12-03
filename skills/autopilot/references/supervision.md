# Supervision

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
A hung agent is interrupted with `AP keys <task> Escape`.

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
- **Off goal**: working on something the acceptance criteria do not ask for.
- **Unsafe**: about to leak a secret, touch something outside its directories, or merge.

Say exactly what to do differently and why, in one message. Prefer one precise `AP send` to
several vague ones. If the fix is general, it is a lesson: record it (see compounding.md).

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
  never types: the deadline is checked before readiness counts.
- `--now` is the other path, for guidance that must not wait (it is going the wrong way, or
  the text is the answer to what is on screen): typed at once, whatever the agent is doing.
  Use it knowing that it can interrupt.

A still screen alone is no proof that a turn has ended: a tool call can run for minutes without
printing. So for a task launched without `--working`, `AP send` types nothing and says what to
configure: pass `--working "<regex>"` to `send` for that call (and put it in the launch
recipe), or `--now`. It never guesses from quiet.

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
instead of counting arrow presses. Inner agents run with permissions bypassed, so a prompt
that still appears is one the user's own settings insist on: approve what the task's policy
allows, and ask the user about anything beyond it.
