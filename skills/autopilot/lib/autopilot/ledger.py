"""The supervisor's evidence chain.

An append-only JSON-lines ledger in which every entry carries the hash of the
previous one.  Bulky evidence (pane captures, prompts) is stored beside it
and bound by its SHA-256.

What ``verify`` can and cannot show:

- An edited, reordered or removed entry in the middle breaks the hash links.
- Entries cut off the end leave a valid shorter chain, so the ledger also
  keeps a head record (``ledger.head``: length and last hash).  A ledger that
  disagrees with its head has been truncated or extended behind its back,
  and ``append`` refuses to write to it: the next routine entry would
  otherwise rewrite the head and erase the trace.  ``recover`` continues the
  chain with an entry that states the mismatch.
- Both files live in the same directory.  This is evidence against accidents
  and casual edits, not against someone able to rewrite both.  For that, keep
  an anchor elsewhere: every report prints the chain's tip, and
  ``verify(anchor=...)`` proves that hash is still part of the chain.

Invariant owned here: nothing reaches disk unredacted.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .lock import task_lock
from .redact import Redactor

GENESIS = "0" * 64
RECOVERY = "recovery"


class LedgerMismatch(RuntimeError):
    """The ledger and its head record disagree: entries were cut off or added behind it."""


def display_data(entry: Dict[str, Any]) -> Dict[str, Any]:
    """A ledger preview must not reveal answers reserved for golden evaluation."""
    data = entry["data"]
    if entry["kind"] == "evaluation":
        return {key: len(value) if key == "goldens" else value for key, value in data.items()}
    return data


def iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _digest(entry: Dict[str, Any]) -> str:
    body = {key: value for key, value in entry.items() if key != "hash"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class Ledger:
    def __init__(self, directory: Path, clock: Callable[[], float],
                 redactor: Optional[Redactor] = None,
                 cold: Optional[Callable[[str], Optional[bytes]]] = None):
        """``cold`` reads a file of an archived task by its path in the task
        directory (``Archive.cold``): with it the chain of a task whose raw
        records were archived is read and verified exactly like a raw one."""
        self.directory = Path(directory)
        self.path = self.directory / "ledger.jsonl"
        self.head = self.directory / "ledger.head"
        self.clock = clock
        self.redactor = redactor or Redactor()
        self.cold = cold

    def _bytes(self, relative: str) -> Optional[bytes]:
        """A file of the task: the raw one when it is there, else its archived copy."""
        path = self.directory / relative
        if path.exists():
            return path.read_bytes()
        return self.cold(relative) if self.cold else None

    def entries(self) -> List[Dict[str, Any]]:
        raw = self._bytes("ledger.jsonl")
        if raw is None:
            return []
        # One record per "\n" and nothing else: a string may hold U+2028 or U+0085, which
        # JSON writes as they are and ``str.splitlines`` takes for the end of a line.
        return [json.loads(line) for line in raw.decode("utf-8").split("\n") if line.strip()]

    def append(self, kind: str, data: Optional[Dict[str, Any]] = None,
               evidence: Optional[str] = None) -> Dict[str, Any]:
        """Add an entry, unless the ledger no longer matches its head record.

        Appending to a ledger whose tail was cut off would rewrite the head
        from the shortened chain and erase the only trace of the cut, so a
        mismatch stops everything until ``recover`` puts it on record.
        """
        with task_lock(self.directory):
            self._revive()
            entries = self.entries()
            mismatch = self._verify_head(entries)
            if mismatch:
                raise LedgerMismatch(
                    "%s: %s. Nothing was appended, so the mismatch stays visible. Find out what "
                    "happened, then put it on record and continue with `autopilot ledger <task> "
                    "--recover \"<what happened>\"`" % (self.path, mismatch[0]))
            return self._write(entries, kind, data, evidence)

    def recover(self, reason: str) -> Dict[str, Any]:
        """Continue a ledger that does not match its head, keeping the mismatch in the chain."""
        with task_lock(self.directory):
            self._revive()
            entries = self.entries()
            mismatch = self._verify_head(entries)
            if not mismatch:
                raise ValueError("the ledger matches its head record: there is nothing to recover")
            head = json.loads(self._bytes("ledger.head") or b"{}")
            return self._write(entries, RECOVERY, {
                "reason": reason, "problem": mismatch[0], "head_seq": head.get("seq"),
                "head_hash": head.get("hash", ""), "entries_found": len(entries)})

    def _write(self, entries: List[Dict[str, Any]], kind: str, data: Optional[Dict[str, Any]],
               evidence: Optional[str] = None) -> Dict[str, Any]:
        """Write one entry.  The caller holds the task's lock and has called ``_revive``."""
        now = self.clock()
        entry: Dict[str, Any] = {
            "seq": len(entries) + 1,
            "ts": iso(now),
            "at": round(now, 3),
            "kind": kind,
            "data": self.redactor.scrub(data or {}),
            "prev": entries[-1]["hash"] if entries else GENESIS,
        }
        if evidence is not None:
            entry["evidence"] = self._store(entry["seq"], kind, evidence)
        entry["hash"] = _digest(entry)
        self.directory.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, sort_keys=True, ensure_ascii=False) + "\n")
        scratch = self.head.with_suffix(".head.tmp")
        scratch.write_text(json.dumps({"seq": entry["seq"], "hash": entry["hash"]}), encoding="utf-8")
        os.replace(scratch, self.head)
        return entry

    def _revive(self) -> None:
        """Bring this task's records back if they were archived; the caller holds its lock.

        Archiving holds the same lock from reading a task's files until it has
        removed them, so a writer either wrote before that or arrives here
        after it.  Arriving after it, the chain is in the archive and a new
        ``ledger.jsonl`` would start a second chain over it.  Every writer
        therefore checks here, inside the lock, whatever it knew when it was
        created, and continues the restored chain.  An archive that cannot be
        read raises: nothing is appended to a chain that is unknown.
        """
        from .archive import revive  # archive builds on this module
        revive(self.directory, self.clock)

    def tip(self) -> str:
        """The hash of the last entry: the value to keep elsewhere as an anchor."""
        entries = self.entries()
        return entries[-1]["hash"] if entries else GENESIS

    def _store(self, seq: int, kind: str, evidence: str) -> Dict[str, str]:
        clean = self.redactor.redact(evidence)
        relative = "evidence/%05d-%s.txt" % (seq, kind)
        target = self.directory / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(clean, encoding="utf-8")
        return {"file": relative, "sha256": hashlib.sha256(clean.encode("utf-8")).hexdigest()}

    def verify(self, anchor: str = "") -> List[str]:
        """Every way the chain is broken; an empty list means it is intact.

        ``anchor`` is a tip hash recorded outside this directory (a report, a
        message): it must still be part of the chain.
        """
        problems: List[str] = []
        previous = GENESIS
        entries = self.entries()
        for index, entry in enumerate(entries, start=1):
            label = "entry %d" % index
            if entry.get("seq") != index:
                problems.append("%s: sequence is %r" % (label, entry.get("seq")))
            if entry.get("prev") != previous:
                problems.append("%s: does not link to the previous entry" % label)
            if entry.get("hash") != _digest(entry):
                problems.append("%s: content does not match its hash" % label)
            evidence = entry.get("evidence")
            if evidence:
                problems.extend(self._verify_evidence(label, evidence))
            previous = entry.get("hash", "")
        problems.extend(self._verify_head(entries))
        if anchor and not any(entry.get("hash", "").startswith(anchor) for entry in entries):
            problems.append("anchor %s is not in the chain: history was rewritten or cut before it"
                            % anchor)
        return problems

    def _verify_head(self, entries: List[Dict[str, Any]]) -> List[str]:
        raw = self._bytes("ledger.head")
        if raw is None:
            return ["head record is missing: truncation cannot be ruled out"] if entries else []
        head = json.loads(raw)
        if head.get("seq") != len(entries):
            return ["ledger has %d entries but its head records %s: entries were removed or added "
                    "behind it" % (len(entries), head.get("seq"))]
        if head.get("hash") != entries[-1].get("hash"):
            return ["the last entry does not match the head record"]
        return []

    def dispatch_text(self, seq: int, digest: str) -> str:
        """Read a dispatch by its verified reference, including from a cold archive."""
        stored = self._bytes("evidence/%05d-dispatch.txt" % seq)
        if stored is None or hashlib.sha256(stored).hexdigest() != digest:
            raise ValueError("dispatch evidence missing or changed")
        return stored.decode("utf-8")

    def _verify_evidence(self, label: str, evidence: Dict[str, str]) -> List[str]:
        stored = self._bytes(evidence["file"])
        if stored is None:
            return ["%s: evidence %s is missing" % (label, evidence["file"])]
        if hashlib.sha256(stored).hexdigest() != evidence["sha256"]:
            return ["%s: evidence %s was modified" % (label, evidence["file"])]
        return []
