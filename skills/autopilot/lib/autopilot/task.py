"""A supervised task and the two records it keeps about itself.

``Timeline``  where the time went: phase marks per round.
``Obstacles`` what got in the way: sightings per round, each one of
              ``blocked``, ``inefficient`` or ``avoided``; a round with no
              sighting is ``clear`` (not encountered).
``Task``      the aggregate persisted as ``supervisor/<task-id>/task.json``.
"""
from __future__ import annotations

import copy
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .home import Home
from .messaging import Messaging

BLOCKED, INEFFICIENT, AVOIDED, CLEAR = "blocked", "inefficient", "avoided", "clear"
STATUSES = (BLOCKED, INEFFICIENT, AVOIDED)  # most to least severe
HITS = (BLOCKED, INEFFICIENT)
SCOPES = ("common", "transient")
ACTIVE, QUIET, EXITED = "active", "quiet", "exited"
DEFAULT_ASSISTANTS = 2
ACHIEVED = "achieved"
OUTCOMES = (ACHIEVED, "partial", "failed")

RESOLVED, REOPENED = "resolved", "reopened"

_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


# What the newer look replaces, whoever saved in between.
_LATEST = ("state", "state_at", "last_observation", "reported")
# Lists of records that are only ever added to: what two writers added is all kept.
_APPENDED = ("marks", "obstacles", "sightings", "history")
_GONE = object()


class Conflict(RuntimeError):
    """Two commands changed the same part of a task's record in ways that cannot both be kept."""


def _merged(name: str, base: Any, ours: Any, theirs: Any) -> Any:
    """``ours`` and ``theirs``, both made from ``base``, as one value.

    A part only one side changed is that side's.  Dictionaries are merged key
    by key and lists item by item; what both sides added to a list is kept
    when it is plain values (as a union) or records of an append-only list
    (``_APPENDED``, in time order where they carry a time, and never two
    obstacles of one key).  An observation (``_LATEST``) is the newer one's.
    Anything else both changed differently is a ``Conflict`` named after its part.
    """
    if ours == base or ours == theirs:
        return theirs
    if theirs == base or name in _LATEST:
        return ours
    if isinstance(ours, dict) and isinstance(theirs, dict):
        before = base if isinstance(base, dict) else {}
        found = {}
        for key in list(theirs) + [key for key in ours if key not in theirs]:
            value = _merged(key, before.get(key, _GONE), ours.get(key, _GONE), theirs.get(key, _GONE))
            if value is not _GONE:
                found[key] = value
        return found
    if base is _GONE:
        base = []  # a list both sides began
    if (isinstance(base, list) and isinstance(ours, list) and isinstance(theirs, list)
            and min(len(ours), len(theirs)) >= len(base)):
        head = [_merged(name, *each) for each in zip(base, ours, theirs)]
        mine, other = ours[len(base):], theirs[len(base):]
        if not any(isinstance(item, (dict, list)) for item in mine + other):
            return head + other + [item for item in mine if item not in other]
        keys = [item.get("key") for item in mine + other if isinstance(item, dict) and "key" in item]
        if not (mine and other) or (name in _APPENDED and len(keys) == len(set(keys))):
            timed = all(isinstance(item, dict) and "at" in item for item in mine + other)
            return head + (sorted(other + mine, key=lambda item: item["at"]) if timed else other + mine)
    raise Conflict(name)


def new_task_id(title: str, now: float) -> str:
    stamp = datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%d-%H%M%S")
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:24].strip("-")
    return "%s-%s" % (stamp, slug or "task")


def check_task_id(task_id: str) -> str:
    if not _ID.match(task_id):
        raise ValueError("invalid task id %r: use lowercase letters, digits and hyphens" % task_id)
    return task_id


