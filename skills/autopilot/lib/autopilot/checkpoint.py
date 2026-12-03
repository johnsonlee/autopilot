"""A review checkpoint: where an inner agent waits for its supervisor.

An agent whose goal is not finished cannot simply stop and wait: a CLI that
holds it to a goal continues the turn each time it tries to end it, so
"waiting" becomes a loop of model turns that say the same thing.  A
checkpoint turns the wait into one blocking command instead.  The inner agent
*enters* a checkpoint and *waits* at it; the supervisor *delivers* one review
to it, which either asks for changes (``revise``) or lets the held-back step
happen (``release``); the wait prints the review and the agent acknowledges
it in its journal.

Everything is a file in the task's own directory, so nothing is typed into
the session and nothing can be interrupted::

    <task directory>/checkpoints/
      <n>.entered.json    written by the inner agent: it waits at checkpoint n
      <n>.review.json     written by the supervisor: the one review of n
      <n>.consumed.json   written by the wait that printed that review

Invariants owned here:

- Each file is published whole or not at all, and never over one that is
  there: a checkpoint is entered once, reviewed once and consumed once.
- A review belongs to the checkpoint it was written for.  It carries that
  checkpoint's id, which does not exist before the checkpoint is entered, so
  a file left behind or prepared early releases nothing.
- A receipt and an acknowledgement prove different things.  The receipt says
  that one wait took the review; it is written before the review is printed,
  so by itself it does not show that anyone read it.  The acknowledgement
  does: it is a journal line by the agent that quotes the review's token,
  which only the review yields.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .ledger import iso

REVISE, RELEASE = "revise", "release"
DECISIONS = (REVISE, RELEASE)
ENTERED, DELIVERED, CONSUMED, ACKNOWLEDGED = "entered", "delivered", "consumed", "acknowledged"
WAITING = "waiting"
WAIT = 540.0  # one wait, under the ten minutes agent CLIs commonly allow a command
POLL = 5.0  # seconds between two looks at the task directory; nothing else is polled
_ENTERED = re.compile(r"(\d+)\.entered\.json")


class CheckpointError(RuntimeError):
    """A checkpoint action that makes no sense in the state the files are in."""


@dataclass(frozen=True)
class Checkpoint:
    number: int
    id: str
    entered_at: float
    note: str
    decision: str = ""  # of its review, empty while there is none
    text: str = ""
    token: str = ""  # identifies the review: the start of its file's SHA-256
    delivered_at: Optional[float] = None
    consumed_at: Optional[float] = None
    ignored: str = ""  # why a file standing where the review belongs is not one

    def acknowledgement(self, journal: str) -> str:
        """The journal line that acknowledges this checkpoint's review, empty when there is none."""
        if not self.token:
            return ""
        found = re.search(r"^.*\bCHECKPOINT\s+%d\s+READ\s+%s\b.*$" % (self.number, self.token),
                          journal, re.M)
        return found.group(0).strip() if found else ""

    def state(self, journal: str) -> str:
        if not self.decision:
            return ENTERED
        if self.consumed_at is None:
            return DELIVERED
        return ACKNOWLEDGED if self.acknowledgement(journal) else CONSUMED

    @property
    def acknowledge_with(self) -> str:
        """What the agent is asked to write once it has read the review."""
        return "CHECKPOINT %d READ %s: <what the review asks of you, in your own words>" % (
            self.number, self.token)

    def line(self, journal: str) -> str:
        parts = ["%d %s" % (self.number, self.state(journal)), "entered %s" % iso(self.entered_at)]
        if self.decision:
            parts.append("%s %s delivered %s" % (self.decision, self.token, iso(self.delivered_at or 0)))
        if self.consumed_at is not None:
            parts.append("consumed %s" % iso(self.consumed_at))
        if self.ignored:
            parts.append("ignored a review file: %s" % self.ignored)
        return "  ".join(parts)


