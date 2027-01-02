"""Opt-in channel posts go to Supervisor. An explicit reply goes only to the source channel."""
import time
from uuid import uuid4

from .lock import locked
from .telegram_api import TelegramError


class SetupError(Exception):
    """Only fixed, operator-facing messages may cross the HTTP boundary."""


def check_publishers(bot, chat, owner):
    # Telegram can omit the author of a channel post. Never trust a signature.
    # Include bot administrators too, otherwise a second bot could issue commands.
    admins = bot.call("getChatAdministrators", chat_id=chat, return_bots=True)
    publishers = {(entry["user"]["id"], entry["user"]["is_bot"]) for entry in admins
                  if entry["status"] == "creator" or entry.get("can_post_messages") is True}
    if publishers != {(owner, False), (bot.id, True)}:
        raise SetupError("Only the paired account and this bot may have permission to post in this channel.")


def installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='telegram_two_way'").fetchone()


def enable(db, version):
    if db.execute("""SELECT 1 FROM telegram_channel a JOIN telegram_channel b USING(chat)
                     WHERE a.version=? AND a.version!=b.version""", (version,)).fetchone():
        raise SetupError("Use a separate channel for each project to enable two-way replies.")
    # Never inherit consent from another channel, pairing or a prior enable.
    db.execute("""CREATE TABLE IF NOT EXISTS telegram_two_way (
        version TEXT PRIMARY KEY REFERENCES telegram_channel(version) ON DELETE CASCADE,
        epoch TEXT NOT NULL UNIQUE, since INTEGER NOT NULL)""")
    # A published message has no question. Remember receipts for every part to reject echoes.
    db.execute("""CREATE TABLE IF NOT EXISTS telegram_channel_posts (
        epoch TEXT NOT NULL REFERENCES telegram_two_way(epoch) ON DELETE CASCADE,
        post INTEGER NOT NULL, question INTEGER UNIQUE REFERENCES direct_messages(id) ON DELETE CASCADE,
        PRIMARY KEY(epoch,post))""")
    # Retain the public origin in local history after disabling, without retaining a destination.
    db.execute("""CREATE TABLE IF NOT EXISTS telegram_channel_sources (
        question INTEGER PRIMARY KEY REFERENCES direct_messages(id) ON DELETE CASCADE,
        project TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS telegram_channel_answers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        message INTEGER NOT NULL UNIQUE REFERENCES direct_messages(id) ON DELETE CASCADE,
        question INTEGER NOT NULL REFERENCES telegram_channel_posts(question) ON DELETE CASCADE,
        part INTEGER NOT NULL DEFAULT 0, retry_at REAL NOT NULL DEFAULT 0, error INTEGER)""")
    db.execute("CREATE INDEX IF NOT EXISTS telegram_channel_answers_by_question ON telegram_channel_answers(question)")
    db.execute("INSERT INTO telegram_two_way VALUES (?,?,?)", (version, uuid4().hex, int(time.time())))


def settings(db, version):
    if installed(db):
        return db.execute("""SELECT d.epoch,count(a.message) AS pending,max(a.error) AS error
            FROM telegram_two_way d LEFT JOIN telegram_channel_posts p USING(epoch)
            LEFT JOIN telegram_channel_answers a USING(question) WHERE d.version=? GROUP BY d.version""",
                          (version,)).fetchone()


def _id(number):
    return type(number) is int and 0 < number < 2**52


def published(db, version, result):
    number = result.get("message_id")
    if _id(number) and installed(db):
        db.execute("""INSERT OR IGNORE INTO telegram_channel_posts
            SELECT epoch,?,NULL FROM telegram_two_way WHERE version=?""", (number, version))


