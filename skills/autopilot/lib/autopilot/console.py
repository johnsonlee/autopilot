"""Loopback conversations with the supervisor and read-only task reports.

One conversation belongs to no task: the user's direct line to the shared
supervisor (``/api/supervisor/messages``), there whether or not a task exists.

Whether a task's session is alive is asked of tmux for every frame, and a task
whose session has ended is listed as that, apart from the ones that run.  The
console refreshes stale reports, delivers messages and allows explicit deletion
of an inactive task after a separate preview and confirmation.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import stat
import tarfile
import time
import threading
import zlib
import webbrowser
from collections import Counter, deque
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from .agent_messaging import AGENTS
from .assistants import AssistantRecords
from .console_compounding import retro_summary
from .console_redact import agent_message
from .coordination import workload_fields
from .console_context import dispatch, projects, snapshot, summary, topics
from .shared_supervisor import session_name
from .console_stats import SystemStatus
from .archive import Archive, ArchiveError, HEAD, LEDGER, REPORT
from .ledger import GENESIS, _digest
from .liveness import ORDER, Standing
from .messaging import DIRECT, Messaging, Principal, SUPERVISOR, TODO_STATES, USER
from .monitoring import Health, Monitors
from .redact import Redactor
from .report import Report
from .storage import Preserve, open_directory, read_regular
from .task import REOPENED, RESOLVED, STATUSES, Task, check_task_id
from .task_deletion import TaskDeletion
from .task_worktrees import task_worktrees
from .telegram import Telegram
from .telegram_files import conversation_files, download_by_key
from .tmux import ENDED, RUNNING, UNKNOWN, census

INVALID = (OSError, Preserve, ValueError, KeyError, TypeError, AttributeError, RecursionError, OverflowError, EOFError, tarfile.TarError, zlib.error)
LIMIT = 64 * 1024 * 1024
CLOSED_PAGE, CLOSED_LIMIT = 20, 10000  # closed conversations listed at first, and at most
DIRECT_PATH = "/api/supervisor/messages"  # no task id can spell this path
UNOBSERVED = {"state": "unknown", "detail": "", "agent": "", "pending": False}
ASSETS = {"/": ("index.html", "text/html"), "/console.css": ("console.css", "text/css"),
          "/console.js": ("console.js", "text/javascript"), "/channels.js": ("channels.js", "text/javascript"),
          "/deletion.js": ("deletion.js", "text/javascript")}
POLICY = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; "
          "frame-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
REPORT_POLICY = "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors {origin}"


def timestamp(value):
    if type(value) not in (float, int) or not math.isfinite(value):
        raise ValueError("invalid timestamp")
    return value


def feed_cursor(query, *, allow_empty=False):
    """A live feed that opened empty can request its first changes after zero."""
    params = parse_qs(query, keep_blank_values=True, strict_parsing=True) if query else {}
    if set(params) - {"before", "after"} or sum(map(len, params.values())) > 1:
        raise ValueError("invalid activity query")
    cursor = {name: int(values[0]) for name, values in params.items()}
    if not (allow_empty and cursor == {"after": 0}) and any(not 0 < value < 2**63 for value in cursor.values()):
        raise ValueError("invalid activity cursor")
    return cursor


def report_version(path):
    try:
        with open_directory(path.parent) as directory:
            info = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
        if stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= LIMIT:
            return f"{info.st_ino}:{info.st_mtime_ns}:{info.st_ctime_ns}:{info.st_size}"
    except (OSError, Preserve):
        pass
    return None


class DirectMessagingBlocked(Exception):
    """The current supervisor has not confirmed direct messaging support."""

    def __init__(self, status):
        super().__init__(status["detail"])
        self.capability = status.get("direct_capability", "unavailable")


class Console:
    def __init__(self, home, runner, assets, refresh=None, supervisor=None):
        self.home = home
        self.runner = runner
        self.assets = assets
        self.refresh = refresh  # renders a task's report again; None serves reports as they are
        # The shared supervisor: says whether a direct message can be answered, and is
        # woken by one. None serves the conversation without either.
        self.supervisor = supervisor
        self.telegram = Telegram(supervisor)
        self.direct_status = supervisor.direct_status if supervisor else lambda live=None: UNOBSERVED.copy()
        self.wake = supervisor.wake_direct if supervisor else bool
        self.stated = {}  # task id: (report version, the session state that report states)
        self.archive = Archive(home.supervisor, time.time)
        self.clean = Redactor().redact
        self.stats = SystemStatus(home.data, runner)
        self.page_lock = threading.Lock()
        self._retro = (None, None)  # versions of state and facts, aggregate only
        self.messages = Messaging(home)
        self.deletion = TaskDeletion(home, runner, time.time)
        self.assistants = AssistantRecords(home.root / "shared-supervisor")

    def recover_watchdog(self):
        """Restore supervision independently of browser visits. Leave a fresh home untouched."""
        shared = self.supervisor
        if shared.telegram.enabled.exists():
            shared.ensure(standby=False)
            # A running older watchdog may have no Telegram support.
            shared.telegram.ensure()
            return
        if shared.paused.exists() or shared._held(shared.root / "watchdog.lock"):
            return
        # Checking demand opens the message database. Never create it just to poll.
        if (shared.keepalive.exists() or shared.rsi.config.exists() or shared.deputies.path(1).exists()
                or (shared.messages.path.exists() and shared.demand())):
            shared.ensure()

    def task(self, name):
        check_task_id(name)
        if name in self.home.RESERVED:
            raise ValueError("reserved directory")
        data = json.loads(read_regular(self.home.supervision(name) / "task.json", LIMIT))
        if data["id"] != name or data["status"] not in ("open", "closed"):
            raise ValueError("invalid task record")
        return Task(self.home, data)

    def archives(self):
        try:
            return dict(json.loads(read_regular(self.archive.index, LIMIT))["tasks"]), ""
        except FileNotFoundError:
            return {}, ""
        except INVALID:
            return {}, "Archive index unavailable."

    def record(self, task, name, archive):
        try:
            return read_regular(task.dir / name, LIMIT)
        except FileNotFoundError:
            if name not in archive.get("files", {}):
                raise
            return self.archive.verified_members(task.id, archive)[name]

    def target(self, task, live):
        session = task.data.get("session") or ""
        if task.data["status"] == "open" and re.fullmatch(
                "autopilot-" + re.escape(task.id) + r"(?:-(?:[2-9]|[1-9][0-9]))?", session):
            return live.panes.get(session)
        return None

    def resolve(self, name):
        return self.target(self.task(name), census(self.runner))

    def standing(self, task, live):
        """Where the task stands at this request, as `status` says it, redacted for a
        browser: liveness from tmux now, the last observed state as history with its time."""
        facts = Standing.of(task, live, time.time()).to_dict()
        if task.data.get("shared_supervisor") and facts["status"] == "open":
            facts["supervisor"] = live.state(session_name(self.home.root.resolve() / "shared-supervisor"))[0]
        seen = facts.get("last_seen")
        if seen:
            seen["state"] = self.clean(str(seen["state"]))
            if seen["at"] is not None:
                timestamp(seen["at"])
        return {key: self.clean(value) if isinstance(value, str) else value for key, value in facts.items()}

    def agree(self, name, liveness):
        """Keep the task's report saying what its session is now (see ``App.agree``).

        The report is read again only when the file changed, and a refresh is tried
        once per file and state, so a frame costs one ``stat`` per open task and a
        report that cannot be rendered is not rendered again every frame.
        """
        if not self.refresh:
            return
        path = self.home.report(name)
        version = report_version(path)
        with self.page_lock:
            known = self.stated.get(name)
        if not known or known[0] != version:
            try:
                known = (version, Report.stated(read_regular(path, LIMIT).decode()))
            except INVALID:
                known = (version, "")
        if known[1] != liveness:
            self.refresh(name)
            known = (version, liveness)
        with self.page_lock:
            self.stated[name] = known

    def retrospective(self):
        """Reuse unchanged snapshots across polls. Never run a refresh from the console."""
        paths = self.home.retro / "state.json", self.home.retro / "all" / "facts.json"
        with self.page_lock:
            versions = tuple(map(report_version, paths))
            if not all(versions):
                return None
            if versions == self._retro[0]:
                return self._retro[1]
            try:
                state, _ = snapshot(paths[0])
                facts, at = snapshot(paths[1])
                summary = retro_summary(json.loads(state), json.loads(facts), at)
            except INVALID:
                summary = None
            if versions != tuple(map(report_version, paths)):
                return None
            self._retro = versions, summary
            return summary

    def overview(self, closed=CLOSED_PAGE):
        """Every open task, then closed chats or worktrees: all unread replies and the
        ``closed`` most recent others (``older`` says whether there are more)."""
        if not 1 <= closed <= CLOSED_LIMIT:
            raise ValueError("invalid number of closed conversations")
        live = census(self.runner)
        archives, warning = self.archives()
        unread = self.messages.unread(USER)
        with self.messages.connect() as db:
            # Count explicit, outstanding requests, never replies, CI waits or ordinary blockers.
            decisions = Counter(task_id for task_id, text in db.execute(
                """SELECT task_id, content FROM todos WHERE status='blocked'
                   AND instr(lower(content), '[needs-user]') > 0
                   AND task_id IN (SELECT id FROM tasks WHERE status='open')""")
                if "[needs-user]" in self.activity_text(text).lower())
            # The last exchange is the last inserted agent message, independent
            # of the system clock, urgency, shared user posts and read receipts.
            workers = {row["task_id"]: row for row in db.execute("""
                SELECT t.task_id, t.total, m.sender, m.created_at FROM (
                    SELECT task_id, count(*) AS total, max(id) AS latest FROM messages
                    WHERE channel='inner' AND task_id IN (SELECT id FROM tasks WHERE status='open')
                    GROUP BY task_id
                ) AS t JOIN messages AS m ON m.id=t.latest""")}
        rows, skipped = [], 0
        supervised = []
        with_worktrees = set()
        for name in self.home.task_ids():
            try:
                task = self.task(name)
                if task.data["status"] == "open":
                    d = task.data
                    if d.get("shared_supervisor") and d.get("shared_dispatched"):
                        supervised.append(name)
                    standing = self.standing(task, live)
                    running = standing["liveness"] == RUNNING
                    self.agree(name, standing["liveness"])
                    version = report_version(self.home.report(name)) or archives.get(name, {}).get("files", {}).get(REPORT, {}).get("sha256")
                    exchange = workers.get(name)
                    # A prompt reported while the session ran says nothing once it is gone.
                    rows.append(dict(standing, id=name, title=self.clean(d["title"]), created=timestamp(d["created"]),
                                     session=d["session"] if running and self.target(task, live) else "",
                                     unread=unread.get(name, (0, 0))[0],
                                     worker_messages=exchange["total"] if exchange else 0,
                                     last_exchange=dict(sender=exchange["sender"], at=timestamp(exchange["created_at"]))
                                     if exchange else None,
                                     decisions=decisions[name], projects=projects(task, self.activity_text),
                                     agent=d["agent"] if d.get("agent") in AGENTS else "",
                                     assistants=self.roster(name, live),
                                     attention=running and bool(d.get("reported")), report=bool(version), report_version=version))
                elif task.data.get("repos"):
                    # Use only registered paths. Git and process checks belong to explicit preview.
                    if any(row["state"] == "ready" for row in task_worktrees(self.home, task)):
                        with_worktrees.add(name)
            except INVALID:
                skipped += 1
        rows.sort(key=lambda r: (not r["attention"], ORDER.index(r["liveness"]), -r["created"], r["id"]))
        conversations, older = self.messages.closed_conversations(closed, with_worktrees=with_worktrees)
        for data in conversations:
            task = Task(self.home, data)
            version = report_version(self.home.report(task.id)) or archives.get(task.id, {}).get("files", {}).get(REPORT, {}).get("sha256")
            rows.append(dict(self.standing(task, live), id=task.id, title=self.clean(data["title"]),
                             created=timestamp(data["created"]), session="", attention=False,
                             projects=projects(task, self.activity_text),
                             unread=unread.get(task.id, (0, 0))[0], report=bool(version), report_version=version))
        status = self.direct_status(live)
        return {"tasks": rows, "skipped": skipped, "warning": warning, "older": older,
                "supervisor": dict(status, id=DIRECT, detail=self.clean(status["detail"]),
                                   unread=unread.get(DIRECT, (0, 0))[0]),
                "health": Health(self.home, time.time()).snapshot(supervised),
                "system": self.stats.snapshot(), "retro": self.retrospective()}

    def ledger(self, task, archive):
        events, warnings = deque(maxlen=40), []
        saved = task.data.get("last_observation")
        observed = dict(at=timestamp(saved["at"]), event=self.clean(saved["event"])) if saved else None
        try:
            ledger = self.record(task, LEDGER, archive)
            for line in ledger.splitlines():
                entry = json.loads(line)
                at, kind = timestamp(entry["at"]), self.clean(entry["kind"])
                data = entry["data"]
                if kind == "observation" and (observed is None or at >= observed["at"]):
                    observed = dict(at=at, event=self.clean(data["event"]))
                message = data.get("text", "") if kind == "note" else data.get("note", "")
                events.append(dict(at=at, kind=kind, message=self.clean(message)[:1200]))
        except FileNotFoundError:
            pass
        except INVALID:
            warnings.append("Some ledger events could not be read.")
        return list(reversed(events)), observed, warnings

    def detail(self, task, archive):
        events, observed, warnings = self.ledger(task, archive)
        try:
            lines = self.clean(read_regular(task.journal, LIMIT).decode()).splitlines()
            journal = [line[:1200] for line in lines[-40:]]
        except FileNotFoundError:
            journal = []
        except INVALID:
            warnings.append("Journal unavailable.")
            journal = []
        standing = self.standing(task, census(self.runner))
        if standing["status"] == "open":
            self.agree(task.id, standing["liveness"])
        else:
            observed = None  # a closed task shows its outcome and no execution state
        return dict(standing, journal_offset=len(lines) - len(journal) if journal else 0, events=events, observed=observed, journal=journal, warnings=warnings)

    def summary(self, task_id, query):
        if query:
            raise ValueError("unexpected summary query")
        task = self.task(task_id)
        with self.messages.connect() as db:
            return summary(task, db, time.time())

    def dispatch(self, task_id, query):
        if query:
            raise ValueError("unexpected dispatch query")
        task = self.task(task_id)
        with self.messages.connect() as db:
            return dispatch(task, db, self.home.root / "shared-supervisor", self.activity_text)

    def prompt(self, task_id, query):
        """The first dispatched brief, never a draft, current goal or terminal capture."""
        if query:
            raise ValueError("unexpected prompt query")
        task = self.task(task_id)
        self.archive.require_unexpired(task_id)
        archives, warning = self.archives()
        # Use one verified snapshot throughout, without reviving an archived task.
        members = self.archive.verified_members(task_id, archives[task_id]) if task_id in archives else None

        def read(name):
            if members is not None:
                return members.get(name)
            try:
                return read_regular(task.dir / name, LIMIT)
            except FileNotFoundError:
                return None

        empty = dict(task=task_id, text=None)
        raw, head = read(LEDGER), read(HEAD)
        if raw is None or head is None:
            if raw is not None or head is not None or warning or task.round:
                raise ValueError("incomplete ledger")
            return empty

        # Verify the chain against its committed head without opening any unrelated
        # evidence. A concurrent append can invalidate this snapshot, never mix rounds.
        previous, seq = GENESIS, 0
        command, first = "", None
        for line in raw.splitlines():
            entry = json.loads(line)
            seq += 1
            if (type(entry["seq"]) is not int or entry["seq"] != seq
                    or entry["prev"] != previous or entry["hash"] != _digest(entry)):
                raise ValueError("invalid ledger chain")
            previous = entry["hash"]
            if first is None and entry["kind"] == "launch":
                command = entry["data"].get("goal_command", "")
            if first is None and entry["kind"] == "dispatch":
                first = entry
        head = json.loads(head)
        if not seq or type(head["seq"]) is not int or head["seq"] != seq or head["hash"] != previous:
            raise ValueError("ledger head mismatch")
        if first is None:
            return empty
        data, evidence = first["data"], first["evidence"]
        name = "evidence/%05d-dispatch.txt" % first["seq"]
        goal_file = data.get("goal_file", "")
        if (type(data["round"]) is not int or data["round"] != 1 or evidence["file"] != name
                or not isinstance(command, str) or not isinstance(goal_file, str) or type(data["submitted"]) is not bool):
            raise ValueError("invalid initial dispatch")
        body = read(name)
        if not body or hashlib.sha256(body).hexdigest() != evidence["sha256"]:
            raise ValueError("invalid dispatch evidence")
        return dict(task=task_id, text=self.clean(body.decode()), command=self.clean(command),
                    file_backed=bool(goal_file), submitted=data["submitted"])

    def preview(self, task_id, query):
        """Keep the visible transcript live during inspection without sending receipts."""
        task = self.task(task_id)
        frame = self.messages.conversation(Principal(USER), task.id, acknowledge=False,
                                           **feed_cursor(query, allow_empty=True))
        conversation_files(self.messages, task.id, frame["messages"])
        messages = []
        for row in frame["messages"]:
            item = {k: row[k] for k in ("id", "sender", "priority", "status", "created_at")}
            if "attachment" in row:
                item["attachment"] = row["attachment"]
            item["content"] = self.clean(row["content"])
            item["topics"] = topics(task, item["content"])
            messages.append(item)
        return dict(messages=messages, cursor=frame["cursor"])

    @staticmethod
    def cursor(query):
        cursor = parse_qs(query, strict_parsing=True) if query else {}
        if set(cursor) - {"before", "after"} or any(len(values) != 1 for values in cursor.values()):
            raise ValueError("invalid conversation query")
        return {name: int(values[0]) for name, values in cursor.items()}

    def conversation(self, task_id, query):
        task = self.task(task_id)
        self.messages.save_task(task.data, import_only=True)
        frame = self.messages.conversation(Principal(USER), task_id, **self.cursor(query))
        conversation_files(self.messages, task_id, frame["messages"])
        for row in frame["messages"]:
            row["topics"] = topics(task, self.clean(row["content"]))
        return frame

    def activity_text(self, content):
        # Only short coordination notes. Never fall back to terminal captures,
        # transcripts or journal entries when a note is absent or unsafe.
        if len(content) > 1200 or re.search(
                r"[\x00-\x1f\x7f\u2028-\u202e\u2066-\u2069]|\x60\x60\x60|^\s*[$>%#] |"
                r"^\s*(?:\[?(?:DEBUG|TRACE|INFO|WARN|ERROR)\b|\d{4}-\d\d-\d\d[T ]\d\d:)|"
                r"(?:[\w.-]+@\S+[$#]|[?&](?:key|sig|auth)=|<think|<analysis|<reasoning)|"
                r"\b(?:private|internal only|analysis|chain.of.thought|"
                r"reasoning|terminal (?:output|log)|traceback|stdout|stderr|bearer|password|passwd|"
                r"secret|token|api.key|credential|authorization|cookie|private.key)\b|"
                r"私有|推理过程|思维链|终端日志|密钥|[A-Za-z0-9_/-]{40,}", content, re.I):
            return "Content withheld"
        return self.clean(content)

    def channel_message(self, row):
        clean = self.clean if row["sender"] == USER else agent_message
        text = clean(row["content"])
        return dict(id=row["id"], sender=row["sender"], at=timestamp(row["created_at"]),
                    priority=row["priority"], text=text, **workload_fields(row, text))

    def channel(self, task_id, query):
        """Only the agent exchange and what the user explicitly shared. No read receipts."""
        task = self.task(task_id)
        rows = self.messages.channel(Principal(USER), task.id, limit=31, **feed_cursor(query, allow_empty=True))
        return dict(task=task.id, more=len(rows) > 30,
                    messages=[self.channel_message(row) for row in rows[:30]])

    @staticmethod
    def assistant_summary(record, live):
        # The Console may observe a missing pane but must not change the record
        # or publish an exit event. Only the supervisor can confirm transitions.
        summary = {key: record[key] for key in ("slot", "owner", "agent", "state", "turn", "updated")}
        # The supervisor acknowledging the event says nothing about acceptance.
        summary["pending_ack"] = bool(record["token"])
        if summary["state"] != "exited":
            state = live.state(record["session"])[0]
            if state != RUNNING:
                summary["turn_state"] = summary["state"]
                summary["state"] = "exited" if state == ENDED else UNKNOWN
        return summary

    def roster(self, task_id, live):
        members = [self.assistant_summary(record, live) for path in self.assistants.paths(task_id)
                   if (record := self.assistants.read(path, quiet=True))]
        return sorted(members, key=lambda member: member["slot"])

    def assistant(self, task_id, query):
        """Only the selected slot's latest brief and result. Never parse the truncated prompt history."""
        slot = re.fullmatch(r"slot=([1-9][0-9]{0,15})", query)
        if not slot or self.task(task_id).data["status"] != "open":
            raise ValueError("invalid assistant request")
        record = self.assistants.read(self.assistants.path(task_id, int(slot[1])))
        if not record:
            raise ValueError("assistant unavailable")
        return dict(self.assistant_summary(record, census(self.runner)), task=task_id,
                    brief=self.activity_text(record["brief"]), answer=self.activity_text(record["answer"]))

    def topic_history(self, task_id, query):
        return self.activity(task_id, query, combined=True)

    def activity(self, task_id, query, combined=False):
        task = self.task(task_id)
        params = feed_cursor(query)
        cursor = next(iter(params.values()), 2**63 - 1)
        order = "id > ? ORDER BY id ASC" if "after" in params else "id < ? ORDER BY id DESC"
        channel = "" if combined else "AND channel='inner'"
        with self.messages.connect() as db:
            rows = list(db.execute(f"""SELECT id, sender, receiver, channel, created_at, content FROM messages
                                      WHERE task_id=? {channel} AND {order} LIMIT 31""",
                                   (task_id, cursor)))
            todos = list(db.execute("""SELECT id, status, updated_at, content FROM todos
                                       WHERE task_id=? ORDER BY updated_at DESC, id DESC LIMIT ?""",
                                    (task_id, -1 if combined else 20)))
        obstacles = []
        for item in task.data.get("obstacles", []):
            title = self.activity_text(item["title"])
            for event in item["sightings"] + item.get("history", []):
                status = event.get("event") or event["status"]
                if status in (*STATUSES, RESOLVED, REOPENED):
                    obstacles.append(dict(at=timestamp(event["at"]), status=status, text=title))
        obstacles.sort(key=lambda event: event["at"], reverse=True)
        if combined:
            rows = [dict(row) for row in rows]
            conversation_files(self.messages, task.id, rows)
        messages = []
        for row in rows[:30]:
            clean = self.clean if row["channel"] == USER else agent_message
            text = clean(row["content"])
            if combined and "attachment" in row:
                text = (text + "\n" + row["attachment"]["name"]).strip()
            messages.append(dict(id=row["id"], sender=row["sender"], receiver=row["receiver"],
                                 at=timestamp(row["created_at"]), text=text, **workload_fields(row, text)))
        items = [dict(id=r["id"], status=r["status"], at=timestamp(r["updated_at"]),
                      text=self.activity_text(r["content"])) for r in todos if r["status"] in TODO_STATES]
        for entry in messages + items + obstacles[:20]:
            entry["topics"] = topics(task, entry["text"])
        for item in items:
            item["topics"] = list(dict.fromkeys(["todo-" + str(item["id"]), *item["topics"]]))
        return dict(task=task_id, more=len(rows) > 30, obstacles=obstacles[:20], messages=messages, todos=items)

    def post(self, task_id, body, *, channel=False):
        if not isinstance(body, dict) or set(body) - {"content", "priority"}:
            raise ValueError("only content and priority can be submitted")
        task = self.task(task_id)
        if task.data["status"] != "open":
            raise ValueError("task is closed")
        self.messages.save_task(task.data, import_only=True)
        if channel:
            posted = self.messages.share(Principal(USER), task.id, **body)
            return dict(self.channel_message(posted), task=task.id)
        message = self.messages.send(Principal(USER), task_id, SUPERVISOR, **body)
        message["topics"] = topics(task, self.clean(message["content"]))
        return message

    def direct_message(self, message, known=()):
        """A message of the direct conversation as the browser gets it. ``tasks`` are the
        ids in a supervisor's reply that are tasks on record here, so the browser offers a
        way into a task only when it exists, whatever the reply claims."""
        message.pop("request")
        words = dict.fromkeys(re.findall(r"[a-z0-9][a-z0-9-]*", message["content"]))
        message["tasks"] = [word for word in words if word in known] if message["sender"] == SUPERVISOR else []
        return message

    def direct_conversation(self, query):
        frame = self.messages.conversation(Principal(USER), DIRECT, **self.cursor(query))
        conversation_files(self.messages, DIRECT, frame["messages"])
        known = set(self.home.task_ids())
        for message in frame["messages"]:
            self.direct_message(message, known)
        return frame

    def post_direct(self, body):
        if not isinstance(body, dict) or set(body) - {"content", "priority", "request"}:
            raise ValueError("only content, priority and a request key can be submitted")
        status = self.direct_status()
        if status.get("direct_capability") in ("unavailable", "unverified") or status["state"] == "legacy":
            raise DirectMessagingBlocked(status)
        message = self.messages.send(Principal(USER), DIRECT, SUPERVISOR, **body)
        with suppress(OSError):  # the message is kept; the console says the supervisor is not up
            self.wake()
        return self.direct_message(message)

    def route(self, path):
        if path in ASSETS:
            filename, mime = ASSETS[path]
            return mime, (self.assets / filename).read_bytes(), POLICY
        target = urlsplit(path)
        if target.path == "/api/tasks":
            query = parse_qs(target.query, strict_parsing=True) if target.query else {}
            if set(query) - {"closed"} or any(len(values) != 1 for values in query.values()):
                raise ValueError("invalid task list query")
            value = self.overview(*(int(values[0]) for values in query.values()))
        else:
            match = re.fullmatch(r"/(api/tasks|reports)/([a-z0-9][a-z0-9-]{0,63})", path)
            if not match:
                raise KeyError(path)
            task = self.task(match[2])
            archives, _ = self.archives()
            entry = archives.get(task.id, {})
            if match[1] == "reports":
                report = self.record(task, REPORT, entry).decode()
                return "text/html", self.clean(report).encode(), REPORT_POLICY
            value = self.detail(task, entry)
        return "application/json", json.dumps(value, allow_nan=False).encode(), POLICY


