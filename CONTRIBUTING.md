# Contributing

How to work on autopilot itself. For what it is and how to use it, see
[README.md](README.md).

## Repository layout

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

## Develop

```sh
python3 -m venv .venv && .venv/bin/pip install coverage
make check     # tests with the coverage gate, then the skill lint; uses .venv when it exists
```

The Makefile picks `.venv/bin/python` when that file exists, else `python3`; `PYTHON=<interpreter>`
overrides it (CI does, per matrix version). Prefer the plain form in a task you hand to an agent:
an agent CLI that confines reads to its working directories resolves `PYTHON=.venv/bin/python`
before make runs, finds a link to an interpreter outside them, and stops for approval each time.

`make check` runs two targets from the [Makefile](Makefile):

- `make test` runs the unit tests in [tests/](tests) under coverage and prints the coverage
  report. The gate is 100% line and branch coverage, set in [.coveragerc](.coveragerc); less
  fails.
- `make lint` runs `autopilot playbook lint` on the working tree, which checks the skill's
  organisation. The complete UTF-8 [SKILL.md](skills/autopilot/SKILL.md), including frontmatter
  and line endings, must fit both limits: 200 lines and 4,000 tokens. The lint has no tokenizer and
  estimates a token at 3.5 bytes, so the file may hold 14,000 bytes. Keep core
  responsibilities in the entrypoint and link to conditional guidance where it is needed.
  A rule that holds for every task stays in SKILL.md in full; a link says when to read its
  target. The lint also checks what an agent needs to read a reference in full: every
  relative link in SKILL.md and `references/` leads to a file and a heading that exist, a
  reference is at most 20,000 bytes (one read of a file may return no more), one longer than
  100 lines links to its sections before the first of them, and none is named `AGENTS.md` or
  `CLAUDE.md` in any letter case (an agent CLI loads such a file as its instructions).

CI ([.github/workflows/ci.yml](.github/workflows/ci.yml)) runs both on macOS and Ubuntu, on
Python 3.9, 3.10 and 3.13.
What the tests need beyond the runner image (coverage, tmux on macOS, and Python 3.9 where
the image has none) is installed once per runner image and kept in the Actions cache; later runs restore
it. A change to that workflow file, or a new runner image, installs afresh.
A pull request reads the caches of `main`, which a daily run of CI on `main` fills; after a change
to the workflow file, `gh workflow run ci.yml --ref main` fills them at once.
The console frontend has a separate CI job using Node.js 22. Run its terminal, theme, sidebar and navigation
checks locally with `node --test tests/console_frontend.cjs`; no npm dependencies are needed.
The production server uses Python and tmux. The browser uses the pinned xterm and fit assets in
`skills/autopilot/assets/console/vendor`, which includes upstream licenses and archive integrity hashes.
Python integration tests start an isolated tmux socket and a real loopback WebSocket viewer.
`make check` runs on one interpreter: where the oldest supported one is installed (on macOS the
system `/usr/bin/python3`, 3.9), run the unit tests under it too before you push, with
`/usr/bin/python3 -m unittest discover -s tests -t .`

## Pull requests

A pull request has to argue for itself. Its description follows
[.github/pull_request_template.md](.github/pull_request_template.md): the problem, the
evidence that the change helps, how to verify it, how general it is, the compounding leverage
in numbers, and what produced it (agent CLI, model and effort, or a person).

CI checks the description against the template
([.github/workflows/pr-body.yml](.github/workflows/pr-body.yml)); a section left empty or
without the figure it asks for fails. The template is the schema: change it and the check
changes with it. Check a description before you open the pull request:

```sh
skills/autopilot/bin/autopilot pr body --file <file>
```

The required PR check rejects any commit message with a Co-authored-by line
unless it names the GitHub Actions or Dependabot bot with its GitHub noreply
address. Remove other co-author lines before pushing.

Every pull request from a branch of this repository, which takes write access to push, gets
auto-merge enabled ([.github/workflows/auto-merge.yml](.github/workflows/auto-merge.yml)): it
merges itself once the required checks are green and its review threads are resolved. Pull
requests from forks wait for a maintainer.

