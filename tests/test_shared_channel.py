"""Opt-in user posts share an ID, never a supervisor receipt or an implicit audience."""
import io
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from unittest import mock

from .support import Case
from autopilot.message_mcp import serve_messaging
from autopilot.messaging import (DIRECT, INNER, MAX_CONTENT, SHARED_PREFIX, SUPERVISOR, USER, VERSION,
                                 Messaging, Principal)
from autopilot.task import Task


def ids(rows):
    return [row["id"] for row in rows]


class SharedChannelTest(Case):
    def setUp(self):
        super().setUp()
        self.first = Task.create(self.home, "First", self.clock(), "first")
        Task.create(self.home, "Other", self.clock(), "other")
        self.store = Messaging(self.home, self.clock, self.clock.sleep)
        self.user, self.boss = Principal(USER), Principal(SUPERVISOR)
        self.worker = Principal(INNER, "first")

    def test_upgrade_keeps_task_and_direct_receipts_separate_even_with_the_same_message_id(self):
        store = self.store
        # A database with shared posts but without private supervisor chat.
        post = store.share(self.user, "first", "shared")
        with store.connect(write=True) as db:
            db.execute("DROP TABLE direct_tasks")
            db.execute("DROP TABLE direct_messages")
            db.execute("PRAGMA user_version = 1")
        message = store.send(self.user, DIRECT, SUPERVISOR, "private", "urgent", request="retry-01")
        self.assertEqual(message["id"], post["id"])
        self.assertEqual(store.unread(SUPERVISOR), {"first": (1, post["id"]), DIRECT: (1, message["id"])})
        read, = store.receive(self.boss, limit=1)
        self.assertEqual((read["task_id"], read["content"]), (DIRECT, "private"))
        self.assertNotIn("request", read)
        self.assertEqual(store.unread(SUPERVISOR), {"first": (1, post["id"])})
        self.assertEqual(store.unread(INNER), {"first": (1, post["id"])})
        self.assertEqual(store.receive(self.worker)[0]["content"], post["content"])
        self.assertEqual(store.receive(self.boss)[0]["content"], post["content"])
        self.assertEqual(store.channel(self.user, "first"), store.history(self.boss, "first"))
        self.assertEqual(store.unread(SUPERVISOR), {})
        self.assertEqual(store.unread(INNER), {})
        with self.assertRaises(PermissionError):
            store.share(self.user, DIRECT, "direct messages are private")

    def test_private_messages_stay_private_even_with_the_same_prefix(self):
        store = self.store
        private = store.send(self.user, "first", SUPERVISOR, SHARED_PREFIX + "same text")
        reply = store.send(self.boss, "first", USER, "private")
        agent = store.send(self.worker, "first", SUPERVISOR, "worker")
        self.assertEqual(store.channel(self.user, "first"), [agent])
        self.assertEqual(store.history(self.worker, "first"), [agent])
        with store.connect() as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], VERSION)
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='channel_posts'").fetchone())
            schema = db.execute("SELECT sql FROM sqlite_master WHERE name='messages'").fetchone()[0]
        shared = store.share(self.user, "first", "same text")
        self.assertEqual(shared["content"], private["content"])
        self.assertEqual((shared["sender"], shared["receiver"], shared["channel"]), (USER, SUPERVISOR, USER))
        store.share(self.user, "other", "other task")
        direct = store.send(self.boss, "first", INNER, "guidance")
        self.assertEqual(store.channel(self.user, "first"), [direct, shared, agent])
        self.assertEqual(store.history(self.worker, "first"), [direct, shared, agent])
        self.assertEqual(store.history(self.user, "first"), [shared, reply, private])
        self.assertEqual(store.history(self.boss, "first"), [direct, shared, agent, reply, private])
        self.assertEqual(store.unread(USER), {"first": (1, reply["id"])})
        self.assertEqual(store.unread(SUPERVISOR)["first"], (3, shared["id"]))
        self.assertEqual(ids(store.receive(self.worker)), [shared["id"], direct["id"]])
        with store.connect() as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], VERSION)
            self.assertEqual(db.execute("SELECT sql FROM sqlite_master WHERE name='messages'").fetchone()[0], schema)
            self.assertEqual(db.execute("SELECT count(*) FROM messages").fetchone()[0], 6)

    def test_worker_first_does_not_acknowledge_a_post_in_the_user_conversation(self):
        store = self.store
        post = store.share(self.user, "first", "look")
        cursor = store.conversation(self.user, "first")["cursor"]
        self.clock.sleep(1)
        worker_read, = store.receive(self.worker)
        self.assertEqual(worker_read["read_at"], self.clock())
        self.assertEqual(store.history(self.boss, "first"), [post])
        self.assertEqual(store.unread(INNER), {})
        self.assertEqual(store.unread(SUPERVISOR), {"first": (1, post["id"])})
        self.assertEqual(store.conversation(self.user, "first", after=cursor)["messages"], [])
        self.clock.sleep(2)
        boss_read, = store.receive(self.boss)
        self.assertEqual(boss_read["read_at"], self.clock())
        self.assertEqual(store.conversation(self.user, "first", after=cursor)["messages"], [boss_read])
        self.assertEqual(store.history(self.worker, "first"), [worker_read])
        self.assertEqual(store.channel(self.user, "first", after=post["id"]), [])
        self.assertEqual(store.channel(self.user, "first"), [boss_read])

    def test_supervisor_first_preserves_worker_priority_page_and_receipt(self):
        store = self.store
        low = store.share(self.user, "first", "low", "low")
        high = store.send(self.boss, "first", INNER, "high", "high")
        equal = store.share(self.user, "first", "equal", "high")
        urgent = store.share(self.user, "first", "urgent", "urgent")
        other = store.share(self.user, "other", "another")
        self.assertEqual(ids(store.receive(self.boss, task="first")), ids([urgent, equal, low]))
        self.assertEqual(store.history(self.worker, "first", before=urgent["id"], limit=2), [equal, high])
        self.assertEqual(store.unread(INNER), {"first": (4, urgent["id"]), "other": (1, other["id"])})
        self.clock.sleep(3)
        batch = store.receive(self.worker, task="first", limit=2)
        self.assertEqual(ids(batch), ids([urgent, high]))
        self.assertEqual({r["revision"] for r in batch}, {batch[0]["revision"]})
        self.assertEqual(store.unread(INNER)["first"], (2, equal["id"]))
        self.assertEqual(ids(store.receive(self.worker)), ids([equal, low]))
        self.assertFalse(store.receive(self.worker))
        self.assertEqual(store.unread(INNER), {"other": (1, other["id"])})
        self.assertEqual(store.unread(SUPERVISOR), {"other": (1, other["id"])})

    def test_channel_pages_follow_ids_without_sending_receipts(self):
        store = self.store
        posts = [store.share(self.user, "first", str(i)) if i % 2 else
                 store.send(self.boss, "first", INNER, str(i)) for i in range(34)]
        self.assertEqual(store.channel(self.user, "first"), posts[-1:2:-1])
        self.assertEqual(store.channel(self.user, "first", before=posts[3]["id"]), posts[2::-1])
        self.assertEqual(store.channel(self.user, "first", after=0, limit=2), posts[:2])
        self.assertEqual(store.channel(self.user, "first", after=posts[31]["id"]), posts[-2:])
        self.assertEqual(store.unread(INNER)["first"][0], 34)
        self.assertEqual(store.unread(SUPERVISOR)["first"][0], 17)

    def test_permissions_validation_and_closed_tasks(self):
        store = self.store
        for role in (self.boss, self.worker):
            with self.assertRaises(PermissionError):
                store.share(role, "first", "impersonate")
            with self.assertRaises(PermissionError):
                store.channel(role, "first")
        with self.assertRaises(PermissionError):
            store.send(self.user, "first", INNER, "invalid")
        with self.assertRaises(PermissionError):
            store.share(Principal(USER, "other"), "first", "wrong task")
        with self.assertRaises(PermissionError):
            store.history(self.worker, "other")
        for kwargs in ({"before": 2, "after": 3}, {"before": -1}, {"after": 2**63},
                       {"after": False}, {"limit": 0}, {"limit": 101}):
            with self.assertRaises(ValueError):
                store.channel(self.user, "first", **kwargs)
        for content in ("  ", None, "x" * MAX_CONTENT):
            with self.assertRaises(ValueError):
                store.share(self.user, "first", content)
        with self.assertRaises(ValueError):
            store.share(self.user, "first", "text", "other")
        post = store.share(self.user, "first", "text")
        self.first.close("achieved", self.clock())
        self.first.save()
        with self.assertRaisesRegex(ValueError, "closed"):
            store.share(self.user, "first", "later")
        self.assertEqual(store.channel(self.user, "first"), [post])

    def test_failed_share_rolls_back_the_entire_delivery(self):
        store = self.store
        original = store.share(self.user, "first", "original")
        with store.connect(write=True) as db:
            db.execute("""CREATE TRIGGER fail_post BEFORE INSERT ON channel_posts
                          BEGIN SELECT RAISE(ABORT, 'post failed'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "post failed"):
            store.share(self.user, "first", "failed")
        self.assertEqual(store.history(self.boss, "first"), [original])
        self.assertEqual(store.channel(self.user, "first"), [original])
        self.assertEqual(store.conversation(self.user, "first")["cursor"], original["revision"])

    def test_concurrent_inboxes_deliver_once_per_role(self):
        store = self.store
        posts = [store.share(self.user, "first", str(n)) for n in range(20)]
        with ThreadPoolExecutor(max_workers=8) as pool:
            jobs = [(role, pool.submit(store.receive, role, limit=5))
                    for role in [self.worker, self.boss] * 4]
        for role in (self.worker, self.boss):
            self.assertEqual(sorted(i for who, job in jobs if who == role for i in ids(job.result())), ids(posts))
            self.assertFalse(store.receive(role))

    def test_first_share_between_lookup_and_lock_respects_priority(self):
        store = self.store
        direct = store.send(self.boss, "first", INNER, "routine")
        original = store.connect
        other = Messaging(self.home, self.clock, self.clock.sleep)

        @contextmanager
        def interleave(write=False):
            if write:
                other.share(self.user, "first", "urgent", "urgent")
            with original(write) as db:
                yield db

        with mock.patch.object(store, "connect", interleave):
            self.assertEqual(store.receive(self.worker, limit=1)[0]["sender"], USER)
        self.assertEqual(ids(store.receive(self.worker)), [direct["id"]])

    def test_existing_worker_mcp_poll_sees_the_first_share_but_no_private_messages(self):
        token = self.store.issue(INNER, "first")
        self.store.send(self.user, "first", SUPERVISOR, "private")

        def first_share(seconds):
            self.clock.sleep(seconds)
            self.store.share(self.user, "other", "other task")
            self.store.share(self.user, "first", "public")

        worker = Messaging(self.home, self.clock, first_share)
        calls = [("inbox", {"wait": 1}), ("history", {"task": "first"}), ("inbox", {})]
        source = io.StringIO("\n".join(json.dumps({
            "jsonrpc": "2.0", "method": "tools/call", "id": i,
            "params": {"name": name, "arguments": arguments}
        }) for i, (name, arguments) in enumerate(calls)))
        sink = io.StringIO()
        serve_messaging(worker, token, source, sink)
        batch, history, empty = [json.loads(json.loads(line)["result"]["content"][0]["text"])
                                 for line in sink.getvalue().splitlines()]
        post, = batch
        self.assertEqual((post["sender"], post["content"]), (USER, SHARED_PREFIX + "public"))
        self.assertEqual(history, batch)
        self.assertEqual(empty, [])
        self.assertEqual(self.clock.slept, [0.5])