class Checkpoints:
    """The checkpoints of one task, as the files in its directory say."""

    def __init__(self, directory: Path, clock: Callable[[], float],
                 sleep: Callable[[float], None]):
        self.directory = Path(directory)
        self.root = self.directory / "checkpoints"
        self.clock = clock
        self.sleep = sleep

    def journal(self) -> str:
        path = self.directory / "JOURNAL.md"
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def _file(self, number: int, what: str) -> Path:
        return self.root / ("%d.%s.json" % (number, what))

    def _publish(self, path: Path, record: Dict[str, Any]) -> bool:
        """Write ``record`` whole or not at all, and never over a file that is there.

        The text is written beside its place and linked into it: a reader
        sees the finished file or none, and the link fails when the name is
        taken, which is what makes each step happen once.
        """
        self.root.mkdir(parents=True, exist_ok=True)
        handle, scratch = tempfile.mkstemp(dir=str(self.root), prefix=".", suffix=".tmp")
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(record, indent=2, ensure_ascii=False) + "\n")
        try:
            os.link(scratch, path)
        except FileExistsError:
            return False
        finally:
            os.unlink(scratch)
        return True

    def numbers(self) -> List[int]:
        if not self.root.is_dir():
            return []
        found = (_ENTERED.fullmatch(path.name) for path in self.root.iterdir())
        return sorted(int(match.group(1)) for match in found if match)

    def get(self, number: int) -> Checkpoint:
        entered = json.loads(self._file(number, ENTERED).read_text(encoding="utf-8"))
        fields: Dict[str, Any] = {}
        review = self._file(number, "review")
        if review.exists():
            raw = review.read_bytes()
            problem = self._problem(raw, number, entered["id"])
            if problem:
                fields["ignored"] = problem
            else:
                record = json.loads(raw.decode("utf-8"))
                fields.update(decision=record["decision"], text=record["text"],
                              delivered_at=record["at"], token=hashlib.sha256(raw).hexdigest()[:12])
        consumed = self._file(number, CONSUMED)
        if fields.get("decision") and consumed.exists():
            fields["consumed_at"] = json.loads(consumed.read_text(encoding="utf-8"))["at"]
        return Checkpoint(number, entered["id"], entered["at"], entered["note"], **fields)

    @staticmethod
    def _problem(raw: bytes, number: int, ident: str) -> str:
        """Why the file where a review belongs is not this checkpoint's review, or empty."""
        try:
            record = json.loads(raw.decode("utf-8"))
        except ValueError:
            return "it is not a review record"
        if not isinstance(record, dict) or record.get("decision") not in DECISIONS \
                or not isinstance(record.get("text"), str) or not isinstance(record.get("at"), (int, float)):
            return "it is not a review record"
        if (record.get("number"), record.get("id")) != (number, ident):
            return "it was not written for this checkpoint (it names checkpoint %s, id %s)" % (
                record.get("number"), record.get("id"))
        return ""

    def current(self) -> Optional[Checkpoint]:
        numbers = self.numbers()
        return self.get(numbers[-1]) if numbers else None

    def all(self) -> List[Checkpoint]:
        return [self.get(number) for number in self.numbers()]

    # -- the inner agent's two steps --------------------------------------

    def enter(self, note: str) -> Checkpoint:
        """Stand at a checkpoint: the next one, or the one still waiting for its review.

        Entering again before the review was read changes nothing, so an
        agent that repeats the step after an interruption stays where it was.
        """
        current = self.current()
        if current is not None and current.consumed_at is None:
            return current
        number = current.number + 1 if current else 1
        at = round(self.clock(), 3)
        ident = hashlib.sha256(("%d|%r|%s" % (number, at, note)).encode("utf-8")).hexdigest()[:12]
        self._publish(self._file(number, ENTERED), {"number": number, "id": ident, "at": at,
                                                    "note": note})
        return self.get(number)

    def wait(self, timeout: float = WAIT, interval: float = POLL) -> Optional[Checkpoint]:
        """Block until the current checkpoint has its review; ``None`` at the timeout.

        One call is one command for the agent, however long it blocks, and
        all it does meanwhile is look at the task directory every
        ``interval`` seconds.  The review is consumed here, by the one wait
        whose receipt is published: a wait that loses that race, or comes
        later, is told the review was already read and is handed nothing, so
        a review is never returned as new twice.  A timeout changes nothing.
        The receipt is written before the review is printed; a wait that dies
        in between leaves a receipt nobody read, which is why a receipt is
        not an acknowledgement, and why ``again`` exists.
        """
        current = self.current()
        if current is None:
            raise CheckpointError("no checkpoint was entered, so there is nothing to wait for: run "
                                  "`checkpoint enter` first")
        start = self.clock()
        while True:
            current = self.get(current.number)
            if current.consumed_at is not None:
                raise CheckpointError(
                    "checkpoint %d already has its review (%s, read %s): there is nothing new to "
                    "wait for, and this is not a new review. If you have not seen its text, "
                    "`checkpoint review` prints it again. When your work is ready for review "
                    "again, run `checkpoint enter` and then wait" % (
                        current.number, current.decision, iso(current.consumed_at)))
            if current.decision:
                # A receipt that cannot be published was published by another wait first: the
                # review is that wait's, and the next look above says so.
                if self._publish(self._file(current.number, CONSUMED), {
                        "number": current.number, "id": current.id, "token": current.token,
                        "at": round(self.clock(), 3)}):
                    return self.get(current.number)
            else:
                elapsed = self.clock() - start
                if elapsed >= timeout:
                    return None
                self.sleep(min(max(interval, 1.0), timeout - elapsed))

    def again(self) -> Checkpoint:
        """The latest review that was consumed, to be read once more.

        This is the way back for a review whose receipt exists but whose text
        the agent never saw (the wait was killed between the two, or the
        output was lost).  It publishes nothing and changes no state: the
        review stays the one delivery it was.
        """
        consumed = [item for item in self.all() if item.consumed_at is not None]
        if not consumed:
            raise CheckpointError("no review has been read at a checkpoint yet, so there is none "
                                  "to print again: `checkpoint wait` is what receives one")
        return consumed[-1]

    # -- the supervisor's step ----------------------------------------------

    def deliver(self, decision: str, text: str) -> Checkpoint:
        """Give the current checkpoint its one review.

        Refused unless the inner agent stands at a checkpoint that has none:
        a review cannot be prepared for a checkpoint that was not entered,
        and a second one cannot replace the first.  A file that is not this
        checkpoint's review is moved aside, never read as one.
        """
        if decision not in DECISIONS:
            raise ValueError("a review decides %s" % " or ".join(DECISIONS))
        if not text.strip():
            raise CheckpointError("the review is empty: pass its text, or a file that holds it")
        current = self.current()
        if current is None:
            raise CheckpointError("the inner agent has not entered a checkpoint: nothing was "
                                  "delivered. `checkpoint watch` waits until it has")
        if current.decision:
            raise CheckpointError(
                "checkpoint %d already has its review (%s, %s): nothing was delivered. A "
                "checkpoint takes one review; the next one goes to the checkpoint the inner agent "
                "enters next" % (current.number, current.decision,
                                 "not read yet" if current.consumed_at is None else "read"))
        path = self._file(current.number, "review")
        if current.ignored:
            os.replace(path, self._file(current.number, "ignored"))
        if not self._publish(path, {"number": current.number, "id": current.id, "decision": decision,
                                    "at": round(self.clock(), 3), "text": text.strip()}):
            raise CheckpointError(
                "checkpoint %d was given a review by someone else at the same moment: yours was "
                "not delivered. `checkpoint status` shows the one that stands" % current.number)
        return self.get(current.number)