The README has translations: [README.zh.md](README.zh.md), [README.ja.md](README.ja.md) and
[README.ko.md](README.ko.md). [README.md](README.md) is the source, and a change to it updates
the three translations in the same pull request. Commands, options, paths and code blocks
stay as they are in English; only prose, a comment inside a code block and the labels of a
diagram are translated. `tests/test_readme_languages.py` fails when the four files drift apart
in structure: headings, badges, tables, code blocks, and per section the code spans, link
targets and list items.

## Versioning

The version is `metadata.version` in [skills/autopilot/SKILL.md](skills/autopilot/SKILL.md),
and only the release workflow changes it.

- A pull request describes its changes under `## [Unreleased]` in
  [skills/autopilot/CHANGELOG.md](skills/autopilot/CHANGELOG.md) and leaves the version alone.
  CI fails a pull request whose version differs from the base branch
  (`autopilot version --base-manifest <file>`).
- After a merge, the release workflow turns `[Unreleased]` into the next version: additions
  are minor, fixes and changes are patches, removals and breaking changes major.

## Contributing lessons back

`autopilot playbook promote` commits a validated lesson on its own `playbook/<key>` branch in
the shared clone of this repository (`~/.local/share/autopilot/repositories/johnsonlee/autopilot` by
default; `autopilot origin sync` makes it). If the signed-in GitHub user has push
access to this repository, it then opens a pull request from that branch, naming the tasks,
CLI and model that produced the evidence; otherwise the write-back stays local. Nothing is
ever pushed to the default branch directly, and there is no fork fallback.

Adopting a lesson locally, publishing its branch, opening the pull request and having it
merged are recorded as separate outcomes, so `autopilot playbook publish` can retry whatever
is pending without repeating what already happened.

The rules an entry has to meet are in
[skills/autopilot/references/compounding.md](skills/autopilot/references/compounding.md).

## Maintaining

This section is for people with write access to the repository.

### The release workflow

[.github/workflows/release.yml](.github/workflows/release.yml) runs
`autopilot release --propose` after a merge. `[Unreleased]` becomes the next version on a
`release/v<version>` branch, with SKILL.md and new playbook entries stamped. The default
branch only changes through pull requests, so the release is one too: the workflow opens it
with auto-merge on, waits for the merge, then tags `v<version>` and publishes the GitHub
release with that changelog section as its notes. A release pull request that is still current
is reused by later runs, never closed and reopened.

The workflow runs one release at a time and does not cancel a run in progress, so a run that
waits holds that place. Its wait (900 seconds at most, a look every 20) therefore ends as soon
as the pull request cannot merge as it stands:

- `main` moved on after the release was proposed: the run ends well, prints `released: False`
  and a `stopped:` line, and the next run closes the outdated pull request and proposes anew.
- A required check ended in failure: the run fails and names the checks; nothing is tagged or
  published. Fix the cause on `main` and the next run supersedes the pull request; or re-run
  the checks, and the next run waits for it again.

A check that is pending, held for approval, cancelled or not required, and any state the run
cannot read, keeps it waiting as before. A state it cannot read is said once per reason in the
run's log, as `note: could not read ...` with the command's error: before the checks of a new
release pull request exist, one such line ("no required checks reported") is normal; one that
names a refusal (`Resource not accessible by integration`, an HTTP error) means the wait could
not see what it asks for. The workflow's token has `checks: read` and `statuses: read` for
that question, beside the write permissions the release itself needs.

The workflow starts on a push to `main` that touches the skill, when CI or Auto-merge
completes successfully on a pull request (the merge follows whichever ends last; Auto-merge on
the release pull request itself starts nothing), hourly, and by hand.

### Repository settings it needs

- "Allow auto-merge" on the repository.
- Under Actions, "Allow GitHub Actions to create and approve pull requests".

### Held runs and `RELEASE_TOKEN`

GitHub holds the workflow runs of a pull request opened with a workflow's own token until
they are approved, and the branch rules do not count checks from a run dispatched on the
branch instead (both observed on the v0.1.0 release). The release workflow therefore approves
the held runs itself while it waits for the merge.

If its token is not allowed to, either:

- approve the held runs on the release pull request, or
- add a `RELEASE_TOKEN` secret (a token with contents and pull-requests write). The workflow
  then opens the release as an ordinary pull request whose checks start by themselves.