def match(store, bot, message, owner):
    chat = message.get("chat", {})
    number, date = message.get("message_id"), message.get("date")
    if (chat.get("type") != "channel" or type(chat.get("id")) is not int or not _id(number) or not _id(date)
            or message.keys() & {"forward_origin", "forward_date", "via_bot", "sender_business_bot",
                                 "is_automatic_forward", "edit_date", "suggested_post_info"}
            or not all(isinstance(message.get(k, ""), str) for k in ("text", "caption"))):
        return None
    sender = message.get("from", {})
    author = message.get("sender_chat", chat)
    if (author.get("type") != "channel" or author.get("id") != chat["id"] or
            ("from" in message and (sender.get("id") != owner or sender.get("is_bot") is not False))):
        return None
    # An echo may arrive before the publisher has saved Telegram's receipt.
    with locked(store.home.telegram / "channel.lock"), store._transaction() as (db, _):
        if not installed(db):
            return None
        row = db.execute("""SELECT d.epoch,c.project,c.files FROM telegram_two_way d
            JOIN telegram_channel c USING(version) WHERE c.chat=? AND d.since<?
            AND NOT EXISTS (SELECT 1 FROM telegram_channel_posts p WHERE p.epoch=d.epoch AND p.post=?)""",
                         (chat["id"], date, number)).fetchone()
    if not row or (not row["files"] and not message.get("text")):
        return None
    try:
        check_publishers(bot, chat["id"], owner)
    except SetupError:
        return None
    except TelegramError as error:
        if error.code not in (400, 403):
            raise
        return None
    return dict(row, post=number)


def accept(db, post, message):
    # A file download may have outlived the operator's consent.
    saved = db.execute("""INSERT OR IGNORE INTO telegram_channel_posts
        SELECT epoch,?,? FROM telegram_two_way WHERE epoch=?""", (post["post"], message["id"], post["epoch"]))
    if not saved.rowcount:
        raise ValueError("This channel post is no longer available.")
    db.execute("INSERT INTO telegram_channel_sources VALUES (?,?)", (message["id"], post["project"]))


def annotate(db, rows):
    """Only expose local IDs to Supervisor. Never let a model specify a Telegram chat."""
    questions = {r["id"]: r for r in rows if r["sender"] == "user" and r["task_id"] == "@supervisor"}
    if questions and installed(db):
        marks = ",".join("?" * len(questions))
        for question, project in db.execute(f"SELECT question,project FROM telegram_channel_sources WHERE question IN ({marks})",
                                            tuple(questions)):
            questions[question].update(reply_to=question, telegram_project=project, telegram_channel=True)
    return rows


def answer(db, message, reply_to, *, file=False):
    if (message["sender"] != "supervisor" or message["receiver"] != "user" or
            message["task_id"] != "@supervisor" or not _id(reply_to) or not installed(db)):
        raise ValueError("Choose a Telegram channel post from the Supervisor inbox.")
    # Replace the private delivery in the same transaction. Never redirect the next
    # unrelated message, even when questions arrive concurrently from several channels.
    queued = db.execute("""INSERT INTO telegram_channel_answers(message,question)
        SELECT ?,p.question FROM telegram_channel_posts p
        JOIN telegram_two_way d USING(epoch) JOIN telegram_channel c USING(version)
        WHERE p.question=? AND (c.files OR NOT ?)""", (message["id"], reply_to, file))
    if not queued.rowcount:
        raise ValueError("Check the post, channel settings and file permissions. Do not retry privately.")
    db.execute("DELETE FROM telegram_outbox WHERE direct=?", (message["id"],))


def next_answer(db, binding, now):
    if installed(db):
        return db.execute("""SELECT a.id,a.message,a.part,d.version,d.epoch,c.chat,c.files,
            p.post AS reply_to,m.task_id,m.content FROM telegram_channel_answers a
            JOIN telegram_channel_posts p USING(question) JOIN telegram_two_way d USING(epoch)
            JOIN telegram_channel c USING(version) JOIN telegram_state s ON s.id=c.pair
            JOIN direct_messages m ON m.id=a.message
            WHERE s.binding=? AND a.retry_at<=? ORDER BY a.id LIMIT 1""", (binding, now)).fetchone()