def handler(console):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # URLs can contain private text.

        def local(self):
            port = self.server.server_port
            hosts = self.headers.get_all("Host", [])
            if len(hosts) == 1 and hosts[0] in (f"127.0.0.1:{port}", f"localhost:{port}"):
                return "http://" + hosts[0]
            self.send_error(403)
            return ""

        def conversation_request(self, origin):
            origins = self.headers.get_all("Origin") or []
            valid = self.headers.get_all("X-Autopilot-Console") == ["1"]
            valid = valid and (origins == [origin] if self.command == "POST" else origins in ([], [origin]))
            if not valid:
                self.send_error(403)
            return valid

        def deletion(self, origin, task_id, body=None, *, check=False):
            try:
                if self.command == "GET":
                    result = console.deletion.preview(task_id, check=check)
                else:
                    required = {"confirmation", "remove_worktrees"}
                    if not isinstance(body, dict) or set(body) not in (
                            {"confirmation", "worktrees"}, required, required | {"discard_local"}):
                        raise ValueError("Confirm the task ID and the listed worktrees.")
                    result = console.deletion.confirm(task_id, **body)
                    console.stated.pop(task_id, None)
                code = 200
            except (ValueError, Preserve) as error:
                result, code = {"error": console.clean(str(error))}, 409
            except INVALID + (ArchiveError, sqlite3.Error):
                result, code = {"error": "Cannot verify task data. Refresh and check the task before retrying."}, 409
            self.respond("application/json", json.dumps(result).encode(), POLICY, origin, code)

        def do_POST(self):
            origin = self.local()
            if not origin or not self.conversation_request(origin):
                return
            match = re.fullmatch(r"/api/(messages|channel|deletion)/([a-z0-9][a-z0-9-]{0,63})", self.path)
            if not match and self.path not in (DIRECT_PATH, "/api/telegram"):
                self.send_error(404)
                return
            try:
                if self.headers.get_content_type() != "application/json":
                    raise ValueError("JSON required")
                sizes = self.headers.get_all("Content-Length") or []
                if len(sizes) != 1 or self.headers.get("Transfer-Encoding") or not 0 < int(sizes[0]) <= 100000:
                    raise ValueError("invalid message size")
                self.connection.settimeout(5)
                data = json.loads(self.rfile.read(int(sizes[0])))
                if self.path == "/api/telegram":
                    code, result = console.telegram.request(data)
                    return self.respond("application/json", json.dumps(result).encode(), POLICY, origin, code)
                if not match:
                    body = console.post_direct(data)
                elif match[1] == "deletion":
                    return self.deletion(origin, match[2], data)
                else:
                    body = console.post(match[2], data, channel=match[1] == "channel")
            except DirectMessagingBlocked as error:
                detail = json.dumps({"error": str(error), "direct_capability": error.capability}).encode()
                return self.respond("application/json", detail, POLICY, origin, 409)
            except INVALID:
                self.send_error(400)
                return
            self.respond("application/json", json.dumps(body).encode(), POLICY, origin, 201)

        def do_HEAD(self):
            if self.path.startswith("/reports/"):
                self.do_GET()
            else:
                self.send_error(405)

        def do_GET(self):
            origin = self.local()
            if not origin:
                return
            try:
                target = urlsplit(self.path)
                file = re.fullmatch(r"/api/telegram/files/([0-9a-f]{32})", self.path)
                if file:
                    if not self.conversation_request(origin):
                        return
                    return self.respond("application/octet-stream", download_by_key(console.messages, file[1]),
                                        POLICY, origin)
                match = re.fullmatch(r"/api/(messages|channel|assistant|activity|summary|topics|dispatch|prompt|preview|deletion)/([a-z0-9][a-z0-9-]{0,63})", target.path)
                if match or target.path == DIRECT_PATH:
                    if not self.conversation_request(origin):
                        return
                    if not match:
                        value = console.direct_conversation(target.query)
                    elif match[1] == "deletion":
                        if target.query not in ("", "check=worktrees"):
                            raise ValueError("unexpected deletion query")
                        return self.deletion(origin, match[2], check=bool(target.query))
                    else:
                        read = {"messages": console.conversation, "channel": console.channel, "activity": console.activity,
                                "assistant": console.assistant, "summary": console.summary, "topics": console.topic_history,
                                "dispatch": console.dispatch, "prompt": console.prompt, "preview": console.preview}[match[1]]
                        value = read(match[2], target.query)
                    mime, body, policy = "application/json", json.dumps(value).encode(), POLICY
                else:
                    mime, body, policy = console.route(self.path)
            except INVALID + (ArchiveError, sqlite3.Error):
                self.send_error(404)
                return
            self.respond(mime, body, policy, origin)

        def respond(self, mime, body, policy, origin, code=200):
            self.send_response(code)
            if mime == "application/octet-stream":
                self.send_header("Content-Disposition", "attachment")
                self.send_header("Content-Type", mime)
            else:
                self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Content-Security-Policy", policy.replace("{origin}", origin))
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

    return Handler


def serve(console, port, launch_browser, out, *, ready=None):
    if not 0 <= port <= 65535:
        raise ValueError("port must be between 0 and 65535")
    with ThreadingHTTPServer(("127.0.0.1", port), handler(console)) as server:
        url = "http://127.0.0.1:%d/" % server.server_port
        if ready:
            ready(server.server_port)
        print(url, file=out, flush=True)
        if console.supervisor is not None:
            # serve_forever calls this even when idle. Run disk and SQLite checks off the HTTP thread.
            checks = Monitors(console.supervisor, lambda message: print(message, file=out, flush=True))
            server.service_actions = lambda: checks.schedule("watchdog", 15, console.recover_watchdog)
        if launch_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
