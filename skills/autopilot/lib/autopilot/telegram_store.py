"""One Telegram pairing. Keep message bodies and read receipts in Messaging alone."""
import json
import re
import sqlite3
from contextlib import contextmanager

from .messaging import DIRECT, DIRECT_TABLE, SUPERVISOR, TASK_TABLE, USER, Principal
from .storage import Preserve, read_regular
from .task import check_task_id


def _number(value, minimum=0):
    if type(value) is not int or not minimum <= value < 2**63 - 1:
        raise ValueError("invalid Telegram identifier")
    return value


class TelegramStore:
    def __init__(self, shared, binding):
        if not re.fullmatch("[a-f0-9]{32}", binding):
            raise ValueError("invalid Telegram binding")
        self.home, self.messages, self.binding = shared.home, shared.messages, binding

    def initialize(self, offset):
        """Set the cutoff for both directions in one transaction, including on re-pair."""
        with self.messages.connect(write=True) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS telegram_state (
                id INTEGER PRIMARY KEY CHECK(id=1), binding TEXT NOT NULL, offset INTEGER NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS telegram_topics (
                task TEXT PRIMARY KEY NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
                thread INTEGER NOT NULL UNIQUE)""")
            # NULL identifies a reply to a direct message. No row means no known target.
            db.execute("""CREATE TABLE IF NOT EXISTS telegram_replies (
                message INTEGER PRIMARY KEY, task TEXT REFERENCES tasks(id) ON DELETE CASCADE)""")
            db.execute("CREATE INDEX IF NOT EXISTS telegram_replies_by_task ON telegram_replies(task)")
            # Revisions change on read. Message IDs can be reused after task deletion.
            # Queue inserts alone, in commit order, and remove references on deletion.
            db.execute("""CREATE TABLE IF NOT EXISTS telegram_outbox (
                id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT NOT NULL,
                message INTEGER UNIQUE REFERENCES messages(id) ON DELETE CASCADE,
                direct INTEGER UNIQUE REFERENCES direct_messages(id) ON DELETE CASCADE)""")
            for source, column in ((TASK_TABLE, "message"), (DIRECT_TABLE, "direct")):
                db.execute(f"""CREATE TRIGGER IF NOT EXISTS telegram_{source} AFTER INSERT ON {source}
                    WHEN NEW.sender='supervisor' AND NEW.receiver='user' AND NEW.channel='user'
                    BEGIN INSERT INTO telegram_outbox(scope, {column})
                          SELECT NEW.task_id, NEW.id FROM telegram_state; END""")
            db.execute("DELETE FROM telegram_topics")
            db.execute("DELETE FROM telegram_replies")
            db.execute("DELETE FROM telegram_outbox")
            db.execute("INSERT OR REPLACE INTO telegram_state VALUES (1, ?, ?)", (self.binding, _number(offset)))

    @contextmanager
    def _transaction(self):
        with self.messages.connect(write=True) as db:
            row = db.execute("SELECT offset FROM telegram_state WHERE binding=?", (self.binding,)).fetchone()
            if not row:
                raise ValueError("Telegram pairing changed")
            yield db, row[0]

    def disconnect(self):
        """Remove the trigger's source row and stop retaining delivery references."""
        with self.messages.connect(write=True) as db:
            if db.execute("DELETE FROM telegram_state WHERE binding=?", (self.binding,)).rowcount:
                db.execute("DELETE FROM telegram_topics")
                db.execute("DELETE FROM telegram_replies")
                db.execute("DELETE FROM telegram_outbox")

    def offset(self):
        with self._transaction() as (_, offset):
            return offset

    def skip(self, update_id):
        with self._transaction() as (db, _):
            db.execute("UPDATE telegram_state SET offset=max(offset, ?)", (_number(update_id) + 1,))

    def _check_task(self, db, scope):
        if not isinstance(scope, str) or scope in self.home.RESERVED:
            raise ValueError("invalid task")
        row = self.messages.task(db, Principal(USER), check_task_id(scope))
        try:
            path = self.home.supervision(scope) / "task.json"
            disk = json.loads(read_regular(path, 64 * 1024 * 1024))
        except (OSError, Preserve) as error:
            raise ValueError("task record unavailable") from error
        for record in (disk, json.loads(row["record"])):
            if (not isinstance(record, dict) or record.get("id") != scope or
                    record.get("status") != "open" or record.get("shared_supervisor") is not True):
                raise ValueError("expected an open task managed by the shared supervisor")

    def accept(self, update_id, scope, content):
        """The ordered update cursor is also the deduplication key for both inboxes."""
        with self._transaction() as (db, offset):
            if _number(update_id) < offset:
                return False
            if scope != DIRECT:
                self._check_task(db, scope)
            self.messages.send_in(db, Principal(USER), scope, SUPERVISOR, content, "normal")
            db.execute("UPDATE telegram_state SET offset=?", (update_id + 1,))
            return True

    def next_message(self):
        with self._transaction() as (db, _):
            row = db.execute("""SELECT q.scope, q.id, coalesce(m.content, d.content) AS text, t.record
                FROM telegram_outbox q LEFT JOIN messages m ON m.id=q.message
                LEFT JOIN direct_messages d ON d.id=q.direct LEFT JOIN tasks t ON t.id=q.scope
                ORDER BY q.id LIMIT 1""").fetchone()
            if not row:
                return None
            title = "Supervisor" if row["scope"] == DIRECT else json.loads(row["record"])["title"]
            return dict(scope=row["scope"], id=row["id"], text=row["text"], title=title)

    def delivered(self, scope, id):
        with self._transaction() as (db, _):
            db.execute("DELETE FROM telegram_outbox WHERE scope=? AND id=?", (scope, id))

    def topic(self, scope):
        with self._transaction() as (db, _):
            row = db.execute("SELECT thread FROM telegram_topics WHERE task=?", (scope,)).fetchone()
            return row[0] if row else None

    def scope(self, thread_id):
        with self._transaction() as (db, _):
            row = db.execute("SELECT task FROM telegram_topics WHERE thread=?", (_number(thread_id, 1),)).fetchone()
            return row[0] if row else None

    def bind_topic(self, scope, thread_id):
        with self._transaction() as (db, _):
            try:
                db.execute("INSERT INTO telegram_topics VALUES (?, ?)", (scope, _number(thread_id, 1)))
            except sqlite3.IntegrityError as error:
                raise ValueError("unknown task or conflicting Telegram topic") from error

    def bind_reply(self, message_id, scope):
        if not isinstance(scope, str):
            raise ValueError("invalid reply target")
        with self._transaction() as (db, _):
            try:
                db.execute("INSERT INTO telegram_replies VALUES (?, ?)",
                           (_number(message_id, 1), None if scope == DIRECT else scope))
            except sqlite3.IntegrityError as error:
                raise ValueError("unknown task or conflicting Telegram message") from error

    def reply_scope(self, message_id):
        with self._transaction() as (db, _):
            row = db.execute("SELECT coalesce(task, ?) FROM telegram_replies WHERE message=?",
                             (DIRECT, _number(message_id, 1))).fetchone()
            return row[0] if row else None
