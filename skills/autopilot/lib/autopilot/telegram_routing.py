"""Decide Telegram destinations once, before either outbox can send a task update."""
import json

from .console_context import projects
from .console_redact import activity_text
from .task import Task


def catalog(home, db):
    names = {}
    for row in db.execute("SELECT record FROM tasks ORDER BY created_at DESC"):
        for name in projects(Task(home, json.loads(row["record"])), activity_text):
            names.setdefault(name.lower(), name)
    return sorted(names.values(), key=str.lower)


def install(db):
    # v0.27 used the pairing ID as the primary key, allowing just one channel.
    # Upgrade on the first configuration change, inside the writer's transaction.
    columns = {row["name"] for row in db.execute("PRAGMA table_info(telegram_channel)")}
    if "project" in columns:
        return
    if columns:
        db.execute("DROP TRIGGER telegram_channel_enqueue")
        db.execute("ALTER TABLE telegram_channel RENAME TO old_telegram_channel")
        db.execute("ALTER TABLE telegram_channel_queue RENAME TO old_telegram_channel_queue")
    db.execute("""CREATE TABLE telegram_channel (
        project TEXT NOT NULL PRIMARY KEY COLLATE NOCASE,
        pair INTEGER NOT NULL REFERENCES telegram_state(id) ON DELETE CASCADE,
        version TEXT NOT NULL UNIQUE, chat INTEGER NOT NULL, title TEXT NOT NULL, username TEXT NOT NULL,
        files INTEGER NOT NULL, error INTEGER, retry_at REAL NOT NULL DEFAULT 0)""")
    db.execute("""CREATE TABLE telegram_channel_queue (
        id INTEGER NOT NULL, version TEXT NOT NULL REFERENCES telegram_channel(version) ON DELETE CASCADE,
        message INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE, part INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(id,version))""")
    if columns:
        db.execute("INSERT INTO telegram_channel SELECT '',* FROM old_telegram_channel")
        db.execute("INSERT INTO telegram_channel_queue SELECT * FROM old_telegram_channel_queue")
        db.execute("DROP TABLE old_telegram_channel_queue")
        db.execute("DROP TABLE old_telegram_channel")
    # Producers include long-running workers on older releases. No connection-local
    # function may be required to insert messages. Only new task posts get markers.
    db.execute("""CREATE TABLE telegram_routes (
        id INTEGER PRIMARY KEY REFERENCES telegram_outbox(id) ON DELETE CASCADE, repos TEXT NOT NULL)""")
    db.execute("""CREATE TRIGGER telegram_channel_enqueue AFTER INSERT ON telegram_outbox
        WHEN NEW.message IS NOT NULL AND EXISTS (SELECT 1 FROM telegram_channel) BEGIN
        INSERT INTO telegram_routes SELECT NEW.id,worktrees FROM tasks WHERE id=NEW.scope; END""")


def waiting(db):
    return (db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='telegram_routes'").fetchone()
            and db.execute("SELECT 1 FROM telegram_routes LIMIT 1").fetchone())


def route(home, db):
    """Run under BEGIN IMMEDIATE before dequeuing or changing subscriptions."""
    if not waiting(db):
        return
    channels = {c["project"].lower(): c for c in db.execute("SELECT * FROM telegram_channel")}
    rows = db.execute("""SELECT q.id,q.message,t.record,r.repos FROM telegram_routes r
        JOIN telegram_outbox q ON q.id=r.id JOIN tasks t ON t.id=q.scope ORDER BY q.id""").fetchall()
    for row in rows:
        record = json.loads(row["record"])
        record["repos"] = json.loads(row["repos"])
        destinations = {}
        for name in projects(Task(home, record), activity_text):
            channel = channels.get(name.lower())
            if channel:
                # A multi-project task can match the same physical channel twice.
                # Prefer the text-only setting when attachment consent differs.
                if channel["chat"] not in destinations or not channel["files"]:
                    destinations[channel["chat"]] = channel
        if destinations:
            # Removing the private row also clears the marker. Delivery retries,
            # including attachment failures, can never fall back to the private chat.
            db.execute("DELETE FROM telegram_outbox WHERE id=?", (row["id"],))
        else:
            db.execute("DELETE FROM telegram_routes WHERE id=?", (row["id"],))
            if "" in channels:
                destinations[channels[""]["chat"]] = channels[""]
        for destination in destinations.values():
            db.execute("INSERT INTO telegram_channel_queue(id,version,message) VALUES (?,?,?)",
                       (row["id"], destination["version"], row["message"]))
