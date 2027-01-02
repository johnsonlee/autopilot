"""Durable task scheduling metadata and role-bound message delivery.

A conversation belongs to a task, with one exception: ``DIRECT``, the user's
conversation with the shared supervisor.  It has no task record, no worker and
no todo list, so it is kept in a table of its own and never appears among the
tasks.  Its name cannot be a task id.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass
from typing import Optional

from . import telegram_posts
from .materiality import identity, should_surface

USER, SUPERVISOR, INNER = "user", "supervisor", "inner"
DIRECT = "@supervisor"
TASK_TABLE, DIRECT_TABLE = "messages", "direct_messages"
VERSION = 2
PRIORITIES = {"low": 0, "normal": 1, "high": 2, "urgent": 3}
TODO_STATES = ("pending", "in_progress", "blocked", "done", "cancelled")
MAX_CONTENT = 16000
PAGE_SIZE = 100
SHARED_PREFIX = "[shared with worker] "

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY, goal TEXT NOT NULL, cwd TEXT NOT NULL,
    worktrees TEXT NOT NULL, outcomes TEXT NOT NULL, status TEXT NOT NULL,
    created_at REAL NOT NULL, updated_at REAL NOT NULL, record TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS tasks_by_status ON tasks(status, updated_at DESC, id);
CREATE TABLE IF NOT EXISTS todos (
    id INTEGER PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id),
    content TEXT NOT NULL, status TEXT NOT NULL, priority INTEGER NOT NULL,
    created_at REAL NOT NULL, updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS todos_for_task ON todos(task_id, status, priority DESC, id);
CREATE TABLE IF NOT EXISTS principals (
    digest BLOB PRIMARY KEY, role TEXT NOT NULL, task_id TEXT
);
CREATE INDEX IF NOT EXISTS principals_by_scope ON principals(role, task_id);
CREATE TABLE IF NOT EXISTS message_clock (id INTEGER PRIMARY KEY CHECK(id = 1), revision INTEGER);
INSERT OR IGNORE INTO message_clock VALUES (1, 0);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id),
    sender TEXT NOT NULL, receiver TEXT NOT NULL, channel TEXT NOT NULL,
    content TEXT NOT NULL, priority INTEGER NOT NULL CHECK(priority BETWEEN 0 AND 3),
    status TEXT NOT NULL CHECK(status IN ('unread','read')),
    created_at REAL NOT NULL, read_at REAL, revision INTEGER NOT NULL,
    CHECK((channel = 'user' AND ((sender = 'user' AND receiver = 'supervisor')
        OR (sender = 'supervisor' AND receiver = 'user')))
       OR (channel = 'inner' AND ((sender = 'inner' AND receiver = 'supervisor')
        OR (sender = 'supervisor' AND receiver = 'inner'))))
);
CREATE INDEX IF NOT EXISTS messages_inbox ON messages(receiver, priority DESC, id)
    WHERE status = 'unread';
CREATE INDEX IF NOT EXISTS messages_task_inbox ON messages(task_id, receiver, priority DESC, id)
    WHERE status = 'unread';
CREATE INDEX IF NOT EXISTS messages_conversation ON messages(task_id, channel, id DESC);
CREATE INDEX IF NOT EXISTS messages_task_history ON messages(task_id, id DESC);
CREATE INDEX IF NOT EXISTS messages_changes ON messages(task_id, channel, revision);
CREATE INDEX IF NOT EXISTS messages_by_revision ON messages(revision);
CREATE TABLE IF NOT EXISTS direct_messages (
    id INTEGER PRIMARY KEY, task_id TEXT NOT NULL CHECK(task_id = '@supervisor'),
    sender TEXT NOT NULL, receiver TEXT NOT NULL, channel TEXT NOT NULL CHECK(channel = 'user'),
    content TEXT NOT NULL, priority INTEGER NOT NULL CHECK(priority BETWEEN 0 AND 3),
    status TEXT NOT NULL CHECK(status IN ('unread','read')),
    created_at REAL NOT NULL, read_at REAL, revision INTEGER NOT NULL, request TEXT UNIQUE,
    CHECK((sender = 'user' AND receiver = 'supervisor') OR (sender = 'supervisor' AND receiver = 'user'))
);
CREATE INDEX IF NOT EXISTS direct_messages_inbox ON direct_messages(receiver, priority DESC, id)
    WHERE status = 'unread';
CREATE INDEX IF NOT EXISTS direct_messages_changes ON direct_messages(revision);
CREATE TABLE IF NOT EXISTS direct_tasks (
    message_id INTEGER PRIMARY KEY REFERENCES direct_messages(id),
    task_id TEXT NOT NULL, created_at REAL NOT NULL
);
"""

