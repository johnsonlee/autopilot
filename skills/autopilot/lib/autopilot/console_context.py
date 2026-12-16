"""Task-local references and measured console facts. No inbox reads or guesses from silence."""
import math
import re

from .messaging import TODO_STATES

_REPO = r"[a-z0-9_.-]{1,100}/[a-z0-9_.-]{1,100}"
_NUMBER = r"[1-9][0-9]{0,14}"
_TAG = re.compile(rf"\[topic:([a-z0-9][a-z0-9_-]{{0,47}}|(?:{_REPO})?#{_NUMBER})\]", re.I)
_REFERENCE = re.compile(
    rf"https://github\.com/({_REPO})/(?:issues|pull)/({_NUMBER})\b"
    rf"|https?://[^\s)\]]+"
    rf"|(?<![\w/.-])({_REPO})#({_NUMBER})\b"
    rf"|(?:\btodo|待办)\s*#({_NUMBER})\b"
    rf"|(?<![a-z0-9_/#&])#({_NUMBER})(?![a-z0-9_])", re.I)


def topics(task, text):
    """Explicit tags take precedence over references mentioned incidentally."""
    repos = {str(repo.get("slug", "")).lower() for repo in task.data["repos"]}
    primary = next(iter(repos)) if len(repos) == 1 else ""
    tags = _TAG.findall(text)
    if not tags:
        for url, number, repo, issue, todo, bare in _REFERENCE.findall(text):
            if url or repo:
                tags.append((url or repo) + "#" + (number or issue))
            elif todo:
                tags.append("todo-" + todo)
            elif bare and len(repos) <= 1:
                tags.append("#" + bare)
    normalized = []
    for tag in tags:
        key = tag.lower()
        if primary and key.startswith(primary + "#"):
            key = key[len(primary):]
        normalized.append(key)
    return list(dict.fromkeys(normalized))


_PHASES = {"working": "execution", "implement": "execution", "verify": "execution",
           "explore": "execution", "deliver": "execution", "execution": "execution",
           "wait-ci": "ci", "waiting-ci": "ci", "blocked": "blocked", "idle": "idle"}


def timing(task, now):
    """Count only bounded phases. Quiet overlays and an open tail have no known cause."""
    start, end = task.data["created"], task.end(now)
    marks = task.data["marks"]
    elapsed = max(0, end - start)
    totals = {}
    previous = start
    for mark in marks:
        at = mark["at"]
        if not math.isfinite(at) or not previous <= at <= end:
            return {"elapsed": elapsed, "unknown": elapsed}
        previous = at
    for mark, following in zip(marks, marks[1:]):
        kind = _PHASES.get(mark["phase"])
        if kind and not mark["overlay"] and mark["round"] == following["round"]:
            totals[kind] = totals.get(kind, 0) + following["at"] - mark["at"]
    return dict(totals, elapsed=elapsed, unknown=max(0, elapsed - sum(totals.values())))


def summary(task, db, now):
    counts = dict.fromkeys(TODO_STATES, 0)
    for status, count in db.execute("SELECT status, count(*) FROM todos WHERE task_id=? GROUP BY status", (task.id,)):
        if status in counts:
            counts[status] = count
    last = dict(db.execute("""SELECT sender, max(created_at) FROM messages
                              WHERE task_id=? AND sender IN ('inner','supervisor') GROUP BY sender""", (task.id,)))
    return dict(task=task.id, counts=counts, last=last, time=timing(task, now))
