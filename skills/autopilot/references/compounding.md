# The compounding system

The aim: an obstacle costs time once. After that, every task starts with its remedy.

## The loop

1. **Record** each obstacle sighting: `AP obstacle <task> <key> --status ...`
   - `blocked`: progress stopped until someone acted
   - `inefficient`: progress continued but wasted time
   - `avoided`: it would have happened, and a lesson applied up front prevented it
   - no sighting in a round means not encountered
   - `--scope common` when it will recur in other tasks, `transient` when it is particular to this run
   - `--origin supervisor|inner|environment` when you know where it came from: the cross-task
     report lists what originated with you and counts the rest as not recorded, never as "not yours"
2. **Capture the remedy** as a candidate lesson with the same key: `AP lesson add <key> ...`
   - `tip`: a method (goes under `## Tips`)
   - `policy`: a constraint (goes under `## Policy`)
   - `script`: a general, reusable Python script with its test (`--script`, `--test`)
   - `--audience inner` (default) reaches the inner agent's prompt; `outer` is for supervisors
   - `--tag` selects when it applies (`always` by default); `--only-agent` limits it to a CLI
3. **Reuse**: `AP prompt` injects every matching entry, validated or on trial.
4. **Validate** across tasks: the obstacle avoided in at least two tasks with the lesson's
   current revision applied, and no hit after the first avoidance. `AP lesson list` shows the evidence for each
   candidate.
5. **Write back**: `AP playbook promote <key>` writes the entry into the playbook of the
   skill's clone (the shared clone of its repository, the contribution workspace: [layout.md](layout.md)),
   regenerates that playbook's `INDEX.md`, describes the entry under `[Unreleased]` in its
   CHANGELOG and commits on a `playbook/<key>` branch there. The candidate stays where it is.
6. **Contribute**: when you have push access to the skill's repository, `promote` then opens
   a pull request from that branch, naming the tasks, CLI and model behind the evidence.
   Without push access the write-back stays in the clone; there is no fork fallback. Nothing
   is pushed to the default branch, and nothing here sets a version: the release workflow
   does, after a merge.
7. **Retire**: the clone is never used in place of the running skill's playbook, so it is the candidate that keeps the lesson
   applying to your own tasks, with or without push access, until a version that ships it is
   the one running. `AP lesson list` then shows it as `SHIPPED` (the built-in entry is in
   force) and `AP lesson remove <key>` retires the local copy. If the shipped entry differs
   from yours (it was edited in review, or you revised yours since), yours stays in force in
   its place and both revisions are shown, until you remove it.

   Each write-back is recorded with how far it got: `local`, `pushed` (branch published, no
   pull request yet), `open`, `merged` or `closed`. `AP playbook publish` retries what is
   pending and refreshes what is open, reusing an existing pull request rather than opening
   a second one.

## Self-verifying lessons

Give a lesson two screen patterns and its evidence becomes mechanical:

- `--detect "<regex>"`: what the inner agent's screen shows when the obstacle occurs
- `--applies "<regex>"`: what it shows when the situation in which the obstacle can occur
  arises at all (for a lesson about shell commands: the line the CLI prints when it runs one)

Every screen `watch` samples is checked, not only the one it returns, so an obstacle that
came and went between two wake-ups still counts. Line wrapping and box borders are ignored:
write each pattern as the plain phrase.

- **Hit**: `detect` matched. Recorded once per round, `blocked` when the agent is waiting on
  it, otherwise `inefficient`.
- **Avoided**: what is avoided is the obstacle; the lesson is what was applied. Recorded for
  the obstacle when you close a round, and only when all of this holds: the round's prompt
  carried the lesson, `applies` matched during the round, `detect` never did (the final
  screen is scanned before closing), and you closed the round as `achieved`. A round closed
  as `partial` or `failed`, or never given an outcome, counts for nothing. Without `applies`
  on its lesson an obstacle is never recorded as avoided automatically. `AP round` and
  `AP stop` name the lessons applied that way under "obstacles avoided, by the lesson
  applied" (the key `avoided` in their JSON result).
- **Not encountered**: everything else. A round in which the situation never showed says
  nothing about the lesson.

Evidence belongs to a revision. When `AP prompt` prepares a round it snapshots every lesson
it carries: the full text and a digest of what decides whether it works (body, patterns,
script). The round is observed with the snapshot's patterns and its sightings carry the
snapshot's revision, so editing a lesson mid-round cannot move the round's evidence onto
text the inner agent never saw. A lesson the prompt did not carry is still watched for hits,
but what it sees belongs to no revision: it describes the problem, it is not evidence.
Reword a lesson, change a pattern or edit its script and the new revision starts with no
evidence; `AP lesson list` names the revision it is counting.