class Timeline:
    """Phase marks; the time between two marks belongs to the earlier one.

    The supervisor names the semantic phase (``implement``, ``verify`` ...).
    Observation overlays it: time during which the screen stood still
    (waiting for input, idle between rounds, hung) is carved out as
    ``quiet``, and the semantic phase resumes when the agent works again.
    """

    DEFAULT = "working"
    QUIET_PHASE = "quiet"

    def __init__(self, marks: List[Dict[str, Any]]):
        self.marks = marks

    def mark(self, phase: str, at: float, round_no: int, overlay: bool = False) -> None:
        last = self.marks[-1] if self.marks else None
        if last and last["phase"] == phase and last["round"] == round_no:
            return
        at = max(at, last["at"]) if last else at
        self.marks.append({"at": round(at, 3), "round": round_no, "phase": phase,
                           "overlay": overlay})

    def semantic(self, round_no: int) -> str:
        for mark in reversed(self.marks):
            if mark["round"] == round_no and not mark["overlay"]:
                return mark["phase"]
        return self.DEFAULT

    def observe(self, state: str, at: float, round_no: int) -> None:
        if state in (QUIET, EXITED):
            self.mark(self.QUIET_PHASE, at, round_no, overlay=True)
        elif state == ACTIVE:
            self.mark(self.semantic(round_no), at, round_no)

    def durations(self, until: float) -> Dict[int, Dict[str, float]]:
        """Seconds per phase per round, the last mark running to ``until``."""
        totals: Dict[int, Dict[str, float]] = {}
        for index, mark in enumerate(self.marks):
            end = self.marks[index + 1]["at"] if index + 1 < len(self.marks) else until
            spent = max(0.0, end - mark["at"])
            phases = totals.setdefault(mark["round"], {})
            phases[mark["phase"]] = phases.get(mark["phase"], 0.0) + spent
        return totals


