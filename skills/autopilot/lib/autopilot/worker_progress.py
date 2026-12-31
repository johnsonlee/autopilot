"""Round-scoped evidence registrations. A registration is never itself an advance."""
from __future__ import annotations

import json

from .progress_evidence import WAIT_REASONS, validate_probes

WAITS = tuple(WAIT_REASONS)
MAX_WAIT = 7200


def registration(db, task, number):
    # Read the same inbox database as the to-do query. Existing installations
    # acquire the table only once a worker registers its first output or wait.
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='worker_progress'").fetchone():
        return {}
    row = db.execute("SELECT report FROM worker_progress WHERE task_id=? AND round=?", (task, number)).fetchone()
    return json.loads(row[0]) if row else {}


def report(store, actor, *, task, outputs=None, wait=None, seconds=None):
    """Serialize updates independently of task saves, including from older workers."""
    if wait is None or wait == "none":
        if seconds is not None:
            raise ValueError("seconds requires a wait reason")
    elif wait not in WAITS or type(seconds) is not int or not 1 <= seconds <= MAX_WAIT:
        raise ValueError("choose a wait reason and 1 to 7200 seconds")
    if outputs is not None:
        validate_probes(outputs)

    with store.connect(write=outputs is not None or wait is not None) as db:
        row = store.task(db, actor, task)
        record = json.loads(row["record"])
        rounds = record["rounds"]
        if not (row["status"] == "open" and record.get("shared_supervisor") and record.get("shared_dispatched")
                and rounds and rounds[-1]["outcome"] is None):
            raise ValueError("progress requires an active shared task with an open round")
        number = len(rounds)
        data = registration(db, task, number)
        if outputs is None and wait is None:
            return dict(task=task, round=number, **data)
        db.execute("""CREATE TABLE IF NOT EXISTS worker_progress (
            task_id TEXT PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
            round INTEGER NOT NULL, report TEXT NOT NULL)""")
        if outputs is not None:
            data["outputs"] = outputs
        if wait == "none":
            data.pop("wait", None)
        elif wait:
            data["wait"] = dict(reason=wait, until=store.clock() + seconds)
        db.execute("INSERT OR REPLACE INTO worker_progress VALUES (?,?,?)", (task, number, json.dumps(data)))
        return dict(task=task, round=number, **data)
