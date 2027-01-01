"""Private Bot API long polling. No webhooks and no inbox reads or acknowledgements."""
import sqlite3
from contextlib import suppress

from .messaging import DIRECT
from .redact import Redactor
from .rsi_review import read_record
from .storage import durable_json
from .telegram import private_message
from .telegram_api import Bot, TelegramError, chunks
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
        message = private_message(update)
        if (not message or message["from"]["id"] != self.owner or
                message["text"].strip().startswith("/start") or not message["text"].strip()):
            self.store.skip(number)
            return
        target = self.target(message)
        if target == DIRECT:
            status = self.shared.direct_status()
            if status.get("direct_capability") in ("unavailable", "unverified") or status["state"] == "legacy":
                self.store.skip(number)
                self.send("Supervisor messaging is unavailable. Check the console and resend.")
                return
        try:
            accepted = self.store.accept(number, target, self.clean(message["text"]))
        except ValueError:
            self.store.skip(number)
            self.send("Cannot route this reply. Check the task in the console or start a new direct message.")
            return
        if accepted:
            with suppress(OSError):
                self.shared.wake_direct()

    def send(self, text, scope=DIRECT, title=""):
        options = {}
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
        for part in chunks(self.clean(text)):
            if part.strip():
                result = self.bot.call("sendMessage", chat_id=self.owner, text=part,
                                       link_preview_options={"is_disabled": True}, **options)
                if not options:
                    self.store.bind_reply(result["message_id"], scope)

    def tick(self, active):
        if self.bot is None:
            self.bot = Bot(Keychain(self.shared.runner).read(self.binding))
        queued = self.store.next_message()
        updates = self.bot.call("getUpdates", offset=self.store.offset(), timeout=0 if queued else 4,
                                allowed_updates=["message"])
        for update in updates:
            if not active():
                return
            self.receive(update)
        if not active():
            return
        if queued:
            self.send(queued["text"], queued["scope"], queued["title"])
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
        Bridge(shared).watch(active)
