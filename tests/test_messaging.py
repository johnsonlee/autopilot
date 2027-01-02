import io
import json
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from .support import Case, SKILL
from autopilot.agent_messaging import configure, run_worker, TOKEN
from autopilot.message_mcp import serve_messaging
from autopilot.messaging import DIRECT, INNER, USER, SUPERVISOR, Messaging, Principal
from autopilot.runner import Result, Runner
from autopilot.task import Task


class MessagingTest(Case):
    def setUp(self):
        super().setUp()
        self.first = Task.create(self.home, "First", self.clock(), "first")
        self.second = Task.create(self.home, "Second", self.clock(), "second")
        self.store = Messaging(self.home, self.clock, self.clock.sleep)
        self.user = Principal(USER)
        self.supervisor = Principal(SUPERVISOR)
        self.inner = Principal(INNER, "first")

    def test_role_matrix_and_receipts(self):
        allowed = {(USER, SUPERVISOR), (INNER, SUPERVISOR), (SUPERVISOR, INNER), (SUPERVISOR, USER)}
        for sender in (self.user, self.supervisor, self.inner):
            for receiver in (USER, SUPERVISOR, INNER):
                if (sender.role, receiver) in allowed:
                    self.store.send(sender, "first", receiver, sender.role + " says hello")
                else:
                    with self.assertRaises(PermissionError):
                        self.store.send(sender, "first", receiver, "forbidden")
        with self.assertRaises(PermissionError):
            self.store.send(self.inner, "second", SUPERVISOR, "wrong task")
        with self.assertRaises(PermissionError):
            self.store.receive(self.inner, task="second")
        with self.assertRaises(PermissionError):
            self.store.conversation(self.inner, "first")
        direct = self.store.send(self.supervisor, "first", INNER, "urgent task correction", "urgent")
        inbox = self.store.receive(self.inner)
        self.assertEqual(inbox[0]["id"], direct["id"])
        self.assertEqual(inbox[0]["status"], "read")
        self.assertEqual(self.store.receive(self.inner, wait=1), [])
        self.assertEqual(self.clock.slept[-2:], [0.5, 0.5])
        visible = self.store.conversation(self.user, "first")
        self.assertEqual([row["channel"] for row in visible["messages"]], [USER, USER])
        self.assertEqual(visible["messages"][-1]["status"], "read")
        self.store.receive(self.supervisor)
        delta = self.store.conversation(self.user, "first", after=visible["cursor"])
        self.assertEqual(delta["messages"][0]["status"], "read")

    def test_backend_tokens_rotate_and_bind_tasks(self):
        token = self.store.issue(INNER, "first")
        self.assertEqual(self.store.principal(token), self.inner)
        other = self.store.issue(SUPERVISOR)
        self.assertEqual(self.store.principal(other), self.supervisor)
        self.store.issue(INNER, "first")
        for bad in (token, "", "unknown"):
            with self.assertRaises(PermissionError):
                self.store.principal(bad)
        with self.assertRaises(PermissionError):
            self.store.issue(USER)
        with self.assertRaises(ValueError):
            self.store.issue(INNER, "missing")

    def test_concurrent_receivers_do_not_double_deliver(self):
        for number in range(30):
            self.store.send(self.supervisor, "first", INNER, str(number))
        with ThreadPoolExecutor(max_workers=6) as clients:
            batches = list(clients.map(lambda _: self.store.receive(self.inner, limit=5), range(6)))
        self.assertEqual(len({message["id"] for batch in batches for message in batch}), 30)
        self.assertEqual(self.store.receive(self.inner), [])

    def test_a_competing_read_between_lookup_and_write_does_not_replay(self):
        self.store.send(self.supervisor, "first", INNER, "once")
        original = self.store.connect
        other = Messaging(self.home, self.clock, self.clock.sleep)

        @contextmanager
        def interleave(write=False):
            if write:
                self.assertEqual(len(other.receive(self.inner)), 1)
            with original(write) as db:
                yield db

        with mock.patch.object(self.store, "connect", interleave):
            self.assertEqual(self.store.receive(self.inner), [])

    def test_scheduling_fields_and_todo_status(self):
        self.first.data.update(goal="Deliver", cwd="/work", repos=[{"path": "/work"}])
        self.first.save()
        check = self.store.todo(self.inner, "first", "Verify evidence", "high")
        with self.assertRaises(ValueError):
            self.store.todo(self.supervisor, "second", item=check["id"], status="done")
        self.clock.sleep(3)
        self.store.todo(self.supervisor, "first", item=check["id"], status="done")
        schedule = self.store.schedule(self.supervisor, "first")
        self.assertEqual((schedule["goal"], schedule["cwd"], schedule["worktrees"]),
                         ("Deliver", "/work", [{"path": "/work"}]))
        self.assertEqual((schedule["todos"][0]["status"], schedule["updated_at"]), ("done", self.clock()))
        for owner, status in ((self.user, "done"), (self.inner, "weird")):
            with self.assertRaises(ValueError):
                self.store.todo(owner, "first", "check", status=status)
        self.first.close("achieved", self.clock())
        self.first.save()
        with self.assertRaisesRegex(ValueError, "closed"):
            self.store.todo(self.inner, "first", "one more")
        with self.assertRaisesRegex(ValueError, "closed"):
            self.store.send(self.user, "first", SUPERVISOR, "hello")
        self.assertEqual(self.store.schedule(self.inner, "first")["outcomes"]["task"], "achieved")

    def test_pagination_includes_entire_receipt_batch_and_validates_inputs(self):
        for n in range(6):
            self.store.send(self.user, "first", SUPERVISOR, str(n))
        latest = self.store.conversation(self.user, "first", limit=2)
        self.assertEqual([row["content"] for row in latest["messages"]], ["4", "5"])
        older = self.store.conversation(self.user, "first", before=latest["messages"][0]["id"], limit=2)
        self.assertEqual([row["content"] for row in older["messages"]], ["2", "3"])
        self.store.receive(self.supervisor)
        delta = self.store.conversation(self.user, "first", after=latest["cursor"], limit=1)
        self.assertEqual(len(delta["messages"]), 6)
        for content, priority in (("", "normal"), ("Hello", "unknown"), (3, "normal")):
            with self.assertRaises(ValueError):
                self.store.send(self.user, "first", SUPERVISOR, content, priority)
        for options in ({"limit": 101}, {"wait": 46}):
            with self.assertRaises(ValueError):
                self.store.receive(self.supervisor, **options)
        with self.assertRaises(ValueError):
            self.store.conversation(self.user, "first", after=-3)
        with self.assertRaises(ValueError):
            self.store.conversation(self.user, "first", before=2, after=3)
        self.assertEqual(self.store.conversation(self.user, "first", after=delta["cursor"])["messages"], [])
        self.store.send(self.supervisor, "first", USER, "new")
        receipt = self.store.conversation(self.user, "first", after=delta["cursor"])["messages"][0]
        self.assertEqual((receipt["status"], receipt["read_at"]), ("read", self.clock()))

    def test_stdio_protocol_scopes_calls_and_reports_invalid_requests(self):
        inner = self.store.issue(INNER, "first")
        def invoke(method, params=None, ident=1):
            return json.dumps({"jsonrpc":"2.0", "method":method, "params":params or {}, "id":ident})
        frames = [
            "{", "[]", '{"jsonrpc":"2.0","id":0}', '{"jsonrpc":"2.0","method":"notifications/initialized"}',
            invoke("initialize", {"protocolVersion": "2024-11-05"}),
            invoke("initialize", {"protocolVersion": "future"}),
            invoke("tools/list"), invoke("ping"), invoke("resources/list"),
            invoke("tools/call", {"name":"send", "arguments":{"task":"first","receiver":"user","content":"no"}}),
            invoke("tools/call", {"name":"send", "arguments":{"task":"first","receiver":"supervisor","content":"yes"}}),
            invoke("tools/call", {"name":"task", "arguments":{"task":"first"}}),
            invoke("tools/call", {"name":"history", "arguments":{"task":"first"}}),
        ]
        out = io.StringIO()
        serve_messaging(self.store, inner, io.StringIO("\n".join(frames)), out)
        replies = [json.loads(line) for line in out.getvalue().splitlines()]
        malformed = replies.pop(2)
        self.assertEqual(malformed["error"]["code"], -32600)
        self.assertEqual([row["error"]["code"] for row in replies[:2]], [-32700, -32600])
        self.assertEqual(replies[2]["result"]["protocolVersion"], "2024-11-05")
        self.assertEqual(replies[3]["result"]["protocolVersion"], "2025-11-25")
        self.assertEqual(replies[4]["result"]["tools"][0]["inputSchema"]["properties"]["receiver"]["enum"], [SUPERVISOR])
        self.assertEqual(replies[5]["result"], {})
        self.assertEqual(replies[6]["error"]["code"], -32601)
        self.assertTrue(replies[7]["result"]["isError"])
        self.assertEqual(json.loads(replies[8]["result"]["content"][0]["text"])["content"], "yes")
        self.assertEqual(json.loads(replies[9]["result"]["content"][0]["text"])["id"], "first")
        self.assertEqual(json.loads(replies[10]["result"]["content"][0]["text"])[0]["content"], "yes")
        supervisor_out = io.StringIO()
        serve_messaging(self.store, self.store.issue(SUPERVISOR),
                        io.StringIO(invoke("tools/list")), supervisor_out)
        supervisor = {spec["name"]: spec for spec in json.loads(supervisor_out.getvalue())["result"]["tools"]}
        worker = {spec["name"]: spec for spec in replies[4]["result"]["tools"]}
        self.assertEqual(len(supervisor), 5)
        self.assertEqual(supervisor["send"]["inputSchema"]["properties"]["receiver"]["enum"], [USER, INNER])
        self.assertEqual(supervisor["todo"]["inputSchema"], worker["todo"]["inputSchema"])
        self.assertIn("notify the user only", supervisor["send"]["description"])
        self.assertIn("Use todo for routine progress", supervisor["send"]["description"])
        self.assertIn("blocked todo with [needs-user]", supervisor["todo"]["description"])
        self.assertNotIn("notify the user", worker["send"]["description"])
        self.assertNotIn("[needs-user]", worker["todo"]["description"])
        self.out.seek(0)
        from autopilot.cli import main
        app = self.app(stdin=io.StringIO(invoke("initialize")))
        self.assertEqual(main(["messaging", "mcp"], app), 0)
        self.assertIn("capability is required", self.out.getvalue())

    def test_supervisor_can_record_progress_and_resolve_a_decision_without_more_user_messages(self):
        token = self.store.issue(SUPERVISOR)

        def call(name, **arguments):
            request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": name, "arguments": dict(arguments, task="first")}}
            output = io.StringIO()
            serve_messaging(self.store, token, io.StringIO(json.dumps(request)), output)
            result = json.loads(output.getvalue())["result"]
            self.assertNotIn("isError", result)
            return json.loads(result["content"][0]["text"])

        work = call("todo", content="Review release", status="in_progress")
        call("todo", item=work["id"], status="done")
        self.assertEqual(self.store.unread(USER), {})
        decision = call("todo", content="[needs-user] Ship today?", status="blocked")
        notice = call("send", receiver=USER, content="Ship today?")
        self.assertEqual(self.store.unread(USER), {"first": (1, notice["id"])})
        self.store.send(self.user, "first", SUPERVISOR, "Yes")
        call("todo", item=decision["id"], status="done")
        self.assertEqual([item["status"] for item in call("task")["todos"]], ["done", "done"])
        self.assertEqual(self.store.unread(USER), {"first": (1, notice["id"])})

    def test_agent_configuration_keeps_capability_out_of_arguments(self):
        launcher = SKILL / "bin/autopilot"
        for agent, flag in (("codex", "-c"), ("claude", "--mcp-config")):
            argv = configure([agent, "resume"], self.first.work_dir, launcher, self.home)
            self.assertEqual(argv[:2], [agent, flag])
            self.assertIn(TOKEN, " ".join(argv))
        workspace = self.first.work_dir
        self.assertEqual(configure(["devin"], workspace, launcher, self.home), ["devin"])
        config = workspace / ".devin/mcp_config.local.json"
        first = config.read_text()
        configure(["devin"], workspace, launcher, self.home)
        self.assertEqual(config.read_text(), first)
        with self.assertRaisesRegex(ValueError, "already defines"):
            configure(["devin"], workspace, Path("/other"), self.home)
        with mock.patch("autopilot.agent_messaging.os.execvpe") as execvpe:
            run_worker(self.first, ["claude"], launcher, self.env)
        command, args, env = execvpe.call_args.args
        self.assertEqual(command, "claude")
        self.assertNotIn(env[TOKEN], " ".join(args))
        self.assertEqual(self.store.principal(env[TOKEN]), self.inner)
        self.assertEqual(configure(["other"], workspace, launcher, self.home), ["other"])

    def test_local_codex_worker_releases_the_writer_when_its_pane_exits(self):
        def launch(*args):
            with mock.patch("autopilot.agent_messaging.Runner", return_value=self.runner), \
                    mock.patch("autopilot.agent_messaging.os.execvpe") as execvpe:
                run_worker(self.first, ["codex", *args], SKILL / "bin/autopilot", self.env)
            return execvpe.call_args.args[1]

        self.runner.on(["codex", "--help"], Result(0, "Options:\n  --no-daemon  Skip background server"))
        self.assertEqual(launch("--model", "x")[-3:], ["--no-daemon", "--model", "x"])
        self.assertEqual(launch("--no-daemon").count("--no-daemon"), 1)
        for arg in ("--remote=ws://localhost", "--cloud"):
            self.assertNotIn("--no-daemon", launch(arg))
        self.runner.on(["codex", "--help"], Result(0, "Options:\n --help"))
        self.assertNotIn("--no-daemon", launch())

    def test_devin_local_files_stay_out_of_git(self):
        workspace = self.first.work_dir
        git = Runner()
        git.run(["git", "init", "-q"], cwd=str(workspace), check=True)
        exclude = workspace / ".git/info/exclude"
        original = exclude.read_text() if exclude.exists() else ""
        launcher = SKILL / "bin/autopilot"
        configure(["devin"], workspace, launcher, self.home, git)
        self.assertIn(original.rstrip(), exclude.read_text())
        self.assertEqual(git.run(["git", "status", "--porcelain"], cwd=str(workspace)).out, "")
        stable = exclude.read_text()
        configure(["devin"], workspace, launcher, self.home, git)
        self.assertEqual(exclude.read_text(), stable)
        exclude.unlink()
        configure(["devin"], workspace, launcher, self.home, git)
        self.assertIn("/.devin/config.local.json", exclude.read_text())
        git.run(["git", "add", "-f", ".devin/mcp_config.local.json"], cwd=str(workspace), check=True)
        with self.assertRaisesRegex(ValueError, "tracked Devin"):
            configure(["devin"], workspace, launcher, self.home, git)

    def test_imported_legacy_record_and_read_only_history(self):
        task = Task.create(self.home, "Old", self.clock(), "old", persist=False)
        self.store.save_task(task.data, import_only=True)
        self.store.save_task(task.data)
        tell = self.store.send(self.user, "first", SUPERVISOR, "user only")
        self.store.send(self.inner, "first", SUPERVISOR, "worker only")
        self.assertEqual(len(self.store.history(self.supervisor, "first")), 2)
        self.assertEqual(self.store.history(self.user, "first", before=tell["id"]), [])
        with self.assertRaises(ValueError):
            self.store.history(self.inner, "first", before=-1)
        with self.assertRaises(PermissionError):
            self.store.history(self.inner, "second")

    def test_direct_conversation_needs_no_task_and_shares_nothing_with_one(self):
        # A task may be called "supervisor": the direct conversation is not a task of any name.
        Task.create(self.home, "Same name", self.clock(), "supervisor")
        asked = self.store.send(self.user, DIRECT, SUPERVISOR, "Can we talk first?", request="key-0001")
        self.assertEqual((asked["task_id"], asked["channel"], asked["status"]), (DIRECT, USER, "unread"))
        again = self.store.send(self.user, DIRECT, SUPERVISOR, "Can we talk first?", request="key-0001")
        self.assertEqual(again["id"], asked["id"])
        for sender, receiver, content, priority in ((self.user, SUPERVISOR, "Something else", "normal"),
                                                    (self.user, SUPERVISOR, "Can we talk first?", "urgent"),
                                                    (self.supervisor, USER, "Can we talk first?", "normal")):
            with self.assertRaisesRegex(ValueError, "already belongs to a different message"):
                self.store.send(sender, DIRECT, receiver, content, priority, request="key-0001")
        self.assertEqual(self.store.direct_state()["unread"], 1)
        named = self.store.send(self.user, "supervisor", SUPERVISOR, "In the task of that name")
        # The two conversations number their messages apart, so the same number is in both:
        # reading one leaves the other of that number unread.
        self.assertEqual(named["id"], asked["id"])
        self.assertEqual(self.store.unread(SUPERVISOR), {"supervisor": (1, named["id"]), DIRECT: (1, asked["id"])})
        for bad in ("short", "has space in it", 12345678):
            with self.assertRaisesRegex(ValueError, "request key"):
                self.store.send(self.user, DIRECT, SUPERVISOR, "hello", request=bad)
        with self.assertRaisesRegex(ValueError, "only the direct conversation"):
            self.store.send(self.user, "first", SUPERVISOR, "hello", request="key-0002")
        # No worker reaches it, whichever way it asks, and the supervisor cannot route one into it.
        for attempt in (lambda: self.store.send(self.inner, DIRECT, SUPERVISOR, "let me in"),
                        lambda: self.store.send(Principal(INNER), DIRECT, SUPERVISOR, "let me in"),
                        lambda: self.store.receive(self.inner, task=DIRECT),
                        lambda: self.store.history(self.inner, DIRECT),
                        lambda: self.store.conversation(self.inner, DIRECT),
                        lambda: self.store.send(self.supervisor, DIRECT, INNER, "to a worker")):
            with self.assertRaises(PermissionError):
                attempt()
        self.assertEqual(self.store.receive(self.inner), [])
        for attempt in (lambda: self.store.schedule(self.supervisor, DIRECT),
                        lambda: self.store.todo(self.supervisor, DIRECT, "plan"),
                        lambda: self.store.issue(INNER, DIRECT)):
            with self.assertRaisesRegex(ValueError, "unknown task"):
                attempt()
        self.assertEqual(self.store.direct_state(), {"unread": 1, "awaiting": True, "last_at": self.clock()})
        # A scoped inbox takes one conversation; the unscoped one takes all, urgent first.
        self.assertEqual([row["id"] for row in self.store.receive(self.supervisor, task="supervisor")], [named["id"]])
        self.store.send(self.user, "first", SUPERVISOR, "task question")
        self.store.send(self.user, DIRECT, SUPERVISOR, "urgent direct", "urgent")
        batch = self.store.receive(self.supervisor)
        self.assertEqual([(row["task_id"], row["content"]) for row in batch], [
            (DIRECT, "urgent direct"), (DIRECT, "Can we talk first?"), ("first", "task question")])
        self.assertEqual({row["status"] for row in batch}, {"read"})
        self.assertEqual(self.store.direct_state()["unread"], 0)
        self.assertTrue(self.store.direct_state()["awaiting"])
        self.store.send(self.user, DIRECT, SUPERVISOR, "only this one")
        self.assertEqual([row["content"] for row in self.store.receive(self.supervisor, task=DIRECT)], ["only this one"])
        reply = self.store.send(self.supervisor, DIRECT, USER, "Yes. What is the goal?")
        self.store.send(self.supervisor, "first", USER, "task reply")
        self.assertFalse(self.store.direct_state()["awaiting"])
        self.assertEqual(self.store.unread(USER), {"first": (1, mock.ANY), DIRECT: (1, reply["id"])})
        seen = self.store.conversation(self.user, DIRECT)
        self.assertEqual([row["content"] for row in seen["messages"]], [
            "Can we talk first?", "urgent direct", "only this one", "Yes. What is the goal?"])
        self.assertEqual(seen["messages"][-1]["status"], "read")
        self.assertEqual(self.store.unread(USER), {"first": (1, mock.ANY)})  # the task's reply is still unread
        self.assertEqual([row["content"] for row in self.store.conversation(self.user, "first")["messages"]],
                         ["task question", "task reply"])
        self.assertEqual(self.store.conversation(self.user, DIRECT, after=seen["cursor"])["messages"], [])
        self.assertEqual(len(self.store.history(self.supervisor, DIRECT)), 4)
        self.assertEqual(len(self.store.history(self.user, DIRECT, limit=2)), 2)
        with self.store.connect() as db:  # nothing stands in for a task
            self.assertEqual({row[0] for row in db.execute("SELECT id FROM tasks")}, {"first", "second", "supervisor"})

    def test_a_mixed_inbox_orders_equal_priorities_by_arrival_even_after_a_clock_correction(self):
        self.store.send(self.user, DIRECT, SUPERVISOR, "first")
        self.clock.now -= 1
        self.store.send(self.inner, "first", SUPERVISOR, "second")
        self.clock.now -= 1
        self.store.send(self.user, DIRECT, SUPERVISOR, "third")
        self.assertEqual([row["content"] for row in self.store.receive(self.supervisor)],
                         ["first", "second", "third"])

    def test_a_direct_request_is_tied_to_one_task(self):
        asked = self.store.send(self.user, DIRECT, SUPERVISOR, "Create it")
        reply = self.store.send(self.supervisor, DIRECT, USER, "On it")
        for unknown in (reply["id"], 999, -1, True, 2**63):
            with self.assertRaisesRegex(ValueError, "unknown direct request"):
                self.store.reserve_task(unknown, "new-task")
        self.assertEqual(self.store.reserve_task(asked["id"], "new-task"), ("new-task", True))
        self.assertEqual(self.store.reserve_task(asked["id"], "another"), ("new-task", False))
        self.store.release_task(asked["id"])
        self.assertEqual(self.store.reserve_task(asked["id"], "another"), ("another", True))

    def test_a_database_of_the_previous_version_gains_the_direct_conversation(self):
        self.store.send(self.user, "first", SUPERVISOR, "kept")
        with self.store.connect(write=True) as db:
            db.execute("DROP TABLE direct_tasks")
            db.execute("DROP TABLE direct_messages")
        with self.store.connect() as db:
            db.execute("PRAGMA user_version = 1")
        self.store.send(self.user, DIRECT, SUPERVISOR, "after the upgrade")
        self.assertEqual(self.store.conversation(self.user, "first")["messages"][0]["content"], "kept")
        with self.store.connect() as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)

    def test_unread_filtered_queries_have_indexes(self):
        with self.store.connect() as db:
            for receiver in (INNER, SUPERVISOR):
                spec, values = self.store.inbox_filter(Principal(receiver), None)
                query = f"EXPLAIN QUERY PLAN SELECT id FROM messages WHERE {spec} ORDER BY priority DESC,id LIMIT 20"
                self.assertIn("messages_inbox", db.execute(query, values).fetchone()[3])
