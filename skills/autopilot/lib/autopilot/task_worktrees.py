"""Git worktree review and cleanup for a confirmed inactive task deletion."""
from __future__ import annotations

import os
import stat
from contextlib import ExitStack
from pathlib import Path
from typing import Optional

from .git_storage import GitProof, LocalChanges
from .home import Home
from .maintenance import repo_key
from .repo import worktree_names
from .storage import Policy, Preserve, checked, lease, remove_empty_worktree_dir, require_unused
from .task import Task, check_task_id


def _managed(home: Home, task_id: str, repo: dict) -> Path:
    if not all(isinstance(repo.get(field), str) and repo[field] for field in ("path", "slug", "branch")):
        raise Preserve("incomplete worktree ownership record")
    slug = repo["slug"]
    repo_key(slug)  # validate both components before deriving any managed path
    for name in worktree_names(slug):
        target = home.worktree(task_id, name)
        if str(target) == repo["path"]:
            return target
    raise Preserve("worktree is outside the recorded task repository")


def task_worktrees(home: Home, task: Task, *, check: bool = False, remove: bool = False,
                   discard_local: Optional[bool] = None, reviewed: Optional[list] = None) -> list:
    """Preview paths by default. Only check local Git state when requested.

    For removal the caller holds the task launch and retrospective locks and
    verifies the worker has exited. An inactive task may still be open.
    """
    task_id = check_task_id(task.id)
    repos = task.data.get("repos")
    if not isinstance(repos, list):
        raise ValueError("invalid task repository list")
    rows, targets = [], []
    seen = set()
    for record in repos:
        repo = record if isinstance(record, dict) else {}
        raw = repo.get("path")
        row = dict(path=raw if isinstance(raw, str) else "", state="blocked", reason="")
        rows.append(row)
        try:
            path = _managed(home, task_id, repo)
            if path in seen:
                raise Preserve("duplicate worktree ownership record")
            seen.add(path)
            checked(path)
            info = path.lstat()
            if not stat.S_ISDIR(info.st_mode):
                raise Preserve("worktree is not a directory")
        except FileNotFoundError:
            row.update(state="missing", reason="Worktree already absent")
        except (ValueError, Preserve, OSError) as error:
            row["reason"] = str(error)
        else:
            row.update(state="ready", reason="Safety checks run on confirmation")
            targets.append((path, info, repo, row))

    if (check and not remove) or reviewed is not None:
        # Reconstruct the review from the task record, never from request paths.
        for path, _, repo, row in targets:
            try:
                require_unused(path)
                slug = repo["slug"]
                proof = GitProof(home.repository(*slug.split("/")), expected_slug=slug)
                proof.inspect_worktree(path, expected_branch=repo["branch"])
            except LocalChanges as error:
                row.update(discard=error.changes, fingerprint=error.fingerprint)
            except Preserve as error:
                row.update(state="blocked", reason=str(error))
            except (OSError, ValueError):
                row.update(state="blocked", reason="Cannot verify local Git data")
    if not remove:
        return rows
    for row in rows:
        if row["state"] == "blocked":
            raise ValueError("Worktree cleanup blocked: " + row["reason"])
    if reviewed is not None:
        if reviewed != rows:
            raise ValueError("Worktrees changed. Reopen the dialog and review the current files.")
        # Only individual checkouts shown with changes qualify for discard.
        discard_local = False
    if targets:
        _remove(home, targets, discard_local)
    if repos:
        remove_empty_worktree_dir(home, task_id)
    return rows


def _remove(home: Home, targets: list, discard_local: Optional[bool]) -> None:
    """Hold all clone leases and preflight every checkout before removing any."""
    context = "maintenance policy"
    removed = []
    try:
        Policy.load(home)
        with ExitStack() as locks:
            for key in sorted({repo_key(repo["slug"]) for _, _, repo, _ in targets}):
                context = key
                locks.enter_context(lease(home, key, exclusive=True, blocking=False))
            # GitProof rechecks use, ownership, local changes, HEAD and private
            # history on the removal pass. A single checkout only needs that pass.
            for dry in ((True, False) if len(targets) > 1 else (False,)):
                for path, original, repo, row in targets:
                    context = path.name
                    checked(path)
                    if not os.path.samestat(original, path.lstat()):
                        raise Preserve("worktree identity changed during cleanup")
                    slug = repo["slug"]
                    proof = GitProof(home.repository(*slug.split("/")), expected_slug=slug)
                    proof.remove_worktree(path, dry=dry, expected_branch=repo["branch"],
                                          discard_local=bool(discard_local or row.get("discard")),
                                          retain_branch=discard_local is not None,
                                          reviewed_fingerprint=row.get("fingerprint", ""))
                    if not dry:
                        row.update(state="removed", reason="")
                        removed.append(path.name)
    except (OSError, Preserve, ValueError) as error:
        # A checkout can change after preflight. Retain the task and tell
        # the caller which removals succeeded so a retry can skip them.
        detail = "Worktree cleanup blocked (%s). %s" % (context, error)
        if discard_local is None:
            detail += ". Reload the Console and review the worktree changes before confirming again"
        if removed:
            detail += ". Already removed " + ", ".join(removed)
        raise ValueError(detail) from error
