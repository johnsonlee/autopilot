"""Shared clones and per-task worktrees.

One clone per repository lives in ``repositories/<owner>/<repository>/`` and is
shared by every task; each task works in its own worktree under
``worktrees/<task-id>/<repository>/``, so parallel tasks never fight over a
checkout and a repository is downloaded once.  Both are below the data root:
they hold the user's code.  A task never works in the clone's own checkout.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Tuple

from .git_storage import GitProof
from .home import Home
from .runner import Runner

_REMOTE = re.compile(r"^(?:https?://|ssh://|git@)[^/:]+[/:](?P<owner>[^/]+)/(?P<name>[^/]+?)(?:\.git)?/?$")
_SLUG = re.compile(r"^(?P<owner>[A-Za-z0-9_.-]+)/(?P<name>[A-Za-z0-9_.-]+)$")


def parse_source(source: str) -> Tuple[str, str, str]:
    """``(owner, name, clone-url)`` for ``owner/repo``, a remote URL or a local path."""
    remote = _REMOTE.match(source)
    if remote:
        return remote.group("owner"), remote.group("name"), source
    slug = _SLUG.match(source)
    if slug and not Path(source).exists():
        return slug.group("owner"), slug.group("name"), "https://github.com/%s.git" % source
    path = Path(source).expanduser().resolve()
    name = path.name[:-4] if path.name.endswith(".git") else path.name
    return "local", name, str(path)


class SharedRepository:
    def __init__(self, home: Home, runner: Runner, source: str):
        self.home = home
        self.runner = runner
        self.owner, self.name, self.url = parse_source(source)
        self.path = home.repository(self.owner, self.name)

    @property
    def slug(self) -> str:
        return "%s/%s" % (self.owner, self.name)

    def _git(self, *args: str) -> str:
        return self.runner.run(["git", "-C", str(self.path)] + list(args), check=True).out.strip()

    def sync(self) -> Path:
        """Clone on first use, fetch afterwards."""
        if (self.path / ".git").exists():
            self._git("fetch", "--prune", "origin")
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.runner.run(["git", "clone", "--no-hardlinks", self.url, str(self.path)], check=True)
        return self.path

    def default_base(self) -> str:
        head = self.runner.run(["git", "-C", str(self.path), "symbolic-ref", "--short",
                                "refs/remotes/origin/HEAD"])
        return head.out.strip() if head.ok and head.out.strip() else "HEAD"

    def worktree(self, task_id: str, branch: str, base: str = "") -> Path:
        """The task's worktree on ``branch``, created from ``base`` when the branch is new."""
        target = self.home.worktree(task_id, self.name)
        if target.exists():
            return target
        target.parent.mkdir(parents=True, exist_ok=True)
        exists = self.runner.run(["git", "-C", str(self.path), "rev-parse", "--verify",
                                  "--quiet", "refs/heads/" + branch]).ok
        if exists:
            self._git("worktree", "add", str(target), branch)
        else:
            self._git("worktree", "add", "-b", branch, str(target), base or self.default_base())
        return target

    def remove_worktree(self, task_id: str) -> None:
        """Remove only a clean, idle worktree with published history."""
        from .maintenance import repo_key
        from .storage import lease

        target = self.home.worktree(task_id, self.name)
        with lease(self.home, repo_key(self.slug), exclusive=True):
            if target.exists():
                GitProof(self.path).remove_worktree(target)
