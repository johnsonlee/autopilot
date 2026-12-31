"""Read the latest closed tasks without refreshing reports or opening archives.

The unit is one lesson in one started round. Prompt selection proves coverage,
not execution. Only an attributed avoidance in an achieved round proves benefit.
"""
from __future__ import annotations

import json
import math
from collections import Counter, defaultdict

from .archive import sha256
from .home import Home
from .playbook import Entry, KINDS
from .retro import DEFAULT_WINDOW
from .storage import Preserve, read_regular
from .task import ACHIEVED, AVOIDED, HITS, check_task_id

INVALID = (OSError, Preserve, ValueError, TypeError, AttributeError, KeyError, RecursionError, OverflowError)


def _number(value):
    if type(value) not in (float, int) or not math.isfinite(value) or value < 0:
        raise ValueError("invalid measurement")
    return value


def _credit(sighting, key, snapshot, applicable):
    """A script requires a supervisor note. Old detector credits do not count."""
    entry = Entry.parse(snapshot["entry"])
    if entry.id != key or entry.kind not in KINDS:
        raise ValueError("invalid lesson snapshot")
    if sighting.get("by") == "supervisor":
        return bool(sighting.get("note", "").strip())
    return sighting.get("by") == "detector" and key in applicable and entry.kind != "script"


def _observe(data, counts, hits, prevented):
    seen = defaultdict(lambda: defaultdict(list))
    for item in data["obstacles"]:
        for sighting in item["sightings"]:
            seen[sighting["round"]][item["key"]].append(sighting)

    wins = misses = 0
    for number, record in enumerate(data["rounds"], 1):
        if record["started"] is None:
            continue
        if record["n"] != number:
            raise ValueError("invalid round")
        applied = data["applied"].get(str(number), {})
        applicable = set(data["applicable"].get(str(number), []))
        for key in applicable | seen[number].keys():
            sightings = seen[number][key]
            snapshot = applied.get(key, {})
            revision = snapshot.get("revision")
            failed = [s for s in sightings if s["status"] in HITS]
            for hit in failed:
                hits[key].append((_number(hit["at"]), data["id"]))
                counts["lost_seconds"] += _number(hit["cost"])
            # Manual reports of unrelated problems count towards recurrence,
            # but don't imply that a lesson for that problem was available.
            if key not in applicable and not snapshot and not any(s.get("by") == "detector" for s in failed):
                continue
            counts["applicable"] += 1
            counts["covered"] += bool(revision)
            if failed:
                if not snapshot:
                    counts["uncovered_hits"] += 1
                elif not revision or not any(hit.get("revision") == revision for hit in failed):
                    continue  # no attribution to the revision the worker actually saw
                misses += 1
            elif revision and record.get("outcome") == ACHIEVED:
                for s in sightings:
                    if (s["status"] == AVOIDED and s.get("revision") == revision
                            and _credit(s, key, snapshot, applicable)):
                        prevented[key].append(_number(s["at"]))
                        wins += 1
                        break
    counts["benefited"] += bool(wins)
    counts["avoided"] += wins
    counts["misses"] += misses
    if wins or misses:
        counts["streak"] = 0 if wins else counts["streak"] + 1


def _scripts(directory, task, cursor):
    raw = read_regular(directory / "ledger.jsonl")
    if (not task["ledger"] or task["ledger"]["chain"] != "intact"
            or sha256(raw) != cursor["ledger.jsonl"]):
        raise ValueError("unverified ledger")
    entries = (json.loads(line) for line in raw.split(b"\n") if line.strip())
    return {e["data"]["key"] for e in entries if e["kind"] == "lesson" and e["data"].get("kind") == "script"}


