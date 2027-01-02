"""No network. Exercise Console consent, SQLite fan-out and the poller independently."""
from unittest import mock

from .support import Case, Task, TmuxSim
from .test_telegram_bridge import BINDING, TOKEN
from autopilot.messaging import DIRECT, INNER, SUPERVISOR, USER, Principal
from autopilot.storage import durable_json
from autopilot.telegram import Telegram
from autopilot.telegram_api import Bot, TelegramError
from autopilot.telegram_bridge import Bridge
from autopilot.telegram_channel import Channel, SetupError, target_id
from autopilot.telegram_files import body, file_path, snapshot
from autopilot.telegram_store import TelegramStore

CHAT = dict(id=-1001234567890, type="channel", title="Builds", username="builds")
ADMIN = dict(status="administrator", can_post_messages=True)


class TelegramChannelCase(Case):
    def setUp(self):
        super().setUp()
        TmuxSim(self.runner)
        self.shared = self.app().shared_supervisor
        self.session = self.shared.telegram
        self.session.root.mkdir(parents=True)
        durable_json(self.session.config, dict(owner=42, username="OwnBot", topics=False, binding=BINDING))
        self.console = Telegram(self.shared)
        self.bridge = Bridge(self.shared)
        self.store = self.bridge.store
        self.store.initialize(1)
        self.channel = Channel(self.store)
        self.task = Task.create(self.home, "Build", self.clock(), "work")
        self.task.data["shared_supervisor"] = True
        self.task.save()
        self.messages = self.shared.messages
        self.boss = Principal(SUPERVISOR)
        self.bot = self.bridge.bot = mock.Mock(id=123456789)
        self.bot.call.side_effect = self.api
        for patch in (mock.patch("autopilot.telegram.Keychain", return_value=mock.Mock(read=lambda _: TOKEN)),
                      mock.patch("autopilot.telegram.Bot", return_value=self.bot)):
            patch.start()
            self.addCleanup(patch.stop)

    def api(self, method, **kw):
        return {"getChat": CHAT, "getChatMember": ADMIN, "getUpdates": [],
                "sendMessage": {"message_id": self.bot.call.call_count}}[method]

    def request(self, action, expected=200, **fields):
        code, data = self.console.request(dict(action=action, **fields))
        self.assertEqual(code, expected, data)
        self.assertNotIn(TOKEN, str(data))
        return data

    def check(self):
        return self.request("channel_check", target=" @builds ")["preview"]["ticket"]

    def enable(self, files=False):
        return self.request("channel_enable", ticket=self.check(), files=files)["channel"]

    def queue(self, label):
        with snapshot(self.home, "work", "review.png", b"image", True) as meta:
            self.store.send_file("work", body(self.home, "work", meta, label), meta)
        return meta

    def post(self):
        self.channel.deliver(self.bot, self.channel.next_post())

    def repos(self, *names):
        self.task.data["repos"] = [{"slug": name} for name in names]
        self.task.save()

    def configure(self, project, files=False):
        preview = self.request("channel_check", target="@builds", project=project)["preview"]
        self.assertEqual(preview["project"], project)
        result = self.request("channel_enable", ticket=preview["ticket"], files=files)
        return result["project_channels"][project]


