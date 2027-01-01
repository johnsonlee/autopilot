"""Task progress from durable outcomes, not how often a terminal changes."""
from __future__ import annotations

import re
from contextlib import suppress
from pathlib import Path

from .git_storage import GitProof
from .messaging import Messaging
from .progress_evidence import WAIT_REASONS, observations, revision
from .storage import Preserve
from .task import ACHIEVED, EXITED, HITS, Task
from .worker_progress import MAX_WAIT, registration


def _outputs(task):
    """Bounded local probes only. Missing evidence never counts as new output."""
    plan = task.data.get("local_quality_plans", {}).get(str(task.round), {})
    artifact = plan.get("check", {}).get("artifact")
    if artifact:
        with suppress(OSError, Preserve):
            yield "artifact", revision(Path(artifact))
    # Share a single command deadline across all worktrees. No status scan or fetch.
    repos = task.data["repos"] or [{"path": task.data.get("cwd")}]
    git = GitProof(task.work_dir, timeout=0.5)
    for index, repo in enumerate(repos):
        path = repo.get("path")
        if path and (Path(path) / ".git").exists():
            with suppress(OSError, Preserve):
                head = git.git("rev-parse", "--verify", "HEAD", at=Path(path))
                yield str(index), head.strip().decode("ascii")


def _reported_wait(wait, previous, now, pressure):
    if not isinstance(wait, dict):
        return "", None, None
    reason, until = wait.get("reason"), wait.get("until")
    if (not isinstance(reason, str) or reason not in WAIT_REASONS
            or type(until) not in (int, float) or not 0 < until <= now + MAX_WAIT):
        return "", None, None
    # Once relieved, a stale declaration cannot pause a later pressure episode.
    if reason == "resources" and (pressure is False or until == previous.get("released")):
        return "", None, until
    return WAIT_REASONS[reason], until, None


def _wait(task, pr):
    phase = re.sub(r"[ _]+", "-", task.timeline.semantic(task.round).lower())
    match = re.fullmatch(r"(?:await|wait)(?:ing)?-(?:for-)?(user|decision|approval|review|ci)", phase)
    if match and match[1] != "ci":
        return "review" if match[1] == "review" else "user decision"
    checks = pr.get("checks", {})
    if not checks:
        return "CI" if match else ""
    if pr.get("state") == "OPEN" and checks.get("pending"):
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


def progress(task: Task, previous: dict, now: float, *, pr=None, pressure=None) -> dict:
    """Pass the last result's state and the cached pull request, if any.

    Start the observation clock at the first sample. A task's age alone cannot
    tell us how recently its worker made progress before monitoring started.
    """
    if not task.round:
        return dict(level="unknown", reason="not_started", summary="Awaiting dispatch",
                    details=[], metrics={}, state={})
    pr = pr or {}
    with Messaging(task.home).connect() as db:
        report = registration(db, task.id, task.round)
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

    # A retry can reuse the same paths with smaller counts. Give it fresh
    # baselines while preserving the stall clock across unsuccessful rounds.
    prior = previous if previous.get("probe_round") == task.round else {}
    probes, counts, advanced = observations(task, report.get("outputs", []), prior.get("probes", {}))
    reported, until, released = _reported_wait(report.get("wait"), prior, now, pressure)
    retries = _retries(task)
    failed = outcomes[-2:] == ["failed", "failed"]
    actionable = (pr.get("checks", {}).get("failing") or pr.get("unresolved")
                  or pr.get("merge_state") in ("BEHIND", "DIRTY")
                  or "changes requested by a reviewer" in pr.get("blockers", []))
    waiting = ""
    if task.round_open and task.data.get("state") != EXITED and not (failed or retries >= 3 or actionable):
        waiting = _wait(task, pr)
        if not waiting and reported and now < until:
            waiting = reported
    # Keep separate clocks. A long review doesn't penalize a worker and
    # cycling between pending and failing checks doesn't erase active time.
    active = paused = 0
    if not advanced and best == previous.get("best") and outputs == previous.get("outputs"):
        delta = max(0, now - previous["at"])
        active, paused = previous["active"], previous["paused"]
        if previous["waiting"]:
            end = min(now, previous.get("wait_until") or now)
            duration = max(0, end - previous["at"])
            paused += duration
            delta -= duration
        active += delta
    seconds = int(paused if waiting else active)
    minutes = seconds // 60
    current = f"Round {task.round} · {accepted} accepted"
    if total:
        current += f" · {done}/{total} to-dos done"
    if counts["verified"]:
        current += f" · {counts['verified']} verified"
    if counts["files"]:
        current += f" · {counts['files']} output file" + ("s" if counts["files"] != 1 else "")
    details = []
    if counts["unavailable"]:
        details.append(f"Unavailable outputs · {counts['unavailable']}")
    if pr.get("checks"):
        details.append(f"{passing} passing · {pr['checks'].get('pending', 0)} pending · "
                       f"{pr['checks'].get('failing', 0)} failing")
    cost = int(task.obstacles.cost())
    if cost:
        details.append(f"{cost}s recorded obstacle cost")

    level, reason, summary = "ok", "", current
    if waiting:
        summary = f"Waiting for {waiting} · {minutes} min"
        if seconds >= MAX_WAIT:
            level, reason, summary = "warning", "long_wait", f"Recheck {waiting} wait · {minutes} min"
    elif minutes >= 45:
        level, reason, summary = "critical", "stalled", f"No new evidence for {minutes} min"
    elif failed:
        level, reason, summary = "warning", "failed_rounds", "Two consecutive failed rounds"
    elif retries >= 3:
        level, reason, summary = "warning", "repeated_obstacle", f"Same open obstacle hit {retries} times"
    elif reported and paused >= MAX_WAIT and now >= until:
        level, reason, summary = "warning", "long_wait", f"Recheck expired {reported} wait · {int(paused // 60)} min"
    elif minutes >= 15:
        level, reason, summary = "warning", "stalled", f"No new evidence for {minutes} min"
    if summary != current:
        details.insert(0, current)
    if not waiting and reason != "stalled":
        details.append(f"{minutes} active min since last advance or baseline")
    return dict(level=level, reason=reason, summary=summary, details=details,
                metrics=dict(seconds=seconds, done=done, total=total, round=task.round,
                             accepted=accepted, passing=passing, retries=retries, obstacle_seconds=cost, **counts),
                state=dict(at=now, active=active, paused=paused, best=best, outputs=outputs, probes=probes,
                           probe_round=task.round, waiting=waiting, wait_until=until if waiting == reported else None,
                           released=released))
