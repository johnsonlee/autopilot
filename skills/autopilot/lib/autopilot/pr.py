"""The pull-request gate.

A PR is only "done" when it is merged; until then it has to stay clean.
``PullRequest.status`` gives the supervisor (and the inner agent) one
independent verdict with the concrete blockers, through the ``gh`` CLI: the
script fallback for when no GitHub MCP server is available.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Tuple

from .runner import Runner

_FIELDS = ("number,url,title,state,isDraft,mergeable,mergeStateStatus,reviewDecision,"
           "statusCheckRollup,headRefName,baseRefName,mergeCommit")
_THREADS = """query($owner: String!, $name: String!, $number: Int!, $cursor: String) {
  repository(owner: $owner, name: $name) { pullRequest(number: $number) {
    reviewThreads(first: 100, after: $cursor) {
      nodes { isResolved } pageInfo { hasNextPage endCursor } } } } }"""
_MAX_THREAD_PAGES = 100
_PASSING = ("SUCCESS", "NEUTRAL", "SKIPPED")
_PENDING = ("PENDING", "EXPECTED", "QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED")
_MERGE_STATES = {
    "BEHIND": "not up to date with its base branch",
    "DIRTY": "has merge conflicts",
    "BLOCKED": "blocked by branch protection (required reviews or checks)",
    "UNSTABLE": "has failing or pending non-required checks",
    "DRAFT": "is a draft",
    "UNKNOWN": "mergeability is still being computed",
}


@dataclass(frozen=True)
class PrStatus:
    url: str
    title: str
    state: str
    merge_state: str
    checks: Dict[str, int]
    unresolved: int
    blockers: Tuple[str, ...]
    merge_commit: str

    @property
    def merged(self) -> bool:
        return self.state == "MERGED"

    @property
    def clean(self) -> bool:
        return self.state == "OPEN" and not self.blockers

    @property
    def verdict(self) -> str:
        if self.merged:
            return "merged"
        if self.state == "CLOSED":
            return "closed"
        return "clean" if self.clean else "not-clean"

    def to_dict(self) -> Dict[str, Any]:
        return {"url": self.url, "title": self.title, "state": self.state,
                "merge_state": self.merge_state, "checks": self.checks,
                "unresolved": self.unresolved, "blockers": list(self.blockers),
                "verdict": self.verdict}


class PullRequest:
    def __init__(self, runner: Runner, ref: str, repo: str = ""):
        self.runner = runner
        self.ref = ref
        self.repo = repo

    @staticmethod
    def identity(url: str) -> Tuple[str, str]:
        match = re.fullmatch(r"https://github\.com/([\w.-]+/[\w.-]+)/pull/([1-9]\d*)", url)
        if not match:
            raise ValueError("a full GitHub pull request URL is required")
        return match.group(1), match.group(2)

    def status(self) -> PrStatus:
        command = ["gh", "pr", "view", self.ref, "--json", _FIELDS]
        if self.repo:
            command += ["--repo", self.repo]
        view = json.loads(self.runner.run(command, check=True, timeout=10).out)
        checks = self._checks(view.get("statusCheckRollup") or [])
        unresolved = self._unresolved(view["url"])
        blockers: List[str] = []
        if view["state"] == "OPEN":
            if view.get("isDraft"):
                blockers.append(_MERGE_STATES["DRAFT"])
            if view.get("mergeable") == "CONFLICTING":
                blockers.append(_MERGE_STATES["DIRTY"])
            reason = _MERGE_STATES.get(view.get("mergeStateStatus", ""))
            if reason and reason not in blockers:
                blockers.append(reason)
            if checks["failing"]:
                blockers.append("%d failing check(s)" % checks["failing"])
            if checks["pending"]:
                blockers.append("%d pending check(s)" % checks["pending"])
            if unresolved:
                blockers.append("%d unresolved review thread(s)" % unresolved)
            if view.get("reviewDecision") == "CHANGES_REQUESTED":
                blockers.append("changes requested by a reviewer")
        return PrStatus(view["url"], view.get("title", ""), view["state"],
                        view.get("mergeStateStatus", ""), checks, unresolved, tuple(blockers),
                        (view.get("mergeCommit") or {}).get("oid", ""))

    @staticmethod
    def _checks(rollup: List[Dict[str, Any]]) -> Dict[str, int]:
        counts = {"passing": 0, "failing": 0, "pending": 0}
        for check in rollup:
            outcome = check.get("conclusion") or check.get("state") or check.get("status") or ""
            if outcome in _PASSING:
                counts["passing"] += 1
            elif outcome in _PENDING:
                counts["pending"] += 1
            else:
                counts["failing"] += 1
        return counts

    def _unresolved(self, url: str) -> int:
        found = re.search(r"github\.com/([^/]+)/([^/]+)/pull/(\d+)", url)
        if not found:
            return 0
        owner, name, number = found.groups()
        unresolved, cursor = 0, ""
        for _ in range(_MAX_THREAD_PAGES):
            command = ["gh", "api", "graphql", "-f", "query=" + _THREADS, "-F", "owner=" + owner,
                       "-F", "name=" + name, "-F", "number=" + number]
            if cursor:
                command += ["-f", "cursor=" + cursor]
            page = json.loads(self.runner.run(command, check=True, timeout=10).out)
            threads = page["data"]["repository"]["pullRequest"]["reviewThreads"]
            unresolved += sum(1 for node in threads["nodes"] if not node["isResolved"])
            if not threads["pageInfo"]["hasNextPage"]:
                return unresolved
            cursor = threads["pageInfo"]["endCursor"]
        # Never call a pull request clean on a partial inspection.
        raise RuntimeError("could not inspect every review thread of %s" % url)

    def watch(self, clock: Callable[[], float], sleep: Callable[[float], None], *,
              timeout: float, interval: float) -> Tuple[str, PrStatus]:
        """Block until the PR is merged or closed, its verdict or blockers
        change, or the timeout passes.  Returns ``(event, status)``."""
        start = clock()
        first = self.status()
        current = first
        while current.verdict not in ("merged", "closed"):
            if (current.verdict, current.blockers) != (first.verdict, first.blockers):
                return "changed", current
            remaining = timeout - (clock() - start)
            if remaining <= 0:
                return "timeout", current
            sleep(min(interval, remaining))  # never past the time the caller allowed
            current = self.status()
        return current.verdict, current
