"""Telegram delivery against a temporary task home and the real messaging database."""
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from .support import Case, Task
from autopilot.messaging import DIRECT, INNER, MAX_CONTENT, SUPERVISOR, USER, VERSION, Principal
from autopilot.telegram_store import TelegramStore, attach_metadata, attachment_by_key


PHOTO = dict(key="1" * 32, name="图片.jpg", size=23, photo=True)
REPORT = dict(key="2" * 32, name="report.pdf", size=1400, photo=False)


class TelegramStoreTest(Case):
    def setUp(self):
        super().setUp()
        self.shared = self.app().shared_supervisor
        self.messages = self.shared.messages
        self.boss = Principal(SUPERVISOR)
        self.store = TelegramStore(self.shared, "a" * 32)
        self.task = self.create("first")

    def create(self, name):
        task = Task.create(self.home, name.title(), self.clock(), name)
        task.data["shared_supervisor"] = True
        task.save()
        return task

    def test_ordered_updates_deduplicate_and_survive_restart(self):
        self.store.initialize(40)
        self.assertFalse(self.store.accept(39, "missing", "stale"))
        self.assertTrue(self.store.accept(40, DIRECT, "Hello"))
        self.assertFalse(self.store.accept(40, DIRECT, "Hello"))
        self.store.skip(41)
        self.store.skip(1)
        self.assertFalse(self.store.accept(41, DIRECT, "ignored"))
        with ThreadPoolExecutor(max_workers=4) as clients:
            results = list(clients.map(lambda _: self.store.accept(44, "first", "你好"), range(4)))
        self.assertEqual(results.count(True), 1)
        restart = TelegramStore(self.shared, "a" * 32)
        self.assertEqual(restart.offset(), 45)
        self.assertFalse(restart.accept(44, DIRECT, "wrong route"))
        self.assertIsNone(restart.next_message())
        self.assertEqual(self.messages.receive(Principal(INNER, "first")), [])
        inbox = self.messages.receive(self.boss)
        self.assertCountEqual([(m["sender"], m["task_id"], m["content"]) for m in inbox],
                              [(USER, DIRECT, "Hello"), (USER, "first", "你好")])

    def test_invalid_updates_and_rollback_leave_cursor_and_inbox_intact(self):
        with self.assertRaises(ValueError):
            TelegramStore(self.shared, "oops")
        self.store.initialize(3)
        for bad in (True, -1, 2**63, "3"):
            with self.assertRaises(ValueError):
                self.store.skip(bad)
        for scope, text in ((DIRECT, " "), ("first", "x" * (MAX_CONTENT + 1)), (None, "bad"),
                            ("../", "bad"), ("archive", "bad"), ("missing", "bad")):
            with self.assertRaises(ValueError):
                self.store.accept(3, scope, text)
        send = self.messages.send_in

        def interrupted(*args):
            send(*args)
            raise RuntimeError("interrupted before cursor update")

        with mock.patch.object(self.messages, "send_in", interrupted), self.assertRaises(RuntimeError):
            self.store.accept(3, DIRECT, "rollback")
        self.assertEqual(self.store.offset(), 3)
        self.assertEqual(self.messages.receive(self.boss), [])

    def test_only_live_shared_tasks_accept_input(self):
        self.store.initialize(1)
        task = Task.create(self.home, "Personal", self.clock(), "personal")
        with self.assertRaises(ValueError):
            self.store.accept(1, task.id, "private")
        self.task.close("achieved", self.clock())
        self.task.save()
        with self.assertRaises(ValueError):
            self.store.accept(1, self.task.id, "closed")
        path = self.create("orphan").dir / "task.json"
        path.write_text('{"id":"different","status":"open","shared_supervisor":true}')
        with self.assertRaises(ValueError):
            self.store.accept(1, "orphan", "mismatched")
        path.unlink()
        with self.assertRaises(ValueError):
            self.store.accept(1, "orphan", "missing")
        self.assertEqual(self.messages.receive(self.boss), [])

    def test_incoming_attachments_are_scoped_and_survive_disconnect(self):
        self.store.initialize(6)
        self.assertIsNone(attachment_by_key(self.messages, PHOTO["key"]))
        attach_metadata(self.messages, DIRECT, [])
        page = [{"id": 1}]
        attach_metadata(self.messages, DIRECT, page)
        self.assertEqual(page, [{"id": 1}])
        with self.messages.connect() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='telegram_attachments'").fetchone())
        self.assertTrue(self.store.accept(6, DIRECT, "Look", attachment=PHOTO))
        self.assertFalse(self.store.accept(6, DIRECT, "Retry", attachment=REPORT))
        self.assertTrue(self.store.accept(7, "first", "Read", attachment=REPORT))
        self.assertEqual(self.store.offset(), 8)
        self.assertIsNone(self.store.next_message())
        self.assertEqual(self.messages.unread(SUPERVISOR)["first"][0], 1)
        self.store.disconnect()
        for scope, expected in ((DIRECT, PHOTO), ("first", REPORT)):
            rows = self.messages.conversation(Principal(USER), scope, acknowledge=False)["messages"]
            self.assertEqual([row["id"] for row in rows], [1])
            attach_metadata(self.messages, scope, rows)
            self.assertEqual(rows[0]["attachment"], expected)
            self.assertIs(rows[0]["attachment"]["photo"], expected["photo"])
            self.assertEqual(attachment_by_key(self.messages, expected["key"]), (scope, expected))
        self.assertEqual(self.messages.unread(SUPERVISOR)["first"][0], 1)
        self.assertIsNone(attachment_by_key(self.messages, "bad"))
        self.assertIsNone(attachment_by_key(self.messages, "3" * 32))
        self.assertEqual(self.messages.direct_state()["unread"], 1)

    def test_outbound_file_queue_uses_source_message_id_not_queue_id(self):
        self.store.initialize(5)
        self.store.accept(5, DIRECT, "A question")
        self.store.accept(6, "first", "Another")
        reply = self.store.send_file(DIRECT, "Result", REPORT, priority="high")
        self.assertEqual((reply["sender"], reply["receiver"], reply["id"], reply["priority"]),
                         (SUPERVISOR, USER, 2, 2))
        self.assertEqual(reply["attachment"], REPORT)
        self.store.send_file("first", "Photo", PHOTO)
        self.messages.send(self.boss, DIRECT, USER, "Plain")
        self.task.close("achieved", self.clock())
        self.task.save()
        for scope, expected in ((DIRECT, REPORT), ("first", PHOTO)):
            queued = self.store.next_message()
            self.assertEqual((queued["scope"], queued["attachment"]), (scope, expected))
            self.store.delivered(scope, queued["id"])
        self.assertNotIn("attachment", self.store.next_message())
        page = [{"id": i} for i in range(4, 1004)] + [{"id": 2}, {"id": 2, "task_id": "first"}]
        attach_metadata(self.messages, DIRECT, page)
        self.assertEqual([row["attachment"] for row in page if "attachment" in row], [REPORT])
        self.assertEqual(self.messages.unread(USER)["first"][0], 1)
        self.assertEqual(attachment_by_key(self.messages, PHOTO["key"]), ("first", PHOTO))
        self.store.initialize(10)
        self.assertEqual(attachment_by_key(self.messages, REPORT["key"]), (DIRECT, REPORT))
        self.assertIsNone(self.store.next_message())

    def test_file_validation_and_key_conflicts_rollback_inbox_outbox_and_offset(self):
        self.store.initialize(7)
        for change in ({"photo": 1}, {"key": "A" * 32}, {"key": 1}, {"size": 0}, {"size": 2**63},
                       {"size": True}, {"size": -1}, {"path": "/tmp/test"}, {"name": None},
                       *({"name": name} for name in ("", " ", ".", "..", "/file", "dir\\file", "x\ny"))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.store.accept(7, DIRECT, "Bad upload", attachment=dict(PHOTO, **change))
        self.assertTrue(self.store.accept(7, "first", "Valid upload", attachment=REPORT))
        with self.assertRaises(ValueError):
            self.store.accept(8, DIRECT, "Bad upload", attachment=REPORT)
        for invalid in (REPORT, {}, None):
            with self.assertRaises(ValueError):
                self.store.send_file(DIRECT, "Bad file", invalid)
        self.assertEqual(self.store.offset(), 8)
        self.assertEqual(self.messages.history(self.boss, DIRECT), [])
        self.assertIsNone(self.store.next_message())
        self.assertEqual(attachment_by_key(self.messages, REPORT["key"]), ("first", REPORT))
        self.assertIsNone(attachment_by_key(self.messages, PHOTO["key"]))

    def test_file_routing_requires_binding_and_active_task_and_cascades_with_message(self):
        self.store.initialize(1)
        other = Task.create(self.home, "Other", self.clock(), "other")
        with self.assertRaises(ValueError):
            self.store.send_file(other.id, "Private", REPORT)
        with self.assertRaises(ValueError):
            TelegramStore(self.shared, "b" * 32).send_file(DIRECT, "Wrong binding", REPORT)
        self.store.send_file("first", "Photos", PHOTO)
        self.store.accept(1, "first", "Report", attachment=REPORT)
        self.task.close("achieved", self.clock())
        self.task.save()
        with self.assertRaises(ValueError):
            self.store.send_file("first", "Closed", dict(PHOTO, key="3" * 32))
        page = [{"id": 1}, {"id": 2}]
        attach_metadata(self.messages, other.id, page)
        self.assertEqual(page, [{"id": 1}, {"id": 2}])
        with self.messages.deleting(self.task.data):
            pass
        self.assertIsNone(attachment_by_key(self.messages, REPORT["key"]))
        self.assertIsNone(attachment_by_key(self.messages, PHOTO["key"]))
        self.assertIsNone(self.store.next_message())
        self.assertEqual(self.messages.send(self.boss, other.id, USER, "Plain")["id"], 1)
        self.assertNotIn("attachment", self.store.next_message())

    def test_only_new_user_facing_replies_in_insertion_order_across_reads_and_close(self):
        with self.messages.connect() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'telegram_%'").fetchall())
        self.messages.send(self.boss, DIRECT, USER, "old direct")
        self.messages.send(self.boss, "first", USER, "old task")
        self.store.initialize(5)
        self.messages.conversation(Principal(USER), DIRECT)
        self.messages.conversation(Principal(USER), "first")
        self.messages.share(Principal(USER), "first", "worker post")
        self.messages.send(Principal(INNER, "first"), "first", SUPERVISOR, "private worker note")
        self.messages.send(self.boss, "first", INNER, "private supervisor note")
        self.assertIsNone(self.store.next_message())
        self.messages.send(self.boss, "first", USER, "final")
        self.messages.send(self.boss, DIRECT, USER, "later")
        self.task.close("achieved", self.clock())
        self.task.save()
        reply = self.store.next_message()
        self.assertEqual(reply, dict(scope="first", id=1, text="final", title="First"))
        self.store.delivered(DIRECT, reply["id"])
        self.assertEqual(self.messages.unread(USER)["first"][0], 1)
        self.messages.conversation(Principal(USER), "first")
        self.assertEqual(self.store.next_message(), reply)
        self.store.delivered("first", reply["id"])
        self.assertEqual(self.store.next_message(), dict(scope=DIRECT, id=2, text="later", title="Supervisor"))
        self.store.delivered(DIRECT, 2)
        self.assertIsNone(self.store.next_message())
        with self.messages.connect() as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], VERSION)
            self.assertEqual(db.execute("SELECT status FROM direct_messages WHERE content='later'").fetchone()[0],
                             "unread")

    def test_deletion_removes_topic_and_queue_entry_even_if_message_id_is_reused(self):
        self.store.initialize(1)
        before = self.messages.send(self.boss, "first", USER, "removed")
        self.store.bind_topic("first", 17)
        self.store.bind_reply(90, "first")
        old = self.store.next_message()
        with self.messages.deleting(self.task.data):
            pass
        self.assertIsNone(self.store.next_message())
        self.assertIsNone(self.store.scope(17))
        self.assertIsNone(self.store.reply_scope(90))
        task = self.create("second")
        after = self.messages.send(self.boss, task.id, USER, "kept")
        self.assertEqual(before["id"], after["id"])
        self.store.delivered(task.id, old["id"])
        self.assertEqual(self.store.next_message()["text"], "kept")

    def test_only_replies_to_known_messages_have_a_destination(self):
        self.store.initialize(1)
        self.store.bind_reply(10, DIRECT)
        self.store.bind_reply(11, "first")
        self.store.bind_reply(12, "first")
        for message, scope in ((10, "first"), (11, DIRECT), (13, "unknown"), (13, None), (0, DIRECT)):
            with self.assertRaises(ValueError):
                self.store.bind_reply(message, scope)
        self.assertEqual(self.store.reply_scope(10), DIRECT)
        self.assertEqual(self.store.reply_scope(11), "first")
        self.assertEqual(self.store.reply_scope(12), "first")
        self.assertIsNone(self.store.reply_scope(13))
        self.task.close("achieved", self.clock())
        self.task.save()
        with self.assertRaises(ValueError):
            self.store.accept(1, self.store.reply_scope(12), "no longer open")

    def test_repair_invalidates_old_consumer_and_discards_queue_and_topics(self):
        self.store.initialize(8)
        self.create("second")
        self.store.bind_topic("first", 123)
        self.store.bind_reply(42, DIRECT)
        for task, topic in ((DIRECT, 4), ("first", 456), ("second", 123), ("second", 0)):
            with self.assertRaises(ValueError):
                self.store.bind_topic(task, topic)
        self.assertEqual(self.store.scope(123), "first")
        self.assertEqual(self.store.topic("first"), 123)
        self.messages.send(self.boss, DIRECT, USER, "old pairing")
        new = TelegramStore(self.shared, "b" * 32)
        new.initialize(2)
        self.assertEqual(new.offset(), 2)
        self.assertIsNone(new.topic("first"))
        self.assertIsNone(new.scope(123))
        self.assertIsNone(new.reply_scope(42))
        self.assertIsNone(new.next_message())
        self.messages.send(self.boss, DIRECT, USER, "new pairing")
        with self.assertRaises(ValueError):
            self.store.next_message()
        with self.assertRaises(ValueError):
            self.store.accept(8, DIRECT, "invalid")
        self.assertEqual(new.next_message()["text"], "new pairing")
