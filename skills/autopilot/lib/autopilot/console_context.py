"""Task-local references and measured console facts. No inbox reads or guesses from silence."""
import json
import math
import re
from pathlib import Path

from .acceptance import frozen_bar
from .console_compounding import compounding
from .console_redact import agent_message
from .messaging import TODO_STATES
from .pr import PullRequest
from .storage import Preserve, read_regular
from .task import check_task_id

_REPO = r"[a-z0-9_.-]{1,100}/[a-z0-9_.-]{1,100}"
_NUMBER = r"[1-9][0-9]{0,14}"
_TAG = re.compile(rf"\[topic:([a-z0-9][a-z0-9_-]{{0,47}}|(?:{_REPO})?#{_NUMBER})\]", re.I)
_REFERENCE = re.compile(
    rf"https://github\.com/({_REPO})/(?:issues|pull)/({_NUMBER})\b"
    rf"|https?://[^\s)\]]+"
    rf"|(?<![\w/.-])({_REPO})#({_NUMBER})\b"
    rf"|(?:\btodo|待办)\s*#({_NUMBER})\b"
    rf"|(?<![a-z0-9_/#&])#({_NUMBER})(?![a-z0-9_])", re.I)


def _dispatched_plan(task, number):
    """Return only the contract frozen at dispatch for this round."""
    try:
        plan = task.data["local_quality_plans"][number]
        floor, fingerprint = frozen_bar({"contract": plan})
        if task.data["quality_bars"][number] == fingerprint:
            return floor
    except (KeyError, TypeError, ValueError):
        pass
    return {}


