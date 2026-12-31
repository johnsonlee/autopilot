"""Durable task scheduling metadata and role-bound message delivery."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass
from typing import Optional

USER, SUPERVISOR, INNER = "user", "supervisor", "inner"
PRIORITIES = {"low": 0, "normal": 1, "high": 2, "urgent": 3}
TODO_STATES = ("pending", "in_progress", "blocked", "done", "cancelled")
MAX_CONTENT = 16000
PAGE_SIZE = 100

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
"""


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


def _page(limit: int) -> int:
    if type(limit) is not int or not 1 <= limit <= PAGE_SIZE:
        raise ValueError(f"limit must be between 1 and {PAGE_SIZE}")
    return limit


class Messaging:
    def __init__(self, home, clock=time.time, sleep=time.sleep):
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
            if not db.execute("PRAGMA user_version").fetchone()[0]:
                db.execute("PRAGMA journal_mode = WAL")
                db.executescript("BEGIN IMMEDIATE; " + _SCHEMA + "PRAGMA user_version = 1; COMMIT;")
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
        db.execute("""INSERT INTO tasks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                      ON CONFLICT(id) """ + update,
                   (record["id"], record.get("goal", ""), record.get("cwd", ""),
                    json.dumps(record["repos"]), json.dumps({"task": record["outcome"],
                                                             "rounds": record["rounds"]}),
                    record["status"], record["created"], self.clock(), json.dumps(record)))

    def task(self, db, actor, task_id):
        actor.require(task_id)
        row = db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not row:
            raise ValueError("unknown task")
        return row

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

    def send(self, actor, task, receiver, content, priority="normal"):
        with self.connect(write=True) as db:
            return self.send_in(db, actor, task, receiver, content, priority)

    def send_in(self, db, actor, task, receiver, content, priority):
        """Queue a message and its scheduling decision in the same write transaction."""
        channel = USER if USER in (actor.role, receiver) else INNER
        if (actor.role, receiver) not in ((USER, SUPERVISOR), (SUPERVISOR, USER),
                                         (INNER, SUPERVISOR), (SUPERVISOR, INNER)):
            raise PermissionError("this sender cannot message that recipient")
        content, priority = _content(content), _priority(priority)
        if self.task(db, actor, task)["status"] != "open":
            raise ValueError("task is closed")
        cursor = db.execute("""INSERT INTO messages(task_id, sender, receiver, channel, content, priority,
                                 status, created_at, revision) VALUES (?, ?, ?, ?, ?, ?, 'unread', ?, ?)""",
                            (task, actor.role, receiver, channel, content, priority,
                             self.clock(), self.revision(db)))
        return dict(db.execute("SELECT * FROM messages WHERE id = ?", (cursor.lastrowid,)).fetchone())

    def receive(self, actor, *, task=None, limit=20, wait=0):
        _page(limit)
        if type(wait) not in (int, float) or not 0 <= wait <= 45:
            raise ValueError("wait must be between 0 and 45 seconds")
        scope = actor.task if task is None else task
        condition, values = self.inbox_filter(actor, scope)
        query = f"SELECT id FROM messages WHERE {condition} ORDER BY priority DESC, id LIMIT ?"
        deadline = self.clock() + wait
        while True:
            with self.connect() as db:
                ready = db.execute(query, (*values, 1)).fetchone() is not None
            if ready:
                with self.connect(write=True) as db:
                    ids = tuple(row[0] for row in db.execute(query, (*values, limit)))
                    if ids:
                        receipt = self.mark_read(db, ids)
                        rows = db.execute("SELECT * FROM messages WHERE revision = ? ORDER BY priority DESC, id",
                                          (receipt,))
                        return [dict(row) for row in rows]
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
            return {row["task_id"]: (row["total"], row["latest"]) for row in db.execute(
                """SELECT task_id, count(*) AS total, max(id) AS latest FROM messages
                   WHERE receiver = ? AND status = 'unread' GROUP BY task_id""", (receiver,))}

    def closed_conversations(self, limit=20):
        """``(records, older)``: the closed tasks that have a conversation with the user.

        Every one that holds a message the user has not read comes first,
        however long ago it was closed and however many there are: a reply
        nobody can select is a reply lost.  Then the most recently updated of
        the others, ``limit`` of them; ``older`` says that more exist, and a
        larger ``limit`` reaches them.
        """
        unread = "EXISTS (SELECT 1 FROM messages WHERE task_id=t.id AND receiver='user' AND status='unread')"
        query = """SELECT record FROM tasks AS t WHERE status='closed' AND EXISTS (
                     SELECT 1 FROM messages WHERE task_id=t.id AND channel='user')
                     AND %s ORDER BY updated_at DESC, id LIMIT ?"""
        with self.connect() as db:
            waiting = [json.loads(row[0]) for row in db.execute(query % unread, (-1,))]
            recent = [json.loads(row[0]) for row in db.execute(query % ("NOT " + unread), (limit + 1,))]
        return waiting + recent[:limit], len(recent) > limit

    def scheduled(self):
        with self.connect() as db:
            rows = db.execute("SELECT record FROM tasks WHERE status = 'open' ORDER BY updated_at, id")
            records = [json.loads(row[0]) for row in rows]
            return [record for record in records if record.get("shared_supervisor")]

    def mark_read(self, db, ids):
        version = self.revision(db)
        placeholders = ",".join("?" for _ in ids)
        db.execute(f"""UPDATE messages SET status='read', read_at=?, revision=?
                       WHERE status='unread' AND id IN ({placeholders})""", (self.clock(), version, *ids))
        return version

    def conversation(self, actor, task, *, before=0, after=None, limit=50):
        """User-only channel, with keyset history and a cursor that includes read receipts."""
        if actor.role != USER:
            raise PermissionError("the console conversation belongs to the user")
        if before and after is not None:
            raise ValueError("select either message history or live changes")
        limit = _page(limit)
        for cursor in (before, 0 if after is None else after):
            if type(cursor) is not int or not 0 <= cursor < 2**63:
                raise ValueError("invalid message cursor")
        with self.connect(write=True) as db:
            self.task(db, actor, task)
            scope = "task_id = ? AND channel = 'user'"
            if after is None:
                rows = list(db.execute(f"""SELECT * FROM messages WHERE {scope} AND id < ?
                                            ORDER BY id DESC LIMIT ?""", (task, before or 2**63 - 1, limit)))
                rows.reverse()
            else:
                # Don't split a revision shared by a batch of receipts.
                rows = list(db.execute(f"""SELECT * FROM messages WHERE {scope} AND revision > ?
                                            ORDER BY revision, id LIMIT ?""", (task, after, limit)))
                if rows:
                    last = rows[-1]
                    rows.extend(db.execute(f"""SELECT * FROM messages WHERE {scope} AND revision = ? AND id > ?
                                               ORDER BY id""", (task, last["revision"], last["id"])))
            messages = [dict(row) for row in rows]
            cursor = (db.execute("SELECT revision FROM message_clock WHERE id=1").fetchone()[0]
                      if after is None else max((row["revision"] for row in rows), default=after))
            ids = [row["id"] for row in messages if row["receiver"] == USER and row["status"] == "unread"]
            if ids:
                version = self.mark_read(db, ids)
                # Read, a closed conversation is listed by recency, no longer for its unread
                # reply: it is the most recent then, so reading it does not make it vanish.
                db.execute("UPDATE tasks SET updated_at=? WHERE id=? AND status='closed'",
                           (self.clock(), task))
                for row in messages:
                    if row["id"] in ids:
                        row.update(status="read", revision=version, read_at=self.clock())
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

    def history(self, actor, task, *, before=0, limit=30):
        """Recover previous deliveries and inspect receipts without changing inbox state."""
        limit = _page(limit)
        if type(before) is not int or not 0 <= before < 2**63:
            raise ValueError("invalid message cursor")
        with self.connect() as db:
            self.task(db, actor, task)
            where = "task_id=? AND id < ?"
            values = (task, before or 2**63 - 1)
            if actor.role != SUPERVISOR:
                where += " AND channel=?"
                values += (actor.role,)
            return [dict(row) for row in db.execute(
                f"SELECT * FROM messages WHERE {where} ORDER BY id DESC LIMIT ?", (*values, limit))]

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
