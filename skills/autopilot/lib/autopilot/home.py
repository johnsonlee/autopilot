"""The Autopilot Home layout.

    <AUTOPILOT_HOME:~/.autopilot>
      cache/                              shared cache
      origin/<default-branch>/            clone of the skill's own repository
      repositories/<owner>/<repository>/  shared git clones
      worktrees/<task-id>/<repository>/   per-task worktrees
      supervisor/                         the outer agent's home
        <task-id>/                        its per-task state and evidence
        <task-id>/reports/index.html      the task's evolution report
        _retro/                           the cross-task retrospective: state, index, reports
        _archive/                         compressed raw records of closed tasks, and their manifest
      tasks/<task-id>/                    the inner agent's per-task directory

A name that starts with ``_`` is not a valid task id, so neither directory can
collide with a task.

``Home`` is the only place that knows these paths.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import List, Mapping


class Home:
    SHARED = ("cache", "repositories", "worktrees", "supervisor", "tasks")

    def __init__(self, root: Path):
        self.root = Path(root)

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "Home":
        root = env.get("AUTOPILOT_HOME") or os.path.join(os.path.expanduser("~"), ".autopilot")
        return cls(Path(root))

    def ensure(self) -> "Home":
        for name in self.SHARED:
            (self.root / name).mkdir(parents=True, exist_ok=True)
        return self

    @property
    def cache(self) -> Path:
        return self.root / "cache"

    @property
    def supervisor(self) -> Path:
        return self.root / "supervisor"

    @property
    def lessons(self) -> Path:
        """Candidate playbook entries that are not validated yet."""
        return self.supervisor / "playbook"

    @property
    def retro(self) -> Path:
        """The cross-task retrospective: its state, its index and its reports."""
        return self.supervisor / "_retro"

    @property
    def archive(self) -> Path:
        """Compressed raw records of closed tasks that left every window."""
        return self.supervisor / "_archive"

    def origin(self, branch: str) -> Path:
        return self.root / "origin" / branch

    def repository(self, owner: str, name: str) -> Path:
        return self.root / "repositories" / owner / name

    def worktree(self, task_id: str, repository: str) -> Path:
        return self.root / "worktrees" / task_id / repository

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