def _skill_project(task):
    # The check path may refer to the dispatcher's checkout. Never access it
    # or expose its parents. Confirm the skill against the task's own copy.
    try:
        plan = _dispatched_plan(task, str(task.round))
        artifact = Path(plan["check"]["artifact"])
        name = artifact.parent.name
        if (artifact.name != "SKILL.md" or ".." in artifact.parts
                or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", name) or agent_message(name) != name):
            return []
        root = task.home.task_dir(check_task_id(task.id))
        data = read_regular(root / name / "SKILL.md", 65536).decode("utf-8").replace("\r\n", "\n")
    except (KeyError, TypeError, ValueError, OSError, Preserve):
        return []
    front = re.match(r"\A---\n(.*?)\n---(?:\n|$)", data, re.S)
    names = re.findall(r"^name:[ \t]*(.*)$", front[1], re.M) if front else []
    if len(names) == 1 and names[0].strip() in (name, '"' + name + '"', "'" + name + "'"):
        return [name]
    return []


def projects(task):
    """Prefer recorded repositories. A standalone skill can be a project in its own right."""
    names = {}
    repos = task.data.get("repos")
    if repos == []:
        return _skill_project(task)
    for repo in repos if isinstance(repos, list) else []:
        slug = repo.get("slug") if isinstance(repo, dict) else None
        if (isinstance(slug, str) and re.fullmatch(_REPO, slug, re.ASCII | re.I)
                and not {".", ".."}.intersection(slug.split("/")) and agent_message(slug) == slug):
            names.setdefault(slug.lower(), slug)
    return list(names.values())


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


# Explicit marker, plus the continuous monitoring wording used by older tasks.
_ONGOING = re.compile(r"\[ongoing\]|(?:^|[。；，]并?)持续(?:跟进|核对|监控|轮询)|^continuous monitoring\b", re.I)


def monitoring(text):
    return bool(_ONGOING.search(_TAG.sub("", text).lstrip()))


def summary(task, db, now):
    counts = dict.fromkeys(TODO_STATES, 0)
    ongoing = 0
    # Count from one snapshot so a simultaneous completion cannot leave a
    # monitor in the total after its in-progress count has dropped to zero.
    rows = db.execute("""SELECT status, CASE WHEN status='in_progress' THEN content END
                         FROM todos WHERE task_id=?""", (task.id,))
    for status, text in rows:
        if status in counts:
            counts[status] += 1
        if text and monitoring(text):
            ongoing += 1
    last = dict(db.execute("""SELECT sender, max(created_at) FROM messages
                              WHERE task_id=? AND sender IN ('inner','supervisor') GROUP BY sender""", (task.id,)))
    return dict(task=task.id, counts=counts, ongoing=ongoing, last=last, time=timing(task, now))


def snapshot(path):
    """Never pair the contents of one poll with the timestamp of its replacement."""
    before = path.lstat()
    data = read_regular(path, 2 * 1024 * 1024).decode()
    after = path.lstat()
    if (before.st_ino, before.st_mtime_ns) != (after.st_ino, after.st_mtime_ns):
        raise ValueError("snapshot changed")
    return data, after.st_mtime


def issue_snapshot(task, clean):
    """An optional local poll export, never a claim of live GitHub completeness."""
    try:
        repo, = task.data["repos"]
        data, at = snapshot(task.dir / "open.tsv")
        issues = {}
        for line in data.splitlines():
            number, title = line.split("\t", 1)
            if not re.fullmatch(_NUMBER, number) or number in issues or not title.strip():
                return None
            issues[number] = clean(title)
        return dict(at=at, repo=clean(repo["slug"]), issues=issues)
    except (OSError, Preserve, ValueError, KeyError, TypeError):
        return None


def pr_snapshot(task, root):
    """Expose only the last observation matching the currently tracked PR."""
    try:
        tracked = json.loads(read_regular(root / "tracked-prs" / task.id, 8192))
        data, at = snapshot(root / "pr-events" / task.id)
        event = json.loads(data)
        pr = event["pr"]
        repo, number = PullRequest.identity(tracked["url"])
        if (event["task"] != task.id or event["event"] != "pr" or tracked["url"] != pr["url"]
                or repo.lower() not in {r["slug"].lower() for r in task.data["repos"]}):
            return None
        checks = {name: int(pr["checks"][name]) for name in ("passing", "failing", "pending")}
        state = pr["state"]
        if state not in ("OPEN", "CLOSED", "MERGED") or min(checks.values()) < 0:
            return None
        return dict(at=at, topic=topics(task, repo + "#" + number)[0], state=state, checks=checks,
                    draft=pr["merge_state"] == "DRAFT" or "is a draft" in pr.get("blockers", []),
                    changes="changes requested by a reviewer" in pr.get("blockers", []),
                    unresolved=int(pr["unresolved"]))
    except (OSError, Preserve, ValueError, KeyError, TypeError, IndexError, OverflowError):
        return None


def acceptance(task, db, clean):
    """Only the current dispatched contract. Never surface a prompt, command or draft plan."""
    number = str(task.round)
    criteria = _dispatched_plan(task, number).get("criteria")
    if not isinstance(criteria, list) or not criteria or not all(isinstance(c, str) and c.strip() for c in criteria):
        return None
    items = [{"criterion": clean(text)} for text in criteria]
    # A dated supervisor assessment is not an independent acceptance receipt.
    rows = db.execute("""SELECT created_at, content FROM messages
                         WHERE task_id=? AND sender='supervisor' AND content LIKE ?
                         ORDER BY id""", (task.id, "[acceptance:" + number + ":%"))
    for row in rows:
        match = re.fullmatch(r"\[acceptance:\d+:([1-9]\d{0,5})\] (.+)", row["content"])
        if match and int(match[1]) <= len(items):
            # Filter the intact envelope so escaped JSON fields are masked before display.
            report = clean(row["content"]).removeprefix(row["content"][:match.start(2)])
            items[int(match[1])-1].update(report=report, at=row["created_at"])
    return dict(round=task.round, items=items)


def dispatch(task, db, root, clean):
    """All local plan records for this task. Messages use the paged, read-only topic feed."""
    plan = []
    for row in db.execute("""SELECT id, status, updated_at, content FROM todos
                             WHERE task_id=? ORDER BY priority DESC, updated_at DESC, id""", (task.id,)):
        if row["status"] in TODO_STATES:
            text = clean(row["content"])
            plan.append(dict(id=row["id"], at=row["updated_at"], status=row["status"],
                             text=text, topics=topics(task, text),
                             ongoing=row["status"] == "in_progress" and monitoring(text)))
    blocks = []
    obstacles = task.data["obstacles"]
    for item in obstacles if isinstance(obstacles, list) else []:
        try:
            if item["resolved_at"] is None and any(s["status"] == "blocked" for s in item["sightings"]):
                title = clean(item["title"])
                blocks.append(dict(title=title, reason=clean(item["cause"]), topics=topics(task, title)))
        except (KeyError, TypeError):
            continue
    phase = None
    if task.data["marks"]:
        mark = task.data["marks"][-1]
        phase = dict(at=mark["at"], name=clean(mark["phase"]), overlay=mark["overlay"])
    return dict(task=task.id, todos=plan, blocks=blocks, phase=phase, compounding=compounding(task),
                queue=issue_snapshot(task, clean), pr=pr_snapshot(task, root), acceptance=acceptance(task, db, clean))
