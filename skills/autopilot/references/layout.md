# Where things live, and who owns them

Contents: [The roots](#the-roots) · [Paths a prompt names](#paths-a-prompt-names) · [Deleting an inactive task](#deleting-an-inactive-task) · [Storage maintenance](#storage-maintenance)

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
| Telegram pairing and private attachments | `XDG_STATE_HOME` | `~/.local/state/autopilot/supervisor/telegram/` | private files in `files/`, staged copies in `outgoing/`, bot token in the OS credential store |
| Telegram task attachments | `XDG_STATE_HOME` | `~/.local/state/autopilot/supervisor/<task-id>/telegram/` | retained with the task |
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
- `AP prompt` prepares `<work_dir>/playbook/catalog.json` for the current CLI and tags and
  copies each eligible candidate script to `<work_dir>/playbook/scripts/<name>.py`.
  `AP playbook search --dir <work_dir> <keywords>` reads that catalog. The worker can
  inspect a candidate copy without access to the supervisor's files.

For a CLI whose reads are not confined (Devin's bypass mode) no option is needed; a recipe
says which case its CLI is ([agent-clis.md](agent-clis.md#deriving-a-launch-command)).

## Deleting an inactive task

Select the trash icon next to the task under its project in the sidebar.
Closed tasks with a registered worktree appear there even without a user
conversation. Check the worker directory and worktrees before typing the
exact task ID. Copy out any worker scripts or other files you want to reuse
first. Deleting a task permanently removes its local files, both message
channels, todos, reports and archive.
The ID stays reserved to prevent stale writers from recreating the task.
Shared history, other tasks and the supervisor session remain intact.

The same confirmation deletes the listed worktrees.
The console checks each checkout locally and shows which
kinds of changes it contains. Inspect the files with `git status --short --ignored`
and save anything you need before entering the exact task ID and choosing
**Delete task**. **Autopilot permanently deletes each listed worktree without
a backup.** This includes staged and unstaged changes, untracked files and ignored
files. The shared clone and Git branches remain. The recorded task branch
keeps all commits reachable from its tip, including unpushed commits. A commit
left only in the worktree's private reflog after a reset or amend still needs
proof of publication. If a fetched commit is absent from both the task branch
and verified remote history, Autopilot retains it in the shared clone under
`refs/autopilot/fetched/<commit-id>` before removing the worktree.

Confirmation rechecks the reviewed paths, local changes, ownership, worker exit,
active use and Git metadata. If the review is stale, reopen the dialog.
Busy worktrees, nested Git repositories and unverifiable history block cleanup.
If the remote branch is gone, a freshly advertised pull request head can still
prove the history was published. The console checks all worktrees before
removing any. If a later checkout changes during removal, earlier removals
can stand. Review the reported paths before retrying. The task directory under
`worktrees/` is removed only when empty. Automatic maintenance
and `stop --remove-worktrees` still require a clean checkout, including ignored files.

## Storage maintenance

Run `autopilot --json maintenance --dry-run` to inspect one batch. Run
`autopilot --json maintenance` to apply it and advance the durable cursor. Check
`remaining` to see whether further discovery or candidate work is queued.
Doctor, task creation, launch, stop, watch and checkpoint watch can start the
same worker in the background. During watch, a heartbeat checks at most every
30 seconds. One worker owns the sweep for a home. Automatic continuation of
unfinished batches is due after 30 seconds, transient failures retry after 15
minutes, and a completed sweep is due again after 24 hours. There is no daemon
when autopilot is idle. An OS scheduler can invoke the manual command.

Optional configuration lives in `$XDG_CONFIG_HOME/autopilot/maintenance.json`.
Omit keys to use their defaults.

```json
{
  "automatic": true,
  "cache_days": 7,
  "worktree_days": 30,
  "clone_days": 60,
  "archive_days": 180,
  "cache_bytes": null
}
```

Ages are calendar-independent intervals of 86,400 seconds and apply at the
boundary. They must be positive integers and `archive_days` must be greater
than `cache_days`. `automatic: false` leaves manual maintenance available.
Set `cache_bytes` to a nonnegative logical-byte target to allow earlier cleanup
of registered cache entries. It affects only cache. The worker records the
latest automatic result and its scheduling state under
`$XDG_STATE_HOME/autopilot/maintenance`. JSON results report counts and logical
file bytes by class. Archive totals report net logical bytes after accounting
for the receipt, history report and locator. The result also gives the gross
payload bytes and change in retained file bytes. Filesystem free-space deltas are sampled separately by
device and can reflect unrelated activity, compression or deferred reclamation.

| Managed data | Eligibility |
| --- | --- |
| Cache | A producer using the managed cache API owns the blob and publishes it under a writer lease. Readers hold a lease while they use it. Use refreshes the expiry clock. Arbitrary files under the cache root, including pre-existing files, are preserved. v0.10.0 has no cache producer, so the API does not make old unmanaged cache files reclaimable. |
| Task worktrees | A task has closed and its recorded worktree is idle and clean, including ignored files. Its HEAD, private reflog and any worktree `FETCH_HEAD` records must be verifiable against freshly advertised remote history. The worktree is removed without forcing Git and its branch remains. `stop --remove-worktrees` requests immediate removal using the same safety checks and reports its result. |
| Shared clones | The clone has reached the idle age, has no linked worktree, and contains no checkout changes, local-only refs or objects, or unrecognized Git metadata. The worker verifies publication against fresh remote refs. A behind branch tracking the same name on origin can qualify when the clone already has the advertised upstream tip and Git can prove ancestry. Maintenance preserves tracking aliases, divergent branches and branches with a locally unavailable upstream tip. Reused clones record the last managed use. Legacy clones use conservative checkout and Git metadata timestamps. |
| Raw task archives | The task is closed outside the keep set, current scopes and baselines. Both closure and archive publication must be at least the archive age. The archive and ledger must verify and retrospective synthesis must be settled. The receipt retains the historical result, verified ledger tip and rebuildable facts. The report stays at its original URL. A compact historical report is used when restoring the full HTML would eliminate the disk savings. If the compact report and receipt still leave no net savings, the archive is preserved. Ledger verification and restore report that raw evidence expired. |

Maintenance checks whether supported processes are using the paths and
coordinates with Autopilot's own leases. An unavailable or ambiguous check
preserves the candidate. A process that ignores these leases can open or
modify files after a probe, and operating-system permissions limit which
processes are observable. Oversized or unrecognized candidates are preserved
and reported. Symlinked or overlapping application roots cannot be swept.
Separate unrelated storage and use canonical paths for maintenance. Historical
`~/.autopilot` records and backups are outside this lifecycle.
