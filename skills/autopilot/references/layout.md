# Where things live, and who owns them

Three kinds of file. Which kind a file is decides where it is read from and who may write it.

| Kind | What | Read from | Written by |
|---|---|---|---|
| **Built-in** | what a version ships: the CLI and its library, SKILL.md, these references, the report template and CSS, the bundled dictionaries, the playbook's entries, scripts and index | the root of the skill that is running (the `skill` path of `AP version`), wherever that is, and nowhere else | a release; `AP release` and `AP playbook index`, which refuse to run anywhere but in a development checkout (a git work tree) |
| **Run-time artifact** | what autopilot makes while it works: task records, evidence, ledgers, reports, journals, checkpoints, the cross-task state, archives, worktrees, shared clones, candidate lessons, the contribution workspace | the XDG roots below | the commands |
| **User extension** | what a person adds: report dictionaries | `XDG_CONFIG_HOME/autopilot` | the person; autopilot reads it and never writes it |

A run-time artifact never becomes a built-in because it exists: no clone, no candidate and no
file in a root below is read in place of the running skill's own file. There are two explicit
overrides, and each says so where it acts:

- **The candidate overlay** (`supervisor/playbook/`, made by `AP lesson add`, ended by
  `AP lesson remove`). A candidate applies beside the built-in entries; one with the id of a
  built-in entry stands in for it, until it is removed here, whatever a later version ships
  under that id. A candidate that is the built-in entry to the letter (the same revision,
  the same audience, tags and agents) changes nothing: the built-in is in force and
  `AP lesson list` shows the candidate as `SHIPPED`. `AP playbook list` labels every entry
  `[built-in]` or `[candidate]` and marks the one not in force; `AP prompt` prints and records
  the source of each entry it carried (`built-in <version>`, or `candidate <revision>` and the
  built-in revision it stands in for); a task report's lesson rows say the same.
- **A user's dictionary** (`locales/<code>.json`) adds a report language, or overrides strings
  of a bundled one. `AP report` and `AP retro refresh` print which dictionary each language
  used: `built-in`, `user: <file>`, or `built-in with <n> string(s) from <file>`.

## The roots

Autopilot follows the [XDG Base Directory specification](https://specifications.freedesktop.org/basedir/latest/):
four roots, each named `autopilot` below its base directory. `AP doctor` prints them. What goes where follows what the
thing is to you: the code your tasks work on is your data; what autopilot did and where it
stands is state, which matters less and is not worth carrying to another machine; a file you
maintain is configuration; what can be fetched again is cache.

| What | XDG base | Path under the defaults | Why there |
|---|---|---|---|
| your records of a task: `task.json`, `ledger.jsonl`, `evidence/`, `prompts/`, `analysis.json`, `reports/`, `records.html` | `XDG_STATE_HOME` | `~/.local/state/autopilot/supervisor/<task-id>/` | durable history |
| the cross-task report, its state, index and snapshots | `XDG_STATE_HOME` | `~/.local/state/autopilot/supervisor/retro/` | durable history |
| the archive of closed tasks and its manifest | `XDG_STATE_HOME` | `~/.local/state/autopilot/supervisor/archive/` | durable history |
| the candidate overlay; the record of write-backs | `XDG_STATE_HOME` | `~/.local/state/autopilot/supervisor/playbook/`, `supervisor/contributions.json` | written by commands, read by the next task |
| the inner agent's directory: `JOURNAL.md`, `scripts/`, `goals/`, `checkpoints/`, `playbook/scripts/` | `XDG_STATE_HOME` | `~/.local/state/autopilot/tasks/<task-id>/` | durable history |
| shared clones of the repositories tasks work on | `XDG_DATA_HOME` | `~/.local/share/autopilot/repositories/<owner>/<repository>/` | your code: a shared clone holds the branches and the unpushed commits of every worktree made from it, which exist nowhere else |
| per-task worktrees | `XDG_DATA_HOME` | `~/.local/share/autopilot/worktrees/<task-id>/<repository>/` | your code: what a task has written, committed or not |
| the contribution workspace: the clone of the skill's own repository (`AP origin sync`) | `XDG_DATA_HOME` | `~/.local/share/autopilot/repositories/<owner>/<repository>/` of that repository | it is one of the shared clones, the one a task that names the skill's repository uses too: one remote, one clone, whatever the default branch is called. Tasks work in worktrees on their own branches; `AP origin sync` and `AP playbook promote` act only on the clone's own checkout and the branch checked out in it (`sync` rebases that branch on the default branch, so a pending write-back commit is replayed there; `promote` commits on `playbook/<key>`, and refuses before writing anything when a task's worktree has that branch checked out). A skill running from elsewhere never uses it as the source of its built-ins |
| report dictionaries a person adds | `XDG_CONFIG_HOME` | `~/.config/autopilot/locales/<code>.json` | a file a person writes and maintains is configuration |
| the shared cache | `XDG_CACHE_HOME` | `~/.cache/autopilot/` | whatever can be fetched or built again |

Nothing is kept under `XDG_RUNTIME_DIR`: that directory does not survive a logout, and nothing
here is that short-lived.

Each of `XDG_STATE_HOME`, `XDG_DATA_HOME`, `XDG_CONFIG_HOME` and `XDG_CACHE_HOME` is used when
it is an absolute path. Unset, empty or relative, it means its default below `HOME`:
`.local/state`, `.local/share`, `.config`, `.cache`. There is one layout and no other way to
arrange it: a test or a trial gets a home of its own by setting `HOME` and the four variables,
which is what the playbook's `autopilot_sandbox.py --home <dir>` does. That script refuses a
directory that is, holds or lies inside any of the four real roots (only below
`tasks/<task-id>/` of the state root, the inner agent's own directory, may one lie).

## Paths a prompt names

A prompt names autopilot's files in two directories only, and a launch gives the inner
session both. Neither the contribution workspace nor the candidate overlay is given to it,
and no prompt names a path in them.

- **The task directory** (`work_dir` of `AP task new` and `AP status`): the journal, the
  scripts directory, a checkpoint's `--dir`, an over-long goal's file. `launch` starts the
  session there, or in the task's one worktree; a session in a worktree gets the task
  directory as an extra directory (Claude Code: `--add-dir <work_dir>`).
- **The running skill** (`skill` of `AP version`): the `AP` commands of the prompt and the
  built-in scripts (Claude Code: `--add-dir <skill>`).
- A candidate's script is copied by `AP prompt` to `<work_dir>/playbook/scripts/<name>.py`
  and named there, so it needs no directory of its own.

For a CLI whose reads are not confined (Devin's bypass mode) no option is needed; a recipe
says which case its CLI is ([agents.md](agents.md#deriving-a-launch-command)).
