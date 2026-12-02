# autopilot

A skill that runs a task with two agents. The **outer agent** supervises and mentors; the
**inner agent** does the work in its own tmux session under a `/goal` with quantified
acceptance criteria. The supervisor watches, removes obstacles, keeps an audit trail, writes
an evolution report, and turns what it learns into lessons that later tasks start with.

## Install

```sh
npx skills add johnsonlee/autopilot
```

Needs Python 3.9+, tmux, git and any coding-agent CLI (`claude`, `codex`, `devin`, ...).
`gh` is optional and powers the pull-request gate. Missing tools are installed with Homebrew.

## Use

In your agent CLI:

```
/autopilot [--agent <cli>] [--model <model>] [--effort <level>] <task>
```

The inner agent uses the same CLI and model as the outer one unless told otherwise, effort
`medium`, permissions bypassed, no subagents, and can never start a nested autopilot.

There are no per-CLI adapters. The supervisor works out how to launch a CLI from its
`--help`; commands that have carried a task to the end are kept as launch recipes in the
playbook, so each CLI is figured out once.

## What you get

- **Timely supervision**: `watch` blocks until the inner agent needs attention: a prompt you
  named, or no new text on screen (timers and spinners do not count).
- **Resource awareness**: load, memory, disk and network decide whether another agent may
  start, how patient stall detection is, and what the inner agent is told about parallelism.
- **An evidence chain**: every action and observation in a hash-chained, redacted ledger.
- **An evolution report**: one self-contained HTML file per task with themes (auto, light,
  dark) and languages (English plus yours): summary, obstacle matrix, common versus transient
  causes, ranked compounding plan, realized compounding, time and burn-down charts.
- **A compounding system**: obstacles become lessons; lessons that are avoided in two tasks
  without relapse are written back into the skill, indexed and versioned. Lessons with a
  `detect` pattern verify themselves from the screen.

## Layout

```
skills/autopilot/        the skill (what `npx skills add` installs)
  SKILL.md               procedure for the outer agent; version in its front matter
  CHANGELOG.md           one section per version
  bin/autopilot          the CLI (stdlib-only Python)
  lib/autopilot/         one module per concept
  assets/                report template and locales
  references/            detail the procedure links to
  playbook/              validated lessons and scripts, with a generated INDEX.md
tests/                   unit tests; 100% line and branch coverage is enforced
```

Runtime state lives in `~/.autopilot` (override with `AUTOPILOT_HOME`); see SKILL.md.

## Develop

```sh
python3 -m venv .venv && .venv/bin/pip install coverage
make check PYTHON=.venv/bin/python     # tests with the coverage gate, then the skill lint
```

## Versioning

The version is `metadata.version` in `skills/autopilot/SKILL.md`, and only the release
workflow changes it:

- A pull request describes its changes under `## [Unreleased]` in `CHANGELOG.md` and leaves
  the version alone. CI fails a pull request whose version differs from the base branch.
- After a merge, the release workflow runs `autopilot release --propose`: `[Unreleased]`
  becomes the next version (additions are minor, fixes and changes are patches, removals and
  breaking changes major) on a `release/v<version>` branch, with SKILL.md and new playbook
  entries stamped. The default branch only changes through pull requests, so the release is
  one too: the workflow opens it with auto-merge on, starts CI on it, waits for the merge,
  then tags `v<version>` and publishes the GitHub release with that section as its notes.

Every pull request from a branch of this repository, which takes write access to push, gets
auto-merge enabled (`.github/workflows/auto-merge.yml`): it merges itself once the required
checks are green and its review threads are resolved. Pull requests from forks wait for a
maintainer.

The release workflow needs two repository settings: "Allow auto-merge", and under Actions,
"Allow GitHub Actions to create and approve pull requests".

GitHub holds the workflow runs of a pull request opened with a workflow's own token until
they are approved, and the branch rules do not count checks from a run dispatched on the
branch instead (both observed on the v0.1.0 release). The release workflow therefore approves
the held runs itself while it waits for the merge. If its token is not allowed to, approve
them on the release pull request, or add a `RELEASE_TOKEN` secret (a token with contents and
pull-requests write) and the workflow opens the release as an ordinary pull request whose
checks start by themselves. A release pull request that is still current is reused by later
runs, never closed and reopened.

## Pull requests

A pull request has to argue for itself. Its description follows
`.github/pull_request_template.md`: the problem, the evidence that the change helps, how to
verify it, how general it is, the compounding leverage in numbers, and what produced it
(agent CLI, model and effort, or a person). CI checks the description against the template
(`autopilot pr body`); a section left empty or without the figure it asks for fails. The
template is the schema: change it and the check changes with it.

Update an installed copy with `npx skills update autopilot`.

## Contributing lessons back

`autopilot playbook promote` commits a validated lesson on its own `playbook/<key>` branch in
the clone at `~/.autopilot/origin/<default-branch>/`. If the signed-in GitHub user has push
access to this repository, it then opens a pull request from that branch, naming the tasks,
CLI and model that produced the evidence; otherwise the write-back stays local. Nothing is
ever pushed to the default branch directly, and there is no fork fallback.

Adopting a lesson locally, publishing its branch, opening the pull request and having it
merged are recorded as separate outcomes, so `autopilot playbook publish` can retry whatever
is pending without repeating what already happened.
