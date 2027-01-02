"""Pair a private Telegram chat and optionally publish task updates to a channel."""
import re
import secrets
import sqlite3
import threading
import time
from contextlib import suppress
from uuid import uuid4

from .lock import locked
from .rsi_review import read_record
from .storage import Preserve, durable_json
from .telegram_api import Bot, TelegramError
from .telegram_channel import Channel, SetupError, target_id, verify
from .telegram_discussion import linked
from .telegram_keychain import Keychain
from .telegram_routing import catalog
from .telegram_store import TelegramStore
from .tmux import RUNNING


def private_message(update):
    message = update.get("message", {})
    sender, chat = message.get("from", {}), message.get("chat", {})
    owner = sender.get("id")
    if (type(owner) is int and owner > 0 and sender.get("is_bot") is False
            and chat.get("type") == "private" and chat.get("id") == owner
            and all(isinstance(message.get(k, ""), str) for k in ("text", "caption"))
            and not any(k in message for k in ("forward_origin", "via_bot", "sender_chat", "sender_business_bot"))):
        return message
    return None


def latest(bot):
    # Dedicated bot. Only a new /start with our random payload can select an account.
    return bot.call("getUpdates", offset=-1, limit=1, allowed_updates=["message"])


class Telegram:
    def __init__(self, shared):
        self.shared = shared
        self.pending = None
        self.preview = None

    def request(self, body):
        """Serialize confirmation and disconnect across consoles for this state root."""
        try:
            if not self.shared or not isinstance(body, dict):
                raise SetupError("Telegram requires a local supervisor.")
            action = body.get("action")
            fields = {"pair": {"token"}, "poll": {"ticket"}, "confirm": {"ticket"}, "cancel": {"ticket"},
                      "channel_check": {"target"}, "channel_enable": {"ticket", "files"},
                      "channel_disable": {"version"}, "channel_test": {"version"},
                      "channel_move": {"version", "project"},
                      "channel_replies_on": {"version"}, "channel_replies_off": {"version", "epoch"},
                      "disconnect": set(), "start": set(), "status": set()}
            if action == "channel_check" and "project" in body:
                fields[action].add("project")
            if action not in fields or set(body) != fields[action] | {"action"}:
                raise SetupError("Invalid Telegram settings request.")
            if action == "status":
                return 200, self.status()
            session = self.shared.telegram
            session.root.mkdir(mode=0o700, parents=True, exist_ok=True)
            with locked(session.root / "setup.lock"):
                return 200, self.change(action, body, session)
        except (SetupError, TelegramError) as error:
            return 409, {"error": str(error)}
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, Preserve, sqlite3.Error):
            return 409, {"error": "Cannot update Telegram. Check the system keychain and tmux, then retry."}

    def status(self):
        session = self.shared.telegram
        if not session.config.exists():
            return {"state": "disconnected"}
        config = read_record(session.config)
        running = session.status()["state"]
        state = "connected" if running == RUNNING else "stopped"
        alert = read_record(session.root / "health.json")
        result = dict(state=state, username=config["username"], owner=config["owner"], topics=config["topics"])
        channels = Channel(TelegramStore(self.shared, config["binding"])).destinations()
        if "" in channels:
            result["channel"] = channels.pop("")
        if channels:
            result["project_channels"] = channels
        with self.shared.messages.connect() as db:
            names = catalog(self.shared.home, db)
        if names:
            result["projects"] = names
        if running == RUNNING and alert.get("binding") == config["binding"] and "code" in alert:
            result.update(state="error", detail=str(TelegramError(alert["code"])))
        return result

    def channel(self, action, body, binding, keys):
        channel = Channel(TelegramStore(self.shared, binding))
        channels = channel.destinations()
        if action == "channel_check":
            self.preview = None
            project = body.get("project", "")
            channel.check_scope(project, channels)
            target = target_id(body["target"])
            chat = verify(Bot(keys.read(binding)), target)
            ticket = secrets.token_urlsafe(24)
            self.preview = dict(binding=binding, chat=chat, project=project, ticket=ticket, until=time.monotonic() + 300)
            return dict(self.status(), preview=dict(chat, ticket=ticket, project=project))
        if action == "channel_enable":
            preview, self.preview = self.preview, None
            if (not preview or preview["binding"] != binding or time.monotonic() >= preview["until"]
                    or body["ticket"] != preview["ticket"] or type(body["files"]) is not bool):
                raise SetupError("Check the channel again before enabling posts.")
            # Never resolve a mutable username a second time or accept a client-supplied ID.
            chat = verify(Bot(keys.read(binding)), preview["chat"]["chat"])
            if chat != preview["chat"]:
                raise SetupError("Channel details changed. Check the channel again.")
            channel.check_scope(preview["project"], channels)
            channel.enable(chat, body["files"], preview["project"])
            return self.status()
        current = next((c for c in channels.values() if c["version"] == body["version"]), None)
        if not current:
            raise SetupError("Channel settings changed. Reopen Settings and try again.")
        if action == "channel_disable":
            channel.disable(current["version"])
        elif action == "channel_replies_on":
            if "discussion" in current:
                raise SetupError("Replies are already on. Reopen Settings.")
            bot = Bot(keys.read(binding))
            channel.replies(current["version"], group=linked(bot, current["chat"]))
        elif action == "channel_replies_off":
            if "discussion" not in current or body["epoch"] != current["discussion"]["epoch"]:
                raise SetupError("Reply settings changed. Reopen Settings.")
            channel.replies(current["version"], epoch=body["epoch"])
        elif action == "channel_move":
            if current != channels.get("") or not body["project"]:
                raise SetupError("Choose a project for the default channel.")
            channel.check_scope(body["project"], channels)
            chat = verify(Bot(keys.read(binding)), current["chat"])
            if chat["chat"] != current["chat"]:
                raise SetupError("Channel details changed. Check the channel again.")
            channel.enable(chat, current["files"], body["project"], replace=current["version"])
        else:
            Bot(keys.read(binding)).call("sendMessage", chat_id=current["chat"],
                                         text="Autopilot · Telegram channel test")
        return self.status()

    def change(self, action, body, session):
        keys = Keychain(self.shared.runner)
        if session.config.exists():
            if action.startswith("channel_"):
                return self.channel(action, body, read_record(session.config)["binding"], keys)
            if action == "disconnect":
                self.preview = None
                session.stop()
                config = read_record(session.config)
                with locked(session.run_lock, blocking=False):
                    TelegramStore(self.shared, config["binding"]).disconnect()
                    keys.remove(config["binding"])
                    session.config.unlink()
            elif action == "start":
                session.start()
            else:
                raise SetupError("Disconnect the paired bot before pairing again.")
            return self.status()
        if action == "pair":
            self.begin(body["token"])
        pending = self.pending
        if not pending or (action != "pair" and body.get("ticket") != pending["ticket"]):
            raise SetupError("Pairing expired. Connect the bot again.")
        if action == "cancel":
            self.pending = None
            return self.status()
        bot = pending["bot"]
        if action == "poll" and "owner" not in pending:
            for update in bot.call("getUpdates", offset=pending["offset"], allowed_updates=["message"]):
                pending["offset"] = update["update_id"] + 1
                message = private_message(update)
                if message and message.get("text") == "/start " + pending["nonce"]:
                    user = message["from"]
                    account = "@" + user["username"] if user.get("username") else user.get("first_name", "")
                    pending.update(owner=user["id"], account=account[:100])
                    break
        if action == "confirm":
            if "owner" not in pending:
                raise SetupError("Open the Telegram link and press Start first.")
            # Skip even the selected user's messages sent before consent.
            last = latest(bot)
            offset = last[-1]["update_id"] + 1 if last else pending["offset"]
            if time.monotonic() >= pending["until"]:
                self.pending = None
                raise SetupError("Pairing expired. Connect the bot again.")
            self.pending = None
            binding = uuid4().hex
            config = dict(binding=binding, owner=pending["owner"], username=pending["username"],
                          topics=pending["topics"], review=(self.shared.rsi.event() or {}).get("token"))
            try:
                keys.save(binding, pending["token"])
                TelegramStore(self.shared, binding).initialize(offset)
                durable_json(session.config, config)
            except (OSError, RuntimeError, sqlite3.Error, ValueError):
                with suppress(RuntimeError):
                    keys.remove(binding)
                raise
            session.start()
            return self.status()
        result = dict(ticket=pending["ticket"], username=pending["username"], topics=pending["topics"])
        if "owner" in pending:
            return dict(result, state="confirm", owner=pending["owner"], account=pending["account"])
        return dict(result, state="pairing", link=f"https://t.me/{pending['username']}?start={pending['nonce']}")

    def begin(self, token):
        try:
            bot = Bot(token)
        except ValueError:
            raise SetupError("Check the bot token from BotFather.") from None
        profile = bot.call("getMe")
        username = profile.get("username", "")
        if (profile.get("is_bot") is not True or profile.get("id") != int(token.split(":")[0])
                or not re.fullmatch("[A-Za-z0-9_]{5,32}", username)):
            raise SetupError("Telegram did not confirm this bot.")
        if bot.call("getWebhookInfo").get("url") != "":
            raise SetupError("This bot uses a webhook. Choose a dedicated bot.")
        ticket = secrets.token_urlsafe(24)
        self.pending = dict(bot=bot, token=token, username=username, topics=profile.get("has_topics_enabled") is True,
                            nonce=secrets.token_urlsafe(24), ticket=ticket, offset=0, until=time.monotonic()+300)
        # Do not retain an abandoned token until a browser reconnects.
        timer = threading.Timer(300, self.expire, (ticket,))
        timer.daemon = True
        timer.start()

    def expire(self, ticket):
        with locked(self.shared.telegram.root / "setup.lock"):
            if self.pending and self.pending["ticket"] == ticket:
                self.pending = None
