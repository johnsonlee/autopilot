"""Releasing, as the release workflow does it after a merge.

The default branch only changes through pull requests, so a release is one
too: ``Releaser`` stamps the next version on a ``release/v<version>`` branch,
opens a pull request for it with auto-merge on, waits for the merge, then
tags the merged commit and publishes the GitHub release.

Three facts about GitHub shape this:

- GitHub holds the workflow runs of a pull request opened with the workflow's
  own token until someone approves them (``action_required``), and the branch
  rules do not count checks from a run dispatched on the branch instead.  So
  while it waits for the merge, the run approves the held runs itself; where
  its token may not, a maintainer does, or ``RELEASE_TOKEN`` makes the pull
  request an ordinary one.
- A merge performed for that token starts no workflow either, so the same
  run waits for the merge and tags it; ``tag`` is also a reconciliation step
  for a release that was merged while nobody was waiting.
- A merge can land moments after the event that woke the workflow, so the
  run settles on the base branch before deciding there is nothing to release.
"""
from __future__ import annotations

import json
from typing import Any, Callable, Dict, List

from .runner import Result, Runner
from .skill import INITIAL, UNRELEASED, Skill

BRANCH_PREFIX = "release/v"
BOT_NAME = "github-actions[bot]"
BOT_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"


class Releaser:
    def __init__(self, skill: Skill, runner: Runner, clock: Callable[[], float],
                 sleep: Callable[[float], None], base: str):
        self.skill = skill
        self.runner = runner
        self.clock = clock
        self.sleep = sleep
        self.base = base
        self.root = str(skill.repo_root)

    def _git(self, *args: str, check: bool = True) -> Result:
        return self.runner.run(["git", "-C", self.root] + list(args), check=check)

    def _gh(self, *args: str, check: bool = True) -> Result:
        return self.runner.run(["gh"] + list(args), cwd=self.root, check=check)

    def refresh(self) -> None:
        """Bring the checkout to the base branch as it is on the remote now."""
        self._git("fetch", "origin", self.base)
        self._git("reset", "--hard", "FETCH_HEAD")

    def settle(self, wait: float, interval: float = 15.0) -> bool:
        """Whether there is something to release, giving a merge that is about
        to land up to ``wait`` seconds to do so."""
        deadline = self.clock() + wait
        while True:
            self.refresh()
            if self.skill.next_version():
                return True
            if self.clock() >= deadline:
                return False
            self.sleep(interval)

    def tag(self, commit: str = "HEAD") -> str:
        """Make sure the declared version is published: its tag on the remote
        (created on ``commit`` if missing) and its GitHub release.

        The two are reconciled separately, so a run that pushed the tag and
        then failed to create the release is completed by the next one
        without touching the tag.  Returns the tag when anything was
        published, empty when both were already there.
        """
        version = self.skill.version
        tag = "v" + version
        if version == INITIAL:
            return ""
        published = False
        if not self._git("ls-remote", "--exit-code", "--tags", "origin", "refs/tags/" + tag, check=False).ok:
            self._git("tag", tag, commit)
            self._git("push", "origin", tag)
            published = True
        if not self._gh("release", "view", tag, check=False).ok:
            self._gh("release", "create", tag, "--title", tag, "--notes", self.skill.notes(version))
            published = True
        return tag if published else ""

    def _open_releases(self) -> List[Dict[str, Any]]:
        listing = json.loads(self._gh("pr", "list", "--state", "open", "--json",
                                      "number,headRefName,url").out or "[]")
        return [found for found in listing if found["headRefName"].startswith(BRANCH_PREFIX)]

    def standing(self, version: str) -> str:
        """The open release pull request that already proposes ``version`` from
        the base as it is now; empty when there is none.

        Reusing it is what keeps a release whose checks are slow, or never
        started, from being closed and reopened by every run of the workflow.
        """
        branch = BRANCH_PREFIX + version
        for found in self._open_releases():
            if found["headRefName"] != branch:
                continue
            if not self._git("fetch", "origin", branch, check=False).ok:
                continue
            parent = self._git("rev-parse", "FETCH_HEAD~1", check=False).out.strip()
            if parent and parent == self._git("rev-parse", "HEAD").out.strip():
                return str(found["url"])
        return ""

    def supersede(self) -> List[str]:
        """Close release pull requests an earlier run left open: the base has moved on."""
        stale = self._open_releases()
        for found in stale:
            self._gh("pr", "close", str(found["number"]), "--delete-branch")
        return [found["headRefName"] for found in stale]

    def propose(self, date: str) -> str:
        """Stamp the next version on its own branch and open the release pull
        request with auto-merge on.  Returns its URL, empty when ``[Unreleased]``
        holds no change."""
        notes = self.skill.notes(UNRELEASED)
        version = self.skill.release(date)
        if not version:
            return ""
        branch = BRANCH_PREFIX + version
        title = "chore(release): v" + version
        self._git("switch", "-c", branch)
        self._git("add", "--", str(self.skill.root.relative_to(self.skill.repo_root)))
        self._git("-c", "user.name=" + BOT_NAME, "-c", "user.email=" + BOT_EMAIL, "commit", "-m", title)
        self._git("push", "--force", "origin", branch)
        url = self._gh("pr", "create", "--head", branch, "--base", self.base, "--title", title,
                       "--body", notes).out.strip()
        self._gh("pr", "merge", url, "--auto", "--squash")
        return url

    def unblock(self, branch: str) -> List[str]:
        """Approve the workflow runs GitHub is holding on the release branch.
        Returns the runs it approved; a refusal is left for a maintainer."""
        held = self._gh("api", "repos/{owner}/{repo}/actions/runs?branch=%s&status=action_required" % branch,
                        "--jq", ".workflow_runs[].id", check=False)
        approved = []
        for run in held.out.split() if held.ok else []:
            if self._gh("api", "-X", "POST", "repos/{owner}/{repo}/actions/runs/%s/approve" % run, check=False).ok:
                approved.append(run)
        return approved

    def await_merge(self, url: str, timeout: float, interval: float = 20.0) -> str:
        """Wait for the release pull request to merge, approving its held runs
        as they appear; returns the merged commit."""
        deadline = self.clock() + timeout
        while True:
            view = json.loads(self._gh("pr", "view", url, "--json", "state,mergeCommit,headRefName").out)
            if view["state"] == "MERGED":
                return view["mergeCommit"]["oid"]
            if view["state"] == "CLOSED":
                raise RuntimeError("%s was closed without merging" % url)
            self.unblock(view.get("headRefName") or "")
            if self.clock() >= deadline:
                raise RuntimeError(
                    "%s is not merged yet. If its workflow runs are waiting for approval (GitHub "
                    "holds them for a pull request opened with the workflow's own token), approve "
                    "them on the pull request, or set the RELEASE_TOKEN secret so the workflow "
                    "opens it as a user. Once it is merged, the next run of the release workflow "
                    "tags it." % url)
            self.sleep(interval)

    def run(self, date: str, settle: float, wait: float) -> Dict[str, Any]:
        """One pass of the release workflow."""
        pending = self.settle(settle)
        tagged = self.tag()
        url = ""
        superseded: List[str] = []
        if pending:
            url = self.standing(self.skill.next_version())
            if not url:
                superseded = self.supersede()
                url = self.propose(date)
            commit = self.await_merge(url, wait)
            self.refresh()
            tagged = self.tag(commit)
        return {"version": self.skill.version, "released": bool(url), "pull_request": url or "(none)",
                "tag": tagged or "(none)", "superseded": superseded}