class Obstacles:
    """Obstacles keyed by a stable slug that doubles as the lesson id."""

    def __init__(self, items: List[Dict[str, Any]]):
        self.items = items

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        for item in self.items:
            if item["key"] == key:
                return item
        return None

    def sight(self, key: str, status: str, round_no: int, at: float, *, title: str = "",
              scope: str = "", cause: str = "", cost: float = 0.0,
              note: str = "", by: str = "supervisor", revision: str = "") -> Dict[str, Any]:
        if status not in STATUSES:
            raise ValueError("status must be one of %s" % ", ".join(STATUSES))
        if scope and scope not in SCOPES:
            raise ValueError("scope must be one of %s" % ", ".join(SCOPES))
        check_task_id(key)
        item = self.get(key)
        if item is None:
            if not title:
                raise ValueError("first sighting of %r needs a title" % key)
            item = {"key": key, "title": title, "scope": scope or "transient", "cause": cause,
                    "sightings": [], "resolved_at": None}
            self.items.append(item)
        else:
            item["title"] = title or item["title"]
            item["scope"] = scope or item["scope"]
            item["cause"] = cause or item["cause"]
        item["sightings"].append({"round": round_no, "status": status, "at": round(at, 3),
                                  "cost": cost, "cause": cause, "note": note, "by": by, "revision": revision})
        if status in HITS and item["resolved_at"] is not None:
            # A record resolved before transitions were kept still has that one resolution.
            item.setdefault("history", [{"at": item["resolved_at"], "event": RESOLVED}]).append(
                {"at": round(at, 3), "event": REOPENED})
            item["resolved_at"] = None
        return item

    def resolve(self, key: str, at: float) -> Dict[str, Any]:
        """Close the obstacle.  ``resolved_at`` says whether it is closed now; ``history``
        keeps every resolution and every reopening by a later hit, in the order they
        happened, so an obstacle that recurs still shows when it was closed."""
        item = self.get(key)
        if item is None:
            raise KeyError("unknown obstacle %r" % key)
        item["resolved_at"] = round(at, 3)
        item.setdefault("history", []).append({"at": item["resolved_at"], "event": RESOLVED})
        return item

    def dismiss(self, key: str, number: int) -> Dict[str, Any]:
        """Remove a single detector hit from the effective record, retaining the original for audit."""
        item = self.get(key)
        hits = [s for s in (item or {}).get("sightings", [])
                if s["round"] == number and s.get("by") == "detector" and s["status"] in HITS]
        if len(hits) != 1:
            raise ValueError("expected exactly one detector hit for that obstacle and round")
        hit = hits[0]
        item["sightings"].remove(hit)
        if not item["sightings"]:
            self.items.remove(item)
        # Preserve unrelated transitions (including equal timestamps).
        # Move only the reopening caused by this detection to the next
        # genuine hit before its resolution, if there is one.
        history = item.get("history", [])
        for i, move in enumerate(history):
            if move != {"at": hit["at"], "event": REOPENED}:
                continue
            until = history[i + 1]["at"] if i + 1 < len(history) else float("inf")
            remaining = [s["at"] for s in item["sightings"]
                         if s["status"] in HITS and hit["at"] <= s["at"] < until]
            if remaining:
                move["at"] = min(remaining)
            else:
                history.pop(i)
                if i == len(history):
                    item["resolved_at"] = history[-1]["at"]
            break
        return hit

    def cell(self, item: Dict[str, Any], round_no: int) -> str:
        seen = {s["status"] for s in item["sightings"] if s["round"] == round_no}
        for status in STATUSES:
            if status in seen:
                return status
        return CLEAR

    def matrix(self, rounds: List[int]) -> List[Tuple[Dict[str, Any], List[str]]]:
        return [(item, [self.cell(item, number) for number in rounds]) for item in self.items]

    def count(self, round_no: int, statuses: Tuple[str, ...]) -> int:
        return sum(1 for item in self.items if self.cell(item, round_no) in statuses)

    def cost(self) -> float:
        return sum(s["cost"] for item in self.items for s in item["sightings"])

    def open_over_time(self, start: float, end: float) -> List[Tuple[float, int]]:
        """Step series of obstacles still open, from ``start`` to ``end``."""
        events: List[Tuple[float, int]] = []
        for item in self.items:
            hits = [s["at"] for s in item["sightings"] if s["status"] in HITS]
            if not hits:
                continue
            history = item.get("history")
            if history is None:  # a record written before transitions were kept
                history = [] if item["resolved_at"] is None else [
                    {"at": item["resolved_at"], "event": RESOLVED}]
            moves = [(min(hits), True)] + [(move["at"], move["event"] == REOPENED) for move in history]
            opened = False
            # sorted by time alone, here and below: moves of one instant keep their order,
            # so a hit resolved at once opens and then closes, never the reverse
            for at, opens in sorted(moves, key=lambda move: move[0]):
                if opens != opened:
                    opened = opens
                    events.append((at, 1 if opens else -1))
        series, running = [(start, 0)], 0
        for at, delta in sorted(events, key=lambda event: event[0]):
            running += delta
            series.append((at, running))
        series.append((max(end, series[-1][0]), running))
        return series


