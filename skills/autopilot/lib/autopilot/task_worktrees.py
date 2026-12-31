"""Optional Git worktree cleanup for a confirmed inactive task deletion."""
from __future__ import annotations

import os
import stat
import tempfile
from contextlib import ExitStack
from pathlib import Path

from .git_storage import GitProof, IgnoredFiles
from .home import Home
from .maintenance import repo_key
from .repo import worktree_names
from .storage import Policy, Preserve, checked, lease, open_directory, require_unused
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
                   backup_ignored: bool = False) -> list:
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

    if not remove:
        if check:
            # Advisory only. No leases, remote probes or changes to the checkout.
            # Confirmation independently revalidates every step under the leases.
            for path, _, repo, row in targets:
                try:
                    require_unused(path)
                    slug = repo["slug"]
                    proof = GitProof(home.repository(*slug.split("/")), expected_slug=slug)
                    proof.inspect_worktree(path, expected_branch=repo["branch"])
                except IgnoredFiles as error:
                    row.update(state="blocked", reason=str(error), backup_available=True)
                except Preserve as error:
                    row.update(state="blocked", reason=str(error))
                except (OSError, ValueError):
                    row.update(state="blocked", reason="Cannot verify local Git data")
        return rows
    for row in rows:
        if row["state"] == "blocked":
            raise ValueError("Worktree cleanup blocked: " + row["reason"])
    if targets:
        _remove(home, targets, backup_ignored)
    return rows


def _move(source: Path, destination: Path) -> None:
    # One rename on the same filesystem. Never copy through a link or
    # overwrite new work when rolling back a failed proof.
    with open_directory(source.parent) as src, open_directory(destination.parent) as dst:
        try:
            os.stat(destination.name, dir_fd=dst, follow_symlinks=False)
        except FileNotFoundError:
            os.rename(source.name, destination.name, src_dir_fd=src, dst_dir_fd=dst)
        else:
            raise Preserve("destination already exists")


def _restore(path, original, row, saved, source):
    if row["state"] != "removed":
        if not os.path.samestat(original, path.lstat()):
            raise Preserve("cannot restore to a replaced checkout")
        _move(saved, source)


def _backup(home: Home, proof: GitProof, path: Path, original, branch: str, row: dict, locks: ExitStack):
    require_unused(path)
    try:
        proof.inspect_worktree(path, expected_branch=branch)
    except IgnoredFiles as ignored:
        base = home.worktree_backups
        base.mkdir(mode=0o700, exist_ok=True)
        checked(base)
        root = Path(tempfile.mkdtemp(dir=base, prefix=path.parent.name + "-")) / path.name
        row["backup"] = str(root)
        for relative in ignored.paths:
            source, saved = path / relative, root / relative
            checked(source)
            saved.parent.mkdir(parents=True, exist_ok=True)
            _move(source, saved)
            locks.callback(_restore, path, original, row, saved, source)


def _remove(home: Home, targets: list, backup_ignored: bool) -> None:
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
                    # Move once, before the first proof. Files appearing after
                    # that point must block the removal pass as usual.
                    if backup_ignored and (dry or len(targets) == 1):
                        _backup(home, proof, path, original, repo["branch"], row, locks)
                    proof.remove_worktree(path, dry=dry, expected_branch=repo["branch"])
                    if not dry:
                        row.update(state="removed", reason="")
                        removed.append(path.name)
    except (OSError, Preserve, ValueError) as error:
        # A checkout can change after preflight. Retain the task and tell
        # the caller which removals succeeded so a retry can skip them.
        detail = "Worktree cleanup blocked (%s). %s" % (context, error)
        if removed:
            detail += ". Already removed " + ", ".join(removed)
        for _, _, _, row in targets:
            if "backup" in row:
                detail += ". Check backup directory " + row["backup"]
        raise ValueError(detail) from error
