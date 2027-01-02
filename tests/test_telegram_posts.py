"""Telegram direct channel messages and delivery isolation, without a live poller."""
import io
import json
import time
from unittest import mock

from .test_telegram_channel import CHAT, TelegramChannelCase
from autopilot.message_mcp import serve_messaging, tools
from autopilot.messaging import DIRECT, USER, INNER, SUPERVISOR, Principal
from autopilot.telegram_api import TelegramError
from autopilot.telegram_files import body, snapshot
from autopilot.telegram_posts import SetupError

PUBLISHERS = [dict(status="creator", user=dict(id=42, is_bot=False)),
              dict(status="administrator", can_post_messages=True, user=dict(id=123456789, is_bot=True))]


def post(number=71, **fields):
    return {**dict(chat=CHAT, sender_chat=CHAT, message_id=number, date=int(time.time()) + 1, text="What changed?"),
            **fields}


class ChannelPostsTest(TelegramChannelCase):
    def setUp(self):
        super().setUp()
        self.shared.wake_direct = mock.Mock()
        self.repos("org/app")
        self.version = self.configure("org/app", True)["version"]
        self.sent = []
        self.bot.call.side_effect = self.telegram

    def telegram(self, method, **params):
        if method == "getChatAdministrators":
            self.assertIs(params["return_bots"], True)
            return PUBLISHERS
        self.assertEqual(method, "sendMessage")
        self.sent.append(params)
        return dict(message_id=13 + len(self.sent), chat={"id": params["chat_id"]})

    def turn_on(self):
        data = self.request("channel_direct_on", version=self.version)
        return data["project_channels"]["org/app"]["reply_epoch"]

    def turn_off(self, epoch):
        self.request("channel_direct_off", version=self.version, epoch=epoch)

    def publish(self):
        self.messages.send(self.boss, "work", USER, "First update")
        self.post()

    def receive(self, message, update=1):
        self.bridge.receive(dict(update_id=update, channel_post=message))

    def test_console_checks_posting_rights_without_posting(self):
        self.bot.call.side_effect = [PUBLISHERS + [dict(status="administrator", can_post_messages=True,
                                                         user=dict(id=77, is_bot=True))]]
        error = self.request("channel_direct_on", 409, version=self.version)
        self.assertIn("paired account", error["error"])
        self.bot.call.side_effect = self.telegram
        self.request("channel_direct_on", 409, version=self.version, chat=CHAT["id"])
        epoch = self.turn_on()
        self.request("channel_direct_on", 409, version=self.version)
        self.request("channel_direct_off", 409, version=self.version, epoch="stale")
        self.turn_off(epoch)
        self.assertNotIn("reply_epoch", self.request("status")["project_channels"]["org/app"])
        self.assertFalse(self.sent)

    def test_standalone_channel_post_does_not_require_a_task_or_an_earlier_update(self):
        self.turn_on()
        with self.messages.deleting(self.task.data):
            pass
        self.receive(post())
        self.receive(post(), 2)
        self.shared.wake_direct.assert_called_once_with()
        question, = self.messages.receive(self.boss)
        self.assertTrue(question["telegram_channel"])
        self.assertEqual(question["telegram_project"], "org/app")
        self.assertEqual(question["task_id"], DIRECT)
        self.assertEqual(question["reply_to"], question["id"])
        self.assertEqual(question["content"], "What changed?")
        self.messages.send(self.boss, DIRECT, USER, "Answer", reply_to=question["reply_to"])
        self.post()
        self.assertEqual(self.sent, [dict(chat_id=CHAT["id"], text="Answer", link_preview_options={"is_disabled": True},
                                         reply_parameters=dict(message_id=71, allow_sending_without_reply=False))])
        self.assertIsNone(self.store.next_message())
        self.assertIsNone(self.channel.next_post())

    def test_only_new_posts_in_enabled_channel_reach_supervisor(self):
        self.receive(post())
        self.bridge.receive(dict(update_id=2, message=post()))
        self.turn_on()
        for i, invalid in enumerate([{"from": dict(id=99, is_bot=False)}, {"from": dict(id=42, is_bot=True)},
                                     dict(sender_chat=dict(CHAT, id=-44)), dict(via_bot={}), dict(forward_origin={}),
                                     dict(chat=dict(CHAT, type="group")), dict(chat=dict(CHAT, id=-33), sender_chat=dict(CHAT, id=-33)),
                                     dict(message_id=True), dict(date=1), dict(edit_date=1), dict(text=42),
                                     dict(text="", sticker={})], 3):
            self.receive(post(**invalid), i)
        self.bridge.receive(dict(update_id=20, edited_channel_post=post()))
        self.bot.call.side_effect = [PUBLISHERS + [dict(status="creator", user=dict(id=77, is_bot=False))],
                                     TelegramError(403), TelegramError(429)]
        self.receive(post(), 21)
        self.receive(post(), 22)
        with self.assertRaises(TelegramError):
            self.receive(post(), 23)
        self.assertEqual(self.store.offset(), 23)
        self.assertFalse(self.sent)
        self.shared.wake_direct.assert_not_called()
        self.bot.call.side_effect = self.telegram
        self.receive(post(**{"from": dict(id=42, is_bot=False)}), 23)
        self.assertEqual(len(self.messages.receive(self.boss)), 1)

    def test_ambiguous_project_channels_remain_push_only(self):
        epoch = self.turn_on()
        chat = dict(chat=CHAT["id"], title="Both", username="")
        with self.assertRaisesRegex(SetupError, "sharing"):
            self.channel.enable(chat, False, "org/two")
        self.turn_off(epoch)
        self.channel.enable(chat, False, "org/two")
        self.request("channel_direct_on", 409, version=self.version)
        self.receive(post())
        self.shared.wake_direct.assert_not_called()

    def test_missing_receipt_does_not_authorize_any_message(self):
        self.turn_on()
        self.bot.call.side_effect = [dict(message_id=0)]
        self.publish()
        with self.messages.connect() as db:
            self.assertFalse(db.execute("SELECT post FROM telegram_channel_posts").fetchall())

    def test_switch_on_between_queue_and_send_still_rejects_own_post_and_old_updates(self):
        self.messages.send(self.boss, "work", USER, "Task update")
        queued = self.channel.next_post()
        with mock.patch("time.time", return_value=5000.8):
            self.turn_on()
        self.channel.deliver(self.bot, queued)
        self.receive(post(14, date=5001))
        self.receive(post(15, date=5000), 2)
        self.shared.wake_direct.assert_not_called()
        self.assertFalse(self.messages.receive(self.boss))

    def test_never_echo_updates_replies_or_test_posts(self):
        self.turn_on()
        self.publish()
        self.request("channel_test", version=self.version)
        self.receive(post(reply_to_message=dict(message_id=14)))
        question, = self.messages.receive(self.boss)
        self.messages.send(self.boss, DIRECT, USER, "Answer", reply_to=question["id"])
        self.post()
        for number in (14, 15, 16):
            self.receive(post(number), number)
        self.assertEqual(len(self.sent), 3)
        self.assertFalse(self.messages.receive(self.boss))
        self.shared.wake_direct.assert_called_once_with()

    def test_mcp_reverse_order_different_projects_same_post_id_and_private_chat(self):
        self.turn_on()
        second = dict(CHAT, id=-1009988, title="Other")
        self.channel.enable(dict(chat=second["id"], title=second["title"], username=""), True, "org/other")
        version = self.channel.destinations()["org/other"]["version"]
        self.request("channel_direct_on", version=version)
        self.receive(post())
        self.messages.send(Principal(USER), DIRECT, SUPERVISOR, "From console")
        self.receive(post(chat=second, sender_chat=second), 2)
        token = self.messages.issue(SUPERVISOR)

        def rpc(name, **arguments):
            call = dict(id=1, jsonrpc="2.0", method="tools/call", params=dict(name=name, arguments=arguments))
            out = io.StringIO()
            serve_messaging(self.messages, token, [json.dumps(call)], out)
            return json.loads(json.loads(out.getvalue())["result"]["content"][0]["text"])

        self.assertIn("reply_to", tools(self.boss)[0]["inputSchema"]["properties"])
        self.assertNotIn("reply_to", tools(Principal(INNER, "work"))[0]["inputSchema"]["properties"])
        a, private, b = rpc("inbox")
        self.assertEqual([a["telegram_project"], b["telegram_project"]], ["org/app", "org/other"])
        self.assertNotIn("reply_to", private)
        for query in (b, a):
            rpc("send", task=DIRECT, receiver=USER, content=query["telegram_project"], reply_to=query["reply_to"])
            self.post()
        self.assertEqual([(p["chat_id"], p["text"]) for p in self.sent],
                         [(second["id"], "org/other"), (CHAT["id"], "org/app")])
        self.assertIsNone(self.store.next_message())
        self.assertIsNone(self.channel.next_post())
        rpc("send", task=DIRECT, receiver=USER, content="Private")
        self.assertEqual(self.store.next_message()["text"], "Private")
        self.assertIsNone(self.channel.next_post())

    def test_disabling_during_download_discards_attachment_and_question(self):
        epoch = self.turn_on()

        def disconnect(_):
            self.turn_off(epoch)
            return b"contents"

        self.bot.download.side_effect = disconnect
        self.receive(post(text="", document=dict(file_id="file", file_name="data.txt")))
        self.assertFalse(self.messages.receive(self.boss))
        self.assertFalse(list((self.home.telegram / "files").iterdir()))
        self.shared.wake_direct.assert_not_called()

    def test_stale_replies_never_fall_back_to_another_destination(self):
        with self.assertRaises(ValueError):
            self.messages.send(self.boss, DIRECT, USER, "Before setup", reply_to=1)
        epoch = self.turn_on()
        self.receive(post())
        question, = self.messages.receive(self.boss)
        self.messages.send(self.boss, DIRECT, USER, "Queued", reply_to=question["id"])
        pending = self.channel.next_post()
        self.turn_off(epoch)
        self.turn_on()
        self.channel.deliver(self.bot, pending)
        self.assertFalse(self.sent)
        self.assertEqual(self.messages.history(self.boss, DIRECT)[1]["reply_to"], question["id"])
        for who, task, recipient in ((self.boss, DIRECT, USER), (self.boss, "work", USER),
                                     (self.boss, "work", INNER), (Principal(INNER, "work"), "work", SUPERVISOR)):
            with self.assertRaises(ValueError):
                self.messages.send(who, task, recipient, "Wrong destination", reply_to=question["id"])
        with self.assertRaises(ValueError):
            self.messages.send(self.boss, DIRECT, USER, "Private", request="private", reply_to=question["id"])
        self.assertIsNone(self.store.next_message())
        self.assertIsNone(self.channel.next_post())

    def test_text_only_rejects_inbound_and_outbound_files_and_unpair_revokes_routes(self):
        self.request("channel_disable", version=self.version)
        self.bot.call.side_effect = self.api
        self.version = self.configure("org/app", False)["version"]
        self.bot.call.side_effect = self.telegram
        self.turn_on()
        self.receive(post(text="", photo=[dict(file_id="abc")]))
        self.bot.download.assert_not_called()
        self.receive(post(72), 2)
        q, = self.messages.receive(self.boss)
        with self.assertRaises(ValueError), snapshot(self.home, DIRECT, "file", b"file", False) as meta:
            self.store.send_file(DIRECT, "Report", meta, reply_to=q["id"])
        self.messages.send(self.boss, DIRECT, USER, "Answer", reply_to=q["id"])
        self.assertIsNone(self.store.next_message())
        self.store.disconnect()
        self.assertIsNone(self.channel.next_post())

    def test_legacy_supervisor_does_not_redirect_channel_posts_to_private_chat(self):
        self.turn_on()
        self.shared.direct_status = lambda: dict(state="legacy")
        self.receive(post())
        self.assertFalse(self.sent)
        self.shared.wake_direct.assert_not_called()

    def test_default_channel_answer_never_reaches_private_outbox_even_when_retrying_parts(self):
        self.request("channel_disable", version=self.version)
        self.bot.call.side_effect = self.api
        version = self.enable()["version"]
        self.bot.call.side_effect = self.telegram
        self.request("channel_direct_on", version=version)
        self.publish()
        normal = self.store.next_message()
        self.store.delivered(normal["scope"], normal["id"])
        self.receive(post())
        q, = self.messages.receive(self.boss)
        text = "first part " * 400
        self.messages.send(self.boss, DIRECT, USER, text, reply_to=q["reply_to"])
        self.post()
        self.bot.call.side_effect = [TelegramError(429, 60)]
        self.post()
        self.assertTrue(self.channel.status()["pending"])
        self.assertIsNone(self.store.next_message())
        self.bot.call.side_effect = self.telegram
        with mock.patch("autopilot.telegram_channel.time.time", return_value=10**10):
            self.post()
        self.assertEqual("".join(p["text"] for p in self.sent[1:]), text.strip())
        for part in self.sent[1:]:
            self.assertEqual(part["chat_id"], CHAT["id"])
            self.assertEqual(part["reply_parameters"]["message_id"], 71)
        self.assertIsNone(self.channel.next_post())
        self.assertIsNone(self.store.next_message())

    def test_file_posts_and_replies_use_the_same_channel_and_consent(self):
        self.turn_on()
        self.bot.upload.return_value = dict(message_id=14, chat=CHAT)
        self.queue("photo")
        self.post()
        self.bot.download.return_value = b"contents"
        self.receive(post(text="", caption="See file", document=dict(file_id="abc", file_name="report.pdf")))
        question, = self.messages.receive(self.boss)
        self.assertIn("See file", question["content"])
        with snapshot(self.home, DIRECT, "answer.pdf", b"reply", False) as meta:
            self.store.send_file(DIRECT, "Report", meta, reply_to=question["reply_to"])
        self.bot.upload.return_value = dict(message_id=83, chat=CHAT)
        self.post()
        options = self.bot.upload.call_args.kwargs
        self.assertEqual(options["chat_id"], CHAT["id"])
        self.assertEqual(json.loads(options["reply_parameters"]), dict(message_id=71, allow_sending_without_reply=False))
        self.assertIsNone(self.store.next_message())
        self.bot.download.side_effect = TelegramError(413)
        self.receive(post(72, text="", document=dict(file_id="abc")), 2)
        self.assertFalse(self.sent)
        self.assertEqual(self.store.offset(), 3)

    def test_captionless_attachment_finishes_and_missing_file_gets_a_threaded_notice(self):
        self.turn_on()
        self.publish()
        self.receive(post())
        question, = self.messages.receive(self.boss)
        for missing in (False, True):
            with snapshot(self.home, DIRECT, "notes.pdf", b"abc", False) as meta:
                content = body(self.home, DIRECT, meta, "")
                self.store.send_file(DIRECT, content, meta, reply_to=question["reply_to"])
            self.bot.upload.return_value = dict(message_id=85, chat=CHAT)
            if missing:
                with mock.patch("autopilot.telegram_channel.read_attachment", side_effect=FileNotFoundError):
                    self.post()
                self.assertEqual(self.sent[-1]["text"], "Attachment unavailable.")
                self.assertEqual(self.sent[-1]["reply_parameters"]["message_id"], 71)
            else:
                self.post()
                self.assertEqual(self.bot.upload.call_args.kwargs["caption"], "")
            self.assertIsNone(self.channel.next_post())
        self.bot.upload.assert_called_once()
