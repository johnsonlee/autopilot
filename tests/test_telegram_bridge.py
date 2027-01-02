"""A paired operator, real temporary inboxes and a local Bot API double."""
import json
from unittest import mock

from .support import Case, Task, TmuxSim
from autopilot.messaging import DIRECT, SUPERVISOR, USER, Principal
from autopilot.storage import durable_json
from autopilot.telegram_api import TelegramError
from autopilot.telegram_bridge import Bridge
from autopilot.telegram_session import MARKER
from autopilot.telegram_store import TelegramStore

BINDING = "a" * 32
TOKEN = "123456789:" + "A-2_" * 9


def update(number, text="hello", owner=42, **extra):
    return {"update_id": number, "message": {
        "chat": {"type": "private", "id": owner}, "from": {"id": owner, "is_bot": False},
        "text": text, **extra}}


class TelegramBridgeTest(Case):
    def setUp(self):
        super().setUp()
        TmuxSim(self.runner)
        self.shared = self.app().shared_supervisor
        self.shared.wake_direct = mock.Mock()
        self.boss = Principal(SUPERVISOR)
        self.session = self.shared.telegram
        self.session.root.mkdir(parents=True)
        durable_json(self.session.config, dict(owner=42, topics=False, binding=BINDING))
        self.bridge = Bridge(self.shared)
        self.store = self.bridge.store
        self.store.initialize(5)
        self.messages = self.shared.messages
        self.task = Task.create(self.home, "Task title", self.clock(), "work")
        self.task.data["shared_supervisor"] = True
        self.task.save()
        self.sent, self.updates, self.polls, self.topics = [], [], [], []
        for name, result in (("Keychain.read", TOKEN), ("Bot", mock.Mock(call=self.api))):
            patch = mock.patch("autopilot.telegram_bridge." + name, return_value=result)
            patch.start()
            self.addCleanup(patch.stop)

    def api(self, method, **data):
        if method == "getUpdates":
            self.polls.append(data)
            updates, self.updates = self.updates, []
            return updates
        self.assertEqual(data["chat_id"], 42)
        self.assertNotIn(TOKEN, repr(data))
        if method == "createForumTopic":
            self.topics.append(data["name"])
            return {"message_thread_id": 33}
        self.assertEqual(method, "sendMessage")
        self.assertEqual(data["link_preview_options"], {"is_disabled": True})
        self.sent.append(data)
        return {"message_id": 100 + len(self.sent)}

    def inbox(self):
        return [(message["task_id"], message["content"]) for message in self.messages.receive(self.boss)]

    def test_private_updates_only_deduplicate_redact_and_wake(self):
        self.updates = [
            update(5, owner=15), update(6, "/start ticket"), update(7, "  "),
            update(8, forward_origin={}), update(9, via_bot={}), update(10, chat={"type": "group", "id": 42}),
            update(11, "test " + TOKEN, message_thread_id=1), update(11, "duplicate")]
        self.bridge.tick(lambda: True)
        self.assertEqual(self.polls, [dict(timeout=4, offset=5, allowed_updates=["message", "callback_query", "channel_post"])])
        self.assertEqual(self.inbox(), [(DIRECT, "test [REDACTED:telegram-token]")])
        self.assertEqual(self.store.offset(), 12)
        self.shared.wake_direct.assert_called_once_with()
        self.assertEqual(self.sent, [])

    def test_task_replies_and_direct_posts_without_topics(self):
        self.messages.send(self.boss, "work", USER, "done " + TOKEN)
        self.messages.send(self.boss, DIRECT, USER, "status")
        self.bridge.tick(lambda: True)
        self.assertEqual(self.polls[0]["timeout"], 0)
        self.assertEqual(self.sent[0]["text"], "Task title\n\ndone [REDACTED:telegram-token]")
        self.assertEqual(self.store.reply_scope(101), "work")
        self.updates = [update(5, "继续", reply_to_message={"message_id": 101})]
        self.bridge.tick(lambda: True)
        self.assertEqual(self.sent[1]["text"], "status")
        self.assertEqual(self.store.reply_scope(102), DIRECT)
        self.assertEqual(self.inbox(), [("work", "继续")])
        self.assertIsNone(self.store.next_message())
        self.updates = [update(6, reply_to_message={"message_id": 99}), update(7, message_thread_id=50)]
        self.bridge.tick(lambda: True)
        self.assertEqual(self.inbox(), [])
        self.assertEqual(self.store.offset(), 8)
        for message in self.sent[-2:]:
            self.assertIn("Cannot route", message["text"])

    def test_topic_round_trip_reuses_one_topic_without_relying_on_titles(self):
        self.bridge.topics = True
        for text in ("first", "second"):
            self.messages.send(self.boss, "work", USER, text)
            self.bridge.tick(lambda: True)
        self.assertEqual(self.topics, ["Task title"])
        self.assertEqual([m["message_thread_id"] for m in self.sent], [33, 33])
        self.assertEqual([m["text"] for m in self.sent], ["first", "second"])
        self.assertIsNone(self.store.reply_scope(101))
        self.updates = [update(5, "task input", message_thread_id=33), update(6, message_thread_id=55)]
        self.bridge.tick(lambda: True)
        self.assertEqual(self.inbox(), [("work", "task input")])
        self.assertIn("Cannot route", self.sent[-1]["text"])

    def test_legacy_direct_messages_do_not_disappear_silently(self):
        self.shared.direct_status = mock.Mock(return_value={"state": "legacy"})
        self.updates = [update(5)]
        self.bridge.tick(lambda: True)
        self.assertIn("unavailable", self.sent[0]["text"])
        self.assertEqual(self.store.offset(), 6)
        self.assertEqual(self.inbox(), [])
        self.shared.wake_direct.assert_not_called()

    def test_deactivation_during_poll_prevents_both_delivery_directions(self):
        self.messages.send(self.boss, DIRECT, USER, "queued")
        self.updates = [update(5)]
        self.bridge.tick(lambda: False)
        self.bridge.tick(lambda: False)
        self.assertEqual(self.inbox(), [])
        self.assertEqual(self.store.offset(), 5)
        self.assertEqual(self.store.next_message()["text"], "queued")
        self.assertEqual(self.sent, [])

    def test_rsi_proposal_once_across_restarts_and_blank_parts_are_skipped(self):
        self.shared.rsi.event = mock.Mock(return_value={"token": "review", "proposal": "Keep " + TOKEN})
        self.bridge.tick(lambda: True)
        self.bridge.send(" \n  ")
        Bridge(self.shared).tick(lambda: True)
        self.assertEqual([m["text"] for m in self.sent], ["RSI proposal\n\nKeep [REDACTED:telegram-token]"])
        self.assertNotIn(TOKEN, self.bridge.review.read_text())

    def test_watch_retries_with_backoff_retry_after_and_safe_health(self):
        health = self.session.root / "health.json"
        self.bridge.tick = mock.Mock(side_effect=[TelegramError(429, 8), OSError(TOKEN), None, TelegramError(401)])
        self.bridge.watch(mock.Mock(side_effect=[True, True, True, True, False]))
        self.assertEqual(self.clock.slept, [8, 2, 1])
        self.assertEqual(json.loads(health.read_text()), {"binding": BINDING, "code": 401})
        self.bridge.tick = mock.Mock()
        self.bridge.watch(mock.Mock(side_effect=[True, False]))
        self.assertFalse(health.exists())

    def test_disconnect_invalidates_stale_binding_and_stops_queuing(self):
        self.messages.send(self.boss, DIRECT, USER, "queued")
        self.store.bind_reply(11, DIRECT)
        self.store.bind_topic("work", 33)
        TelegramStore(self.shared, "b" * 32).disconnect()
        self.assertEqual(self.store.next_message()["text"], "queued")
        self.store.disconnect()
        self.messages.send(self.boss, DIRECT, USER, "new")
        with self.assertRaises(ValueError):
            self.store.offset()
        with self.messages.connect() as db:
            for table in ("telegram_topics", "telegram_replies", "telegram_outbox", "telegram_state"):
                self.assertEqual(db.execute("SELECT count(*) FROM " + table).fetchone()[0], 0)

    def test_cli_only_runs_as_an_authorized_child_holding_the_lease(self):
        durable_json(self.session.enabled, {"key": "c" * 32})
        self.env[MARKER] = self.session.session()

        def check(active):
            self.assertTrue(active())
            self.assertTrue(self.shared._held(self.session.run_lock))

        with mock.patch.object(Bridge, "watch", side_effect=check) as watch:
            self.assertEqual(self.run_cli("telegram", "run")[0], 0)
            watch.assert_called_once()
        self.assertFalse(self.shared._held(self.session.run_lock))
