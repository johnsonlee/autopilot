"""Where autopilot keeps what it makes and what a user gives it.

Three kinds of file, and only two of them are here:

- **Built-in**: what a version of autopilot ships (this library, SKILL.md, the
  references, the report template, the bundled dictionaries, the playbook).
  It is read relative to the root of the skill that is running, wherever that
  is, and has no place in this module.
- **Run-time artifacts**: what autopilot writes while it works.
- **A user's extensions**: what a person adds; autopilot reads it and never
  writes it.

The last two follow the XDG Base Directory layout, one directory per base::

    $XDG_STATE_HOME/autopilot/            run-time artifacts: the history of the tasks
      supervisor/                         the outer agent's home
        <task-id>/                        its per-task state and evidence
        <task-id>/reports/index.html      the task's evolution report
        <task-id>/telegram/               the task's Telegram attachments
        telegram/                         Telegram pairing, private files and outgoing copies
        retro/                            the cross-task retrospective: state, index, reports
        archive/                          compressed raw records of closed tasks, and their manifest
        playbook/                         candidate lessons on trial: the overlay on the built-in playbook
      tasks/<task-id>/                    the inner agent's per-task directory
    $XDG_DATA_HOME/autopilot/             the user's work: the code the tasks work on
      repositories/<owner>/<repository>/  shared git clones, one per repository
      worktrees/<task-id>/<repository>/   per-task worktrees
    $XDG_CONFIG_HOME/autopilot/
      locales/<code>.json                 a user's extensions: report dictionaries
    $XDG_CACHE_HOME/autopilot/            run-time artifacts that can be fetched or built again

A variable that is unset, empty or not an absolute path means its default below
``$HOME`` (``.local/state``, ``.local/share``, ``.config``, ``.cache``).  Nothing
is kept under ``$XDG_RUNTIME_DIR``: nothing here is ephemeral.

What goes where follows what the thing is to the user.  A worktree and the
shared clone it is made from hold the user's own work, uncommitted edits and
unpushed commits included: that is data, not state (the history of what
autopilot did, which matters less and is not worth carrying to another machine)
and not cache (which may be deleted at any time).

The skill's own repository is one of the shared clones, at the place any task
that names it would use: there is no second clone of it and no directory of its
own.  Write-backs are committed there (``skill.Origin``); the skill that runs
never reads its built-ins from it.

There is one layout.  A test or a trial gets a home of its own by setting
``HOME`` and the four variables, never by another arrangement of directories.

``playbook``, ``retro`` and ``archive`` are the supervisor's own directories beside
those of the tasks, so they are reserved (``Home.RESERVED``) and no task can be
created with one of them as its id.

``Home`` is the only place that knows these paths.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import List, Mapping, Tuple

APP = "autopilot"
BASES = {"state": ("XDG_STATE_HOME", ".local/state"), "data": ("XDG_DATA_HOME", ".local/share"),
         "config": ("XDG_CONFIG_HOME", ".config"), "cache": ("XDG_CACHE_HOME", ".cache")}


def xdg_base(env: Mapping[str, str], kind: str) -> Path:
    """One XDG base directory: the variable when it is an absolute path, else its default."""
    variable, default = BASES[kind]
    value = env.get(variable, "")
    if os.path.isabs(value):
        return Path(value)
    return Path(env.get("HOME") or os.path.expanduser("~")) / default


class Home:
    SHARED = ("supervisor", "tasks")
    WORK = ("repositories", "worktrees")
    RESERVED = ("playbook", "retro", "archive")
    # Older installations may already have a task named telegram. Keep it readable.
    RESERVED_FOR_CREATION = (*RESERVED, "telegram")

    def __init__(self, state: Path, data: Path, config: Path, cache: Path):
        self.root = Path(state)
        self.data = Path(data)
        self.config = Path(config)
        self.cache = Path(cache)

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "Home":
        return cls(*(xdg_base(env, kind) / APP for kind in BASES))

    def roots(self) -> List[Tuple[str, Path]]:
        """Every root, named after its XDG base."""
        return list(zip(BASES, (self.root, self.data, self.config, self.cache)))

    def ensure(self) -> "Home":
        for path in ([self.root / name for name in self.SHARED] + [self.data / name for name in self.WORK]
                     + [self.cache]):
            path.mkdir(parents=True, exist_ok=True)
        return self

    @property
    def supervisor(self) -> Path:
        return self.root / "supervisor"

    @property
    def telegram(self) -> Path:
        """Keep private files outside the lifetime of any pre-existing telegram task."""
        # Canonicalize the XDG base (e.g. macOS /tmp), never the managed children.
        supervisor = self.root.resolve() / "supervisor"
        directory = supervisor / "telegram"
        alternate = supervisor / "@telegram"
        if (directory / "task.json").exists() or alternate.exists():
            return alternate
        return directory

    @property
    def lessons(self) -> Path:
        """Candidate playbook entries that are not validated yet."""
        return self.supervisor / "playbook"

    @property
    def retro(self) -> Path:
        """The cross-task retrospective: its state, its index and its reports."""
        return self.supervisor / "retro"

    @property
    def archive(self) -> Path:
        """Compressed raw records of closed tasks that left every window."""
        return self.supervisor / "archive"

    @property
    def locales(self) -> Path:
        """Report dictionaries a person adds: read here, never written."""
        return self.config / "locales"

    def repository(self, owner: str, name: str) -> Path:
        return self.data / "repositories" / owner / name

    def worktree(self, task_id: str, repository: str) -> Path:
        return self.data / "worktrees" / task_id / repository

    def supervision(self, task_id: str) -> Path:
        return self.supervisor / task_id

    def report(self, task_id: str) -> Path:
        return self.supervision(task_id) / "reports" / "index.html"

    def task_dir(self, task_id: str) -> Path:
        return self.root / "tasks" / task_id

    def task_ids(self) -> List[str]:
        if not self.supervisor.is_dir():
            return []
        return sorted(p.parent.name for p in self.supervisor.glob("*/task.json"))
