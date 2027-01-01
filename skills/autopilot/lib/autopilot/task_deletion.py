"""Explicit deletion of one inactive task from the local console."""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from contextlib import ExitStack
from pathlib import Path

from .archive import Archive
from .assistants import session_slot
from .ledger import iso
from .messaging import Messaging
from .redact import Redactor
from .storage import (Preserve, checked, durable_write, json_record, lease, open_directory,
                      read_regular, validate_roots)
from .task import Task, check_task_id
from .task_worktrees import task_worktrees
from .tmux import ENDED, census

_LEGACY = object()
LIMIT = 64 * 1024 * 1024  # same metadata budget as the console


class TaskDeletion:
    def __init__(self, home, runner, clock):
        self.home, self.runner, self.clock = home, runner, clock
        self.messages = Messaging(home, clock)
        self.archive = Archive(home.supervisor, clock)

    def _check_assistants(self, task_id, snapshot):
        # A helper may outlive its worker. An unacknowledged result can also
        # outlive its session. Never kill helpers or discard their records here.
        records = re.compile(re.escape(task_id) + r"(?:\.([0-9]+))?\.json")
        try:
            with open_directory(self.home.root / "shared-supervisor" / "assistants") as directory:
                for name in os.listdir(directory):
                    match = records.fullmatch(name)
                    if match:
                        raise ValueError("Retire the task assistant first with supervisor assistant stop "
                                         f"{task_id} --slot {match[1] or 1}")
        except FileNotFoundError:
            pass
        for session in (*snapshot.panes, *snapshot.kept):
            slot = session_slot(task_id, session)
            if slot is not None:
                raise ValueError(f"Assistant session for slot {slot} still present without a record. "
                                 f"Check the session first. supervisor assistant stop {task_id} --slot {slot} "
                                 "requires its matching record.")

    def _inactive(self, task_id):
        if not isinstance(task_id, str) or task_id.strip() != task_id or task_id in self.home.RESERVED:
            raise ValueError("invalid task ID")
        validate_roots(self.home)
        record = self.home.supervision(check_task_id(task_id)) / "task.json"
        data = json.loads(read_regular(record, LIMIT))
        if data["id"] != task_id or data["status"] not in ("open", "closed"):
            raise ValueError("invalid task record")
        session = data["session"] or "autopilot-" + task_id
        if not re.fullmatch("autopilot-" + re.escape(task_id) + r"(?:-(?:[2-9]|[1-9][0-9]))?", session):
            raise ValueError("invalid worker session")
        snapshot = census(self.runner)
        if snapshot.state(session)[0] != ENDED or session in snapshot.kept:
            raise ValueError("worker session is still present or its status is unknown")
        self._check_assistants(task_id, snapshot)
        task = Task(self.home, data)
        checked(task.work_dir, missing=True)
        if task.work_dir.exists() and not task.work_dir.is_dir():
            raise Preserve("invalid worker directory")
        return task

    def preview(self, task_id, *, check=False):
        task = self._inactive(task_id)
        return dict(task=task.id, title=Redactor().redact(task.data["title"]), status=task.data["status"],
                    worker_dir=str(task.work_dir) if task.work_dir.exists() else "",
                    worktrees=task_worktrees(self.home, task, check=check))

    def _retrospective(self, task_id):
        # Retire this task's live membership. Preserve cross-task history and
        # queue a fresh report instead of deleting shared snapshots or analyses.
        changes = {}
        index = self.home.retro / "index.json"
        state = self.home.retro / "state.json"
        if index.exists():
            data = json.loads(read_regular(index, LIMIT))
            for key in ("cursors", "facts"):
                data[key].pop(task_id, None)
            changes[index] = data
        if state.exists():
            data = json.loads(read_regular(state, LIMIT))
            if task_id in data["fixtures"]:
                data["fixtures"].remove(task_id)
            if not data["pending"] or data["pending"]["task"] == task_id:
                data["pending"] = dict(reason="deletion", task="", at=iso(self.clock()),
                                       rollover=bool(data["pending"] and data["pending"]["rollover"]))
            changes[state] = data
        return changes

    def confirm(self, task_id, confirmation, remove_worktrees=False, *, discard_local=_LEGACY, worktrees=_LEGACY):
        if not isinstance(task_id, str) or confirmation != task_id or type(remove_worktrees) is not bool:
            raise ValueError("confirm deletion with the exact task ID and a boolean cleanup choice")
        # New dialogs submit the exact list they showed. Never infer permission
        # to remove files from a pre-upgrade tab's task-only confirmation.
        if worktrees is not _LEGACY:
            if not isinstance(worktrees, list) or remove_worktrees or discard_local is not _LEGACY:
                raise ValueError("Review the worktrees again before deleting.")
        elif discard_local is _LEGACY:
            discard_local = None
        elif type(discard_local) is not bool or (discard_local and not remove_worktrees):
            raise ValueError("discarding local changes requires explicit worktree removal")
        task = self._inactive(task_id)
        with lease(self.home, "task-creation:" + task_id, exclusive=True, blocking=False), \
                lease(self.home, "launch:" + task_id, exclusive=True, blocking=False), \
                lease(self.home, "retro-membership", exclusive=True, blocking=False), \
                self.archive.deletion(task_id) as (files, changes):
            changes.update(self._retrospective(task_id))
            shared = self.home.root / "shared-supervisor"
            files.extend(shared / name / task_id for name in ("pending", "ack", "tracked-prs", "pr-events", "pr-ack"))
            for path in files:
                checked(path, missing=True)
                if path.exists() and not path.is_file():
                    raise Preserve("unexpected task metadata")
            paths = {p: p.lstat() for p in files + [task.work_dir, task.dir] if p.exists()}
            original = {path: read_regular(path, LIMIT) for path in changes}
            # Recheck inside the launch lease even for a closed record. Refuse
            # conflicts before touching Git, then check again at the SQLite commit.
            with self.messages.connect() as db:
                self.messages.check_deletion(db, task.data)
            if self._inactive(task_id).data != task.data:
                raise ValueError("task changed, refresh before deleting")
            if worktrees is _LEGACY:
                worktrees = task_worktrees(self.home, task, remove=remove_worktrees, discard_local=discard_local)
            else:
                worktrees = task_worktrees(self.home, task, remove=True, reviewed=worktrees)
            staging = self._remove(task, paths, changes, original)
        result = dict(task=task_id, deleted=True, worktrees=worktrees)
        try:
            shutil.rmtree(staging)
        except OSError:
            result["warning"] = "Task deleted. Some local files remain in " + str(staging)
        return result

    def _remove(self, task, paths, changes, original):
        # Rename into a private directory on the same filesystem. No recursive
        # deletion or slow Git operations while other tasks wait for SQLite.
        with ExitStack() as rollback:
            with self.messages.deleting(task.data):
                staging = Path(tempfile.mkdtemp(dir=self.home.root, prefix=".delete-"))
                rollback.callback(staging.rmdir)
                for path, value in changes.items():
                    durable_write(path, json_record(value))
                    rollback.callback(durable_write, path, original[path])
                for index, (path, initial) in enumerate(paths.items()):
                    target = staging / str(index)
                    with open_directory(path.parent) as parent:
                        current = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
                        if not os.path.samestat(initial, current):
                            raise Preserve("task files changed during deletion")
                        os.rename(path.name, target, src_dir_fd=parent)
                    rollback.callback(os.rename, target, path)
            rollback.pop_all()
        return staging
