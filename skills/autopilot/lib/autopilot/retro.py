"""The cross-task retrospective: a sliding window over the latest closed tasks.

    supervisor/retro/state.json       scopes, fixtures, the queued update, the synthesis state
    supervisor/retro/index.json       per task: its source cursors and the facts read from them
    supervisor/retro/analysis.json    the supervisor's synthesis, when there is one
    supervisor/retro/<scope>/         index.html (latest), facts.json, history.jsonl and one
                                      <UTC time>-<digest>.html.gz per state the report has shown

Three things are kept apart on purpose.

- **Facts** are computed from each task's own records (``task.json``, the
  ledger, ``analysis.json``, the report) and cached in the index under a
  cursor: a hash per source.  A source that changes, appears or disappears
  moves its cursor, and only then are that task's facts read again, so an
  update that was missed is repaired by comparing cursors, with no timer.
  What cannot be read is recorded as unknown, never as zero.
- **A scope** is a named window: the latest N closed tasks, optionally of one
  repository, ordered by closure time and then by task id.  It governs what a
  report presents.  It does not decide what is kept: relapses and unresolved
  actions are collected over the whole history, and what may be archived is
  decided for all scopes together (``cold``).
- **The synthesis** is the supervisor's, and is only ever asked for: a repeated
  or relapsed obstacle, or lesson evidence that newly qualifies, sets
  ``synthesis needed`` until an analysis covers that evidence.  Unchanged
  evidence asks for nothing again.
"""
from __future__ import annotations

import gzip
import json
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set

from .archive import STALE_SCRATCH, Archive, ArchiveError, Reader, sha256, sweep_scratch, write_atomic
from .evaluation import evidence
from .evaluation_metrics import compare
from .home import Home
from .ledger import RECOVERY, Ledger, iso
from .playbook import LessonBook
from .report import INTERVENTIONS, LEVERAGE, Analysis
from .task import AVOIDED, CLEAR, HITS, OUTCOMES, STATUSES, check_task_id

DEFAULT_SCOPE, DEFAULT_WINDOW = "all", 10
SOURCES = ("task.json", "ledger.jsonl", "ledger.head", "analysis.json", "reports/index.html")
EVIDENCE = "evidence/"
EXPOSED, UNKNOWN = "exposed", "unknown"
RESOLVED = ("promoted",)
SUPERVISOR = "supervisor"
ORIGINS = (SUPERVISOR, "inner", "environment")
Render = Callable[[Dict[str, Any], Dict[str, Any], List[str], str], str]


def _dump(value: Any, indent: Optional[int] = 1) -> bytes:
    return (json.dumps(value, sort_keys=True, ensure_ascii=False, indent=indent) + "\n").encode("utf-8")


def english(text: Any) -> str:
    """The English wording of a text that may be given per language."""
    if isinstance(text, dict):
        return str(text.get("en") or next(iter(text.values()), ""))
    return str(text or "")


def _task_facts(data: Dict[str, Any]) -> Dict[str, Any]:
    rounds = data["rounds"]
    started = rounds[0]["started"] if rounds else data["created"]
    obstacles = {}
    for item in data["obstacles"]:
        sightings = item["sightings"]
        hits = [s for s in sightings if s["status"] in HITS]
        seen = {s["status"] for s in sightings}
        obstacles[item["key"]] = {
            "title": item["title"], "scope": item["scope"], "origin": item.get("origin", ""),
            "status": next((status for status in STATUSES if status in seen), CLEAR),
            "hits": len(hits), "costed": sum(1 for s in hits if s["cost"]),
            "cost": sum(s["cost"] for s in hits),
            "sightings": [{"status": s["status"], "at": s["at"], "revision": s.get("revision", "")}
                          for s in sightings]}
    applied = {key: snapshot["revision"] for number in sorted(data["applied"], key=int)
               for key, snapshot in data["applied"][number].items()}
    # The same per round: a later round may carry another revision of a lesson, and a
    # situation observed in one round says nothing about the revision of another.
    lessons = [{"round": int(number),
                "applied": {key: snapshot["revision"]
                            for key, snapshot in data["applied"].get(number, {}).items()},
                "applicable": sorted(data["applicable"].get(number, []))}
               for number in sorted(set(data["applied"]) | set(data["applicable"]), key=int)]
    closed = data["closed"]
    return {"readable": True, "title": data["title"], "status": data["status"],
            "outcome": data["outcome"], "created": data["created"], "closed": closed,
            "duration": round(closed - started, 3) if closed else None, "rounds": len(rounds),
            "agent": data["agent"], "model": data["model"], "effort": data.get("effort", ""),
            "repos": [repo["slug"] for repo in data["repos"]], "obstacles": obstacles,
            "applied": applied, "lessons": lessons,
            "applicable": sorted({key for keys in data["applicable"].values() for key in keys})}


