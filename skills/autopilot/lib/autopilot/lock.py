"""One lock for everything that writes a task's records, and for archiving them.

Archiving removes raw files after copying them, so it must not run while
anything is writing one, and nothing may start writing one that is about to
be removed.  A check on the archiving side cannot ensure that: a writer that
already has a file open keeps writing to it wherever it is moved.  So both
sides take the same lock.

``task_lock(directory)`` is held by every writer in this library for the
whole of its write (a ledger append with its evidence file, a prompt, a
report) and by ``Archive`` from the moment it reads a task's files until it
has removed them.  It is an advisory ``flock`` on ``<directory>/.lock``:
exclusive between processes and between threads, released by the kernel when
its holder dies, so a crash leaves nothing to clean up.  It is not
re-entrant: do not take it twice on one path.

What it cannot do: stop a program that does not take it.  A hand edit of a
task's file while that task is being archived is not protected.  It is
detected afterwards, not prevented: the manifest records the hash of every
archived file and the ledger chain binds each evidence file.  A raw file that
appears beside an archive is never dropped: a record that may be rewritten
(an analysis, a report, a prompt) is merged into the archive by the next
rollover, and an append-only one (the ledger, its head, evidence) that
contradicts its archived copy is a conflict that stops archiving and
restoring for that task until a person has looked (``Archive.conflicts``).
"""
from __future__ import annotations

import contextlib
import fcntl
from pathlib import Path
from typing import Iterator

LOCK = ".lock"


@contextlib.contextmanager
def locked(path: Path, *, blocking: bool = True) -> Iterator[None]:
    """Hold an exclusive lock on ``path`` (created when missing) for the block."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def task_lock(directory: Path, *, blocking: bool = True) -> "contextlib.AbstractContextManager[None]":
    """The lock of one task's records: ``directory`` is its supervisor directory."""
    return locked(Path(directory) / LOCK, blocking=blocking)
