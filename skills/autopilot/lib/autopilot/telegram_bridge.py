"""One Bot API poller for the paired account and opt-in channel discussions."""
import re
import sqlite3
import threading
from contextlib import suppress

from .messaging import DIRECT
from .redact import Redactor
from .rsi_review import read_record
from .storage import durable_json
from .telegram import private_message
from .telegram_api import Bot, TelegramError, chunks
from .telegram_approval import callback
from .telegram_channel import Channel
from .telegram_discussion import match
from .telegram_files import body, caption, download, media, read_attachment, snapshot, upload
from .telegram_keychain import Keychain
from .telegram_store import TelegramStore


class Bridge:
    def __init__(self, shared):
        self.shared = shared
        self.root = shared.telegram.root
        config = read_record(shared.telegram.config)
        self.binding = config["binding"]
        self.store = TelegramStore(shared, self.binding)
        self.owner, self.topics = config["owner"], config["topics"]
        self.clean = Redactor().redact
        self.bot = None
        self.failed_file = (None, 0)
        self.review = self.root / "review.json"
        last = read_record(self.review)
        self.seen = last.get("token") if last.get("binding") == self.binding else config.get("review")

    def target(self, message):
        thread = message.get("message_thread_id")
        if thread and self.topics and thread != 1:
            return self.store.scope(thread)
        if "reply_to_message" in message:
            return self.store.reply_scope(message["reply_to_message"]["message_id"])
        if not thread or thread == 1:
            return DIRECT
        return None

    def receive(self, update):
        number = update["update_id"]
        if "callback_query" in update:
            callback(self, update["callback_query"])
            self.store.skip(number)
            return
        message = private_message(update)
        comment = None
        if not message:
            message = update.get("message", {})
            comment = match(self.store, self.bot, message, self.owner)
            if not comment:
                self.store.skip(number)
                return
        elif message["from"]["id"] != self.owner:
            self.store.skip(number)
            return
        text = message.get("text", "").strip()
        if re.fullmatch(r"/start(?:@\w+)?(?:\s.*)?", text, re.S):
            self.store.skip(number)
            return
        target = comment["task_id"] if comment else self.target(message)
        if target == DIRECT:
            status = self.shared.direct_status()
            if status.get("direct_capability") in ("unavailable", "unverified") or status["state"] == "legacy":
                self.store.skip(number)
                self.send("Supervisor messaging is unavailable. Check the console and resend.")
                return
        try:
            if not target:
                raise ValueError("Unknown conversation.")
            if text:
                accepted = self.store.accept(number, target, self.clean(text), comment=comment)
            else:
                accepted = self.receive_file(number, target, message, comment)
        except ValueError:
            self.store.skip(number)
            if not comment:
                self.send("Cannot route this reply. Check the task in the console or start a new direct message.")
            return
        if accepted:
            with suppress(OSError):
                self.shared.wake_direct()

    def receive_file(self, number, target, message, comment=None):
        if number < self.store.offset():
            return False
        try:
            selection = media(message)
            if not selection:
                self.store.skip(number)
                # Don't reply to service updates (e.g. a topic created by this bot).
                if not comment and message.keys() & {"sticker", "contact", "location", "venue", "poll", "dice", "paid_media"}:
                    self.send("Unsupported message. Send text, a photo or a file instead.")
                return False
            if target != DIRECT:
                # Skip stale tasks before transferring bytes. accept() rechecks under lock.
                with self.shared.messages.connect() as db:
                    self.store.check_task(db, target)
            name, data, photo = download(self.bot, selection)
        except TelegramError as error:
            previous, count = self.failed_file
            count = count + 1 if previous == number else 1
            self.failed_file = number, count
            if error.code == 429 or (count < 3 and (not error.code or error.code >= 500)):
                raise
            self.store.skip(number)
            if not comment:
                self.send("File too large. Send a file up to 20 MB." if error.code == 413 else
                          "Could not download the file. Please resend it.")
            return False
        try:
            with snapshot(self.shared.home, target, name, data, photo) as meta:
                content = body(self.shared.home, target, meta, self.clean(message.get("caption", "")))
                return self.store.accept(number, target, content, attachment=meta, comment=comment)
        except FileNotFoundError as error:
            raise ValueError("Conversation removed during download.") from error

    def send(self, text, scope=DIRECT, title="", attachment=None, *, queued=None, sent_parts=0):
        options = {}
        if attachment:
            text = caption(attachment, text)
        if scope != DIRECT:
            name = self.clean(title).strip() or scope
            if self.topics:
                thread = self.store.topic(scope)
                if not thread:
                    result = self.bot.call("createForumTopic", chat_id=self.owner, name=name[:100])
                    thread = result["message_thread_id"]
                    self.store.bind_topic(scope, thread)
                options["message_thread_id"] = thread
            else:
                text = name + "\n\n" + text
        text = self.clean(text)
        if attachment and not sent_parts:
            try:
                data = read_attachment(self.shared.home, scope, attachment)
            except (OSError, RuntimeError, ValueError):
                text = "Attachment unavailable. Check the original file in Autopilot.\n\n" + text
            else:
                # Keep a long message intact instead of truncating it to a caption.
                label = text if len(text.encode("utf-16-le")) <= 2048 else ""
                try:
                    result = upload(self.bot, attachment, data, label, chat_id=self.owner, **options)
                except TelegramError as error:
                    if error.code not in (400, 413):
                        raise
                    text = "Telegram rejected the attachment. Download it in Autopilot.\n\n" + text
                else:
                    # Part one is the file. A later caption failure must not resend it.
                    if queued is not None and not label and text:
                        sent_parts = 1
                        self.store.uploaded(queued, sent_parts, scope, None if options else result["message_id"])
                    elif not options:
                        self.store.bind_reply(result["message_id"], scope)
                    if label or not text:
                        return
        for index, part in enumerate(chunks(text), 1):
            if index >= sent_parts and part.strip():
                result = self.bot.call("sendMessage", chat_id=self.owner, text=part,
                                       link_preview_options={"is_disabled": True}, **options)
                if sent_parts:
                    self.store.uploaded(queued, index + 1, scope, None if options else result["message_id"])
                elif not options:
                    self.store.bind_reply(result["message_id"], scope)

    def tick(self, active):
        if self.bot is None:
            self.bot = Bot(Keychain(self.shared.runner).read(self.binding))
        queued = self.store.next_message()
        updates = self.bot.call("getUpdates", offset=self.store.offset(), timeout=0 if queued else 4,
                                allowed_updates=["message", "callback_query"])
        for update in updates:
            if not active():
                return
            self.receive(update)
        if not active():
            return
        if queued:
            self.send(queued["text"], queued["scope"], queued["title"], queued.get("attachment"),
                      queued=queued["id"], sent_parts=queued.get("sent_parts", 0))
            self.store.delivered(queued["scope"], queued["id"])
        proposal = self.shared.rsi.event()
        if proposal and "proposal" in proposal and proposal["token"] != self.seen:
            self.send("RSI proposal\n\n" + proposal["proposal"])
            self.seen = proposal["token"]
            durable_json(self.review, dict(binding=self.binding, token=self.seen))

    def watch(self, active):
        health = self.root / "health.json"
        delay = 1
        while active():
            try:
                self.tick(active)
                health.unlink(missing_ok=True)
                delay = 1
            except (TelegramError, OSError, RuntimeError, sqlite3.Error, ValueError, KeyError) as error:
                with suppress(OSError, RuntimeError):
                    durable_json(health, dict(binding=self.binding, code=getattr(error, "code", 0)))
                self.shared.sleep(max(delay, getattr(error, "retry_after", 0)))
                delay = min(delay * 2, 60)


def run(shared):
    with shared.telegram.running() as active:
        bridge = Bridge(shared)
        stop = threading.Event()
        publisher = threading.Thread(target=Channel(bridge.store).watch, args=(bridge, active, stop), daemon=True)
        publisher.start()
        try:
            bridge.watch(active)
        finally:
            stop.set()
            publisher.join()
