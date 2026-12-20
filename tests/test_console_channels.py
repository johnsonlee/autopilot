"""The worker channel is explicit, private by default and independent of read receipts."""
import json
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

from .support import Case, SKILL
from autopilot.console import Console, handler
from autopilot.messaging import INNER, SUPERVISOR, USER, Principal
from autopilot.task import Task


class ChannelTest(Case):
    path = "/api/channel/work"

    def setUp(self):
        super().setUp()
        self.console = Console(self.home, self.runner, SKILL / "assets" / "console")
        self.store = self.console.messages
        self.task = Task.create(self.home, "Work", 10, "work")
        Task.create(self.home, "Other", 10, "other")
        self.user, self.boss, self.worker = Principal(USER), Principal(SUPERVISOR), Principal(INNER, "work")
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler(self.console))
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.port = server.server_port
        host = f"localhost:{self.port}"
        self.headers = {"Host": host, "Origin": "http://" + host, "X-Autopilot-Console": "1",
                        "Content-Type": "application/json"}

    def request(self, code=200, *, data=None, path=None, headers=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            body = json.dumps(data) if data is not None else None
            conn.request("POST" if body else "GET", path or self.path, body=body,
                         headers=self.headers if headers is None else headers)
            response = conn.getresponse()
            payload = response.read()
            self.assertEqual(response.status, code)
            if code < 300:
                self.assertEqual(response.getheader("Cache-Control"), "no-store")
                return json.loads(payload)
        finally:
            conn.close()

    def test_channel_contains_only_agent_messages_and_explicit_user_posts(self):
        store = self.store
        store.send(self.user, "work", SUPERVISOR, "[shared with worker] ordinary private message")
        store.send(self.boss, "work", USER, "Private reply")
        store.send(self.boss, "other", INNER, "Other task")
        store.share(self.user, "other", "Other channel")
        self.assertEqual(self.request(), dict(task="work", more=False, messages=[]))
        store.send(self.boss, "work", INNER, "Check tests")
        store.send(self.worker, "work", SUPERVISOR, "Private analysis")
        posted = self.request(201, data={"content": "Check token=hidden", "priority": "high"})
        self.assertEqual(set(posted), {"id", "sender", "at", "priority", "text"})
        self.assertEqual(posted["sender"], USER)
        self.assertIn("Check token=[REDACTED]", posted["text"])
        self.assertNotIn("hidden", posted["text"])
        before = store.history(self.boss, "work")
        self.assertEqual((before[0]["sender"], before[0]["priority"]), (USER, 2))
        frame = self.request()
        self.assertEqual(frame["messages"][0], posted)
        self.assertEqual([(m["sender"], m["text"]) for m in frame["messages"][1:]],
                         [(INNER, "Content withheld"), (SUPERVISOR, "Check tests")])
        self.assertEqual(store.history(self.boss, "work"), before)
        self.assertEqual(store.unread(USER)["work"][0], 1)
        self.assertEqual(store.unread(INNER)["work"][0], 2)
        self.task.close("partial", 20)
        self.task.save()
        self.request(400, data={"content": "Too late"})
        self.assertEqual(self.request(), frame)

    def test_equal_channel_messages_keep_their_priorities(self):
        normal = self.request(201, data={"content": "Check tests"})
        urgent = self.request(201, data={"content": "Check tests", "priority": "urgent"})
        self.assertEqual((normal["priority"], urgent["priority"]), (1, 3))
        self.assertEqual(self.request()["messages"], [urgent, normal])

    def test_overview_counts_all_agent_messages_and_paging_has_no_gaps(self):
        def counts():
            return {row["id"]: row["worker_messages"] for row in self.request(path="/api/tasks")["tasks"]}

        self.assertEqual(counts(), {"work": 0, "other": 0})
        self.store.send(self.boss, "other", INNER, "Other")
        ids = [self.store.send(self.boss, "work", INNER, "Start")["id"]]
        for number in range(61):
            ids.append(self.store.send(self.worker, "work", SUPERVISOR, f"Step {number}")["id"])
            if number % 5 == 0:
                self.store.send(self.user, "work", SUPERVISOR, "Private")
                ids.append(self.store.share(self.user, "work", "Shared")["id"])
        self.assertEqual(counts(), {"work": 62, "other": 1})
        for direction, expected in (("before", ids[::-1]), ("after", ids[1:])):
            query = "" if direction == "before" else f"?after={ids[0]}"
            for start in range(0, len(expected), 30):
                page = self.request(path=self.path + query)
                found = [row["id"] for row in page["messages"]]
                self.assertEqual(found, expected[start:start+30])
                self.assertEqual(page["more"], start + 30 < len(expected))
                query = f"?{direction}={found[-1]}"
        self.store.receive(self.worker)
        self.assertEqual(self.request(path=self.path + f"?after={ids[-1]}")["messages"], [])
        self.assertEqual(counts(), {"work": 62, "other": 1})

    def test_origin_identity_task_and_query_boundaries(self):
        mime, script, _ = self.console.route("/channels.js")
        self.assertEqual(mime, "text/javascript")
        self.assertTrue(script)
        post = {"content": "Post"}
        for data in (None, post):
            self.request(403, data=data, headers={})
            self.request(403, data=data, headers=dict(self.headers, Origin=f"http://127.0.0.1:{self.port}"))
            self.request(403, data=data, headers=dict(self.headers, Host="other.example"))
        self.request(403, data=post, headers={"X-Autopilot-Console": "1"})
        self.request(400, data=post, headers={**self.headers, "Content-Type": "text/plain"})
        self.request(404, data=post, path=self.path + "?task=other")
        self.request(404, path="/api/channel/missing")
        for query in ("before=0", "after=-1", "before=", "after=1&before=2", "after=1&after=2",
                      "task=other", "after=invalid", "before=9223372036854775808"):
            self.request(404, path=self.path + "?" + query)
        for key in ("sender", "receiver", "task", "channel", "role", "id"):
            self.request(400, data={**post, key: SUPERVISOR})
        for data in ([], {}, {"content": " "}, {**post, "priority": "invalid"}):
            self.request(400, data=data)
        self.assertEqual(self.store.history(self.boss, "work"), [])
