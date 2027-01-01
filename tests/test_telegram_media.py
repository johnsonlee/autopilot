"""Attachment relay tests with real local files and no network or keychain access."""
from unittest import mock

from .support import Case, Task, TmuxSim
from .test_telegram_bridge import BINDING, TOKEN, update
from autopilot.messaging import DIRECT, USER, Principal
from autopilot.storage import durable_json
from autopilot.telegram_api import MAX_DOWNLOAD, TelegramError
from autopilot.telegram_bridge import Bridge
from autopilot.telegram_files import body, conversation_files, file_path, read_attachment, snapshot

DOCUMENT = dict(file_id="doc", file_name="../../paper.pdf")


def attachment(number, **fields):
    event = update(number, **fields)
    del event["message"]["text"]
    return event


class TelegramMediaTest(Case):
    def setUp(self):
        super().setUp()
        TmuxSim(self.runner)
        self.shared = self.app().shared_supervisor
        self.shared.wake_direct = mock.Mock()
        self.messages = self.shared.messages
        self.session = self.shared.telegram
        self.session.root.mkdir(parents=True)
        durable_json(self.session.config, dict(owner=42, topics=False, binding=BINDING))
        self.task = Task.create(self.home, "Review", self.clock(), "work")
        self.task.data["shared_supervisor"] = True
        self.task.save()
        self.bridge = Bridge(self.shared)
        self.store = self.bridge.store
        self.store.initialize(10)
        self.bot = self.bridge.bot = mock.Mock()
        self.bot.download.return_value = b"file bytes"
        self.bot.upload.return_value = {"message_id": 80}
        self.bot.call.side_effect = self.api
        self.sent = []

    def api(self, method, **data):
        if method == "getUpdates":
            return []
        self.assertEqual(method, "sendMessage")
        self.assertNotIn(TOKEN, data["text"])
        self.assertNotIn(str(self.home.root), data["text"])
        self.assertEqual(data["chat_id"], 42)
        self.sent.append(data)
        return {"message_id": 100 + len(self.sent)}

    def rows(self, scope=DIRECT):
        rows = self.messages.conversation(Principal(USER), scope, acknowledge=False)["messages"]
        conversation_files(self.messages, scope, rows)
        return rows

    def queue(self, text="OK", scope=DIRECT, photo=False):
        name = "pic.jpg" if photo else "paper.pdf"
        with snapshot(self.home, scope, name, b"file bytes", photo) as meta:
            self.store.send_file(scope, body(self.home, scope, meta, text), meta)
        return meta

    def tick(self):
        self.bridge.tick(lambda: True)

    def test_photo_from_owner_is_saved_once_and_redacted_before_waking(self):
        small = dict(file_id="thumb", width=25, height=25)
        large = dict(file_id="full", width=400, height=300)
        event = attachment(10, photo=[large, small], caption="请检查 " + TOKEN)
        self.bridge.receive(event)
        self.bridge.receive(event)
        self.bot.download.assert_called_once_with("full")
        self.shared.wake_direct.assert_called_once_with()
        self.assertEqual(self.store.offset(), 11)
        row, = self.rows()
        self.assertEqual(row["content"], "请检查 [REDACTED:telegram-token]")
        self.assertIs(row["attachment"]["photo"], True)
        self.assertEqual(read_attachment(self.home, DIRECT, row["attachment"]), b"file bytes")
        self.assertEqual(len(list((self.session.root / "files").iterdir())), 1)
        self.assertIsNone(self.store.next_message())
        self.assertEqual(self.sent, [])

    def test_files_route_only_to_the_bound_task_by_reply_or_topic(self):
        self.store.bind_reply(22, "work")
        self.bridge.receive(attachment(10, document=DOCUMENT, reply_to_message={"message_id": 22}))
        self.bridge.topics = True
        self.store.bind_topic("work", 88)
        self.bridge.receive(attachment(11, voice=dict(file_id="voice"), message_thread_id=88))
        self.assertEqual(self.rows(), [])
        rows = self.rows("work")
        self.assertEqual([r["content"] for r in rows], ["", ""])
        self.assertEqual([r["attachment"]["name"] for r in rows], ["paper.pdf", "voice.ogg"])
        self.assertEqual(self.shared.wake_direct.call_count, 2)
        self.assertEqual(self.store.offset(), 12)

    def test_untrusted_unknown_and_service_messages_do_not_start_a_download(self):
        self.bridge.receive(attachment(10, owner=21, document=DOCUMENT))
        self.bridge.receive(attachment(11, chat=dict(type="group", id=42), document=DOCUMENT))
        self.bridge.receive(attachment(12, document=DOCUMENT, forward_origin={}))
        self.bridge.receive(attachment(13, forum_topic_created={}))
        self.assertEqual(self.sent, [])
        self.bridge.receive(attachment(14, sticker={}))
        self.assertIn("Unsupported", self.sent[-1]["text"])
        self.bridge.receive(attachment(15, document=DOCUMENT, reply_to_message={"message_id": 999}))
        self.assertIn("Cannot route", self.sent[-1]["text"])
        self.assertEqual(self.store.offset(), 16)
        self.shared.wake_direct.assert_not_called()
        self.bot.download.assert_not_called()
        self.assertEqual(self.rows(), [])

    def test_malformed_captions_and_text_are_skipped_before_download(self):
        self.bridge.receive(attachment(10, document=DOCUMENT, caption={"text": "bad"}))
        self.bridge.receive(update(11, text=None, document=DOCUMENT))
        self.assertEqual(self.store.offset(), 12)
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.sent, [])
        self.bot.download.assert_not_called()
        self.shared.wake_direct.assert_not_called()

    def test_removed_task_during_download_and_subsequent_stale_topic_are_skipped(self):
        self.bridge.topics = True
        self.store.bind_topic("work", 88)

        def remove_directory(_):
            self.task.dir.rename(self.root / "removed")
            return b"downloaded"

        self.bot.download.side_effect = remove_directory
        for number in (10, 11):
            self.bridge.receive(attachment(number, document=DOCUMENT, message_thread_id=88))
            self.assertEqual(self.store.offset(), number + 1)
            self.assertIn("Cannot route", self.sent[-1]["text"])
        self.bot.download.assert_called_once_with("doc")
        self.shared.wake_direct.assert_not_called()
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.rows("work"), [])
        self.assertFalse(self.task.dir.exists())

    def test_permanent_download_failure_is_skipped_with_one_actionable_reply(self):
        self.bridge.receive(attachment(10, document=dict(DOCUMENT, file_size=MAX_DOWNLOAD + 1)))
        self.bot.download.assert_not_called()
        self.assertIn("too large", self.sent[-1]["text"])
        self.bot.download.side_effect = TelegramError(400)
        self.bridge.receive(attachment(11, document=DOCUMENT))
        self.assertIn("resend", self.sent[-1]["text"])
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.store.offset(), 12)
        self.assertEqual(self.rows(), [])
        self.shared.wake_direct.assert_not_called()

    def test_download_retries_are_bounded_per_update_and_respect_rate_limits(self):
        self.bot.download.side_effect = [TelegramError(code) for code in (0, 503, 500, 429, 429, 429)] + [b"ok"]
        for expected in (0, 503):
            with self.assertRaises(TelegramError) as caught:
                self.bridge.receive(attachment(10, document=DOCUMENT))
            self.assertEqual(caught.exception.code, expected)
            self.assertEqual(self.store.offset(), 10)
        self.bridge.receive(attachment(10, document=DOCUMENT))
        self.assertEqual(len(self.sent), 1)
        for _ in range(3):
            with self.assertRaises(TelegramError):
                self.bridge.receive(attachment(11, document=DOCUMENT))
            self.assertEqual(self.store.offset(), 11)
        self.bridge.receive(attachment(11, document=DOCUMENT))
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(self.store.offset(), 12)
        self.shared.wake_direct.assert_called_once_with()

    def test_outgoing_photo_caption_and_reply_binding_do_not_expose_local_path(self):
        self.queue("Summary " + TOKEN, "work", photo=True)
        self.tick()
        self.bot.upload.assert_called_once_with("sendPhoto", "pic.jpg", b"file bytes", chat_id=42,
                                                caption="Review\n\nSummary [REDACTED:telegram-token]")
        self.assertEqual(self.store.reply_scope(80), "work")
        self.assertEqual(self.sent, [])
        self.assertIsNone(self.store.next_message())

    def test_unsupported_photo_geometry_falls_back_to_document_in_same_topic(self):
        self.bridge.topics = True
        self.store.bind_topic("work", 88)
        self.bot.upload.side_effect = [TelegramError(400), dict(message_id=81)]
        self.queue("", "work", photo=True)
        self.tick()
        self.assertEqual(self.bot.upload.call_args_list,
                         [mock.call(method, "pic.jpg", b"file bytes", chat_id=42, caption="", message_thread_id=88)
                          for method in ("sendPhoto", "sendDocument")])
        self.assertIsNone(self.store.reply_scope(81))
        self.assertEqual(self.sent, [])

    def test_long_caption_sends_intact_utf16_chunks_with_separate_reply_bindings(self):
        text = "🌏" * 2100
        self.queue(text)
        self.tick()
        self.bot.upload.assert_called_once_with("sendDocument", "paper.pdf", b"file bytes", chat_id=42, caption="")
        self.assertEqual(len(self.sent), 2)
        self.assertEqual("".join(data["text"] for data in self.sent), text)
        for message in (80, 101, 102):
            self.assertEqual(self.store.reply_scope(message), DIRECT)

    def test_retry_resumes_long_caption_after_restart_without_repeating_title_or_upload(self):
        text = "世界" * 3200
        meta = self.queue(text, "work")
        attempts = iter([True, False, True, False])

        def flaky(method, **data):
            if method == "sendMessage" and next(attempts):
                raise TelegramError(429)
            return self.api(method, **data)

        self.bot.call.side_effect = flaky
        for progress in (1, 2):
            with self.assertRaises(TelegramError):
                self.tick()
            self.assertEqual(self.store.next_message()["sent_parts"], progress)
            self.assertEqual(self.store.reply_scope(80), "work")
            self.bridge = Bridge(self.shared)
            self.bridge.bot = self.bot
        file_path(self.home, "work", meta).unlink()
        self.tick()
        self.bot.upload.assert_called_once()
        self.assertEqual("".join(part["text"] for part in self.sent), "Review\n\n" + text)
        self.assertEqual([self.store.reply_scope(n) for n in (101, 102)], ["work", "work"])
        self.assertIsNone(self.store.next_message())
        with self.messages.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM telegram_uploads").fetchone()[0], 0)

    def test_topic_caption_retry_keeps_thread_without_reply_mapping(self):
        self.bridge.topics = True
        self.store.bind_topic("work", 88)
        text = "x" * 1025
        self.queue(text, "work")
        self.bot.call.side_effect = [[], TelegramError(500)]
        with self.assertRaises(TelegramError):
            self.tick()
        self.bot.call.side_effect = self.api
        self.tick()
        self.bot.upload.assert_called_once()
        self.assertEqual(self.sent[0]["message_thread_id"], 88)
        self.assertEqual(self.sent[0]["text"], text)
        self.assertIsNone(self.store.reply_scope(80))
        self.assertIsNone(self.store.reply_scope(101))

    def test_unqueued_upload_cannot_advance_another_delivery(self):
        self.queue("Queued", "work")
        queued = self.store.next_message()
        with snapshot(self.home, DIRECT, "sample.txt", b"sample", False) as meta:
            text = "x" * 1025
            self.bridge.send(body(self.home, DIRECT, meta, text), attachment=meta)
        self.assertEqual(self.sent[0]["text"], text)
        self.assertEqual(self.store.reply_scope(80), DIRECT)
        with self.assertRaises(ValueError):
            self.store.uploaded(queued["id"], 1, DIRECT, 90)
        self.assertIsNone(self.store.reply_scope(90))
        with self.assertRaises(ValueError):
            self.store.uploaded(queued["id"], 1, "work", 80)
        self.assertEqual(self.store.next_message(), queued)

    def test_missing_snapshot_and_permanently_rejected_upload_notify_and_advance(self):
        meta = self.queue("Missing")
        file_path(self.home, DIRECT, meta).unlink()
        self.tick()
        self.assertIn("unavailable", self.sent[-1]["text"])
        self.assertIn("Missing", self.sent[-1]["text"])
        self.bot.upload.assert_not_called()
        self.bot.upload.side_effect = [TelegramError(400), TelegramError(413)]
        for photo in (False, True):
            self.queue("Keep this caption", photo=photo)
            self.tick()
            self.assertIn("rejected", self.sent[-1]["text"])
            self.assertIn("Keep this caption", self.sent[-1]["text"])
            self.assertIsNone(self.store.next_message())

    def test_temporary_upload_failure_keeps_queue_and_local_file_for_retry(self):
        meta = self.queue("Retry", photo=True)
        self.bot.upload.side_effect = [TelegramError(429, 6), dict(message_id=83)]
        with self.assertRaises(TelegramError) as caught:
            self.tick()
        self.assertEqual(caught.exception.retry_after, 6)
        self.assertEqual(self.store.next_message()["attachment"], meta)
        self.tick()
        self.assertEqual(self.bot.upload.call_args_list[0], self.bot.upload.call_args_list[1])
        self.assertEqual(self.store.reply_scope(83), DIRECT)
        self.assertEqual(read_attachment(self.home, DIRECT, meta), b"file bytes")
        self.assertEqual(self.sent, [])
        self.assertIsNone(self.store.next_message())
