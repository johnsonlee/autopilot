"""Only the paired account may reply to a recorded post in its linked discussion."""
from uuid import uuid4

from .telegram_api import TelegramError


class SetupError(Exception):
    """Only fixed, operator-facing messages may cross the HTTP boundary."""


def linked(bot, channel):
    """Use Telegram's association in both directions. Never accept a group ID from the client."""
    try:
        chat = bot.call("getChat", chat_id=channel)
        room = chat.get("linked_chat_id")
        if (chat.get("type") != "channel" or chat.get("id") != channel or
                type(room) is not int or not -2**52 < room < 0):
            raise SetupError("In Telegram, open the channel’s settings and link a group under Discussion.")
        group = bot.call("getChat", chat_id=room)
        if (group.get("type") != "supergroup" or group.get("id") != room or
                group.get("linked_chat_id") != channel or not isinstance(group.get("title"), str)):
            raise SetupError("Check the channel’s linked discussion group in Telegram.")
        member = bot.call("getChatMember", chat_id=room, user_id=bot.id)
        if (member.get("status") == "administrator" or
                (member.get("status") == "member" and group.get("permissions", {}).get("can_send_messages") is True
                 and bot.call("getMe").get("can_read_all_group_messages") is True)):
            return room, group["title"]
    except TelegramError as error:
        if error.code not in (400, 403):
            raise
    raise SetupError("Add this bot as an administrator of the linked discussion group to receive comments.")


def installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='telegram_discussions'").fetchone()


def enable(db, version, room, title):
    # A fresh opt-in must not restore old posts or in-flight answers.
    db.execute("""CREATE TABLE IF NOT EXISTS telegram_discussions (
        version TEXT PRIMARY KEY REFERENCES telegram_channel(version) ON DELETE CASCADE,
        epoch TEXT NOT NULL UNIQUE, room INTEGER NOT NULL, title TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS telegram_publications (
        epoch TEXT NOT NULL REFERENCES telegram_discussions(epoch) ON DELETE CASCADE,
        post INTEGER NOT NULL, source INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
        PRIMARY KEY(epoch,post))""")
    # An automatic forward, an accepted comment and our own answers are valid parents.
    db.execute("""CREATE TABLE IF NOT EXISTS telegram_threads (
        epoch TEXT NOT NULL, number INTEGER NOT NULL, post INTEGER NOT NULL,
        question INTEGER UNIQUE REFERENCES messages(id) ON DELETE CASCADE,
        PRIMARY KEY(epoch,number),
        FOREIGN KEY(epoch,post) REFERENCES telegram_publications(epoch,post) ON DELETE CASCADE)""")
    # The two local IDs preserve the origin in history even if the operator
    # turns replies off before Supervisor reads the comment. No route survives.
    db.execute("""CREATE TABLE IF NOT EXISTS telegram_comment_sources (
        question INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
        source INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE)""")
    db.execute("""CREATE TABLE IF NOT EXISTS telegram_answers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        message INTEGER NOT NULL UNIQUE REFERENCES messages(id) ON DELETE CASCADE,
        question INTEGER NOT NULL REFERENCES telegram_threads(question) ON DELETE CASCADE,
        part INTEGER NOT NULL DEFAULT 0, retry_at REAL NOT NULL DEFAULT 0, error INTEGER)""")
    db.execute("CREATE INDEX IF NOT EXISTS telegram_answers_by_question ON telegram_answers(question)")
    db.execute("INSERT INTO telegram_discussions VALUES (?,?,?,?)", (version, uuid4().hex, room, title))


def settings(db, version):
    if installed(db):
        return db.execute("""SELECT d.*, count(a.message) AS pending, max(a.error) AS error
            FROM telegram_discussions d LEFT JOIN telegram_threads t ON d.epoch=t.epoch
            LEFT JOIN telegram_answers a ON t.question=a.question WHERE d.version=? GROUP BY d.version""",
                          (version,)).fetchone()


def _id(number):
    return type(number) is int and 0 < number < 2**52


def published(db, post, result):
    number = result.get("message_id")
    if not _id(number) or result.get("chat", {}).get("id") != post["chat"]:
        return
    if "comment" in post:
        db.execute("""INSERT OR IGNORE INTO telegram_threads
            SELECT epoch,?,post,NULL FROM telegram_publications WHERE epoch=? AND post=?""",
                   (number, post["epoch"], post["post"]))
    else:
        db.execute("""INSERT OR IGNORE INTO telegram_publications SELECT d.epoch,?,m.id
            FROM telegram_discussions d JOIN messages m ON m.id=? WHERE d.epoch=? AND m.task_id=?""",
                   (number, post["message"], post["epoch"], post["task_id"]))


def _origin(message):
    origin = message.get("forward_origin", {})
    channel = origin.get("chat", {})
    if (message.get("is_automatic_forward") is True and origin.get("type") == "channel"
            and channel.get("type") == "channel" and _id(origin.get("message_id"))
            and channel.get("id") == message.get("sender_chat", {}).get("id")):
        return channel.get("id"), origin["message_id"]