The pull request that contributes a lesson keeps the same line: evidence for the promoted
revision only, earlier observations labelled as context, measured cost and recorded
avoidances stated as facts, and any saving for later tasks marked as an estimate.

Sightings carry `by: detector` or `by: supervisor`. Prefer detectors. An avoidance you
report by hand needs `--note` saying what showed that the obstacle would have occurred.

## Across tasks

Validation above is unchanged by the cross-task report and by archiving: it reads every
task's `task.json`, which is never archived, over the whole history and not over a window.
The report ([report.md](report.md#the-cross-task-report)) adds the view across tasks: which
obstacles repeat, which relapsed, what each lesson revision met in each task (exposed,
avoided, not encountered, unknown) and which plans are still unresolved. When that evidence
changes it asks for your synthesis (`synthesis NEEDED` in the result of `AP stop`); it never
promotes, validates or rewrites a lesson by itself.

## A rule, not a list: the command forms on record

The tip `plain-commands` was a list of forbidden command forms, hit in nine closed tasks:
each time a form was added, the next task stopped on one that was not listed. It now states
what a command line may be (one program and plain words) and the one thing to do otherwise
(a script file, run with plain arguments). The forms below are the cases on record, kept as
cases; the rule is the tip's first sentence, and whether it covers a form is judged by
reading it.

| Form that stopped | The checker's reason, where recorded | Recorded in | What replaced it |
|---|---|---|---|
| `cd <dir> && <cmd>` | not recorded | the tip's first list (0.1.0) | the command alone, from the working directory, with the path as an argument (`git -C <dir> ...`, `make -C <dir>`); otherwise a script |
| backticks inside a double-quoted argument | not recorded for this form | three tasks in a row | the text in a file the program reads (`--body-file`, `--accept-file`, `-F <file>`) |
| `NAME=value <cmd>`, `env NAME=value <cmd>` | not recorded for this form | n12-cross-task-report | a script that sets the environment: for autopilot itself, `scripts/autopilot_sandbox.py` |
| `$(...)`, `$?` | not recorded | the tip's first list (0.1.0); `exit-status` | a script that runs the inner command and uses its output; the exit status read from the tool result |
| `gh ... --jq "<filter>"` | "gh names a path that is computed at run time" | n15-release-wait | `scripts/gh_fields.py --fields ... -- gh ...` |
| `tmux ... -t =<name>` | "Contains zsh =cmd equals expansion" | n16-send-guard | a script that makes the call with the target in its argument list |

A third reason was recorded without the form it answered: "a command the shell parser
cannot analyze". Six of the nine hits are attributed to a form above (backticks three, the
environment prefix one, `--jq` one, `-t =<name>` one); the other three are not attributed in
the record this table was written from.

The rule's plain words are deliberately fewer than the checker accepts. The tip therefore
asks for one journal line whenever a command inside the rule still stops, or a form had to
be moved into a script, with the checker's reason: the table grows by those lines, and they
are what a supervisor counts to see whether stops on forms nobody listed still occur. Nothing
here shows that they become rarer; later tasks show it.

Two wrappers were written again from scratch in several tasks and now ship as scripts, so a
prompt names them under Tips before the stop is met: `gh_fields.py` (n15) in every prompt,
and `autopilot_sandbox.py` (n12, n13, n16) in a prompt composed with
`AP prompt --tag changes-autopilot`, for a task that changes autopilot's own code.

## Rules of the playbook

- One entry, one idea. Improve an existing entry (same key) rather than adding a near-duplicate.
- The first paragraph of the body is the line injected into prompts: make it an instruction.
- Scripts are stdlib Python at `playbook/scripts/<name>.py`, general rather than task-specific,
  and ship with `tests/playbook/test_<name>.py`; the coverage gate applies to them.
- SKILL.md is the procedure and stays under 200 lines. Knowledge goes in the playbook.
- `AP playbook lint` enforces all of this and runs in CI.

## Staying current

`npx skills update autopilot` updates the installed copy, which is the one source of the
playbook, the report template and the bundled dictionaries. `AP origin sync` updates the
clone, which is only where write-backs are contributed from: its playbook is never the active
one. What applies beyond the installed playbook is the candidates, and they say so
(`[candidate]` in `AP playbook list`, the source in a prompt's record).