def _totals(tasks: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """What a set of closed tasks adds up to.  A figure no task could supply is ``None``."""
    ledgers = [task["ledger"] for task in tasks if task["ledger"]]
    items = [item for task in tasks for item in task["obstacles"].values()]
    return {
        "tasks": len(tasks),
        "outcomes": {outcome: sum(1 for task in tasks if task["outcome"] == outcome)
                     for outcome in OUTCOMES},
        "rounds": sum(task["rounds"] for task in tasks),
        "duration": sum(task["duration"] for task in tasks),
        "obstacles_hit": sum(1 for item in items if item["hits"]),
        "hits": sum(item["hits"] for item in items),
        "costed_hits": sum(item["costed"] for item in items),
        "cost": sum(item["cost"] for item in items),
        "avoided": sum(1 for item in items if item["status"] == AVOIDED),
        "ledgers": len(ledgers),
        "entries": sum(ledger["entries"] for ledger in ledgers) if ledgers else None,
        "interventions": sum(ledger["interventions"] for ledger in ledgers) if ledgers else None,
        "broken_chains": sum(1 for ledger in ledgers if ledger["chain"] != "intact"),
        "analyses": sum(1 for task in tasks if task["analysis"]),
        "reports": sum(1 for task in tasks if task["report"]),
    }


def _relapses(pool: Sequence[Dict[str, Any]], window: Set[str]) -> List[Dict[str, Any]]:
    """Every hit of an obstacle after it was first avoided, over the whole history given."""
    events = sorted((sighting["at"], task["id"], key, sighting["status"], sighting["revision"])
                    for task in pool for key, item in task["obstacles"].items()
                    for sighting in item["sightings"])
    avoided: Set[str] = set()
    found = []
    for at, task_id, key, status, revision in events:
        if status == AVOIDED:
            avoided.add(key)
        elif key in avoided:
            found.append({"key": key, "task": task_id, "at": at, "revision": revision,
                          "in_window": task_id in window})
    return found


def _revisions(window: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Per lesson revision, what each task of the window says about it.

    ``exposed``: the obstacle was hit under this revision, or its situation
    was observed without an avoidance being credited.  ``avoided``: an
    avoidance was recorded.  ``clear`` (not encountered): the revision was in
    the prompt and nothing was observed, which says nothing about the lesson
    and is never counted as avoided.
    """
    rows: Dict[Any, Dict[str, List[str]]] = {}
    for task in window:
        rounds = task.get("lessons")
        if rounds is None:  # facts read before rounds were kept apart: one revision per lesson
            rounds = [{"applied": task["applied"], "applicable": task["applicable"]}]
        applicable = {(key, revision) for entry in rounds for key, revision in entry["applied"].items()
                      if key in entry["applicable"]}
        pairs = {pair for entry in rounds for pair in entry["applied"].items()}
        pairs |= {(key, sighting["revision"]) for key, item in task["obstacles"].items()
                  for sighting in item["sightings"] if sighting["revision"]}
        for key, revision in sorted(pairs):
            seen = {sighting["status"]
                    for sighting in task["obstacles"].get(key, {}).get("sightings", [])
                    if sighting["revision"] == revision}
            row = rows.setdefault((key, revision), {EXPOSED: [], AVOIDED: [], CLEAR: [], "hit": []})
            if seen & set(HITS):
                row[EXPOSED].append(task["id"])
                row["hit"].append(task["id"])
            elif AVOIDED in seen:
                row[AVOIDED].append(task["id"])
            elif (key, revision) in applicable:
                row[EXPOSED].append(task["id"])
            else:
                row[CLEAR].append(task["id"])
    return [dict(row, key=key, revision=revision) for (key, revision), row in sorted(rows.items())]


def _actions(pool: Sequence[Dict[str, Any]], window: Set[str]) -> List[Dict[str, Any]]:
    """Unresolved plans from the tasks' own analyses, over the whole history given.

    The same plan restated by a later task is one action, and the later task's
    word on its status counts.  Ranked by the leverage recorded with it.
    """
    found: Dict[str, Dict[str, Any]] = {}
    for task in pool:
        for plan in (task["analysis"] or {"plans": []})["plans"]:
            action = found.setdefault(english(plan["title"]), {"tasks": []})
            action.update(plan, task=task["id"])
            action["tasks"].append(task["id"])
    unresolved = [dict(action, in_window=action["task"] in window)
                  for action in found.values() if action["status"] not in RESOLVED]
    return sorted(unresolved, key=lambda action: (
        LEVERAGE.index(action["leverage"]) if action["leverage"] in LEVERAGE else len(LEVERAGE),
        not action["in_window"], english(action["title"])))


class Retro:
    def __init__(self, home: Home, clock: Callable[[], float], archive: Archive,
                 lessons: LessonBook, *, snapshot_only: bool = False):
        self.home = home
        self.clock = clock
        self.archive = archive
        self.lessons = lessons
        self.root = home.retro
        self.state_path = self.root / "state.json"
        self.index_path = self.root / "index.json"
        self.analysis_path = self.root / "analysis.json"
        self.state: Dict[str, Any] = (None if snapshot_only else self._read(self.state_path)) or {
            "version": 1, "keep": DEFAULT_WINDOW, "fixtures": [], "pending": None,
            "scopes": {DEFAULT_SCOPE: {"window": DEFAULT_WINDOW, "repo": "", "languages": []}},
            "synthesis": {"needed": False, "id": "", "reasons": [], "covered": [], "since": ""}}
        self.index: Dict[str, Any] = (None if snapshot_only else self._read(self.index_path)) or {
            "cursors": {}, "facts": {}}

    @staticmethod
    def _read(path: Path) -> Any:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def save(self) -> None:
        write_atomic(self.state_path, _dump(self.state))
        write_atomic(self.index_path, _dump(self.index, indent=None))

    # -- configuration -----------------------------------------------------

    def scope(self, name: str, window: Optional[int] = None, repo: Optional[str] = None,
              languages: Sequence[str] = (), drop: bool = False) -> Dict[str, Any]:
        """Define, change or drop a named scope.  Only what is given changes."""
        check_task_id(name)
        scopes = self.state["scopes"]
        if drop:
            if name == DEFAULT_SCOPE or name not in scopes:
                raise ValueError("no scope %r to drop (the scope %r always exists)"
                                 % (name, DEFAULT_SCOPE))
            return scopes.pop(name)
        scope = scopes.setdefault(name, {"window": DEFAULT_WINDOW, "repo": "", "languages": []})
        if window is not None:
            if window < 1:
                raise ValueError("a window holds at least one task")
            scope["window"] = window
        if repo is not None:
            scope["repo"] = repo
        scope["languages"] = sorted(set(scope["languages"]) | set(languages))
        return scope

    def fixture(self, task_ids: Sequence[str], remove: bool = False) -> List[str]:
        """Name disposable test fixtures: tasks no window ever counts."""
        unknown = sorted(set(task_ids) - set(self.home.task_ids()))
        if unknown:
            raise KeyError("unknown task %r" % unknown[0])
        current = set(self.state["fixtures"])
        self.state["fixtures"] = sorted(current - set(task_ids) if remove else current | set(task_ids))
        return self.state["fixtures"]

    def keep(self, count: int) -> None:
        """How many of the latest closed tasks stay raw whatever the scopes say."""
        if count < 1:
            raise ValueError("at least one closed task stays raw")
        self.state["keep"] = count

    def queue(self, reason: str, task_id: str, rollover: bool) -> None:
        """Put an update on record before it is attempted, so one that is cut short is resumed."""
        self.state["pending"] = {"reason": reason, "task": task_id, "rollover": rollover,
                                 "at": iso(self.clock())}
        write_atomic(self.state_path, _dump(self.state))

    # -- facts and cursors -------------------------------------------------

    def cursor(self, task_id: str, entries: Dict[str, Dict[str, Any]]) -> Dict[str, Optional[str]]:
        """One hash per source of a task, raw or archived (``entries``: the archive's
        manifest); ``None`` for a source that is absent."""
        root = self.home.supervision(task_id)
        receipt = self.archive.expiry(task_id)
        if receipt is not None:
            return {"expiry": sha256(_dump(receipt))}
        entry = entries.get(task_id, {"files": {}, "archive": ""})
        hashes = {name: meta["sha256"] for name, meta in entry["files"].items()}
        found: Dict[str, Optional[str]] = {}
        for name in SOURCES:
            path = root / name
            found[name] = sha256(path.read_bytes()) if path.exists() else hashes.get(name)
        evidence = {name: digest for name, digest in hashes.items() if name.startswith(EVIDENCE)}
        evidence.update({path.relative_to(root).as_posix(): sha256(path.read_bytes())
                         for path in (root / EVIDENCE).rglob("*") if path.is_file()})
        found["evidence"] = sha256(_dump(evidence))
        # The manifest says what an archive should hold; this says what is on disk now.
        packed = self.archive.root / entry["archive"]
        found["archive"] = (sha256(packed.read_bytes()) if packed.is_file() else "missing") \
            if entry["archive"] else ""
        return found

    def facts(self, task_id: str, cursor: Dict[str, Optional[str]], *,
              snapshot: Optional[Reader] = None) -> Dict[str, Any]:
        """What one task's records say, read where they are: raw, or from its archive in memory."""
        root = self.home.supervision(task_id)
        if snapshot is None:
            receipt = self.archive.expiry(task_id)
            if receipt is not None:
                return receipt["facts"]
        cold = snapshot if snapshot is not None else self.archive.cold(task_id)
        problems: List[str] = []

        def load(name: str) -> Any:
            try:
                path = root / name
                raw = path.read_bytes() if path.exists() else (cold(name) if cold else None)
                return None if raw is None else json.loads(raw.decode("utf-8"))
            except (ValueError, ArchiveError) as error:
                problems.append("%s: %s cannot be read (%s)" % (task_id, name, error))
                return None

        try:
            found = _task_facts(load("task.json"))
        except (KeyError, TypeError, AttributeError):
            problems.append("%s: task.json does not describe a task: everything about it is "
                            "unknown" % task_id)
            return {"id": task_id, "readable": False, "problems": problems}
        found["id"] = task_id
        found["report"] = cursor["reports/index.html"] is not None
        found["ledger"] = None
        found["evaluation"] = {}
        ledger = Ledger(root, self.clock, cold=cold)
        try:
            entries = ledger.entries()
            chain = ledger.verify() if entries else ["ledger.jsonl is missing or empty"]
            if cursor.get("archive"):
                chain.extend(self.archive.conflict_problems(task_id, self.archive.entry(task_id)))
            problems.extend("%s: %s" % (task_id, problem) for problem in chain)
            if entries:
                found["ledger"] = {
                    "entries": len(entries), "chain": "broken" if chain else "intact",
                    "tip": entries[-1]["hash"][:16],
                    "interventions": sum(1 for entry in entries if entry["kind"] in INTERVENTIONS),
                    "recoveries": sum(1 for entry in entries if entry["kind"] == RECOVERY)}
                if not chain:
                    found["evaluation"] = evidence(entries)
        except (ValueError, KeyError, TypeError, ArchiveError) as error:
            problems.append("%s: the ledger cannot be read (%s)" % (task_id, error))
        analysis = load("analysis.json")
        found["analysis"] = None
        if isinstance(analysis, dict):
            found["analysis"] = {"verdict": str(analysis.get("verdict", "")), "plans": [
                {"title": plan.get("title", ""), "leverage": plan.get("leverage", ""),
                 "status": plan.get("status", "proposed"), "owner": plan.get("owner", ""),
                 "verify": plan.get("verify", ""), "obstacles": list(plan.get("obstacles") or [])}
                for plan in Analysis(analysis).plans]}
        found["problems"] = problems
        return found

    def reconcile(self, rebuild: bool = False) -> List[str]:
        """Bring the index up to date from the cursors; returns what had moved."""
        moved = []
        cursors, facts = self.index["cursors"], self.index["facts"]
        task_ids = self.home.task_ids()
        entries = self.archive.entries()
        for task_id in task_ids:
            cursor = self.cursor(task_id, entries)
            before = cursors.get(task_id, {})
            known = facts.get(task_id, {})
            # Read older indexes once. Expiry receipts are immutable.
            outdated = (known.get("readable") and "expiry" not in cursor
                        and not {"lessons", "evaluation"} <= known.keys())
            if rebuild or outdated or cursor != before:
                facts[task_id] = self.facts(task_id, cursor)
                cursors[task_id] = cursor
                moved.append("%s: %s" % (task_id, ", ".join(
                    name for name in cursor if (cursor[name] or "") != (before.get(name) or ""))
                    or "read again"))
        for task_id in sorted(set(cursors) - set(task_ids)):
            del cursors[task_id], facts[task_id]
            moved.append("%s: gone" % task_id)
        return moved

    # -- the window --------------------------------------------------------

    def closed(self, repo: str = "", fixtures: bool = False) -> List[Dict[str, Any]]:
        """Closed tasks in window order: by closure time, the task id breaking a tie."""
        excluded = set() if fixtures else set(self.state["fixtures"])
        pool = [task for task in self.index["facts"].values()
                if task["readable"] and task["status"] == "closed" and task["id"] not in excluded
                and (not repo or repo in task["repos"])]
        return sorted(pool, key=lambda task: (task["closed"], task["id"]))

    def cold(self) -> List[str]:
        """The closed tasks whose raw records may be archived.

        Decided for all reports together, never by one of them: a task stays
        raw while it is among the latest ``keep`` closed tasks or inside the
        window of any scope.  Running tasks and tasks that cannot be read are
        never in this list.
        """
        closed = self.closed(fixtures=True)
        hot = {task["id"] for task in closed[-self.state["keep"]:]}
        for scope in self.state["scopes"].values():
            hot |= {task["id"] for task in self.closed(scope["repo"])[-scope["window"]:]}
        return [task["id"] for task in closed if task["id"] not in hot]

    def summarize(self, name: str) -> Dict[str, Any]:
        """Everything a report of one scope states as fact.  Deterministic: no clock."""
        scope = self.state["scopes"][name]
        size, repo = scope["window"], scope["repo"]
        facts = self.index["facts"]
        pool = self.closed(repo)
        window, earlier = pool[-size:], pool[:-size]
        baseline = earlier[-size:]
        ids = {task["id"] for task in window}
        archived = self.archive.entries()
        titles = {key: item["title"] for task in window for key, item in task["obstacles"].items()}

        def hit_in(key: str, tasks: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
            return [task["obstacles"][key] for task in tasks
                    if task["obstacles"].get(key, {}).get("hits")]

        order = sorted(titles, key=lambda key: (-len(hit_in(key, window)), key))
        items = [item for task in window for item in task["obstacles"].values() if item["hits"]]
        unreadable = sorted(task["id"] for task in facts.values() if not task["readable"])
        shown = window + baseline + [task for task in facts.values() if not task["readable"]]
        return {
            "scope": {"name": name, "window": size, "repo": repo},
            "sample": len(window), "closed": len(pool),
            "cutoff": {"from": window[0]["closed"], "to": window[-1]["closed"],
                       "last": window[-1]["id"]} if window else None,
            "fixtures": len(self.closed(repo, fixtures=True)) - len(pool),
            "running": sorted([task["id"], task["title"]] for task in facts.values()
                              if task["readable"] and task["status"] != "closed"),
            "unknown": unreadable,
            "tasks": [{
                "id": task["id"], "title": task["title"], "outcome": task["outcome"],
                "closed": task["closed"], "rounds": task["rounds"], "duration": task["duration"],
                "agent": task["agent"], "model": task["model"], "effort": task["effort"],
                "hits": sum(item["hits"] for item in task["obstacles"].values()),
                "cost": sum(item["cost"] for item in task["obstacles"].values()),
                "ledger": task["ledger"], "analysis": bool(task["analysis"]),
                "report": task["report"],
                "archive": ("" if task["ledger"] and task["ledger"]["chain"] == "expired"
                            else archived.get(task["id"], {"archive": ""})["archive"])}
                for task in window],
            "totals": _totals(window),
            "evaluation": compare(window, baseline),
            "matrix": [{"key": key, "title": titles[key],
                        "cells": [task["obstacles"].get(key, {}).get("status", CLEAR)
                                  for task in window]} for key in order],
            "repeated": [{"key": key, "title": titles[key],
                          "tasks": [task["id"] for task in window
                                    if task["obstacles"].get(key, {}).get("hits")],
                          "hits": sum(item["hits"] for item in hit_in(key, window)),
                          "costed": sum(item["costed"] for item in hit_in(key, window)),
                          "cost": sum(item["cost"] for item in hit_in(key, window)),
                          "history": len(hit_in(key, pool))}
                         for key in order if len(hit_in(key, window)) > 1],
            "relapses": _relapses(pool, ids),
            "revisions": _revisions(window),
            "unattributed": sum(1 for task in window for item in task["obstacles"].values()
                                for sighting in item["sightings"] if not sighting["revision"]),
            "origins": {"recorded": sum(1 for item in items if item["origin"]), "of": len(items),
                        "supervisor": [
                            {"task": task["id"], "key": key, "title": item["title"],
                             "hits": item["hits"], "costed": item["costed"], "cost": item["cost"]}
                            for task in window for key, item in sorted(task["obstacles"].items())
                            if item["hits"] and item["origin"] == SUPERVISOR]},
            "baseline": {"tasks": [task["id"] for task in baseline],
                         "totals": _totals(baseline) if baseline else None},
            "actions": _actions(pool, ids),
            "warnings": [problem for task in shown for problem in task["problems"]]
            + self.archive.problems(),
        }

    # -- the synthesis -----------------------------------------------------

    def signals(self) -> List[str]:
        """The evidence a synthesis has to account for, over the whole history."""
        pool = self.closed()
        found = ["relapsed:%s:%s" % (relapse["key"], relapse["task"])
                 for relapse in _relapses(pool, set())]
        for key in {key for task in pool for key in task["obstacles"]}:
            hit = sum(1 for task in pool if task["obstacles"].get(key, {}).get("hits"))
            if hit > 1:
                found.append("repeated:%s:%d" % (key, hit))
        try:
            found += ["validated:%s:%s" % (entry.id, self.lessons.revision(entry.id))
                      for entry in self.lessons.candidates.entries()
                      if self.lessons.verdict(entry.id).validated]
        except (ValueError, KeyError):
            pass  # a task.json that cannot be read: already among the warnings, and no evidence
        return sorted(set(found))

    def _synthesis(self, analysis: Dict[str, Any]) -> Dict[str, Any]:
        """Needed while there is evidence no analysis covers; the same evidence asks once."""
        before = self.state["synthesis"]
        signals = self.signals()
        token = sha256("\n".join(signals).encode("utf-8"))[:12] if signals else ""
        covered = signals if str(analysis.get("covers", "")) == token else before["covered"]
        reasons = [signal for signal in signals if signal not in covered]
        return {"needed": bool(reasons), "id": token, "reasons": reasons, "covered": covered,
                "since": before["since"] if before["id"] == token else iso(self.clock())}

    # -- rolling over ------------------------------------------------------

    def measure(self) -> int:
        """Bytes under the supervisor's directory: raw records, archives and indexes alike."""
        return sum(path.stat().st_size for path in self.home.supervisor.rglob("*")
                   if path.is_file())

    def rollover(self) -> Dict[str, Any]:
        """Archive what left every window.  One task failing does not stop the others."""
        done, failed, kept = [], [], []
        for task_id in self.cold():
            if self.archive.expiry(task_id) is not None:
                continue
            task = self.index["facts"][task_id]
            meta = {key: task[key] for key in ("title", "outcome", "created", "closed", "repos",
                                               "agent", "model", "effort", "ledger")}
            try:
                result = self.archive.store(task_id, meta)
            except (ArchiveError, OSError) as error:
                failed.append("%s: %s" % (task_id, error))
                continue
            if result["action"] != "unchanged":
                done.append("%s: %s" % (task_id, result["action"]))
            kept += ["%s/%s" % (task_id, name) for name in result["kept"]]
            # The same records, now read from the archive: the cursor follows them there.
            self.index["cursors"][task_id] = self.cursor(task_id, self.archive.entries())
        return {"archived": done, "failed": failed, "kept": kept}

    def archivable(self) -> List[str]:
        """The tasks of ``cold`` that still have raw records to archive."""
        return [task_id for task_id in self.cold()
                if self.archive.expiry(task_id) is None and self.archive.cold_files(task_id)]

    def refresh(self, render: Render, languages: Sequence[str] = (), version: str = "",
                rollover: bool = False, rebuild: bool = False) -> Dict[str, Any]:
        """Reconcile, optionally roll over, and render every scope whose input changed.

        Nothing is written for a scope whose facts, analysis and languages are
        what they were at its last snapshot, so running this again is free.
        """
        before = self.measure()
        repaired = self.archive.recover() if self.archive.root.exists() else []
        repaired += sweep_scratch(self.root, STALE_SCRATCH, self.clock())
        moved = self.reconcile(rebuild)
        rolled = self.rollover() if rollover else {"archived": [], "failed": [], "kept": []}
        for task in self.closed(fixtures=True):  # the address every report links a task by
            self.archive.locate(task["id"])
        analysis = self._read(self.analysis_path) or {}
        self.state["synthesis"] = self._synthesis(analysis)
        now = self.clock()
        rendered = []
        for name, scope in sorted(self.state["scopes"].items()):
            codes = ["en"] + sorted((set(languages) | set(scope["languages"])) - {"en"})
            summary = dict(self.summarize(name), failed=rolled["failed"], synthesis={
                key: self.state["synthesis"][key] for key in ("needed", "id", "reasons", "since")})
            summary["analysis_current"] = analysis.get("covers", "") == summary["synthesis"]["id"]
            digest = sha256(_dump({"summary": summary, "analysis": analysis, "languages": codes,
                                   "version": version}))
            directory = self.root / name
            history = directory / "history.jsonl"
            rows = history.read_bytes() if history.exists() else b""
            last = json.loads(rows.splitlines()[-1]) if rows else {"digest": ""}
            published = last["digest"] == digest
            if not published:
                stamp = datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                last = {"at": iso(now), "digest": digest, "sample": summary["sample"],
                        "snapshot": "%s-%s.html.gz" % (stamp, digest[:8]),
                        "window": [task["id"] for task in summary["tasks"]]}
                rows += json.dumps(last, sort_keys=True).encode("utf-8") + b"\n"
            snapshot = directory / last["snapshot"]  # beside index.html: its links hold as it lies
            # The history row is the commit: it fixes the snapshot's name and time, and the
            # snapshot is the committed content.  Whatever a run cut short left behind, the
            # latest entry is published again from that content and compared byte for byte
            # (never taken for current because a file exists); unchanged input rewrites
            # nothing and adds no row.
            try:
                html = gzip.decompress(snapshot.read_bytes()) if published else b""
            except (OSError, EOFError, zlib.error):
                html = b""
            html = html or render(summary, analysis, codes, last["at"]).encode("utf-8")
            wrote = [write_atomic(history, rows),
                     write_atomic(snapshot, gzip.compress(html, mtime=0)),
                     write_atomic(directory / "facts.json", _dump(summary, indent=None)),
                     write_atomic(directory / "index.html", html)]
            if any(wrote):
                rendered.append(name)
        self.state["pending"] = None
        self.save()
        return dict(rolled, moved=moved, rendered=rendered, repaired=repaired, before=before,
                    after=self.measure(),
                    synthesis=self.state["synthesis"])
