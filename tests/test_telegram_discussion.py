"""Telegram delivery receipts, automatic forwards and owner comments, without a live poller."""
import io
import json
from unittest import mock

from .support import Task
from .test_telegram_channel import CHAT, ADMIN, TelegramChannelCase
from .test_telegram_bridge import TOKEN
from autopilot.message_mcp import serve_messaging, tools
from autopilot.messaging import DIRECT, USER, INNER, SUPERVISOR, Principal
from autopilot.telegram_api import TelegramError
from autopilot.telegram_bridge import Bridge
from autopilot.telegram_files import body, snapshot

GROUP = dict(id=-1009876543210, type="supergroup", title="Discussion", linked_chat_id=CHAT["id"])
LINKED = dict(CHAT, linked_chat_id=GROUP["id"])


def root(post=14, number=65):
    return dict(chat=GROUP, is_automatic_forward=True, sender_chat=CHAT, message_id=number,
                forward_origin=dict(type="channel", chat=CHAT, message_id=post))


def comment(number=71, **fields):
    return {**{"from": dict(id=42, is_bot=False), "chat": GROUP, "reply_to_message": root(),
               "message_id": number, "text": "What changed?"}, **fields}


class DiscussionTest(TelegramChannelCase):
    def setUp(self):
        super().setUp()
        self.shared.wake_direct = mock.Mock()
        self.repos("org/app")
        self.version = self.configure("org/app", True)["version"]
        self.sent = []
        self.bot.call.side_effect = self.telegram

    def telegram(self, method, **params):
        if method == "getChat":
            return GROUP if params["chat_id"] == GROUP["id"] else LINKED
        if method == "getChatMember":
            self.assertEqual(params, dict(chat_id=GROUP["id"], user_id=self.bot.id))
            return ADMIN
        self.assertEqual(method, "sendMessage")
        self.sent.append(params)
        return dict(message_id=13 + len(self.sent), chat={"id": params["chat_id"]})

    def turn_on(self):
        data = self.request("channel_replies_on", version=self.version)
        return data["project_channels"]["org/app"]["discussion"]["epoch"]

    def turn_off(self, epoch):
        self.request("channel_replies_off", version=self.version, epoch=epoch)

    def publish(self):
        source = self.messages.send(self.boss, "work", USER, "First update")
        self.post()
        return source["id"]

    def receive(self, message, update=1):
        self.bridge.receive(dict(update_id=update, message=message))

    def test_console_verifies_both_chats_and_permission_without_posting(self):
        for replies, text in (([CHAT], "Discussion"), ([LINKED, dict(GROUP, linked_chat_id=-1)], "linked"),
                              ([LINKED, GROUP, {"status": "member"}], "administrator"),
                              ([LINKED, TelegramError(400)], "administrator"), ([TelegramError(429)], "rate limit")):
            self.bot.call.side_effect = replies
            error = self.request("channel_replies_on", 409, version=self.version)
            self.assertIn(text, error["error"])
        self.bot.call.side_effect = self.telegram
        self.request("channel_replies_on", 409, version=self.version, room=GROUP["id"])
        epoch = self.turn_on()
        self.request("channel_replies_on", 409, version=self.version)
        self.request("channel_replies_off", 409, version=self.version, epoch="stale")
        info = self.request("status")["project_channels"]["org/app"]
        self.assertEqual(info["discussion"], dict(title=GROUP["title"], id=GROUP["id"], epoch=epoch))
        self.turn_off(epoch)
        self.assertNotIn("discussion", self.request("status")["project_channels"]["org/app"])
        self.assertFalse(self.sent)

    def test_task_comment_and_explicit_answer_survive_restart_and_interleaved_updates(self):
        self.turn_on()
        source = self.publish()
        self.bridge = Bridge(self.shared)
        self.bridge.bot = self.bot
        self.receive(comment(text="Question " + TOKEN))
        self.receive(comment(text="duplicate"))
        self.receive(comment(), 2)
        self.shared.wake_direct.assert_called_once_with()
        question, = self.messages.receive(self.boss)
        self.assertEqual((question["task_id"], question["sender"], question["content"]),
                         ("work", USER, "Question [REDACTED:telegram-token]"))
        self.assertEqual(question["telegram_post_source"], source)
        self.assertEqual(question["reply_to"], question["id"])
        self.assertEqual(self.messages.history(self.boss, "work")[0]["reply_to"], question["id"])
        self.messages.send(self.boss, "work", USER, "Regular update")
        self.post()
        self.assertEqual(self.sent[-1]["chat_id"], CHAT["id"])
        self.messages.send(self.boss, "work", USER, "Answer", reply_to=question["reply_to"])
        self.post()
        self.assertEqual(self.sent[-1], dict(chat_id=GROUP["id"], text="Answer", link_preview_options={"is_disabled": True},
                                            reply_parameters=dict(message_id=71, allow_sending_without_reply=False)))
        self.assertIsNone(self.channel.next_post())
        self.assertIsNone(self.store.next_message())
        self.receive(comment(72, reply_to_message=dict(chat=GROUP, message_id=16)), 3)
        self.assertEqual(self.messages.receive(self.boss)[0]["telegram_post_source"], source)

    def test_existing_member_with_read_and_write_access_needs_no_elevation(self):
        group = dict(GROUP, permissions={"can_send_messages": True})
        self.bot.call.side_effect = [LINKED, group, {"status": "member"}, {"can_read_all_group_messages": True}]
        self.assertTrue(self.turn_on())
        self.assertFalse(self.sent)

    def test_only_verified_owner_and_post_are_allowed(self):
        self.receive(comment())
        self.publish()
        self.turn_on()
        self.receive(comment(), 2)
        self.publish()
        for i, invalid in enumerate([{"from": dict(id=99, is_bot=False)}, {"from": dict(id=42, is_bot=True)},
                                     dict(sender_chat=CHAT), dict(via_bot={}), dict(forward_origin={}),
                                     dict(chat=dict(GROUP, id=-33)), dict(reply_to_message={}),
                                     dict(reply_to_message=root(15, 65) | {"is_automatic_forward": False}),
                                     dict(reply_to_message=root(15, 65) | {"sender_chat": {"id": -1}}),
                                     dict(reply_to_message=root(15, 65) | {"chat": {"id": -2}}),
                                     dict(reply_to_message=root(999)), dict(message_id=True)], 3):
            self.receive(comment(**dict({"reply_to_message": root(15)}, **invalid)), i)
        self.assertFalse(self.messages.receive(self.boss))
        self.shared.wake_direct.assert_not_called()
        self.receive(root(15), 20)
        self.receive(comment(reply_to_message={}, message_thread_id=65), 21)
        self.assertEqual(self.messages.receive(self.boss)[0]["task_id"], "work")
        self.assertEqual(self.store.offset(), 22)

    def test_mcp_replies_can_arrive_out_of_order_and_do_not_broadcast(self):
        self.turn_on()
        first, second = self.publish(), self.publish()
        self.receive(comment())
        self.messages.send(Principal(USER), "work", SUPERVISOR, "From console")
        self.receive(comment(72, reply_to_message=root(15, 66)), 2)
        token = self.messages.issue(SUPERVISOR)

        def rpc(name, **arguments):
            call = dict(id=1, jsonrpc="2.0", method="tools/call", params=dict(name=name, arguments=arguments))
            out = io.StringIO()
            serve_messaging(self.messages, token, [json.dumps(call)], out)
            return json.loads(json.loads(out.getvalue())["result"]["content"][0]["text"])

        self.assertIn("reply_to", tools(self.boss)[0]["inputSchema"]["properties"])
        self.assertNotIn("reply_to", tools(Principal(INNER, "work"))[0]["inputSchema"]["properties"])
        a, private, b = rpc("inbox")
        self.assertEqual([a["telegram_post_source"], b["telegram_post_source"]], [first, second])
        self.assertNotIn("reply_to", private)
        for query in (b, a):
            rpc("send", task="work", receiver=USER, content="Answer", reply_to=query["reply_to"])
            self.post()
        self.assertEqual([p["reply_parameters"]["message_id"] for p in self.sent[2:]], [72, 71])
        self.assertIsNone(self.store.next_message())
        self.assertIsNone(self.channel.next_post())

    def test_disabling_during_download_discards_attachment_and_comment(self):
        epoch = self.turn_on()
        self.publish()

        def disconnect(_):
            self.turn_off(epoch)
            return b"contents"

        self.bot.download.side_effect = disconnect
        self.receive(comment(text="", document=dict(file_id="file", file_name="data.txt")))
        self.assertFalse(self.messages.receive(self.boss))
        self.assertFalse(list((self.home.supervision("work") / "telegram").iterdir()))
        self.shared.wake_direct.assert_not_called()

    def test_default_channel_answer_never_reaches_private_outbox_even_when_retrying_parts(self):
        self.request("channel_disable", version=self.version)
        self.bot.call.side_effect = self.api
        version = self.enable()["version"]
        self.bot.call.side_effect = self.telegram
        self.request("channel_replies_on", version=version)
        self.publish()
        normal = self.store.next_message()
        self.store.delivered(normal["scope"], normal["id"])
        self.receive(comment())
        q, = self.messages.receive(self.boss)
        text = "first part " * 400
        self.messages.send(self.boss, "work", USER, text, reply_to=q["reply_to"])
        self.post()
        self.bot.call.side_effect = [LINKED, TelegramError(429, 60)]
        self.post()
        self.assertTrue(self.channel.status()["pending"])
        self.assertIsNone(self.store.next_message())
        self.bot.call.side_effect = self.telegram
        with mock.patch("autopilot.telegram_channel.time.time", return_value=10**10):
            self.post()
        self.assertEqual("".join(p["text"] for p in self.sent[1:]), text.strip())
        for part in self.sent[1:]:
            self.assertEqual(part["chat_id"], GROUP["id"])
            self.assertEqual(part["reply_parameters"]["message_id"], 71)
        self.assertIsNone(self.channel.next_post())
        self.assertIsNone(self.store.next_message())

    def test_text_only_channel_rejects_file_replies_and_drops_deleted_task_posts(self):
        self.request("channel_disable", version=self.version)
        self.bot.call.side_effect = self.api
        self.version = self.configure("org/app", False)["version"]
        self.bot.call.side_effect = self.telegram
        self.turn_on()
        self.publish()
        self.receive(comment())
        question, = self.messages.receive(self.boss)
        with self.assertRaises(ValueError), snapshot(self.home, "work", "file", b"file", False) as meta:
            self.store.send_file("work", "Report", meta, reply_to=question["id"])
        self.messages.send(self.boss, "work", USER, "Text", reply_to=question["id"])
        with self.messages.deleting(self.task.data):
            pass
        self.assertIsNone(self.channel.next_post())
        self.assertIsNone(self.store.next_message())
        self.receive(comment(72), 2)
        self.shared.wake_direct.assert_called_once_with()

    def test_disabled_changed_and_closed_threads_never_become_private_messages(self):
        epoch = self.turn_on()
        self.publish()
        self.bot.call.side_effect = [CHAT, TelegramError(403), TelegramError(429)]
        self.receive(comment())
        self.receive(comment(), 2)
        with self.assertRaises(TelegramError):
            self.receive(comment(), 3)
        self.bot.call.side_effect = self.telegram
        self.receive(comment(), 3)
        q, = self.messages.receive(self.boss)
        self.messages.send(self.boss, "work", USER, "Reply", reply_to=q["id"])
        pending = self.channel.next_post()
        self.bot.call.side_effect = [CHAT]
        self.post()
        self.assertIn("Reply pending", self.request("status")["project_channels"]["org/app"]["detail"])
        self.turn_off(epoch)
        self.bot.call.side_effect = self.telegram
        self.channel.deliver(self.bot, pending)
        self.turn_on()
        self.assertEqual(self.messages.history(self.boss, "work")[1]["reply_to"], q["id"])
        self.receive(comment(), 4)
        with self.assertRaises(ValueError):
            self.messages.send(self.boss, "work", USER, "Gone", reply_to=q["id"])
        self.assertIsNone(self.store.next_message())
        self.assertIsNone(self.channel.next_post())
        self.assertEqual(len(self.sent), 1)
        self.publish()
        self.task.data["status"] = "closed"
        self.task.save()
        self.receive(comment(reply_to_message=root(15)), 5)
        self.assertFalse(self.messages.receive(self.boss))
        self.assertEqual(len(self.sent), 2)

    def test_cannot_address_other_tasks_direct_or_worker_conversations(self):
        self.turn_on()
        self.publish()
        self.receive(comment())
        q, = self.messages.receive(self.boss)
        other = Task.create(self.home, "Other", self.clock(), "other")
        other.save()
        for who, task, recipient in ((self.boss, "other", USER), (self.boss, DIRECT, USER),
                                     (self.boss, "work", INNER), (Principal(INNER, "work"), "work", SUPERVISOR)):
            with self.assertRaises(ValueError):
                self.messages.send(who, task, recipient, "Wrong destination", reply_to=q["id"])
        self.assertIsNone(self.channel.next_post())
        self.assertIsNone(self.store.next_message())

    def test_file_comments_and_replies_use_the_same_thread_and_consent(self):
        self.turn_on()
        self.bot.upload.return_value = dict(message_id=14, chat=CHAT)
        self.queue("photo")
        self.post()
        self.bot.download.return_value = b"contents"
        self.receive(comment(text="", caption="See file", document=dict(file_id="abc", file_name="report.pdf")))
        question, = self.messages.receive(self.boss)
        self.assertIn("See file", question["content"])
        with snapshot(self.home, "work", "answer.pdf", b"reply", False) as meta:
            self.store.send_file("work", "Report", meta, reply_to=question["reply_to"])
        self.bot.upload.return_value = dict(message_id=83, chat=GROUP)
        self.post()
        options = self.bot.upload.call_args.kwargs
        self.assertEqual(options["chat_id"], GROUP["id"])
        self.assertEqual(json.loads(options["reply_parameters"]), dict(message_id=71, allow_sending_without_reply=False))
        self.assertIsNone(self.store.next_message())
        self.bot.download.side_effect = TelegramError(413)
        self.receive(comment(72, text="", document=dict(file_id="abc")), 2)
        self.assertFalse(self.sent)
        self.assertEqual(self.store.offset(), 3)

    def test_invalid_receipt_and_unpair_do_not_authorize_replies(self):
        self.turn_on()
        self.bot.call.side_effect = [dict(message_id=14, chat=GROUP)]
        self.publish()
        self.receive(comment())
        self.assertFalse(self.messages.receive(self.boss))
        self.bot.call.side_effect = self.telegram
        self.publish()
        self.receive(comment(), 2)
        question, = self.messages.receive(self.boss)
        self.messages.send(self.boss, "work", USER, "Scoped", reply_to=question["reply_to"])
        self.store.disconnect()
        self.assertIsNone(self.channel.next_post())
        self.assertIsNone(self.channel.status())

    def test_captionless_attachment_finishes_and_missing_file_gets_a_threaded_notice(self):
        self.turn_on()
        self.publish()
        self.receive(comment())
        question, = self.messages.receive(self.boss)
        for missing in (False, True):
            with snapshot(self.home, "work", "notes.pdf", b"abc", False) as meta:
                content = body(self.home, "work", meta, "")
                self.store.send_file("work", content, meta, reply_to=question["reply_to"])
            self.bot.upload.return_value = dict(message_id=85, chat=GROUP)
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