# Created by the first explicit share. Old clients continue to use the original
# user-to-supervisor message and receipt. Visibility never depends on its text.
_POSTS = """CREATE TABLE IF NOT EXISTS channel_posts (
    message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
    task_id TEXT NOT NULL REFERENCES tasks(id),
    worker_read_at REAL, worker_revision INTEGER NOT NULL
)"""
_POST_JOIN = """FROM channel_posts p JOIN messages m
                ON m.id=p.message_id AND m.task_id=p.task_id AND m.sender='user'"""


# Created by the first report that declares an event. The message itself is always
# stored; ``surfaced`` says whether it was delivered to the supervisor's inbox.
_EVENTS = """CREATE TABLE IF NOT EXISTS message_events (
    message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
    event TEXT NOT NULL, surfaced INTEGER NOT NULL
)"""
# A report that was filed without delivery. History leaves these out unless asked.
_FILED = "SELECT message_id FROM message_events WHERE surfaced = 0"


def _has_table(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()


def _has_posts(db):
    return _has_table(db, "channel_posts")


@dataclass(frozen=True)
class Principal:
    role: str
    task: Optional[str] = None

    def require(self, task: str) -> None:
        if self.task is not None and task != self.task:
            raise PermissionError("this agent can only access its assigned task")


def _digest(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def _content(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_CONTENT:
        raise ValueError(f"content must contain 1 to {MAX_CONTENT} characters")
    return value.strip()


def _priority(value: str) -> int:
    if value not in PRIORITIES:
        raise ValueError("unknown priority")
    return PRIORITIES[value]


def _request(value) -> Optional[str]:
    if value is not None and not (isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{8,64}", value)):
        raise ValueError("a request key is 8 to 64 letters, digits, hyphens or underscores")
    return value


def _page(limit: int) -> int:
    if type(limit) is not int or not 1 <= limit <= PAGE_SIZE:
        raise ValueError(f"limit must be between 1 and {PAGE_SIZE}")
    return limit


def _window(before, after, limit):
    if before and after is not None:
        raise ValueError("select either message history or live changes")
    for cursor in (before, 0 if after is None else after):
        if type(cursor) is not int or not 0 <= cursor < 2**63:
            raise ValueError("invalid message cursor")
    return _page(limit)


class Messaging:
    def __init__(self, home, clock=time.time, sleep=time.sleep):
        self.home = home
        self.path = home.root / "autopilot.sqlite3"
        self.clock, self.sleep = clock, sleep

    @contextmanager
    def connect(self, write=False):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        with closing(sqlite3.connect(self.path, timeout=10, isolation_level=None)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            if db.execute("PRAGMA user_version").fetchone()[0] < VERSION:
                # Every statement only adds what is missing, so the same script brings an
                # earlier version up to date, and two processes may both run it.
                db.execute("PRAGMA journal_mode = WAL")
                db.executescript("BEGIN IMMEDIATE; " + _SCHEMA + f"PRAGMA user_version = {VERSION}; COMMIT;")
            if write:
                db.execute("BEGIN IMMEDIATE")
            with db:
                yield db

    def save_task(self, record, *, import_only=False):
        if import_only:
            with self.connect() as db:
                if db.execute("SELECT 1 FROM tasks WHERE id = ?", (record["id"],)).fetchone():
                    return
        with self.connect(write=True) as db:
            self.put_task(db, record, import_only=import_only)

    def put_task(self, db, record, *, import_only=False):
        update = ("DO NOTHING" if import_only else
                  "DO UPDATE SET goal=excluded.goal, cwd=excluded.cwd, worktrees=excluded.worktrees,"
                  " outcomes=excluded.outcomes, status=excluded.status, updated_at=excluded.updated_at,"
                  " record=excluded.record")
        try:
            db.execute("""INSERT INTO tasks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                          ON CONFLICT(id) """ + update,
                       (record["id"], record.get("goal", ""), record.get("cwd", ""),
                        json.dumps(record["repos"]), json.dumps({"task": record["outcome"],
                                                                 "rounds": record["rounds"]}),
                        record["status"], record["created"], self.clock(), json.dumps(record)))
            if record.get("promotion"):
                # Closing the old role and revoking its old messaging capability are atomic.
                db.execute("DELETE FROM principals WHERE task_id = ?", (record["id"],))
        except sqlite3.IntegrityError as error:
            if str(error) != "task was permanently deleted":
                raise
            if not import_only:
                raise ValueError(str(error)) from error

    def deleted(self, task_id):
        if not self.path.exists():
            return False
        with self.connect() as db:
            table = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='deleted_tasks'").fetchone()
            return bool(table and db.execute("SELECT 1 FROM deleted_tasks WHERE id=?", (task_id,)).fetchone())

    @staticmethod
    def check_deletion(db, record):
        current = db.execute("SELECT record FROM tasks WHERE id=?", (record["id"],)).fetchone()
        if current and json.loads(current[0]) != record:
            raise ValueError("task changed, refresh before deleting")

    @contextmanager
    def deleting(self, record):
        """Serialize deletion with task saves, including writes by an older running process."""
        task = record["id"]
        with self.connect(write=True) as db:
            self.check_deletion(db, record)
            # Keep only the retired ID. A SQLite trigger also protects the old writer
            # that has already loaded task.json and could otherwise recreate it.
            db.execute("CREATE TABLE IF NOT EXISTS deleted_tasks (id TEXT PRIMARY KEY)")
            db.execute("""CREATE TRIGGER IF NOT EXISTS refuse_deleted_task BEFORE INSERT ON tasks
                          WHEN EXISTS (SELECT 1 FROM deleted_tasks WHERE id=NEW.id)
                          BEGIN SELECT RAISE(ABORT, 'task was permanently deleted'); END""")
            db.execute("INSERT INTO deleted_tasks VALUES (?)", (task,))
            # channel_posts is optional and cascades from messages on its foreign key.
            for table in ("messages", "todos", "principals"):
                db.execute("DELETE FROM " + table + " WHERE task_id=?", (task,))
            db.execute("DELETE FROM tasks WHERE id=?", (task,))
            yield

    def task(self, db, actor, task_id):
        actor.require(task_id)
        row = db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not row:
            raise ValueError("unknown task")
        return row

    def scope(self, db, actor, task):
        """The table that holds a conversation, and whether it takes new messages."""
        if task == DIRECT:
            if actor.role == INNER or actor.task is not None:
                raise PermissionError("the direct conversation is between the user and the supervisor")
            return DIRECT_TABLE, True
        return TASK_TABLE, self.task(db, actor, task)["status"] == "open"

    def issue(self, role: str, task: Optional[str] = None) -> str:
        if (role, task is None) not in ((SUPERVISOR, True), (INNER, False)):
            raise PermissionError("invalid agent scope")
        token = secrets.token_urlsafe(32)
        with self.connect(write=True) as db:
            if task is not None:
                self.task(db, Principal(SUPERVISOR), task)
            db.execute("DELETE FROM principals WHERE role = ? AND task_id IS ?", (role, task))
            db.execute("INSERT INTO principals VALUES (?, ?, ?)", (_digest(token), role, task))
        return token

    def principal(self, token: str) -> Principal:
        if not token:
            raise PermissionError("a messaging capability is required")
        with self.connect() as db:
            row = db.execute("SELECT role, task_id FROM principals WHERE digest = ?", (_digest(token),)).fetchone()
        if not row:
            raise PermissionError("invalid messaging capability")
        return Principal(row["role"], row["task_id"])

    @staticmethod
    def revision(db) -> int:
        db.execute("UPDATE message_clock SET revision = revision + 1 WHERE id = 1")
        return db.execute("SELECT revision FROM message_clock WHERE id = 1").fetchone()[0]

    def send(self, actor, task, receiver, content, priority="normal", request=None, event=None, reply_to=None):
        if reply_to is not None and request is not None:
            raise ValueError("A private request key cannot be used for a channel reply.")
        with self.connect(write=True) as db:
            message = self.send_in(db, actor, task, receiver, content, priority, request, event)
            if reply_to is not None:
                telegram_posts.answer(db, message, reply_to)
            return message

    def observe(self, db, task, event, priority):
        """``(event as stored, surfaced)`` for what a worker declared with its report.

        Compared with the last event of the same topic and metric that the supervisor
        was shown. Whatever is not a well-formed event of this task, and whatever the
        worker marked high or urgent, is delivered.
        """
        db.execute(_EVENTS)
        if isinstance(event, dict):
            event = {"task": task, **event}
        stored = json.dumps(event, ensure_ascii=False)
        if len(stored) > MAX_CONTENT:
            raise ValueError(f"an event holds at most {MAX_CONTENT} characters")
        key = identity(event)
        if not key or key[0] != task or priority >= PRIORITIES["high"]:
            return stored, True
        # Only delivered events are read, newest first, until one is about the same object.
        shown = (json.loads(row[0]) for row in db.execute(
            """SELECT e.event FROM messages m JOIN message_events e ON e.message_id = m.id
               WHERE m.task_id = ? AND e.surfaced = 1 ORDER BY m.id DESC""", (task,)))
        return stored, should_surface(event, next((seen for seen in shown if identity(seen) == key), None))

    @staticmethod
    def with_events(db, rows):
        """Messages of one conversation as dictionaries, each with the event its sender declared, if any."""
        rows = [dict(row) for row in rows]
        # A direct message has an id sequence of its own, and never an event.
        ids = [row["id"] for row in rows if row["task_id"] != DIRECT]
        if ids and _has_table(db, "message_events"):
            found = {row[0]: row for row in db.execute(
                f"""SELECT message_id, event, surfaced FROM message_events
                    WHERE message_id IN ({','.join('?' * len(ids))})""", ids)}
            for row in rows:
                if row["id"] in found:
                    row.update(event=json.loads(found[row["id"]][1]), surfaced=bool(found[row["id"]][2]))
        return rows

    def send_in(self, db, actor, task, receiver, content, priority, request=None, event=None):
        """Queue a message and its scheduling decision in the same write transaction.

        ``request`` is a key the sender chose for this one message of the direct
        conversation: sending it again returns the message already stored, so a
        retry after a lost answer does not say the same thing twice.

        ``event`` is what a worker's report observed and concluded. The message is
        stored either way; one that ``should_surface`` finds tells nothing new is
        filed as read, so it neither wakes the supervisor nor enters its inbox, and
        ``history`` returns it when asked for filed reports.
        """
        channel = USER if USER in (actor.role, receiver) else INNER
        if (actor.role, receiver) not in ((USER, SUPERVISOR), (SUPERVISOR, USER),
                                         (INNER, SUPERVISOR), (SUPERVISOR, INNER)):
            raise PermissionError("this sender cannot message that recipient")
        content, priority = _content(content), _priority(priority)
        table, accepting = self.scope(db, actor, task)
        if not accepting:
            raise ValueError("task is closed")
        fields = {"task_id": task, "sender": actor.role, "receiver": receiver, "channel": channel,
                  "content": content, "priority": priority, "status": "unread"}
        if table == DIRECT_TABLE:
            if channel != USER:
                raise PermissionError("the direct conversation is between the user and the supervisor")
            fields["request"] = _request(request)
            sent = db.execute("SELECT * FROM direct_messages WHERE request = ?", (request,)).fetchone()
            if sent:
                # Only the very same message is a retry. Anything else under a used key is
                # refused aloud: answering it with the old row would lose the new message.
                if (sent["sender"], sent["content"], sent["priority"]) != (actor.role, content, priority):
                    raise ValueError("this request key already belongs to a different message")
                return dict(sent)
        elif request is not None:
            raise ValueError("only the direct conversation takes a request key")
        stored = None
        if event is not None:
            if (actor.role, receiver) != (INNER, SUPERVISOR):
                raise ValueError("only a worker's report to the supervisor takes an event")
            stored, surfaced = self.observe(db, task, event, priority)
            if not surfaced:
                fields["status"] = "read"
        fields.update(created_at=self.clock(), revision=self.revision(db))
        cursor = db.execute(f"INSERT INTO {table}({', '.join(fields)}) VALUES ({', '.join('?' * len(fields))})",
                            tuple(fields.values()))
        if stored:
            db.execute("INSERT INTO message_events VALUES (?, ?, ?)", (cursor.lastrowid, stored, surfaced))
        return self.with_events(db, db.execute(f"SELECT * FROM {table} WHERE id = ?", (cursor.lastrowid,)))[0]

    def share(self, actor, task, content, priority="normal"):
        """One user post, addressed to the supervisor and explicitly shared with this task's worker."""
        if actor.role != USER:
            raise PermissionError("only the user can share a post")
        if task == DIRECT:
            raise PermissionError("a direct conversation has no worker")
        with self.connect(write=True) as db:
            message = self.send_in(db, actor, task, SUPERVISOR, SHARED_PREFIX + _content(content), priority)
            db.execute(_POSTS)
            db.execute("CREATE INDEX IF NOT EXISTS posts_by_task ON channel_posts(task_id, message_id)")
            db.execute("""CREATE INDEX IF NOT EXISTS posts_unread ON channel_posts(task_id, message_id)
                          WHERE worker_read_at IS NULL""")
            db.execute("INSERT INTO channel_posts(message_id, task_id, worker_revision) VALUES (?, ?, ?)",
                       (message["id"], task, message["revision"]))
            return message

    def _inbox(self, db, actor, task):
        condition, values = self.inbox_filter(actor, task)
        query = f"SELECT * FROM messages WHERE {condition}"
        if actor.role != INNER and task in (None, DIRECT):
            # A task and a direct message can have the same numeric id. Keep task_id
            # with the result, and never expose the user's idempotency key to the inbox.
            query += f""" UNION ALL SELECT id, task_id, sender, receiver, channel, content,
                          priority, status, created_at, read_at, revision
                          FROM direct_messages WHERE {condition}"""
            values += values
        if actor.role == INNER and _has_posts(db):
            query += f" UNION ALL SELECT m.* {_POST_JOIN} WHERE p.worker_read_at IS NULL"
            if task is not None:
                query += " AND p.task_id=?"
                values += (task,)
        return query, values

    def receive(self, actor, *, task=None, limit=20, wait=0):
        _page(limit)
        if type(wait) not in (int, float) or not 0 <= wait <= 45:
            raise ValueError("wait must be between 0 and 45 seconds")
        scope = actor.task if task is None else task
        deadline = self.clock() + wait
        while True:
            with self.connect() as db:
                query, values = self._inbox(db, actor, scope)
                ready = db.execute(query + " LIMIT 1", values).fetchone() is not None
            if ready:
                with self.connect(write=True) as db:
                    # Recheck both queues under the writer lock, including a concurrent first share.
                    query, values = self._inbox(db, actor, scope)
                    # The original message id orders a worker's task and shared queue.
                    # Only the global inbox combines two id sequences. Before a receipt,
                    # the revision is the insertion order across both tables.
                    order = "revision" if scope is None and actor.role != INNER else "id"
                    rows = list(db.execute(query + f" ORDER BY priority DESC, {order} LIMIT ?", (*values, limit)))
                    if rows:
                        private = [r["id"] for r in rows if r["task_id"] == DIRECT]
                        ordinary = [r["id"] for r in rows if r["task_id"] != DIRECT and r["receiver"] == actor.role]
                        posts = [r["id"] for r in rows if r["receiver"] != actor.role]
                        now = self.clock()
                        receipt = self.mark_read(db, ordinary, posts, now, private)
                        received = [dict(row, status="read", read_at=now,
                                         revision=row["revision"] if row["task_id"] == DIRECT and actor.role == USER
                                         else receipt) for row in rows]
                        return telegram_posts.annotate(db, received) if actor.role == SUPERVISOR else received
            remaining = deadline - self.clock()
            if remaining <= 0:
                return []
            self.sleep(min(0.5, remaining))

    @staticmethod
    def inbox_filter(actor, task):
        if task is not None:
            actor.require(task)
            return "receiver = ? AND task_id = ? AND status = 'unread'", (actor.role, task)
        return "receiver = ? AND status = 'unread'", (actor.role,)

    def unread(self, receiver):
        with self.connect() as db:
            query, values = self._inbox(db, Principal(receiver), None)
            return {row["task_id"]: (row["total"], row["latest"]) for row in db.execute(
                f"SELECT task_id, count(*) AS total, max(id) AS latest FROM ({query}) GROUP BY task_id", values)}

    def direct_state(self):
        """What the direct conversation asks of the supervisor: messages it has not read,
        a user message it has read and not answered (``awaiting``), and when it was last used."""
        with self.connect() as db:
            unread = db.execute("""SELECT count(*) FROM direct_messages
                                   WHERE receiver = 'supervisor' AND status = 'unread'""").fetchone()[0]
            # A reply only covers messages the supervisor had already read.
            # A question received during that reply may be read later, then
            # interrupted. Its receipt must outlive both the reply and its display.
            awaiting = db.execute("""SELECT EXISTS (
                SELECT 1 FROM direct_messages WHERE sender='user' AND revision > COALESCE((
                    SELECT revision FROM direct_messages WHERE sender='supervisor' ORDER BY id DESC LIMIT 1
                ), 0))""").fetchone()[0]
            last = db.execute("SELECT created_at FROM direct_messages ORDER BY id DESC LIMIT 1").fetchone()
        return {"unread": unread, "awaiting": bool(awaiting),
                "last_at": last["created_at"] if last else None}

    def reserve_task(self, request, task_id):
        """``(task id, new)``: the task that answers a direct request.

        The first call records ``task_id`` for the user's message ``request``
        before anything is created; every later call gets that same id back, so
        creating again after an interruption cannot make a second task.
        """
        if type(request) is not int or not 0 < request < 2**63:
            raise ValueError("unknown direct request")
        with self.connect(write=True) as db:
            asked = db.execute("SELECT sender FROM direct_messages WHERE id = ?", (request,)).fetchone()
            if not asked or asked["sender"] != USER:
                raise ValueError("unknown direct request: give the id of the user's message that asked for the task")
            new = db.execute("INSERT OR IGNORE INTO direct_tasks VALUES (?, ?, ?)",
                             (request, task_id, self.clock())).rowcount == 1
            reserved = db.execute("SELECT task_id FROM direct_tasks WHERE message_id = ?", (request,)).fetchone()
            return reserved[0], new

    def release_task(self, request):
        """Forget the reservation of a task that could not be created, so the request can be tried again."""
        with self.connect(write=True) as db:
            db.execute("DELETE FROM direct_tasks WHERE message_id = ?", (request,))

    def closed_conversations(self, limit=20, *, with_worktrees=frozenset()):
        """``(records, older)``: closed tasks with a user conversation or a managed worktree.

        Every one that holds a message the user has not read comes first,
        however long ago it was closed and however many there are: a reply
        nobody can select is a reply lost.  Then the most recently updated of
        the others, ``limit`` of them; ``older`` says that more exist, and a
        larger ``limit`` reaches them.
        """
        unread = "EXISTS (SELECT 1 FROM messages WHERE task_id=t.id AND receiver='user' AND status='unread')"
        query = """SELECT record FROM tasks AS t WHERE status='closed' AND %s AND (EXISTS (
                     SELECT 1 FROM messages WHERE task_id=t.id AND channel='user') OR has_worktree(t.id))
                     ORDER BY updated_at DESC, id LIMIT ?"""
        with self.connect() as db:
            # Filter before LIMIT so both kinds share one page, without an unbounded IN list.
            db.create_function("has_worktree", 1, with_worktrees.__contains__)
            waiting = [json.loads(row[0]) for row in db.execute(query % unread, (-1,))]
            recent = [json.loads(row[0]) for row in db.execute(query % ("NOT " + unread), (limit + 1,))]
        return waiting + recent[:limit], len(recent) > limit

    def scheduled(self):
        with self.connect() as db:
            rows = db.execute("SELECT record FROM tasks WHERE status = 'open' ORDER BY updated_at, id")
            records = [json.loads(row[0]) for row in rows]
            return [record for record in records if record.get("shared_supervisor")]

    def mark_read(self, db, ids, posts, now, private=()):
        version = self.revision(db)
        for table, batch in ((TASK_TABLE, ids), (DIRECT_TABLE, private)):
            if batch:
                placeholders = ",".join("?" for _ in batch)
                # A direct reply's revision records when it was sent. Viewing it
                # changes the receipt, never which user messages it answered.
                revision = "CASE WHEN receiver='user' THEN revision ELSE ? END" if table == DIRECT_TABLE else "?"
                db.execute(f"""UPDATE {table} SET status='read', read_at=?, revision={revision}
                               WHERE status='unread' AND id IN ({placeholders})""", (now, version, *batch))
        if posts:
            placeholders = ",".join("?" for _ in posts)
            db.execute(f"""UPDATE channel_posts SET worker_read_at=?, worker_revision=?
                           WHERE worker_read_at IS NULL AND message_id IN ({placeholders})""", (now, version, *posts))
        return version

    def conversation(self, actor, task, *, before=0, after=None, limit=50, acknowledge=True):
        """User-only channel, with keyset history and a cursor that includes read receipts."""
        if actor.role != USER:
            raise PermissionError("the console conversation belongs to the user")
        limit = _window(before, after, limit)
        with self.connect(write=acknowledge) as db:
            if not acknowledge:
                # A preview must read the page and its revision from one snapshot.
                db.execute("BEGIN")
            table, _accepting = self.scope(db, actor, task)
            scope = "task_id = ? AND channel = 'user'"
            if after is None:
                rows = list(db.execute(f"""SELECT * FROM {table} WHERE {scope} AND id < ?
                                            ORDER BY id DESC LIMIT ?""", (task, before or 2**63 - 1, limit)))
                rows.reverse()
            else:
                # Don't split a revision shared by a batch of receipts.
                rows = list(db.execute(f"""SELECT * FROM {table} WHERE {scope} AND revision > ?
                                            ORDER BY revision, id LIMIT ?""", (task, after, limit)))
                if rows:
                    last = rows[-1]
                    rows.extend(db.execute(f"""SELECT * FROM {table} WHERE {scope} AND revision = ? AND id > ?
                                               ORDER BY id""", (task, last["revision"], last["id"])))
            messages = [dict(row) for row in rows]
            cursor = (db.execute("SELECT revision FROM message_clock WHERE id=1").fetchone()[0]
                      if after is None else max((row["revision"] for row in rows), default=after))
            ids = [row["id"] for row in messages if row["receiver"] == USER and row["status"] == "unread"]
            if acknowledge and ids:
                now = self.clock()
                if table == DIRECT_TABLE:
                    version = self.mark_read(db, (), (), now, ids)
                else:
                    version = self.mark_read(db, ids, (), now)
                    # Read, a closed conversation is listed by recency, no longer for its unread
                    # reply: it is the most recent then, so reading it does not make it vanish.
                    db.execute("UPDATE tasks SET updated_at=? WHERE id=? AND status='closed'",
                               (self.clock(), task))
                for row in messages:
                    if row["id"] in ids:
                        row.update(status="read", revision=row["revision"] if table == DIRECT_TABLE else version,
                                   read_at=now)
                if after is None:
                    cursor = version
            return {"messages": messages, "cursor": cursor}

    def schedule(self, actor, task):
        with self.connect() as db:
            result = dict(self.task(db, actor, task))
            result.pop("record")
            for field in ("worktrees", "outcomes"):
                result[field] = json.loads(result[field])
            result["todos"] = [dict(row) for row in db.execute(
                "SELECT * FROM todos WHERE task_id = ? ORDER BY priority DESC, id", (task,))]
            return result

    def channel(self, actor, task, *, before=0, after=None, limit=31):
        """Read the agents' exchange and explicit user posts by immutable ID, without receipts."""
        if actor.role != USER:
            raise PermissionError("the console channel belongs to the user")
        return self._channel(actor, task, before, after, _window(before, after, limit))

    def _channel(self, actor, task, before, after, limit, filed=True):
        sign, order, cursor = ("<", "DESC", before or 2**63 - 1) if after is None else (">", "ASC", after)
        with self.connect() as db:
            # The schema lookup and the page must see the same snapshot during a first share.
            db.execute("BEGIN")
            self.task(db, actor, task)
            query = f"""SELECT m.*, NULL AS worker_read_at, NULL AS worker_revision
                        FROM messages m WHERE m.task_id=? AND m.channel='inner' AND m.id {sign} ?"""
            if not filed and _has_table(db, "message_events"):
                query += f" AND m.id NOT IN ({_FILED})"
            values = (task, cursor)
            if _has_posts(db):
                query += f""" UNION ALL SELECT m.*, p.worker_read_at, p.worker_revision {_POST_JOIN}
                              WHERE p.task_id=? AND p.message_id {sign} ?"""
                values += (task, cursor)
            rows = db.execute(query + f" ORDER BY id {order} LIMIT ?", (*values, limit))
            messages = []
            for row in rows:
                item = dict(row)
                at, revision = item.pop("worker_read_at"), item.pop("worker_revision")
                if actor.role == INNER and revision is not None:
                    item.update(status="unread" if at is None else "read", read_at=at, revision=revision)
                messages.append(item)
            return messages

    def history(self, actor, task, *, before=0, limit=30, filed=False):
        """Recover previous deliveries and inspect receipts without changing inbox state.

        ``filed`` adds the reports that were kept without delivery, and gives every
        report the event its worker declared.
        """
        limit = _window(before, None, limit)
        if actor.role == INNER:
            rows = self._channel(actor, task, before, None, limit, filed=bool(filed))
            if not filed:
                return rows
            with self.connect() as db:
                return self.with_events(db, rows)
        with self.connect() as db:
            table, _accepting = self.scope(db, actor, task)
            where = "task_id=? AND id < ?"
            values = (task, before or 2**63 - 1)
            if actor.role != SUPERVISOR:
                where += " AND channel=?"
                values += (actor.role,)
            if not filed and table == TASK_TABLE and _has_table(db, "message_events"):
                where += f" AND id NOT IN ({_FILED})"
            rows = [dict(row) for row in db.execute(
                f"SELECT * FROM {table} WHERE {where} ORDER BY id DESC LIMIT ?", (*values, limit))]
            if actor.role == SUPERVISOR:
                telegram_posts.annotate(db, rows)
            return self.with_events(db, rows) if filed else rows

    def todo(self, actor, task, content="", priority="normal", status="pending", item=None):
        if actor.role == USER or status not in TODO_STATES:
            raise ValueError("invalid task item status or principal")
        with self.connect(write=True) as db:
            if self.task(db, actor, task)["status"] != "open":
                raise ValueError("task is closed")
            now = self.clock()
            if item is None:
                item = db.execute("INSERT INTO todos VALUES (NULL, ?, ?, ?, ?, ?, ?)",
                                  (task, _content(content), status, _priority(priority), now, now)).lastrowid
            else:
                result = db.execute("UPDATE todos SET status=?, updated_at=? WHERE id=? AND task_id=?",
                                    (status, now, item, task))
                if not result.rowcount:
                    raise ValueError("unknown task item")
            db.execute("UPDATE tasks SET updated_at=? WHERE id=?", (now, task))
            return dict(db.execute("SELECT * FROM todos WHERE id=?", (item,)).fetchone())
