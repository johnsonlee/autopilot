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

The workflow runs one release at a time and a waiting run holds that place,
so the wait ends as soon as the pull request cannot merge as it stands: the
base moved on (the next run supersedes it), or a required check failed.
"""
from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Set

from .runner import Result, Runner
from .skill import INITIAL, UNRELEASED, Skill, _declared_version

BRANCH_PREFIX = "release/v"
BOT_NAME = "github-actions[bot]"
BOT_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"
# the states of a check that ended and will not pass by waiting
FAILED = ("FAILURE", "ERROR", "TIMED_OUT", "STARTUP_FAILURE")


class Outdated(RuntimeError):
    """The base branch moved on after the release pull request was proposed."""


class Releaser:
    def __init__(self, skill: Skill, runner: Runner, clock: Callable[[], float],
                 sleep: Callable[[float], None], base: str, note: Callable[[str], None] = lambda line: None):
        self.note = note  # a line for whoever reads the run's log
        self._noted: Set[str] = set()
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

    def released(self) -> str:
        """The commit that released the declared version: the one that set it.

        A release that merged while nobody was waiting is tagged by a later
        run, and by then the base may hold commits that are not part of it:
        ``HEAD`` still declares the version and is not the release.  So the
        base's own history of the manifest is walked back, first parents only,
        while each commit declares this version: the oldest of them is the
        release.  First parents, because the release may have come in by a
        merge commit, and then that merge is what the base holds, not the tip
        of the branch it brought.  Every commit's manifest is read; one that
        cannot be read is an error, never taken for the end of the walk.  A
        checkout without that history (the workflow's is shallow) is completed
        first, and one that stays incomplete is an error too.
        """
        manifest = self.skill.manifest.relative_to(self.skill.repo_root).as_posix()
        if self._shallow():
            self._git("fetch", "--unshallow", "origin", self.base)
            if self._shallow():
                raise RuntimeError("the history of %s is incomplete here, so the commit that "
                                   "released v%s cannot be told: nothing was tagged"
                                   % (self.base, self.skill.version))
        found = ""
        for commit in self._git("rev-list", "--first-parent", "HEAD", "--", manifest).out.split():
            if _declared_version(self._git("show", "%s:%s" % (commit, manifest)).out) != self.skill.version:
                break
            found = commit
        if not found:
            raise RuntimeError("no commit of %s sets version %s: nothing was tagged"
                               % (manifest, self.skill.version))
        return found

    def _shallow(self) -> bool:
        return self._git("rev-parse", "--is-shallow-repository").out.strip() == "true"

    def tag(self, commit: str = "") -> str:
        """Make sure the declared version is published: its tag on the remote
        (created on ``commit`` if missing) and its GitHub release.

        ``commit`` is the merge of the release pull request when this run
        waited for it; without one it is the commit that set the version
        (``released``), never whatever the base branch holds now.

        The two are reconciled separately, so a run that pushed the tag and
        then failed to create the release is completed by the next one
        without touching the tag.  The release is only created once the tag on
        the remote is seen to point at that commit.  Returns the tag when
        anything was published, empty when both were already there.
        """
        version = self.skill.version
        tag = "v" + version
        if version == INITIAL:
            return ""
        ref = "refs/tags/" + tag
        tagged = self._git("ls-remote", "--exit-code", "--tags", "origin", ref, check=False).ok
        announced = self._gh("release", "view", tag, check=False).ok
        if tagged and announced:
            return ""
        commit = commit or self.released()
        if not tagged:
            self._git("tag", tag, commit)
            self._git("push", "origin", tag)
        # an annotated tag lists its commit on a second line, peeled: the last one counts
        listed = self._git("ls-remote", "--tags", "origin", ref, ref + "^{}", check=False).out.split()[::2]
        wanted = self._git("rev-parse", commit + "^{commit}").out.strip()
        if listed[-1:] != [wanted]:
            raise RuntimeError("%s on the remote points at %s, not at %s, the commit that released "
                               "it: no release was published. Move the tag by hand, then run again"
                               % (tag, (listed or ["nothing"])[-1], wanted))
        if not announced:
            self._gh("release", "create", tag, "--title", tag, "--notes", self.skill.notes(version))
        return tag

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

    def _view(self, url: str) -> Dict[str, Any]:
        found: Dict[str, Any] = json.loads(self._gh("pr", "view", url, "--json", "state,mergeCommit,headRefName").out)
        return found

    def outdated(self, branch: str) -> bool:
        """Whether the base branch, as it is on the remote now, holds a commit
        the release branch was not proposed from.  Both ends are read on the
        remote: the checkout is frozen at the start of the run.  No answer (an
        error, a branch that is gone) is not a yes."""
        behind = self._gh("api", "repos/{owner}/{repo}/compare/%s...%s" % (self.base, branch),
                          "--jq", ".behind_by", check=False)
        if behind.ok and behind.out.strip().isdigit():
            return int(behind.out) > 0
        self._unknown("whether %s moved on since %s was proposed" % (self.base, branch), behind)
        return False

    def _unknown(self, what: str, answer: Result) -> None:
        """Say, once per reason, that a state could not be read and why: the
        wait goes on, and a token that is refused must not go unseen."""
        why = (answer.err or answer.out).strip()[:400] or "an empty answer"
        line = "could not read %s (exit %d): %s. Taken as unknown: the wait goes on." % (what, answer.code, why)
        if line not in self._noted:
            self._noted.add(line)
            self.note(line)

    def failed(self, url: str) -> List[str]:
        """The checks the merge requires that ended in failure.

        Only that blocks for good: a check that is queued, running, held for
        approval, cancelled, not reported yet or not required does not.
        ``gh pr checks`` lists each check once, as its latest attempt, so a
        failed attempt that was run again is not in the answer.  No answer,
        or one that cannot be read, names none: unknown is not failed.

        The command reads check runs and commit statuses, which the
        workflow's token may only do with ``checks: read`` and
        ``statuses: read`` among its permissions.
        """
        answer = self._gh("pr", "checks", url, "--required", "--json", "name,state", check=False)
        checks = None
        if answer.ok:
            try:
                checks = json.loads(answer.out)
            except ValueError:
                pass
        if not isinstance(checks, list):
            self._unknown("the required checks of %s" % url, answer)
            return []
        return sorted(str(check.get("name")) for check in checks
                      if isinstance(check, dict) and check.get("state") in FAILED)

    def await_merge(self, url: str, timeout: float, interval: float = 20.0) -> str:
        """Wait for the release pull request to merge, approving its held runs
        as they appear; returns the merged commit.

        The wait ends as soon as the pull request cannot merge as it stands,
        so the run stops holding the workflow's concurrency group: ``Outdated``
        when the base moved on, an error when a required check failed.
        """
        deadline = self.clock() + timeout
        while True:
            view = self._view(url)
            if view["state"] == "MERGED":
                return view["mergeCommit"]["oid"]
            if view["state"] == "CLOSED":
                raise RuntimeError("%s was closed without merging" % url)
            branch = view.get("headRefName") or ""
            self.unblock(branch)
            if self.outdated(branch):
                # its own merge moves the base too: only a pull request still open after that is outdated
                if self._view(url)["state"] != "OPEN":
                    continue
                raise Outdated("%s is outdated: %s moved on after it was proposed. The next run of the "
                               "release workflow supersedes it." % (url, self.base))
            failed = self.failed(url)
            if failed:
                raise RuntimeError(
                    "%s cannot merge as it stands: required checks ended in failure (%s). Nothing was "
                    "tagged or published. Fix the cause on %s, and the next run of the release workflow "
                    "supersedes it; or re-run the checks, and the next run waits for it again."
                    % (url, ", ".join(failed), self.base))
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
            try:
                commit = self.await_merge(url, wait)
            except Outdated as stopped:
                self.refresh()
                return {"version": self.skill.version, "released": False, "pull_request": url,
                        "tag": tagged or "(none)", "superseded": superseded, "stopped": str(stopped)}
            self.refresh()
            tagged = self.tag(commit)
        return {"version": self.skill.version, "released": bool(url), "pull_request": url or "(none)",
                "tag": tagged or "(none)", "superseded": superseded}
