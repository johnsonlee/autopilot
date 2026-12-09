# Reading and typing into the session

Contents: [Reading the session](#reading-the-session) · [Guidance must not cost work in progress](#guidance-must-not-cost-work-in-progress) · [Nothing is typed into a prompt](#nothing-is-typed-into-a-prompt) · [Text that names a command](#text-that-names-a-command) · [Dialogs](#dialogs)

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

## Guidance must not cost work in progress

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

## Nothing is typed into a prompt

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

## Text that names a command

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