def match(store, bot, message, owner):
    chat, sender = message.get("chat", {}), message.get("from", {})
    room, number = chat.get("id"), message.get("message_id")
    if chat.get("type") != "supergroup" or type(room) is not int or not _id(number):
        return None
    automatic = message.get("is_automatic_forward") is True
    if not automatic and (not _id(sender.get("id")) or sender["id"] != owner or sender.get("is_bot") is not False or
            message.keys() & {"forward_origin", "forward_date", "via_bot", "sender_chat", "sender_business_bot"}
            or not all(isinstance(message.get(k, ""), str) for k in ("text", "caption"))):
        return None
    parent = message if automatic else message.get("reply_to_message", {})
    origin = _origin(parent)
    with store._transaction() as (db, _):
        if not installed(db):
            return None
        query = """SELECT p.epoch,p.post,m.task_id,c.chat,d.room FROM telegram_publications p
            JOIN telegram_discussions d USING(epoch) JOIN telegram_channel c USING(version)
            JOIN messages m ON m.id=p.source """
        if origin and parent.get("chat", {}).get("id") == room:
            row = db.execute(query + "WHERE d.room=? AND c.chat=? AND p.post=?", (room, *origin)).fetchone()
            if row and _id(parent.get("message_id")):
                # The automatic forward can reach the poller before sendMessage returns.
                # Its copy in a direct reply gives us the same trusted thread root.
                db.execute("INSERT OR IGNORE INTO telegram_threads VALUES (?,?,?,NULL)",
                           (row["epoch"], parent["message_id"], row["post"]))
        else:
            thread = message.get("message_thread_id")
            reply = parent.get("message_id") if parent.get("chat", {}).get("id") == room else None
            row = db.execute(query + """JOIN telegram_threads t USING(epoch,post)
                WHERE d.room=? AND t.number IN (?,?)""",
                             (room, thread if _id(thread) else None, reply if _id(reply) else None)).fetchone()
    if not row or automatic:
        return None
    # Do not keep accepting commands from a group after a channel administrator unlinks it.
    try:
        if bot.call("getChat", chat_id=row["chat"]).get("linked_chat_id") == room:
            return dict(row, number=number)
    except TelegramError as error:
        if error.code not in (400, 403):
            raise


def accept(db, comment, message):
    # Consent or the task may have changed during a file transfer.
    saved = db.execute("""INSERT OR IGNORE INTO telegram_threads
        SELECT p.epoch,:number,p.post,:question FROM telegram_publications p JOIN messages m ON m.id=p.source
        WHERE p.epoch=:epoch AND p.post=:post AND m.task_id=:task""",
                       dict(comment, question=message["id"], task=message["task_id"]))
    if not saved.rowcount:
        raise ValueError("This comment is no longer available.")
    db.execute("""INSERT INTO telegram_comment_sources SELECT ?,source FROM telegram_publications
        WHERE epoch=? AND post=?""", (message["id"], comment["epoch"], comment["post"]))


def annotate(db, rows):
    """Give Supervisor the local message ID, never a writable Telegram address."""
    questions = {r["id"]: r for r in rows if r["sender"] == "user" and r["task_id"] != "@supervisor"}
    if questions and installed(db):
        marks = ",".join("?" * len(questions))
        for question, source in db.execute(f"SELECT question,source FROM telegram_comment_sources WHERE question IN ({marks})",
                                           tuple(questions)):
            questions[question].update(reply_to=question, telegram_post_source=source)
    return rows


def answer(db, message, reply_to, *, file=False):
    if (message["sender"] != "supervisor" or message["receiver"] != "user" or
            message["task_id"] == "@supervisor" or not _id(reply_to) or not installed(db)):
        raise ValueError("Choose a Telegram comment in this task.")
    # Replace the normal fan-out in the same transaction. Never infer the thread
    # from the next task update, which may be unrelated or intended for another project.
    queued = db.execute("""INSERT INTO telegram_answers(message,question)
        SELECT ?,t.question FROM telegram_threads t JOIN messages m ON m.id=t.question
        JOIN telegram_discussions d USING(epoch) JOIN telegram_channel c USING(version)
        WHERE t.question=? AND m.task_id=? AND (c.files OR NOT ?)""",
                        (message["id"], reply_to, message["task_id"], file))
    if not queued.rowcount:
        raise ValueError("Check the comment, channel reply settings and file permissions. Do not broadcast the reply.")
    db.execute("DELETE FROM telegram_outbox WHERE message=?", (message["id"],))


def next_answer(db, binding, now):
    if installed(db):
        return db.execute("""SELECT a.id,a.message,a.part,d.version,d.epoch,d.room AS chat,c.files,
            c.chat AS channel,t.number AS comment,t.post,m.task_id,m.content,k.record
            FROM telegram_answers a JOIN telegram_threads t USING(question)
            JOIN telegram_discussions d USING(epoch) JOIN telegram_channel c USING(version)
            JOIN telegram_state s ON s.id=c.pair JOIN messages m ON m.id=a.message JOIN tasks k ON k.id=m.task_id
            WHERE s.binding=? AND a.retry_at<=? ORDER BY a.id LIMIT 1""", (binding, now)).fetchone()
