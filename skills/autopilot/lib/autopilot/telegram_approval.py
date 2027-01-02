"""Private, one-use owner approval for a specific channel reply change."""
import secrets
import time
import unicodedata
from contextlib import suppress

from .lock import locked
from .rsi_review import read_record
from .storage import durable_json
from .telegram_api import Bot, TelegramError
from .telegram_channel import Channel
from .telegram_discussion import SetupError, linked
from .telegram_keychain import Keychain
from .telegram_store import TelegramStore

TTL = 180
STALE = "Settings changed. Refresh the page and try again."


def label(text):
    return " ".join("".join(c for c in text if unicodedata.category(c) != "Cf").split())[:128]


class Approvals:
    def __init__(self, shared):
        self.session = shared.telegram
        self.path = self.session.root / "reply-approval.json"
        self.config = read_record(self.session.config)
        self.channels = Channel(TelegramStore(shared, self.config["binding"]))
        self.keys = Keychain(shared.runner)

    def destinations(self):
        if read_record(self.session.config) != self.config:
            raise SetupError("Telegram pairing changed. Open a new link.")
        return self.channels.destinations()

    def current(self, version, epoch):
        for project, channel in self.destinations().items():
            if channel["version"] == version and channel.get("discussion", {}).get("epoch", "") == epoch:
                return project, channel
        raise SetupError(STALE)

    def status(self):
        channels = [dict(project=project, title=c["title"], version=c["version"],
                         epoch=c.get("discussion", {}).get("epoch", ""),
                         group=c.get("discussion", {}).get("title", ""))
                    for project, c in self.destinations().items()]
        entry = read_record(self.path)
        result = dict(username=self.config["username"], channels=channels)
        if entry.get("binding") == self.config["binding"] and time.time() < entry["until"]:
            result.update(version=entry["version"], outcome=entry.get("outcome", "pending"))
        return result

    def request(self, version, epoch, deadline):
        with locked(self.session.root / "setup.lock"):
            project, channel = self.current(version, epoch)
            now = time.time()
            last = read_record(self.path)
            if last.get("binding") == self.config["binding"] and last.get("outcome") != "saved":
                if now < last["sent"] + 30:
                    raise SetupError("Wait 30 seconds before requesting another confirmation.")
                if "nonce" in last and now < last["until"]:
                    raise SetupError("Confirm or cancel the pending request in Telegram first.")
            bot = Bot(self.keys.read(self.config["binding"]))
            if epoch:
                group = channel["discussion"]
                room, title = group["id"], group["title"]
                action = "Turn off"
                note = "Pending thread replies will be discarded. Channel posts will continue."
            else:
                room, title = linked(bot, channel["chat"])
                action = "Turn on"
                note = "Only your comments on new task posts reach Supervisor. Answers are public in the discussion."
            nonce = secrets.token_urlsafe(20)
            text = (f"{action} two-way replies?\n\nProject · {label(project) or 'Default'}\n"
                    f"Channel · {label(channel['title'])} ({channel['chat']})\nDiscussion · {label(title)} ({room})\n\n"
                    f"{note}\n\nApprove only if you requested this change. Valid for 3 minutes.")
            buttons = [[dict(text=action, callback_data="apply:" + nonce),
                        dict(text="Cancel", callback_data="cancel:" + nonce)]]
            result = bot.call("sendMessage", chat_id=self.config["owner"], text=text, protect_content=True,
                              link_preview_options={"is_disabled": True}, reply_markup=dict(inline_keyboard=buttons))
            durable_json(self.path, dict(binding=self.config["binding"], version=version, epoch=epoch,
                                         nonce=nonce, message=result["message_id"], room=room, sent=now,
                                         until=min(deadline, time.time() + TTL)))

    def approve(self, bot, query):
        owner = self.config["owner"]
        sender, message = query.get("from", {}), query.get("message", {})
        chat = message.get("chat", {})
        if (sender.get("id") != owner or sender.get("is_bot") is not False or
                chat.get("type") != "private" or chat.get("id") != owner or
                message.get("from", {}).get("id") != bot.id):
            return "Open the request in the paired private chat."
        with locked(self.session.root / "setup.lock"):
            entry = read_record(self.path)
            command, _, nonce = query.get("data", "").partition(":")
            if (command not in ("apply", "cancel") or not nonce or entry.get("nonce") != nonce
                    or entry["binding"] != self.config["binding"] or message.get("message_id") != entry["message"]
                    or time.time() >= entry["until"]):
                return "This request is no longer active."
            # Consume before changing settings. A redelivery cannot repeat even a failed action.
            del entry["nonce"]
            entry["outcome"] = "cancelled" if command == "cancel" else "failed"
            durable_json(self.path, entry)
            if command == "cancel":
                return "Cancelled. No change."
            version, epoch = entry["version"], entry["epoch"]
            _, channel = self.current(version, epoch)
            group = None if epoch else linked(bot, channel["chat"])
            if (group and group[0] != entry["room"]) or time.time() >= entry["until"]:
                raise SetupError(STALE)
            self.channels.replies(version, group=group, epoch=epoch)
            entry["outcome"] = "saved"
            durable_json(self.path, entry)
            return "Two-way replies are off." if epoch else "Two-way replies are on."


def callback(bridge, query):
    try:
        result = Approvals(bridge.shared).approve(bridge.bot, query)
    except (SetupError, TelegramError) as error:
        result = str(error)
    with suppress(TelegramError):
        bridge.bot.call("answerCallbackQuery", callback_query_id=query["id"], text=result)
