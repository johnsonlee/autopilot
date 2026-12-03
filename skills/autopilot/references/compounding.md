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
5. **Write back**: `AP playbook promote <key>` moves the entry into the skill's playbook,
   regenerates `INDEX.md`, describes it under `[Unreleased]` in the CHANGELOG and commits on
   a `playbook/<key>` branch in `origin/<default-branch>/`.
6. **Contribute**: when you have push access to the skill's repository, `promote` then opens
   a pull request from that branch, naming the tasks, CLI and model behind the evidence.
   Without push access the write-back stays local and still applies to your own tasks; there
   is no fork fallback. Nothing is pushed to the default branch, and nothing here sets a
   version: the release workflow does, after a merge.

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

## Rules of the playbook

- One entry, one idea. Improve an existing entry (same key) rather than adding a near-duplicate.
- The first paragraph of the body is the line injected into prompts: make it an instruction.
- Scripts are stdlib Python at `playbook/scripts/<name>.py`, general rather than task-specific,
  and ship with `tests/playbook/test_<name>.py`; the coverage gate applies to them.
- SKILL.md is the procedure and stays under 200 lines. Knowledge goes in the playbook.
- `AP playbook lint` enforces all of this and runs in CI.

## Staying current

`AP origin sync` updates the clone; `npx skills update autopilot` updates the installed copy.
When a clone exists its playbook is the active one, so local write-backs apply immediately.
