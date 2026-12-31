"""Task progress from durable outcomes, not how often a terminal changes."""
from __future__ import annotations

import hashlib
import re
import stat
from contextlib import suppress
from pathlib import Path

from .git_storage import GitProof
from .messaging import Messaging
from .storage import MAX_METADATA, Preserve, read_regular
from .task import ACHIEVED, HITS, Task


def _outputs(task):
    """Bounded local probes only. Missing evidence never counts as new output."""
    plan = task.data.get("local_quality_plans", {}).get(str(task.round), {})
    artifact = plan.get("check", {}).get("artifact")
    if artifact:
        with suppress(OSError, Preserve):
            path = Path(artifact)
            info = path.lstat()
            if stat.S_ISREG(info.st_mode) and info.st_size:
                # Large deliverables get a size signal. A touch is never progress.
                yield "artifact", (str(info.st_size) if info.st_size > MAX_METADATA else
                                   hashlib.sha256(read_regular(path)).hexdigest())
    # Share a single command deadline across all worktrees. No status scan or fetch.
    repos = task.data["repos"] or [{"path": task.data.get("cwd")}]
    git = GitProof(task.work_dir, timeout=0.5)
    for index, repo in enumerate(repos):
        path = repo.get("path")
        if path and (Path(path) / ".git").exists():
            with suppress(OSError, Preserve):
                revision = git.git("rev-parse", "--verify", "HEAD", at=Path(path))
                yield str(index), revision.strip().decode("ascii")


def _wait(task, pr):
    phase = re.sub(r"[ _]+", "-", task.timeline.semantic(task.round).lower())
    match = re.fullmatch(r"(?:await|wait)(?:ing)?-(?:for-)?(user|decision|approval|review|ci)", phase)
    if match and match[1] != "ci":
        return "review" if match[1] == "review" else "user decision"
    checks = pr.get("checks", {})
    if not checks:
        return "CI" if match else ""
    if (pr.get("state") == "OPEN" and checks.get("pending") and not checks.get("failing")
            and not pr.get("unresolved") and pr.get("merge_state") not in ("BEHIND", "DIRTY")
            and "changes requested by a reviewer" not in pr.get("blockers", [])):
        return "CI"
    return ""


def _retries(task):
    """Hits since the last resolution of the same obstacle in this round."""
    most = 0
    for item in task.obstacles.items:
        if item["resolved_at"] is None:
            since = (item.get("history") or [{}])[-1].get("at", 0)
            hits = sum(s["status"] in HITS and s["round"] == task.round and s["at"] >= since
                       for s in item["sightings"])
            most = max(most, hits)
    return most


def progress(task: Task, previous: dict, now: float, *, pr=None) -> dict:
    """Pass the last result's state and the cached pull request, if any.

    Start the observation clock at the first sample. A task's age alone cannot
    tell us how recently its worker made progress before monitoring started.
    """
    if not task.round:
        return dict(level="unknown", reason="not_started", summary="Awaiting dispatch",
                    details=[], metrics={}, state={})
    pr = pr or {}
    with Messaging(task.home).connect() as db:
        done, total = db.execute(
            "SELECT count(CASE WHEN status='done' THEN 1 END), count(*) FROM todos "
            "WHERE task_id=? AND status!='cancelled'", (task.id,)).fetchone()
    outcomes = [r["outcome"] for r in task.data["rounds"] if r["outcome"]]
    accepted = outcomes.count(ACHIEVED)
    passing = pr.get("checks", {}).get("passing", 0)
    # A cancelled todo, a round retry and oscillating check results cannot
    # manufacture progress. Keep a short history to reject repeated revisions.
    stage = {"not-clean": 1, "clean": 2, "merged": 3}.get(pr.get("verdict"), 0)
    best = dict(previous.get("best", {}))
    outputs = dict(previous.get("outputs", {}))
    for key, count in dict(done=done, accepted=accepted, passing=passing, stage=stage).items():
        best[key] = max(count, best.get(key, 0))
    for key, revision in _outputs(task):
        recent = outputs.get(key, [])
        if revision not in recent:
            outputs[key] = recent[-7:] + [revision]

    waiting = _wait(task, pr)
    # Keep separate clocks. A long review doesn't penalize a worker and
    # cycling between pending and failing checks doesn't erase active time.
    active = paused = 0
    if best == previous.get("best") and outputs == previous.get("outputs"):
        delta = max(0, now - previous["at"])
        active, paused = previous["active"], previous["paused"]
        if previous["waiting"]:
            paused += delta
        else:
            active += delta
    seconds = int(paused if waiting else active)
    retries = _retries(task)
    minutes = seconds // 60
    current = f"Round {task.round} · {accepted} accepted"
    if total:
        current += f" · {done}/{total} to-dos done"
    details = []
    if pr.get("checks"):
        details.append(f"{passing} passing · {pr['checks'].get('pending', 0)} pending · "
                       f"{pr['checks'].get('failing', 0)} failing")
    cost = int(task.obstacles.cost())
    if cost:
        details.append(f"{cost}s recorded obstacle cost")

    level, reason, summary = "ok", "", current
    if waiting:
        summary = f"Waiting for {waiting} · {minutes} min"
        if minutes >= 120:
            level, reason, summary = "warning", "long_wait", f"Recheck {waiting} wait · {minutes} min"
    elif minutes >= 45:
        level, reason, summary = "critical", "stalled", f"No new evidence for {minutes} min"
    elif outcomes[-2:] == ["failed", "failed"]:
        level, reason, summary = "warning", "failed_rounds", "Two consecutive failed rounds"
    elif retries >= 3:
        level, reason, summary = "warning", "repeated_obstacle", f"Same open obstacle hit {retries} times"
    elif minutes >= 15:
        level, reason, summary = "warning", "stalled", f"No new evidence for {minutes} min"
    if summary != current:
        details.insert(0, current)
    if not waiting and reason != "stalled":
        details.append(f"{minutes} active min since last advance or baseline")
    return dict(level=level, reason=reason, summary=summary, details=details,
                metrics=dict(seconds=seconds, done=done, total=total, round=task.round,
                             accepted=accepted, passing=passing, retries=retries, obstacle_seconds=cost),
                state=dict(at=now, active=active, paused=paused, best=best, outputs=outputs, waiting=waiting))
