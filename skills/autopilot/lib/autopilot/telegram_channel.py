"""Opt-in Telegram channel posts and same-channel replies."""
import json
import re
import sqlite3
import time
from uuid import uuid4

from . import telegram_posts
from .lock import locked
from .redact import Redactor
from .telegram_api import TelegramError, chunks
from .telegram_posts import SetupError
from .telegram_files import caption, read_attachment, upload
from .telegram_routing import catalog, install, route, waiting
from .telegram_store import _attachments


def target_id(value):
    """Extract a chat reference locally. Never fetch a URL supplied by the browser."""
    value = value.strip() if isinstance(value, str) else ""
    if re.fullmatch(r"-[1-9][0-9]{0,14}", value):
        return int(value)
    link = re.fullmatch(r"(?:https://)?t\.me/(?:s/)?([a-zA-Z][a-zA-Z0-9_]{0,31})(?:/[0-9]+(?:\?single)?)?/?", value)
    if link:
        return "@" + link[1]
    if re.fullmatch(r"@[a-zA-Z][a-zA-Z0-9_]{0,31}", value):
        return value
    private = re.fullmatch(r"(?:https://)?t\.me/c/([1-9][0-9]{0,11})/[0-9]+(?:\?single)?", value)
    if private:
        return -1000000000000 - int(private[1])
    raise SetupError("Enter @channel, a channel ID or a link to a post. Invite links cannot identify a channel.")


def verify(bot, target):
    try:
        chat = bot.call("getChat", chat_id=target)
        number, title = chat.get("id"), chat.get("title")
        if (chat.get("type") != "channel" or type(number) is not int or not -2**52 < number < 0
                or not isinstance(title, str) or not title.strip()):
            raise SetupError("Choose a Telegram channel. Groups and private chats are not supported.")
        member = bot.call("getChatMember", chat_id=number, user_id=bot.id)
    except TelegramError as error:
        if error.code not in (400, 403):
            raise
        raise SetupError("Check the channel and add this bot as an administrator with Post Messages.") from None
    if member.get("status") != "administrator" or member.get("can_post_messages") is not True:
        raise SetupError("Give this bot the Post Messages permission in the channel's administrator settings.")
    return dict(chat=number, title=title, username=chat.get("username") or "")