def _window(home, state):
    # Reuse the retrospective's verified cursors. Read at most ten task and
    # ledger pairs, even when the user has configured a different report size.
    index = json.loads(read_regular(home.retro / "index.json", 16 * 1024 * 1024))
    tasks = sorted((t for t in index["facts"].values()
                    if t["readable"] and t["status"] == "closed" and t["id"] not in state["fixtures"]),
                   key=lambda t: (_number(t["closed"]), t["id"]))[-DEFAULT_WINDOW:]
    counts = Counter(tasks=len(tasks))
    hits, prevented, scripts = defaultdict(list), defaultdict(list), set()
    for task in tasks:
        task_id = check_task_id(task["id"])
        directory = home.supervision(task_id)
        cursor = index["cursors"][task_id]
        raw = read_regular(directory / "task.json")
        if sha256(raw) != cursor["task.json"]:
            raise ValueError("task changed")
        data = json.loads(raw)
        if data["id"] != task_id or data["status"] != "closed":
            raise ValueError("invalid task")
        started = any(record["started"] is not None for record in data["rounds"])
        counts["started"] += started
        try:
            scripts.update(_scripts(directory, task, cursor))
        except INVALID:
            counts["missing_ledgers"] += 1
            if started:
                counts["missing_started_ledgers"] += 1
                counts["streak"] = 0
            continue
        _observe(data, counts, hits, prevented)

    counts["repeated"] = sum(len({task for _, task in events}) > 1 for events in hits.values())
    first = {key: min(times) for key, times in prevented.items()}
    counts["relapses"] = sum(at > first[key] for key in first for at, _ in hits[key])
    counts["scripts"] = len(scripts)
    counts["unverified"] = counts["applicable"] - counts["avoided"] - counts["misses"]
    counts["lost_seconds"] = _number(counts["lost_seconds"]) or None
    return counts


def compounding(home: Home) -> dict:
    """Aggregate counts only. Never publish task names, raw errors, notes or lesson keys."""
    try:
        state = json.loads(read_regular(home.retro / "state.json"))
        if state["pending"] is not None:
            return dict(level="unknown", reason="pending", summary="Retrospective refresh pending",
                        details=[], metrics={})
        c = _window(home, state)
    except INVALID:
        return dict(level="unknown", reason="unavailable", summary="No current retrospective",
                    details=[], metrics={})

    if c["streak"] >= 2:
        level, reason, summary = "warning", "misses", f'No confirmed benefit in {c["streak"]} recent eligible tasks'
    elif c["relapses"]:
        level, reason, summary = "warning", "relapse", "A previously avoided obstacle returned"
    elif c["repeated"]:
        level, reason, summary = "warning", "repeated", "Obstacles repeated across tasks"
    # An unstarted task cannot hide a missed benefit. Still report every missing ledger.
    elif c["benefited"] and not c["missing_started_ledgers"]:
        level, reason = "ok", ""
        summary = f'Confirmed benefit in {c["benefited"]} of {c["started"]} started tasks'
    elif c["applicable"] or c["missing_ledgers"]:
        level, reason, summary = "unknown", "incomplete", "Insufficient evidence of recent benefit"
    else:
        level, reason, summary = "unknown", "no_sample", "No applicable situations observed"

    details = [f'Closed {c["tasks"]} · started {c["started"]} · benefited {c["benefited"]}']
    if c["applicable"]:
        details.extend([
            f'Prompt coverage {c["covered"]}/{c["applicable"]} · uncovered hits {c["uncovered_hits"]}',
            f'Confirmed avoidances {c["avoided"]} · misses {c["misses"]} · unverified {c["unverified"]}',
        ])
    details.append(f'Repeated obstacles {c["repeated"]} · relapses {c["relapses"]}')
    details.append(f'Script candidates recorded {c["scripts"]} · unverified ledgers {c["missing_ledgers"]}')
    if c["lost_seconds"]:
        details.append(f'{c["lost_seconds"]:g}s recorded obstacle cost')
    metrics = {key: c[key] for key in ("tasks", "started", "benefited", "applicable", "covered", "avoided",
                                      "misses", "uncovered_hits", "streak", "repeated", "relapses", "scripts",
                                      "missing_ledgers", "missing_started_ledgers", "unverified", "lost_seconds")}
    return dict(level=level, reason=reason, summary=summary, details=details,
                metrics=dict(metrics, saved_seconds=None))
