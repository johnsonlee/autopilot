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

## When to intervene

Intervene on evidence, not on impatience. Good reasons:

- **Blocked**: waiting on input you can give, or on something you can unblock.
- **Inefficient**: repeating a failing approach, redoing work, waiting on something avoidable,
  doing serially what the machine can do in parallel (or the reverse under load).
- **Off goal**: working on something the acceptance criteria do not ask for.
- **Unsafe**: about to leak a secret, touch something outside its directories, or merge.

Say exactly what to do differently and why, in one message. Prefer one precise `AP send` to
several vague ones. If the fix is general, it is a lesson: record it (see compounding.md).

## Rounds and phases

A round is one dispatched goal, and it stays open until you close it with the outcome you
verified: `AP round <task> achieved|partial|failed "<what you checked>"`. Unknown is not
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