class Channel:
    def __init__(self, store):
        self.store = store

    @staticmethod
    def installed(db):
        # Paired installations need no migration until explicitly enabled.
        return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='telegram_channel'").fetchone()

    def flush(self):
        with self.store.messages.connect() as db:
            if not waiting(db):
                return
        with self.store._transaction() as (db, _):
            route(self.store.home, db)

    def destinations(self):
        self.flush()
        with self.store.messages.connect() as db:
            if not self.installed(db):
                return {}
            rows = db.execute("""SELECT c.*, (SELECT count(*) FROM telegram_channel_queue q
                WHERE q.version=c.version) AS pending FROM telegram_channel c
                JOIN telegram_state s ON s.id=c.pair WHERE s.binding=?""", (self.store.binding,))
            return {dict(row).get("project", ""): self.describe(db, row) for row in rows}

    def status(self):
        return self.destinations().get("")

    @staticmethod
    def describe(db, row):
        result = dict(chat=row["chat"], title=row["title"], username=row["username"], version=row["version"],
                      files=bool(row["files"]), pending=row["pending"])
        if row["error"] is not None and row["pending"]:
            result["detail"] = ("Check the bot's Post Messages permission." if row["error"] in (400, 403)
                                else str(TelegramError(row["error"])))
        mode = telegram_posts.settings(db, row["version"])
        if mode:
            result["reply_epoch"] = mode["epoch"]
            result["pending"] += mode["pending"]
            if mode["error"] is not None:
                result["detail"] = "Reply pending. Check the original channel post and bot access."
        return result

    def replies(self, version, *, epoch=""):
        with locked(self.store.home.telegram / "channel.lock"), self.store._transaction() as (db, _):
            install(db)
            if epoch:
                db.execute("DELETE FROM telegram_two_way WHERE version=? AND epoch=?", (version, epoch))
            else:
                telegram_posts.enable(db, version)

    def test(self, bot, current):
        with locked(self.store.home.telegram / "channel.lock"):
            result = bot.call("sendMessage", chat_id=current["chat"], text="Autopilot · Telegram channel test")
            if "reply_epoch" in current:
                with self.store._transaction() as (db, _):
                    telegram_posts.published(db, current["version"], result)

    def check_scope(self, project, channels):
        with self.store.messages.connect() as db:
            if project != "" and project not in catalog(self.store.home, db):
                raise SetupError("Choose a project listed in the Console.")
        if project.lower() in {name.lower() for name in channels}:
            raise SetupError("This project already has a channel. Turn off its posts to change channels.")

    def enable(self, chat, files, project="", *, replace=None):
        with self.store._transaction() as (db, _):
            install(db)
            route(self.store.home, db)
            if replace is not None:
                moved = db.execute("""DELETE FROM telegram_channel WHERE project='' AND version=?
                    AND NOT EXISTS (SELECT 1 FROM telegram_channel_queue WHERE version=?)""", (replace, replace))
                if not moved.rowcount:
                    raise SetupError("Reopen Settings and wait for queued posts to finish before moving the channel.")
            if telegram_posts.installed(db) and db.execute("""SELECT 1 FROM telegram_channel
                    JOIN telegram_two_way USING(version) WHERE chat=?""", (chat["chat"],)).fetchone():
                raise SetupError("Turn off two-way replies before sharing this channel across projects.")
            db.execute("""INSERT INTO telegram_channel (project,pair,version,chat,title,username,files)
                VALUES (:project,1,:version,:chat,:title,:username,:files)""",
                       dict(chat, project=project, version=uuid4().hex, files=files))

    def disable(self, version):
        with self.store._transaction() as (db, _):
            route(self.store.home, db)
            db.execute("DELETE FROM telegram_channel WHERE version=?", (version,))

    def next_post(self):
        self.flush()
        with self.store.messages.connect() as db:
            db.execute("BEGIN")
            if not self.installed(db):
                return None
            answer = telegram_posts.next_answer(db, self.store.binding, time.time())
            row = answer or db.execute("""SELECT q.id,q.version,q.part,c.chat,c.files,m.id AS message,m.content,m.task_id,t.record
                FROM telegram_channel_queue q JOIN telegram_channel c ON c.version=q.version
                JOIN telegram_state s ON s.id=c.pair JOIN messages m ON m.id=q.message JOIN tasks t ON t.id=m.task_id
                WHERE s.binding=? AND c.retry_at<=? ORDER BY q.id,c.chat LIMIT 1""", (self.store.binding, time.time())).fetchone()
            if not row:
                return None
            files = _attachments(db, row["task_id"], [row["message"]])
            return dict(row, attachment=files.get(row["message"]))

    def pending(self, post):
        # The destination or task may have been removed while reading the file.
        with self.store.messages.connect() as db:
            if "reply_to" in post:
                return db.execute("""SELECT 1 FROM telegram_channel_answers a JOIN telegram_channel_posts t USING(question)
                    WHERE a.id=? AND a.part=? AND t.epoch=?""",
                                  (post["id"], post["part"], post["epoch"])).fetchone()
            return db.execute("SELECT 1 FROM telegram_channel_queue WHERE id=? AND version=? AND part=?",
                              (post["id"], post["version"], post["part"])).fetchone()

    def publish(self, bot, post):
        """Send at most one part, recording upload progress before long captions."""
        meta, text, step = post["attachment"], post["content"], post["part"]
        if meta:
            text = caption(meta, text)
            if not post["files"] and not text.strip():
                return None, None
        options = {}
        if "reply_to" in post:
            options["reply_parameters"] = dict(message_id=post["reply_to"], allow_sending_without_reply=False)
        else:
            title = json.loads(post["record"])["title"] or post["task_id"]
            text = title + "\n\n" + text
        text = Redactor().redact(text).strip()
        if meta and post["files"] and not step:
            label = text if len(text.encode("utf-16-le")) <= 2048 else ""
            try:
                data = read_attachment(self.store.home, post["task_id"], meta)
            except (OSError, RuntimeError, ValueError):
                pass
            else:
                if not self.pending(post):
                    return None, None
                try:
                    result = upload(bot, meta, data, label, chat_id=post["chat"],
                                    **{key: json.dumps(value) for key, value in options.items()})
                    return (None if label or not text else 1), result
                except TelegramError as error:
                    if error.code not in (400, 413):
                        raise
            # Keep the caption boundaries stable across retries.
            if label or not text:
                text = ("Attachment unavailable.\n\n" + text).strip()
        parts = [part for part in chunks(text) if part.strip()]
        index = max(0, step - 1)
        if not self.pending(post):
            return None, None
        result = bot.call("sendMessage", chat_id=post["chat"], text=parts[index],
                          link_preview_options={"is_disabled": True}, **options)
        return (index + 2 if index + 1 < len(parts) else None), result

    def deliver(self, bot, post):
        with locked(self.store.home.telegram / "channel.lock"):
            self._deliver(bot, post)

    def _deliver(self, bot, post):
        code, retry, result = None, 0, None
        try:
            part, result = self.publish(bot, post)
        except TelegramError as error:
            code = error.code
            retry = time.time() + max(60, error.retry_after)
            part = post["part"]
        with self.store._transaction() as (db, _):
            if result:
                telegram_posts.published(db, post["version"], result)
            if "reply_to" in post:
                if part is None:
                    db.execute("DELETE FROM telegram_channel_answers WHERE id=?", (post["id"],))
                else:
                    db.execute("UPDATE telegram_channel_answers SET part=?,error=?,retry_at=? WHERE id=?",
                               (part, code, retry, post["id"]))
                return
            db.execute("UPDATE telegram_channel SET error=?,retry_at=? WHERE version=?", (code, retry, post["version"]))
            if part is None:
                db.execute("DELETE FROM telegram_channel_queue WHERE id=? AND version=?",
                           (post["id"], post["version"]))
            else:
                db.execute("UPDATE telegram_channel_queue SET part=? WHERE id=? AND version=?",
                           (part, post["id"], post["version"]))

    def watch(self, bridge, active, stop):
        # Share the existing poller's lease and credential, never its retry loop.
        while not stop.wait(1):
            try:
                post = self.next_post()
                if post and bridge.bot and active():
                    self.deliver(bridge.bot, post)
            except (OSError, RuntimeError, sqlite3.Error, KeyError, ValueError):
                stop.wait(5)
