"""Shared clones and per-task worktrees.

One clone per repository lives in ``repositories/<owner>/<repository>/`` and is
shared by every task; each task works in its own worktree under
``worktrees/<task-id>/<repository>/``, so parallel tasks never fight over a
checkout and a repository is downloaded once.  Both are below the data root:
they hold the user's code.  A task never works in the clone's own checkout.

Two sources can share a clone's place (two local directories of one name, one
``owner/name`` on two hosts) and two repositories of one task can share a
name.  Neither is ever resolved by taking what is already there: a clone made
from another source is refused, and a worktree is reused only when it is this
clone's and on the branch asked for.  The second repository of one name in a
task gets the directory ``<owner>--<repository>``.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Tuple

from .git_storage import GitProof
from .home import Home
from .runner import Runner

_REMOTE = re.compile(r"^(?:https?://|ssh://|git@)(?P<host>[^/:]+)[/:](?P<owner>[^/]+)/(?P<name>[^/]+?)(?:\.git)?/?$")
# What may stand before the host of a remote and holds an "@" that is no branch separator:
# the user of a URL (``ssh://git@host/``) or of the scp form (``git@host:``).
_USER = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.-]*://[^/@]+@|[^/@:]+@[^/@:]+:)")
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


def split_branch(spec: str) -> Tuple[str, str]:
    """``(source, branch)`` of ``<source>[@<branch>]`` as ``task new --repo`` takes it.

    The branch follows the first ``@`` after the remote's user, so
    ``git@github.com:owner/repo.git`` is a source with no branch and
    ``git@github.com:owner/repo.git@fix/x`` names the branch ``fix/x``.
    """
    user = _USER.match(spec)
    start = user.end() if user else 0
    source, _, branch = spec[start:].partition("@")
    return spec[:start] + source, branch


def identity(source: str) -> str:
    """One spelling per repository, whatever the protocol: ``host/owner/name`` for a
    remote, the resolved path for a local one (``file://`` or plain).  A host name has
    no case; a path has, except on GitHub, where ``Octo/Repo`` is ``octo/repo``."""
    owner, name, url = parse_source(source[7:] if source.startswith("file://") else source)
    remote = _REMOTE.match(url)
    if not remote:
        return url
    host = remote.group("host").rpartition("@")[2].lower()
    path = owner + "/" + name
    return host + "/" + (path.lower() if host == "github.com" else path)


def worktree_names(slug: str) -> Tuple[str, str]:
    """The directory names a repository's worktree may have below a task: its name, or
    ``<owner>--<name>`` when another repository of the task has that one."""
    owner, name = slug.split("/")
    return name, owner + "--" + name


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
        """Clone on first use, fetch afterwards.

        A clone that is already there was made from some source.  It is only
        fetched when that is the repository asked for now; one made from another
        source that maps to the same place is refused and left as it is.
        """
        if (self.path / ".git").exists():
            origin = self.runner.run(["git", "-C", str(self.path), "config", "--get",
                                      "remote.origin.url"]).out.strip()
            if not origin or identity(origin) != identity(self.url):
                # neither source is printed: a remote URL can carry credentials
                raise RuntimeError(
                    "%s is the shared clone of another repository than the source asked for: "
                    "both map to %s. Nothing was fetched and no worktree was made; move that "
                    "clone away, or give this source another name" % (self.path, self.slug))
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
        target = self._place(task_id)
        if target.exists():
            on = self.runner.run(["git", "-C", str(target), "branch", "--show-current"]).out.strip()
            if on != branch:
                raise RuntimeError("%s is already a worktree of %s on %s, not on %s: nothing was "
                                   "changed" % (target, self.slug, on or "no branch", branch))
            return target
        target.parent.mkdir(parents=True, exist_ok=True)
        exists = self.runner.run(["git", "-C", str(self.path), "rev-parse", "--verify",
                                  "--quiet", "refs/heads/" + branch]).ok
        if exists:
            self._git("worktree", "add", str(target), branch)
        else:
            self._git("worktree", "add", "-b", branch, str(target), base or self.default_base())
        return target

    def _owns(self, target: Path) -> bool:
        """Whether ``target`` is a worktree of this clone: git lists it among the clone's
        worktrees, and the checkout itself answers with the clone's metadata.  The list
        alone can be stale (a directory replaced after it was added)."""
        listing = self.runner.run(["git", "-C", str(self.path), "worktree", "list", "--porcelain"])
        listed = [line[len("worktree "):] for line in listing.out.splitlines()
                  if line.startswith("worktree ")]
        if not any(Path(path).resolve() == target.resolve() for path in listed):
            return False
        common = self.runner.run(["git", "-C", str(target), "rev-parse", "--git-common-dir"])
        return (common.ok and bool(common.out.strip())
                and (target / common.out.strip()).resolve() == (self.path / ".git").resolve())

    def _place(self, task_id: str) -> Path:
        """Where this repository's worktree is, or is to be, below the task: the
        directory of its name, or the one that also carries its owner when another
        repository holds that.  One that is this clone's worktree already comes
        first, whichever of the two it is; else the first that is free.  A directory
        that is there and is not this clone's worktree is never returned: when both
        are taken, that is an error."""
        places = [self.home.worktree(task_id, name) for name in worktree_names(self.slug)]
        found = [place for place in places if place.exists() and self._owns(place)] + [
            place for place in places if not place.exists()]
        if found:
            return found[0]
        raise RuntimeError("no place for a worktree of %s in task %s: %s and %s hold something "
                           "else" % ((self.slug, task_id) + tuple(
                               str(self.home.worktree(task_id, name))
                               for name in worktree_names(self.slug))))

    def remove_worktree(self, task_id: str) -> None:
        """Remove only a clean, idle worktree with published history."""
        from .maintenance import repo_key
        from .storage import lease, remove_empty_worktree_dir

        with lease(self.home, repo_key(self.slug), exclusive=True):
            target = self._place(task_id)
            if target.exists():
                GitProof(self.path).remove_worktree(target)
                remove_empty_worktree_dir(self.home, task_id)