class TelegramChannelTest(TelegramChannelCase):
    def test_references_and_api_allowlist(self):
        for target in ("@builds", "https://t.me/builds", "t.me/builds/73", "https://t.me/s/builds/"):
            self.assertEqual(target_id(target), "@builds")
        for target in (str(CHAT["id"]), "https://t.me/c/1234567890/91?single"):
            self.assertEqual(target_id(target), CHAT["id"])
        for target in (None, 1, "42", "http://host/t.me/test", "https://t.me/+secret", "@unknown/a"):
            with self.assertRaises(SetupError):
                target_id(target)
        bot = Bot(TOKEN)
        self.assertEqual(bot.id, 123456789)
        with mock.patch.object(bot, "_post", return_value=CHAT):
            for method in ("getChat", "getChatMember"):
                self.assertEqual(bot.call(method, chat_id=CHAT["id"]), CHAT)

    def test_permission_and_identity_checks_do_not_publish(self):
        for answers, detail in (([TelegramError(400)], "administrator"), ([TelegramError(429)], "rate limit"),
                                ([dict(CHAT, type="supergroup")], "Groups"), ([dict(CHAT, id=42)], "Groups"),
                                ([CHAT, {"status": "member"}], "Post Messages"),
                                ([CHAT, dict(ADMIN, can_post_messages=1)], "Post Messages")):
            self.bot.call.side_effect = answers
            self.assertIn(detail, self.request("channel_check", 409, target="@builds")["error"])
        self.bot.call.side_effect = self.api
        self.bot.call.reset_mock()
        ticket = self.check()
        self.bot.call.assert_has_calls([mock.call("getChat", chat_id="@builds"),
                                        mock.call("getChatMember", chat_id=CHAT["id"], user_id=123456789)])
        self.assertNotIn("channel", self.request("status"))
        self.bot.call.side_effect = [dict(CHAT, title="Changed"), ADMIN]
        self.request("channel_enable", 409, ticket=ticket, files=False)
        self.assertEqual(self.bot.call.call_args_list[2], mock.call("getChat", chat_id=CHAT["id"]))
        self.assertEqual(self.bot.call.call_count, 4)
        self.assertIsNone(self.channel.status())

    def test_ticket_binding_expiry_and_versioned_controls(self):
        self.request("channel_enable", 409, ticket="forged", files=True)
        self.request("channel_enable", 409, ticket=self.check(), files="true")
        ticket = self.check()
        self.console.preview["until"] = 0
        self.request("channel_enable", 409, ticket=ticket, files=False)
        ticket = self.check()
        self.console.preview["binding"] = "b" * 32
        self.request("channel_enable", 409, ticket=ticket, files=False)
        version = self.enable()["version"]
        self.request("channel_check", 409, target="@other")
        self.request("channel_disable", 409, version="stale")
        self.request("channel_test", 409, version="stale")
        self.assertEqual(self.bot.call.call_count, 10)
        self.request("channel_test", version=version)
        self.bot.call.assert_called_with("sendMessage", chat_id=CHAT["id"], text="Autopilot · Telegram channel test")
        self.request("channel_disable", version=version)
        self.assertNotIn("channel", self.request("status"))
        self.request("channel_test", 409, version=version)

    def test_only_future_task_replies_and_no_inbound_route(self):
        self.messages.send(self.boss, "work", USER, "before")
        self.assertIsNone(self.channel.next_post())
        self.enable()
        self.messages.send(self.boss, DIRECT, USER, "private")
        self.messages.send(self.boss, "work", INNER, "internal note")
        self.messages.send(Principal(INNER, "work"), "work", SUPERVISOR, "private worker note")
        self.store.accept(1, "work", "incoming")
        self.bridge.receive({"update_id": 2, "channel_post": {"text": "untrusted"}})
        self.assertEqual(self.store.offset(), 3)
        self.assertIsNone(self.channel.next_post())
        self.messages.send(self.boss, "work", USER, "after " + TOKEN)
        for _ in range(3):
            self.bridge.tick(lambda: True)
        self.assertIsNone(self.store.next_message())
        self.assertEqual(self.channel.status()["pending"], 1)
        self.post()
        self.bot.call.assert_called_with("sendMessage", chat_id=CHAT["id"], text="Build\n\nafter [REDACTED:telegram-token]",
                                         link_preview_options={"is_disabled": True})
        self.assertIsNone(self.channel.next_post())
        self.assertEqual(self.store.reply_scope(self.bot.call.call_count - 1), "work")
        self.assertIsNone(self.store.reply_scope(self.bot.call.call_count))

    def test_deletion_disable_and_repair_drop_only_their_pending_posts(self):
        version = self.enable()["version"]
        self.messages.send(self.boss, "work", USER, "old")
        self.request("channel_disable", version=version)
        self.enable()
        self.assertIsNone(self.channel.next_post())
        self.assertEqual(self.store.next_message()["text"], "old")
        self.messages.send(self.boss, "work", USER, "delete")
        with self.messages.deleting(self.task.data):
            pass
        self.assertIsNone(self.channel.next_post())
        self.store.initialize(10)
        self.assertNotIn("channel", self.request("status"))
        self.enable()
        self.store.disconnect()
        self.assertIsNone(self.channel.status())
        self.assertIsNone(Channel(TelegramStore(self.shared, "b" * 32)).next_post())

    def test_switch_cancels_dequeued_posts_even_during_file_read(self):
        version = self.enable(files=True)["version"]
        self.messages.send(self.boss, "work", USER, "old")
        old = self.channel.next_post()
        self.channel.disable(version)
        self.channel.enable(dict(chat=-1002345678901, title="Another", username=""), True)
        self.bot.call.reset_mock()
        self.channel.deliver(self.bot, old)
        self.bot.call.assert_not_called()
        self.queue("File")

        def cancel(*args):
            self.channel.disable(self.channel.status()["version"])
            return b"image"

        with mock.patch("autopilot.telegram_channel.read_attachment", side_effect=cancel):
            self.post()
        self.bot.upload.assert_not_called()
        self.bot.call.assert_not_called()

    def test_files_require_opt_in_and_paths_never_go_to_channel(self):
        self.enable()
        self.queue("")
        self.queue("Review")
        with mock.patch("autopilot.telegram_channel.read_attachment") as read:
            self.post()
            self.post()
            read.assert_not_called()
        self.bot.upload.assert_not_called()
        self.assertEqual(self.bot.call.call_count, 5)
        self.assertEqual(self.bot.call.call_args.kwargs["text"], "Build\n\nReview")

    def test_upload_and_missing_or_rejected_file(self):
        self.enable(files=True)
        self.queue("Photo")
        self.post()
        self.bot.upload.assert_called_once_with("sendPhoto", "review.png", b"image",
                                                caption="Build\n\nPhoto", chat_id=CHAT["id"])
        meta = self.queue("Deleted")
        file_path(self.home, "work", meta).unlink()
        self.post()
        self.assertIn("Deleted", self.bot.call.call_args.kwargs["text"])
        self.queue("Rejected")
        self.bot.upload.side_effect = TelegramError(413)
        self.post()
        self.assertIn("Rejected", self.bot.call.call_args.kwargs["text"])
        self.queue("x" * 1200)
        self.post()
        self.assertEqual(self.bot.call.call_args.kwargs["text"], "Build\n\n" + "x" * 1200)
        self.assertIsNone(self.channel.next_post())

    def test_retry_retains_progress_separate_from_private_outbox(self):
        self.enable(files=True)
        text = "z" * 8000
        self.queue(text)
        self.bot.upload.side_effect = TelegramError(429, 102)
        with mock.patch("autopilot.telegram_channel.time.time", return_value=1000):
            self.post()
            self.assertIn("rate limit", self.channel.status()["detail"])
            self.assertIsNone(self.channel.next_post())
        self.assertEqual(self.store.next_message()["scope"], "work")
        self.bot.upload.side_effect = None
        self.post()
        self.assertEqual(self.channel.next_post()["part"], 1)
        self.bot.call.reset_mock()
        self.post()
        self.bot.call.side_effect = TelegramError(403)
        self.post()
        self.assertIn("Post Messages", self.channel.status()["detail"])
        self.assertIsNone(self.channel.next_post())
        self.bot.call.side_effect = self.api
        self.channel = Channel(self.store)
        with mock.patch("autopilot.telegram_channel.time.time", return_value=10**10):
            self.post()
            self.post()
        self.assertEqual(self.bot.upload.call_count, 2)
        sent = [call.kwargs["text"] for call in self.bot.call.call_args_list]
        self.assertEqual(sent[1], sent[2])
        self.assertEqual(sent[0] + sent[2] + sent[3], "Build\n\n" + text)
        self.assertEqual(self.channel.status()["pending"], 0)

    def test_watch_waits_for_the_credential_and_checks_lease(self):
        self.enable()
        self.messages.send(self.boss, "work", USER, "ready")
        post = self.channel.next_post()
        stop = mock.Mock()
        stop.wait.side_effect = [False, False, False, False, False, True]
        active = mock.Mock(side_effect=[False, True])
        with mock.patch.object(self.channel, "next_post", side_effect=[OSError(), None, post, post]):
            self.channel.watch(self.bridge, active, stop)
        self.assertEqual(self.bot.call.call_args.kwargs["text"], "Build\n\nready")
        self.assertIsNone(self.channel.next_post())

    def test_project_with_a_security_keyword_still_routes_exclusively(self):
        self.repos("org/token-tools")
        self.configure("org/token-tools")
        self.messages.send(self.boss, "work", USER, "Token rotation complete")
        self.assertIsNone(self.store.next_message())
        self.post()
        self.assertEqual(self.bot.call.call_args.kwargs["text"], "Build\n\nToken rotation complete")

    def test_dedicated_route_excludes_private_and_default_even_during_retry(self):
        self.repos("Org/App")
        self.channel.enable(dict(chat=-1001111111111, username="", title="Default"), True)
        self.request("channel_check", 409, target="@builds", project="org/missing")
        self.assertEqual(self.request("status")["projects"], ["Org/App"])
        self.configure("Org/App", True)
        self.repos("ORG/app")
        self.messages.send(self.boss, "work", USER, "release")
        self.queue("review")
        self.messages.send(self.boss, DIRECT, USER, "Private")
        self.assertEqual(self.store.next_message()["text"], "Private")
        self.bridge.tick(lambda: True)
        self.assertIsNone(self.store.next_message())
        self.bot.call.side_effect = TelegramError(429, 90)
        self.post()
        info = self.request("status")
        self.assertEqual(info["channel"]["pending"], 0)
        specific = info["project_channels"]["Org/App"]
        self.assertEqual(specific["pending"], 2)
        self.assertIn("rate limit", specific["detail"])
        self.repos("team/else")
        self.messages.send(self.boss, "work", USER, "other")
        self.assertEqual(self.channel.next_post()["chat"], -1001111111111)
        self.assertEqual(self.store.next_message()["text"], "other")
        self.bot.call.side_effect = self.api
        self.post()
        with mock.patch("autopilot.telegram_channel.time.time", return_value=10**10):
            self.post()
            self.post()
        self.bot.upload.assert_called_once_with("sendPhoto", "review.png", b"image",
                                                caption="Build\n\nreview", chat_id=CHAT["id"])
        self.assertEqual(self.store.next_message()["text"], "other")
        self.request("channel_test", version=specific["version"])
        self.request("channel_disable", version=specific["version"])
        self.assertNotIn("project_channels", self.request("status"))

    def test_no_history_replay_or_private_fallback_on_disable(self):
        self.repos("a/one")
        self.messages.send(self.boss, "work", USER, "before")
        route = self.configure("a/one")
        self.queue("")
        self.queue("caption only")
        self.post()
        self.post()
        self.bot.upload.assert_not_called()
        self.assertEqual(self.bot.call.call_args.kwargs["text"], "Build\n\ncaption only")
        self.messages.send(self.boss, "work", USER, "pending")
        self.channel.disable(route["version"])
        self.assertIsNone(self.channel.next_post())
        self.messages.send(self.boss, "work", USER, "after")
        for text in ("before", "after"):
            msg = self.store.next_message()
            self.assertEqual(msg["text"], text)
            self.store.delivered("work", msg["id"])
        self.assertIsNone(self.store.next_message())

    def test_other_projects_stay_private_when_only_a_dedicated_channel_exists(self):
        self.repos("org/app")
        self.configure("org/app")
        self.repos("org/other")
        self.messages.send(self.boss, "work", USER, "other")
        self.assertIsNone(self.channel.next_post())
        self.assertEqual(self.store.next_message()["text"], "other")

    def test_move_cannot_discard_pending_posts(self):
        self.repos("org/app")
        self.enable()
        version = self.channel.status()["version"]
        self.messages.send(self.boss, "work", USER, "in flight")
        self.request("channel_move", 409, project="org/app", version=version)
        self.assertEqual(self.channel.next_post()["version"], version)

    def test_multiple_projects_deduplicate_destinations_and_use_restrictive_attachment_policy(self):
        self.repos("a/one", "a/two", "a/three", "a/four", "a/five")
        for n in ("one", "two", "three", "four"):
            self.channel.enable(dict(chat=CHAT["id"], title="Both", username=""), n != "three", "a/" + n)
        self.channel.enable(dict(chat=-1001111111111, title="Other", username=""), True, "a/five")
        self.queue("shared")
        self.repos("changed/after-send")
        self.assertIsNone(self.store.next_message())
        self.post()
        self.post()
        self.assertIsNone(self.channel.next_post())
        self.bot.upload.assert_called_once_with("sendPhoto", "review.png", b"image",
                                               caption="Build\n\nshared", chat_id=-1001111111111)
        self.assertEqual(self.bot.call.call_args.kwargs["chat_id"], CHAT["id"])

    def test_move_legacy_global_channel_preserves_files_and_checks_scope(self):
        self.repos("org/app")
        with self.messages.connect(write=True) as db:
            db.execute("""CREATE TABLE telegram_channel (
                pair INTEGER PRIMARY KEY REFERENCES telegram_state(id) ON DELETE CASCADE,
                version TEXT NOT NULL UNIQUE, chat INTEGER NOT NULL, title TEXT NOT NULL, username TEXT NOT NULL,
                files INTEGER NOT NULL, error INTEGER, retry_at REAL NOT NULL DEFAULT 0)""")
            db.execute("""CREATE TABLE telegram_channel_queue (
                id INTEGER PRIMARY KEY, version TEXT NOT NULL REFERENCES telegram_channel(version) ON DELETE CASCADE,
                message INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE, part INTEGER NOT NULL DEFAULT 0)""")
            db.execute("""CREATE TRIGGER telegram_channel_enqueue AFTER INSERT ON telegram_outbox
                WHEN NEW.message IS NOT NULL BEGIN INSERT INTO telegram_channel_queue(id,version,message)
                SELECT NEW.id,version,NEW.message FROM telegram_channel; END""")
            db.execute("INSERT INTO telegram_channel VALUES (1, 'v1', ?, 'Builds', 'builds', 1, NULL, 0)", (CHAT["id"],))
        self.assertTrue(self.request("status")["channel"]["files"])
        self.request("channel_move", 409, project="", version="v1")
        self.bot.call.side_effect = [dict(CHAT, id=-1001111111111), ADMIN]
        self.request("channel_move", 409, project="org/app", version="v1")
        self.bot.call.side_effect = self.api
        data = self.request("channel_move", version="v1", project="org/app")
        self.assertNotIn("channel", data)
        active = data["project_channels"]["org/app"]
        self.assertTrue(active["files"])
        self.assertNotEqual(active["version"], "v1")
        self.messages.send(self.boss, "work", USER, "update")
        self.assertIsNone(self.store.next_message())
        self.assertEqual(self.channel.next_post()["chat"], CHAT["id"])
        self.store.initialize(5)
        self.assertFalse(self.channel.destinations())
        self.assertIsNone(self.channel.next_post())
