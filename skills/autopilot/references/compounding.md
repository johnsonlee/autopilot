# The compounding system

Contents: [The loop](#the-loop) · [Writing a lesson](#writing-a-lesson) · [Self-verifying lessons](#self-verifying-lessons) · [Across tasks](#across-tasks) · [A rule, not a list: the command forms on record](#a-rule-not-a-list-the-command-forms-on-record) · [Rules of the playbook](#rules-of-the-playbook) · [Changing the skill itself](#changing-the-skill-itself) · [Staying current](#staying-current)

The aim: an obstacle costs time once. After that, every task starts with its remedy.

## The loop

Use a brief After Action Review (AAR) after a material discrepancy, user correction or
success worth repeating. Compare the intended outcome with what actually happened.
Explain which decisions helped, which assumptions failed and what the evidence supports.
Choose one practice to retain or change. Assign the next check to the agent that can
perform it and record the result when the relevant situation recurs. The worker contributes
firsthand observations; the supervisor checks them against the delivered result. Use the
existing journal, analysis or obstacle record. A one-off observation can stay with the task;
a recurring remedy enters the lesson loop below.
[After Action Review guidance](https://www.armyupress.army.mil/Journals/Journal-of-Military-Learning/Journal-of-Military-Learning-Archives/April-2022/Cates-Action-Review/).

1. **Record** each obstacle sighting: `AP obstacle <task> <key> --status ...`
   - `blocked`: progress stopped until someone acted
   - `inefficient`: progress continued but wasted time
   - `avoided`: it would have happened, and a lesson applied up front prevented it
   - no sighting in a round means not encountered
   - `--scope common` when it will recur in other tasks, `transient` when it is particular to this run
   - `--origin supervisor|inner|environment` when you know where it came from: the cross-task
     report lists what originated with you and counts the rest as not recorded, never as "not yours"
2. **Capture the remedy** as a candidate lesson with the same key: `AP lesson add <key> ...`
   - generalized and desensitized first, never a description of the incident:
     [Writing a lesson](#writing-a-lesson)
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

## Writing a lesson

**A lesson must not be overfitted to the task it came from: generalize it, then desensitize
it, before it is recorded.** A lesson is carried into the prompts of later tasks, of other
repositories, CLIs and users, and a promoted one is published. One that describes a single
incident does not help the next task and can fire where it does not apply; one that carries
the incident's names, paths or ids leaks them into every later prompt and into a public
repository.

The rule covers the title, the body and both patterns (`--detect`, `--applies`), at every
`AP lesson add` (a revision is a `lesson add` with the same key) and again before
`AP playbook promote`. An inner agent does not record lessons: what its journal or its
handoff proposes is material, and the supervisor who records it applies the rule. A nested
supervisor is a supervisor.

1. **Generalize.** State the class of situation and the remedy so that they hold for another
   repository, tool, agent CLI and user. Name what makes the situation recognizable (the
   kind of command, the message on screen, the kind of file), not where it happened this
   time. A pattern matches the class and nothing narrower: the message a tool prints, not
   the file or the branch it printed it about. A lesson that is true of one CLI only says
   so with `--only-agent`, and one for one kind of task with `--tag`; that is scope, not
   overfitting. A launch recipe states how far it was run (the CLI's version, the kind of
   task, what was and was not verified), because a reader needs that to trust it; which
   task, pull request or person that was is not part of it.
2. **Desensitize.** No personal names or user names; no employer, customer or project
   names; no private repository names; no home-directory or machine-specific paths; no
   hostnames; no ticket, pull request or task ids; no URLs of private resources; no
   credentials or PII. Where a concrete value is unavoidable, write a placeholder
   (`<repository>`, `<the user's configuration directory>`, `<task>`). The names of public
   tools, their options and the messages they print are what a lesson is made of and stay.
3. **Test it.** Would this lesson make sense, and be safe to publish, pasted into a
   different user's task on a different project? If not, it is not ready.

**The incident stays in the obstacle record.** `AP obstacle --title`, `--cause` and `--note`
say what happened, where and to whom, in the task's own records, which stay on the machine;
that is the evidence, and the lesson is what is left when the incident is taken out. The
one place a promotion names tasks is its evidence (the entry's `evidence` list, the
changelog line and the pull request). A generated task id carries a slug of the task's
title: give a task whose lessons may be promoted a title you would publish, or an id of
its own (`AP task new --id`).

**How this fits with opaque system identifiers.** They are not PII
([security.md](security.md#what-is-not-pii-here)): while a task runs they are passed to the
systems that need them, complete. That rule is about doing the task. A lesson is not one of
those systems: an account, order, device or record id belongs to one incident, so it is
still not written into a lesson; the lesson says "the order id" or `<order id>`.

One example, with every name in it invented:

| | Overfitted: not ready | Generalized and desensitized |
|---|---|---|
| title | Fix the lock in dana's billing-export checkout | Stop the build tool's daemons when a build waits on a stale lock |
| body | In task `20260102-030405-billing-export` the build in `/Users/dana/work/billing-export` hung until dana ran `./gradlew --stop`; see ticket PAY-1234. | When a build stops at a lock held by an earlier run, stop the build tool's background daemons with its own command (Gradle: `./gradlew --stop`), then build again. Do not delete the lock file by hand. |
| `--detect` | `Timeout waiting to lock .*/Users/dana/work/billing-export` | `Timeout waiting to lock` |
| `--applies` | `gradlew .*billing-export` | `gradlew [a-zA-Z:]+` |

The left column goes into the obstacle record instead:
`AP obstacle <task> stale-build-lock --status blocked --cause-file <file>`.

**What the CLI checks, and what it cannot.** Generalizing is a judgement, and no command
makes it for you. Part of desensitizing is mechanical, and exact enough to be applied:

- `AP lesson add` passes the title and the body through the redactor
  ([security.md](security.md)) and replaces a generated task id
  (`<date>-<time>-<slug>`) with `<task>`. Its result then has a line `masked:` with the
  field, the rule and the count (`body: email 1, home-path 1`), never the text. Nothing is
  refused. The text you passed is unchanged where you keep it; the stored lesson differs
  from it, so read the file and record the lesson again, written for its class.
- A pattern is a regular expression, and a mask would turn it into another expression, so
  patterns are stored as written. When a rule matches one, the result has a line `check:`
  naming the field and the rule. A pattern that names the class of home directories is
  reported like one that names a person: you decide.
- `AP playbook promote` looks at the candidate's title and body the same way. If a rule
  finds anything (a candidate recorded by an earlier version, or edited by hand), it
  refuses, writes nothing and names the fields and rules; the candidate is not rewritten,
  because its evidence belongs to the revision as it stands. Record it again and promote
  that revision. Patterns are reported with `check:` as above.

No rule recognizes a person's name, a project, a private repository, a hostname, a ticket
number, a task id someone chose by hand or an opaque identifier: those are yours to keep
out, with the test in step 3.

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
- An entry is generalized and desensitized ([Writing a lesson](#writing-a-lesson)): it is
  read by every user of the skill.
- The first paragraph of the body is the line injected into prompts: make it an instruction.
- Scripts are stdlib Python at `playbook/scripts/<name>.py`, general rather than task-specific,
  and ship with `tests/playbook/test_<name>.py`; the coverage gate applies to them.
- SKILL.md is the procedure and stays within 200 lines and 4,000 tokens
  (estimated at 3.5 bytes a token). Knowledge goes in the
  playbook. A rule that holds for every task stays in SKILL.md in full; what moves to a
  reference is detail for one situation, and SKILL.md says at that step when to read it.
- A reference is read with one call of a file tool, which may return only its beginning:
  it stays within 20,000 bytes, links to its sections before the first of them once it is
  longer than 100 lines, and is not named like an agent CLI's instruction file. Every
  relative link in SKILL.md and the references leads to a file and a heading that exist.
- `AP playbook lint` enforces all of this and runs in CI.

## Changing the skill itself

**Every change to autopilot itself goes back to its repository as a pull request. A change
that exists only on this machine is not done.** This holds for the procedure (SKILL.md), the
CLI, the references, the playbook and the assets; for a change the user asked for and one a
task showed to be needed; for you and for an inner agent.

- Never edit the installed copy in place: the next `npx skills update` overwrites it, and no
  other user gets the change. An edit in a clone that is not pushed is the same loss, later.
- Work on a branch of the repository named by `metadata.repository` in SKILL.md: a task
  created with `--repo <that repository>` gets a worktree of the shared clone, and a checkout
  the user already has serves as well.
- Follow that repository's CONTRIBUTING.md: its checks pass, the change is described under
  `[Unreleased]` in the CHANGELOG, the version is left alone, and the description passes
  `AP pr body --file <file>`.
- Push the branch and open the pull request as part of the work, unasked, and give the user
  its URL. Then watch it like any pull request that is a deliverable (`AP pr status`).
- Without push access, say so and leave the branch committed for the user to push: nothing
  goes to the default branch, and there is no fork fallback.

A lesson takes the same road with one command: `AP playbook promote` (the loop, steps 5 and 6).
The installed copy changes when a release that carries the change is installed (below).

## Staying current

`npx skills update autopilot` updates the installed copy, which is the one source of the
playbook, the report template and the bundled dictionaries. `AP origin sync` updates the
clone, which is only where write-backs are contributed from: its playbook is never the active
one. What applies beyond the installed playbook is the candidates, and they say so
(`[candidate]` in `AP playbook list`, the source in a prompt's record).
