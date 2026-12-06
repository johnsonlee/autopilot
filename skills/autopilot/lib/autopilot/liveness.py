"""Where a task stands now, told apart from what its session was last seen doing.

Two different things used to be shown as one.  Whether a session is alive is a
fact about this moment, and only the terminal multiplexer knows it: it is asked
each time a listing, a console frame or a report is produced, never remembered.
What the session was doing (``active``, ``quiet``, ``exited``) is an
observation, true when a supervisor last looked: it is history, and is shown
as "last seen" with its age or not at all.

``Standing`` is the one answer `status`, the console, the report's header and
the preflight all give, so they agree:

=============  ==============================================================
``running``    the task is open and its session has a live pane
``ended``      the task is open and its session is gone, or its command has
               exited: the work stopped and nobody ran `autopilot stop`
``unknown``    the task is open and tmux could not say (missing, an error, a
               timeout): neither alive nor ended is claimed
``not launched``  the task is open and never had a session
``closed``     the task has an outcome; no execution state is shown for it
=============  ==============================================================

Nothing here changes anything: no session is stopped, no task closed and no
ledger written.  It only reports.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional

from .ledger import iso
from .task import Task
from .tmux import ENDED, KEPT, RUNNING, UNKNOWN, Census

NOT_LAUNCHED, CLOSED = "not launched", "closed"
OUTCOME = "achieved|partial|failed"
# Most current first: the order of a console's list, where what has ended must not
# stand among the work in progress.
ORDER = (RUNNING, UNKNOWN, NOT_LAUNCHED, ENDED, CLOSED)


def age(seconds: float) -> str:
    """An age in its two largest units, as a person says it: ``45s``, ``12m``, ``3h 05m``, ``2d 3h``."""
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "%ds" % seconds
    if seconds < 3600:
        return "%dm" % (seconds // 60)
    if seconds < 86400:
        return "%dh %02dm" % (seconds // 3600, seconds % 3600 // 60)
    return "%dd %dh" % (seconds // 86400, seconds % 86400 // 3600)


@dataclass(frozen=True)
class Standing:
    task: str
    status: str  # open | closed, as recorded
    session: str  # the recorded session name, empty when none was ever launched
    liveness: str  # one of ORDER
    detail: str  # why it is unknown, or how the session ended
    seen: str  # the last observed execution state; empty for a closed task or when none
    seen_at: Optional[float]
    outcome: str
    now: float

    @classmethod
    def of(cls, task: Task, census: Census, now: float) -> "Standing":
        data = task.data
        session = data["session"] or ""
        if data["status"] != "open":
            return cls(task.id, data["status"], session, CLOSED, "", "", None, data["outcome"] or "", now)
        liveness, detail = census.state(session) if session else (NOT_LAUNCHED, "")
        seen, seen_at = task.last_seen()
        return cls(task.id, "open", session, liveness, detail, seen, seen_at, "", now)

    @property
    def seen_age(self) -> Optional[float]:
        return None if self.seen_at is None else max(0.0, self.now - self.seen_at)

    @property
    def words(self) -> str:
        """The standing in plain words, for a person who does not know how it is stored."""
        if self.liveness == ENDED:
            return "session ended, not closed"
        if self.liveness == UNKNOWN:
            return "session state unknown (%s)" % self.detail
        if self.liveness == CLOSED:
            return "closed, %s" % (self.outcome or "no outcome recorded")
        return self.liveness

    @property
    def last_seen(self) -> str:
        """``active, 2d 3h ago (2026-12-04T06:25:55Z)``: history, never a present fact."""
        if not self.seen:
            return ""
        if self.seen_at is None:
            return "%s (time not recorded)" % self.seen
        return "%s, %s ago (%s)" % (self.seen, age(self.now - self.seen_at), iso(self.seen_at))

    @property
    def next(self) -> str:
        """What to do about a session that ended without the task being closed."""
        if self.liveness != ENDED:
            return ""
        close = "close it with `autopilot stop %s --outcome %s`" % (self.task, OUTCOME)
        if self.detail == KEPT:
            return "%s (`autopilot peek %s` still shows its last screen)" % (close, self.task)
        return "%s, or relaunch it with `autopilot launch %s -- <cli> <arguments>`" % (close, self.task)

    @property
    def line(self) -> str:
        """One phrase for a row of a list: the standing, then the history that goes with it."""
        if self.liveness == CLOSED:
            return self.outcome or "no outcome recorded"
        words = self.words.upper() if self.liveness == ENDED else self.words
        return words + (" (last seen: %s)" % self.last_seen if self.seen else "")

    def to_dict(self) -> Dict[str, Any]:
        """The same facts for a program: the JSON of `status` and the console's data."""
        facts: Dict[str, Any] = {"task": self.task, "status": self.status, "liveness": self.liveness,
                                 "standing": self.words}
        if self.liveness == CLOSED:
            facts["outcome"] = self.outcome
            return facts
        facts.update(session=self.session, detail=self.detail, next=self.next,
                     last_seen=None if not self.seen else {
                         "state": self.seen, "at": self.seen_at, "age_seconds": self.seen_age})
        return facts