class Task:
    def __init__(self, home: Home, data: Dict[str, Any]):
        self.home = home
        self.data = data
        self.timeline = Timeline(data["marks"])
        self.obstacles = Obstacles(data["obstacles"])
        self._loaded = copy.deepcopy(data)  # the record as it was when this snapshot was taken

    @classmethod
    def create(cls, home: Home, title: str, now: float, task_id: str = "",
               *, persist: bool = True) -> "Task":
        task_id = check_task_id(task_id or new_task_id(title, now))
        if task_id in home.RESERVED_FOR_CREATION:
            raise ValueError("task id %r is reserved: the supervisor keeps a directory of its own by that name" % task_id)
        if (home.supervision(task_id) / "task.json").exists():
            raise ValueError("task %s already exists" % task_id)
        if Messaging(home).deleted(task_id):
            raise ValueError("task was permanently deleted, use a new task ID")
        data: Dict[str, Any] = {
            "id": task_id, "title": title, "created": round(now, 3), "status": "open",
            "assistant_limit": DEFAULT_ASSISTANTS,
            "agent": "", "model": "", "effort": "", "allow_subagents": False, "goal_command": "", "goal_limit": 0, "attention": "", "reported": "", "session": "", "cwd": "", "state": "",
            "repos": [], "rounds": [], "marks": [], "obstacles": [], "applied": {}, "applicable": {},
            "outcome": "", "closed": None,
        }
        task = cls(home, data)
        home.task_dir(task_id).mkdir(parents=True, exist_ok=True)
        if persist:
            task.save()
        return task

    @classmethod
    def load(cls, home: Home, task_id: str) -> "Task":
        path = home.supervision(check_task_id(task_id)) / "task.json"
        if not path.exists():
            raise KeyError("unknown task %r" % task_id)
        return cls(home, json.loads(path.read_text(encoding="utf-8")))

    def save(self) -> None:
        path = self.dir / "task.json"
        scratch = path.with_suffix(".json.tmp")
        store = Messaging(self.home)
        with store.connect(write=True) as db:  # one writer at a time, from the read to the rename
            self._merge(path)
            store.put_task(db, self.data)
            self.dir.mkdir(parents=True, exist_ok=True)
            scratch.write_text(json.dumps(self.data, indent=2, ensure_ascii=False) + "\n",
                               encoding="utf-8")
            os.replace(scratch, path)
        self._loaded = copy.deepcopy(self.data)

    def _merge(self, path: Path) -> None:
        """Bring in what another process saved since this snapshot was loaded.

        Two commands on one task each load the record, change it and save it (a
        long ``watch`` beside a ``stop``).  Writing the whole snapshot back would
        undo whatever the other saved meanwhile, so a save is a three-way merge
        of the record as loaded, as changed here and as it is on disk now
        (``_merged``).  What cannot be merged raises ``Conflict`` and nothing is
        written.  A task closed meanwhile stays closed, and no mark made here
        is put on its timeline after the closure.  The caller holds the store's
        write lock, so the read, the scheduling record and the rename are one step.
        """
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return
        try:
            saved = json.loads(text)
        except ValueError:
            saved = None
        if not isinstance(saved, dict) or saved.get("id") != self.id:
            # never written over: what is there may be all that is left of the record
            raise Conflict("%s is not a readable record of task %s: nothing was saved and the "
                           "file was left as it is. Restore it, or move it away, then run this "
                           "again" % (path, self.id))
        try:
            merged = _merged("task", self._loaded, self.data, saved)
        except Conflict as conflict:
            raise Conflict("task %s was changed by another command while this one ran, and both "
                           "changed `%s`: nothing was saved by this one. Run it again"
                           % (self.id, conflict)) from None
        if (saved.get("state_at") or 0) > (merged.get("state_at") or 0):
            # the other command looked later than this one: its look is the latest
            merged.update({name: saved[name] for name in _LATEST if name in saved})
        if saved["status"] == "closed" and self._loaded["status"] != "closed":
            merged["marks"] = [mark for mark in merged["marks"]
                               if mark in saved["marks"] or mark["at"] <= saved["closed"]]
        merged = dict(merged)  # the merge may be this very dictionary, emptied next
        self.data.clear()  # in place: callers hold this dictionary
        self.data.update(merged)
        self.timeline.marks = self.data["marks"]
        self.obstacles.items = self.data["obstacles"]

    @property
    def id(self) -> str:
        return self.data["id"]

    @property
    def dir(self) -> Path:
        """The supervisor's directory for this task."""
        return self.home.supervision(self.id)

    @property
    def work_dir(self) -> Path:
        """The inner agent's directory for this task."""
        return self.home.task_dir(self.id)

    @property
    def journal(self) -> Path:
        return self.work_dir / "JOURNAL.md"

    @property
    def author(self) -> str:
        """What does the work in this task, as it is credited: CLI, model and effort."""
        data = self.data
        return "%s (model %s, effort %s)" % (data["agent"], data["model"] or "CLI default",
                                              data["effort"] or "CLI default")

    @property
    def round(self) -> int:
        return len(self.data["rounds"])

    def prompt_path(self, round_no: int) -> Path:
        return self.dir / "prompts" / ("round-%d.md" % round_no)

    @property
    def round_open(self) -> bool:
        """Whether the current round is still waiting for a verified outcome."""
        rounds = self.data["rounds"]
        return bool(rounds) and rounds[-1].get("outcome") is None

    def apply(self, round_no: int, lessons: Dict[str, Dict[str, str]]) -> None:
        """Remember the lessons a round's prompt carried, exactly as they were.

        ``lessons`` maps a lesson id to ``{"revision", "entry"}``: the digest
        and the full text at the moment the prompt was prepared.  The round's
        observations and evidence refer to this snapshot, not to whatever the
        lesson is edited into later.
        """
        self.data["applied"][str(round_no)] = {key: dict(lessons[key]) for key in sorted(lessons)}

    def applied(self, round_no: int) -> Dict[str, Dict[str, str]]:
        return dict(self.data["applied"].get(str(round_no), {}))

    def finish_round(self, outcome: str, at: float) -> None:
        """Record the outcome the supervisor verified for the current round."""
        if outcome not in OUTCOMES:
            raise ValueError("outcome must be one of %s" % ", ".join(OUTCOMES))
        self.data["rounds"][-1].update(outcome=outcome, ended=round(at, 3))

    def saw_applicable(self, round_no: int, lesson_id: str) -> None:
        """Remember that a lesson's situation was observed in a round."""
        seen = self.data["applicable"].setdefault(str(round_no), [])
        if lesson_id not in seen:
            seen.append(lesson_id)

    def applicable(self, round_no: int) -> List[str]:
        return list(self.data["applicable"].get(str(round_no), []))

    def start_round(self, label: str, at: float) -> int:
        rounds = self.data["rounds"]
        if rounds and rounds[-1]["ended"] is None:  # a finished round keeps the time it ended
            rounds[-1]["ended"] = round(at, 3)
        number = len(rounds) + 1
        rounds.append({"n": number, "label": label or "R%d" % number,
                       "started": round(at, 3), "ended": None, "outcome": None})
        self.timeline.mark(Timeline.DEFAULT, at, number)
        return number

    def observe(self, state: str, at: float, seen: Optional[float] = None) -> None:
        """Record what the session was seen doing.  ``at`` is where the state begins on
        the timeline (a screen that stood still did so before it was looked at) and
        ``seen`` the moment of the look itself, ``at`` when not given: the state is a
        thing of the past from then on, and is only ever shown with that time."""
        self.data["state"] = state
        self.data["state_at"] = round(at if seen is None else seen, 3)
        if self.round and self.data["status"] != "closed":  # a closed task's timeline has ended
            self.timeline.observe(state, at, self.round)

    def last_seen(self) -> Tuple[str, Optional[float]]:
        """The last observed execution state and when it was observed; no time for a
        record written before the time was kept and never watched or peeked at."""
        state = self.data["state"]
        at = self.data.get("state_at") or (self.data.get("last_observation") or {}).get("at")
        return state, (at if state else None)

    def close(self, outcome: str, at: float) -> None:
        self.data.update(status="closed", outcome=outcome, closed=round(at, 3))
        if self.data["rounds"] and self.data["rounds"][-1]["ended"] is None:
            self.data["rounds"][-1]["ended"] = round(at, 3)

    def end(self, now: float) -> float:
        """The instant up to which this task's clocks run."""
        return self.data["closed"] or now
