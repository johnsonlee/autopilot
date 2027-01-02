"""The worker channel is explicit, private by default and independent of read receipts."""
import json
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from unittest.mock import patch

from .support import Case, Result, SKILL
from autopilot.console_redact import agent_message
from autopilot.console import Console, handler
from autopilot.ledger import Ledger, _digest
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

    def helper(self, task="work", number=1, **overrides):
        path = self.console.assistants.path(task, number)
        path.parent.mkdir(parents=True, exist_ok=True)
        suffix = "" if number == 1 else "-" + str(number)
        session = f"autopilot-assistant-{task}-" + "a" * 32 + suffix
        record = dict(task=task, agent="codex", state="ready", session=session,
                      turn=2, updated=12.75, token="d" * 32, history="Prior private turns",
                      brief="Review the fix", answer="Tests passed")
        if number != 1:
            record.update(slot=number, owner="worker")
        record.update(overrides)
        path.write_text(json.dumps(record))
        return path, session

    def test_team_lists_recorded_projects_and_slots_without_prompts_or_extra_tmux_calls(self):
        self.task.data.update(agent="claude", repos=[{"slug": "Org/Repo"}, {"slug": "org/repo"},
                              {"slug": "other/repo"}, {"slug": "https://secret@host/owner/repo"},
                              {"slug": "../path"}, {"slug": "owner/.."}, {"slug": "sk-" + "a"*20 + "/repo"},
                              {"path": "/home/user/repo"}, {"slug": 42}, "other"])
        self.task.save()
        _, second = self.helper(number=2, state="busy", answer="", token="")
        _, first = self.helper()
        self.helper(number=3, slot=2)
        self.helper(number=4, slot=4, state="exited")
        self.runner.on(["tmux"], Result(0, f"0 {first} $5\t/server\n0 {second} $7\t/server"))
        rows = {row["id"]: row for row in self.request(path="/api/tasks")["tasks"]}
        self.assertEqual(len(self.runner.argvs("tmux")), 1)
        self.assertEqual((rows["other"]["agent"], rows["other"]["projects"], rows["other"]["assistants"]),
                         ("", [], []))
        self.assertEqual(rows["work"]["agent"], "claude")
        self.assertEqual(rows["work"]["projects"], ["Org/Repo", "other/repo"])
        self.assertEqual(rows["work"]["assistants"], [
            dict(slot=1, owner="supervisor", agent="codex", state="ready", turn=2, updated=12.75, pending_ack=True),
            dict(slot=2, owner="worker", agent="codex", state="busy", turn=2, updated=12.75, pending_ack=False),
            dict(slot=4, owner="worker", agent="codex", state="exited", turn=2, updated=12.75, pending_ack=True)])
        for value in (first, second, "Prior private turns", "Tests passed", "Review the fix", "d"*32):
            self.assertNotIn(value, json.dumps(rows))

    def test_standalone_skill_uses_the_dispatched_artifact_and_task_local_manifest(self):
        from autopilot.acceptance import frozen_bar
        from autopilot.console_context import projects

        task = self.task
        task.data["rounds"] = [{"n": 1}]
        source = "/elsewhere/another-checkout/export-data/SKILL.md"
        plan = dict(minimum="Check", comparison="Verify", deliverable=source,
                    sources=[dict(kind="brief", reference="Brief", observation="Private draft")],
                    check=dict(artifact=source))
        task.data["local_quality_plans"] = {"1": plan}

        def freeze():
            task.data["quality_bars"] = {"1": frozen_bar({"contract": plan})[1]}

        def labels():
            return projects(task)

        freeze()
        self.assertEqual(labels(), [])
        skill = task.work_dir / "export-data" / "SKILL.md"
        skill.parent.mkdir()
        skill.write_text('---\nname: "export-data"\n---\nPrivate draft')
        task.save()
        before = (task.dir / "task.json").read_bytes()
        rows = self.request(path="/api/tasks")["tasks"]
        self.assertEqual(next(row["projects"] for row in rows if row["id"] == "work"), ["export-data"])
        self.assertNotIn("another-checkout", json.dumps(rows))
        self.assertNotIn("Private draft", json.dumps(rows))
        self.assertEqual((task.dir / "task.json").read_bytes(), before)
        task.data["repos"] = [{"slug": "org/project"}]
        self.assertEqual(labels(), ["org/project"])
        task.data["repos"] = []
        task.data["rounds"].append({"n": 2})
        self.assertEqual(labels(), [])
        task.data["rounds"].pop()
        plan["minimum"] = "Changed"
        self.assertEqual(labels(), [])
        for path in ["../export-data/SKILL.md", "export-data/file.txt", "secret/SKILL.md", 12]:
            plan["check"]["artifact"] = path
            freeze()
            self.assertEqual(labels(), [])
        plan["check"]["artifact"] = source
        freeze()
        for text in ["name: export-data", "---\nname: another\n---\nname: export-data",
                     "---\nname: export-data\nname: export-data\n---"]:
            skill.write_text(text)
            self.assertEqual(labels(), [])
        skill.unlink()
        elsewhere = task.dir / "external"
        elsewhere.write_text("---\nname: export-data\n---\n")
        skill.symlink_to(elsewhere)
        self.assertEqual(labels(), [])

    def test_assistant_detail_is_a_single_read_only_turn_and_never_consumes_an_event(self):
        path, session = self.helper()
        initial = path.read_bytes()
        self.helper(number=2, brief="email reviewer@example.test", answer="Line one\nLine two")
        self.helper(number=3, state="failed", brief="Check private repo and token counts. " * 80, answer="Bearer confidential")
        self.runner.on(["tmux"], Result(0, f"0 {session} $5\t/server"))
        self.store.send(self.boss, "work", USER, "Private reply")
        self.store.send(self.boss, "work", INNER, "Worker only")
        url = "/api/assistant/work?slot="
        self.assertEqual(self.request(path=url+"1"),
                         dict(task="work", slot=1, owner="supervisor", agent="codex", state="ready",
                              turn=2, updated=12.75, pending_ack=True, brief="Review the fix", answer="Tests passed"))
        second = self.request(path=url+"2")
        self.assertEqual((second["owner"], second["state"], second["brief"], second["answer"]),
                         ("worker", "exited", "email [REDACTED:email]", "Line one\nLine two"))
        third = self.request(path=url+"3")
        self.assertEqual((third["state"], third["turn_state"]), ("exited", "failed"))
        self.assertEqual((third["brief"], third["answer"]),
                         ("Check private repo and token counts. " * 80, "Bearer [REDACTED]"))
        self.runner.on(["tmux"], Result(1, "", "tmux unavailable"))
        self.assertEqual(self.request(path=url+"1")["state"], "unknown")
        self.runner.on(["tmux"], Result(0, f"1 {session} $5\t/server"))
        self.assertEqual(self.request(path=url+"1")["state"], "exited")
        self.assertEqual(path.read_bytes(), initial)
        self.assertEqual(self.store.unread(USER)["work"][0], 1)
        self.assertEqual(self.store.unread(INNER)["work"][0], 1)

    def test_ack_changes_the_indicator_without_changing_the_assistant_turn(self):
        path, session = self.helper()
        self.runner.on(["tmux"], Result(0, f"0 {session} $5\t/server"))

        def frame():
            row = next(t for t in self.request(path="/api/tasks")["tasks"] if t["id"] == "work")
            detail = self.request(path="/api/assistant/work?slot=1")
            self.assertEqual(row["assistants"][0], {k: detail[k] for k in row["assistants"][0]})
            return detail

        before = frame()
        self.assertTrue(before["pending_ack"])
        path.write_text(json.dumps(dict(json.loads(path.read_bytes()), token="")))
        self.assertEqual(frame(), dict(before, pending_ack=False))

    def test_assistant_request_requires_an_open_task_an_exact_slot_and_local_headers(self):
        path, _ = self.helper()
        url = "/api/assistant/work?slot=1"
        self.request(403, path=url, headers={})
        self.request(403, path=url, headers=dict(self.headers, Origin="https://example.test"))
        self.request(403, path=url, headers=dict(self.headers, Host="example.test"))
        self.request(404, path=url, data={"content": "Do not send"})
        for query in ("", "?slot=", "?slot=01", "?slot=0", "?slot=-1", "?slot=1&slot=1",
                      "?slot=2", "?slot=1&other=2", "?slot=999999999999999999999"):
            self.request(404, path="/api/assistant/work"+query)
        self.request(404, path="/api/assistant/missing?slot=1")
        other = self.console.assistants.path("other")
        other.write_bytes(path.read_bytes())
        self.request(404, path="/api/assistant/other?slot=1")
        other.unlink()
        other.symlink_to(path)
        self.request(404, path="/api/assistant/other?slot=1")
        self.task.close("partial", 20)
        self.task.save()
        self.request(404, path=url)

    def test_prompt_is_private_read_only_and_never_returns_a_draft(self):
        path = "/api/prompt/work"
        self.request(403, path=path, headers={})
        self.request(403, path=path, headers=dict(self.headers, Origin="https://example.org"))
        self.request(403, path=path, headers=dict(self.headers, Host="example.org"))
        self.request(404, path=path, data={"content": "No writes"})
        self.request(404, path=path + "?round=1")
        self.request(404, path="/api/prompt/missing")
        self.assertEqual(self.request(path=path), dict(task="work", text=None))
        draft = self.task.prompt_path(1)
        draft.parent.mkdir()
        draft.write_text("Not dispatched")
        ledger = Ledger(self.task.dir, self.clock)
        ledger.append("prompt", {"round": 1}, evidence="Prepared only")
        ledger.append("refused", {"action": "dispatch"})
        self.assertEqual(self.request(path=path), dict(task="work", text=None))
        ledger.path.unlink()
        self.request(404, path=path)
        ledger.head.unlink()
        self.task.close("partial", 20)
        self.task.save()
        self.console.archive.store("work", {})
        self.assertEqual(self.request(path=path), dict(task="work", text=None))

    def test_prompt_uses_the_first_dispatch_and_its_launch_without_reading_inboxes(self):
        ledger = Ledger(self.task.dir, self.clock)
        self.store.send(self.boss, "work", USER, "Unread reply")
        self.store.send(self.boss, "work", INNER, "Unread assignment")
        before = self.store.history(self.boss, "work")
        ledger.append("launch", {"goal_command": "/superseded"})
        ledger.append("launch", {"command": "Never show the full invocation", "goal_command": "/goal"})
        ledger.append("prompt", {"round": 1}, evidence="Unfinished draft")
        body = "First dispatch\n" + "测试内容 " * 1000 + "\n## Acceptance criteria\nCheck token=sensitive"
        # A legacy record can predate current redaction rules.
        with patch.object(ledger.redactor, "redact", side_effect=lambda value: value):
            ledger.append("dispatch", {"round": 1, "goal_file": "/worker/goals/round-1.md", "submitted": False},
                          evidence=body)
        ledger.append("launch", {"goal_command": "/later"})
        later = ledger.append("dispatch", {"round": 2, "submitted": True}, evidence="Later brief")
        (self.task.dir / later["evidence"]["file"]).unlink()  # unrelated evidence is never needed
        self.task.data.update(goal="Current goal", goal_command="/now")
        self.task.start_round("one", 11)
        self.task.start_round("two", 12)
        self.task.save()
        self.task.prompt_path(1).parent.mkdir()
        self.task.prompt_path(1).write_text("Edited after dispatch")
        result = self.request(path="/api/prompt/work")
        self.assertEqual(result, dict(task="work", text=body.replace("sensitive", "[REDACTED]"),
                                      command="/goal", submitted=False, file_backed=True))
        self.assertEqual(self.store.history(self.boss, "work"), before)

    def test_prompt_never_substitutes_a_later_round_for_missing_initial_evidence(self):
        ledger = Ledger(self.task.dir, self.clock)
        ledger.append("dispatch", {"round": 2, "submitted": True}, evidence="Second dispatch")
        self.request(404, path="/api/prompt/work")

    def test_prompt_verifies_ledger_head_chain_binding_and_regular_evidence(self):
        path = "/api/prompt/work"
        ledger = Ledger(self.task.dir, self.clock)
        entry = ledger.append("dispatch", {"round": 1, "submitted": True}, evidence="Original")
        evidence = self.task.dir / entry["evidence"]["file"]
        original = ledger.path.read_bytes()
        ledger.path.write_bytes(original.replace(b'"submitted": true', b'"submitted": false'))
        self.request(404, path=path)
        ledger.path.write_bytes(original)
        evidence.write_text("Changed")
        self.request(404, path=path)
        evidence.unlink()
        self.request(404, path=path)
        other = self.task.dir / "another.txt"
        other.write_text("Original")
        evidence.symlink_to(other)
        self.request(404, path=path)
        evidence.unlink()
        evidence.write_text("Original")
        ledger.append("note", {})
        ledger.path.write_bytes(original)
        self.request(404, path=path)
        # Even a self-consistent record cannot select another event's evidence.
        entry["evidence"]["file"] = "another.txt"
        entry["hash"] = _digest(entry)
        ledger.path.write_text(json.dumps(entry) + "\n")
        ledger.head.write_text(json.dumps(dict(seq=1, hash=entry["hash"])))
        self.request(404, path=path)

    def test_prompt_reads_inline_and_archived_evidence_without_reviving_or_bypassing_expiry(self):
        path = "/api/prompt/work"
        ledger = Ledger(self.task.dir, self.clock)
        ledger.append("dispatch", {"round": 1, "submitted": True}, evidence="Inline")
        expected = dict(task="work", text="Inline", command="", file_backed=False, submitted=True)
        self.assertEqual(self.request(path=path), expected)
        self.task.start_round("one", 11)
        self.task.close("partial", 20)
        self.task.save()
        archive = self.console.archive
        archive.store("work", {})
        self.assertEqual(self.request(path=path), expected)
        self.assertFalse(ledger.path.exists())
        self.assertFalse((self.task.dir / "evidence").exists())
        with patch.object(archive, "expiry", return_value={"expired_at": 30}):
            self.request(404, path=path)
        (archive.root / archive.entry("work")["archive"]).write_bytes(b"corrupt")
        self.request(404, path=path)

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
        self.assertEqual(posted.pop("task"), "work")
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

    def test_agent_feeds_mask_only_sensitive_fragments_without_changing_messages_or_receipts(self):
        store = self.store
        safe = ("Review private repository authorization and token rotation. Check stderr handling in "
                "skills/autopilot/assets/console/components/message_renderer.js")
        progress = "Verified the build. " * 35
        cases = [
            (self.worker, "Started " + progress + "token=workerValue " + progress + "finished",
             ("Started " + progress, progress + "finished"),
             ("workerValue",)),
            (self.boss, "Fetch https://example.test/build?key=urlKey&sig=urlSig&page=2 then retry",
             ("Fetch https://example.test/build", "page=2 then retry"), ("urlKey", "urlSig")),
            (self.worker, "Check Bearer shortVal then continue", ("Check", "then continue"), ("shortVal",)),
            (self.boss, "Replay request\nAuthorization: Bearer headerValue123\nCookie: sid=sessionVal; csrf=csrfVal\nDone",
             ("Replay request", "Done"), ("headerValue123", "sessionVal", "csrfVal")),
            (self.worker, "Contact reviewer@example.test or +1 212 555 0198 after review",
             ("Contact", "after review"), ("reviewer@example.test", "555 0198")),
            (self.boss, "[topic:release] Before <analysis>[topic:confidential] hiddenDraft</analysis> after",
             ("[topic:release] Before", "after"), ("confidential", "hiddenDraft")),
        ]
        sent = {}
        for actor, text, keep, hide in cases:
            row = store.send(actor, "work", INNER if actor == self.boss else SUPERVISOR, text)
            sent[row["id"]] = (keep, hide)
        plain = store.send(self.worker, "work", SUPERVISOR, safe)
        before = store.history(self.boss, "work")
        unread = [store.unread(role) for role in (INNER, SUPERVISOR)]
        expected = None
        for path in (self.path, "/api/activity/work", "/api/topics/work"):
            with self.subTest(path=path):
                page = self.request(path=path)
                body = json.dumps(page)
                messages = {row["id"]: row["text"] for row in page["messages"]}
                self.assertEqual(set(messages), set(sent) | {plain["id"]})
                with self.subTest(message=plain["id"]):
                    self.assertEqual(messages[plain["id"]], safe)
                for key, (keep, hide) in sent.items():
                    with self.subTest(message=key):
                        self.assertIn("[REDACTED", messages[key])
                        for fragment in keep:
                            self.assertIn(fragment, messages[key])
                        for secret in hide:
                            self.assertNotIn(secret, body)
                if expected is None:
                    expected = messages
                self.assertEqual(messages, expected)
        self.assertEqual(store.history(self.boss, "work"), before)
        self.assertEqual([store.unread(role) for role in (INNER, SUPERVISOR)], unread)

    def test_redacted_acceptance_evidence_remains_valid_json_in_all_agent_feeds(self):
        prefix = "[acceptance:1:1] "
        report = dict(scope="round", status="met", evidence="Replayed token=abc")
        self.store.send(self.boss, "work", INNER, prefix + json.dumps(report))
        for path in (self.path, "/api/activity/work", "/api/topics/work"):
            with self.subTest(path=path):
                text = self.request(path=path)["messages"][0]["text"]
                self.assertTrue(text.startswith(prefix))
                self.assertNotIn("abc", text)
                result = json.loads(text[len(prefix):])
                evidence = result.pop("evidence")
                self.assertIn("Replayed", evidence)
                self.assertIn("[REDACTED", evidence)
                self.assertEqual(result, dict(scope="round", status="met"))

    def test_agent_messages_protect_quoted_values_private_blocks_and_structured_evidence(self):
        safe = "2027-01-01 20:31 UTC #302 passed basic checks in the private worktree."
        self.assertEqual(agent_message(safe), safe)
        for detail in ('--api-key hidden', '--password "two hidden words"', '请求密钥：hidden', 'token=Bearer hidden', 'Basic hidden==',
                       'token: `two hidden words`',
                       'Auth: Bearer hidden', 'Authorization: ApiKey hidden',
                       'Cookie: sid=hidden; name="two words"; key=hidden',
                       'Key ghp_' + 'a' * 30, 'x' * 64, '-----BEGIN PRIVATE KEY-----hidden-----END PRIVATE KEY-----',
                       '$ cat log\nhidden', '2027-01-01 12:00 INFO hidden'):
            with self.subTest(detail=detail):
                result = agent_message('Start\n\n' + detail + '\n\nDone')
                self.assertTrue(result.startswith('Start') and result.endswith('Done'))
                self.assertIn('[REDACTED', result)
                self.assertNotIn('hidden', result)
        self.assertEqual(agent_message('OK. Authorization: Bearer "hidden value" then retry.'),
                         'OK. Authorization: [REDACTED] then retry.')
        prefix = "[acceptance:2:1] "
        self.assertEqual(agent_message(prefix + '{"status":"met"}'), prefix + '{"status":"met"}')
        evidence = dict(status="met", evidence='Checked token="two hidden words" in all files',
                        samples=[42, {"password": "hidden"}])
        text = agent_message(prefix + json.dumps(evidence))
        self.assertNotIn('hidden', text)
        self.assertEqual(json.loads(text[len(prefix):]),
                         dict(status="met", evidence="Checked token=[REDACTED] in all files",
                              samples=[42, {"password": "[REDACTED]"}]))
        for note in (prefix + '{"evidence":"token=hidden', '<think>a<think>b</think>hidden</think>',
                     '\x1b[0mINFO hidden'):
            self.assertEqual(agent_message(note), 'Content withheld')

    def test_only_exact_supervisor_to_worker_directives_carry_workload_metadata(self):
        from autopilot.coordination import _instruction

        store = self.store
        expected = {}
        for i, mode in enumerate(("hold", "serial", "release"), 1):
            text = _instruction(f"[capacity:{i:032x}]", mode, 60)
            sent = store.send(self.boss, "work", INNER, text, "high")
            expected[sent["id"]] = dict(workload=mode)
            if mode == "release":
                expected[sent["id"]]["delay"] = 60

        # Preserve the standard opening and closing, but change the work requested in between.
        hold = _instruction("[capacity:" + "a" * 32 + "]", "hold", 0)
        custom = hold.replace("Continue light work", "Check the queue")
        self.assertNotEqual(custom, hold)
        store.send(self.boss, "work", INNER, custom, "high")
        store.send(self.boss, "work", INNER, hold.replace("[capacity:", "[other:"), "high")
        store.send(self.worker, "work", SUPERVISOR, hold, "high")
        private = store.send(self.boss, "work", USER, hold, "high")
        shared = store.share(self.user, "work", hold, "high")
        before = store.history(self.boss, "work")
        worker_before = store.history(self.worker, "work")
        for path, excluded in ((self.path, {private["id"]}),
                               ("/api/activity/work", {private["id"], shared["id"]}),
                               ("/api/topics/work", set())):
            with self.subTest(path=path):
                rows = self.request(path=path)["messages"]
                self.assertEqual({m["id"]: m["text"] for m in rows},
                                 {m["id"]: m["content"] for m in before if m["id"] not in excluded})
                for row in rows:
                    metadata = {key: row[key] for key in ("workload", "delay") if key in row}
                    self.assertEqual(metadata, expected.get(row["id"], {}))
                    if "delay" in metadata:
                        self.assertIs(type(row["delay"]), int)
        self.assertEqual(store.history(self.boss, "work"), before)
        self.assertEqual(store.history(self.worker, "work"), worker_before)

    def test_equal_channel_messages_keep_their_priorities(self):
        normal = self.request(201, data={"content": "Check tests"})
        urgent = self.request(201, data={"content": "Check tests", "priority": "urgent"})
        self.assertEqual((normal["priority"], urgent["priority"]), (1, 3))
        self.assertEqual((urgent.pop("task"), normal.pop("task")), ("work", "work"))
        self.assertEqual(self.request()["messages"], [urgent, normal])

    def test_last_exchange_uses_message_order_and_excludes_user_posts_and_receipts(self):
        def exchanges():
            return {t["id"]: t["last_exchange"] for t in self.request(path="/api/tasks")["tasks"]}

        self.assertEqual(exchanges(), {"work": None, "other": None})
        self.store.clock = lambda: 99
        self.store.send(self.boss, "work", INNER, "Start", "urgent")
        self.store.send(self.boss, "other", INNER, "Other assignment")
        self.store.clock = lambda: 71.5
        self.store.send(self.worker, "work", SUPERVISOR, "Initial findings")
        self.store.share(self.user, "work", "Public user post")
        self.store.send(self.user, "other", SUPERVISOR, "Private request")
        expected = {"work": dict(sender=INNER, at=71.5), "other": dict(sender=SUPERVISOR, at=99)}
        unread = self.store.unread(INNER)
        self.assertEqual(exchanges(), expected)
        self.assertEqual(self.store.unread(INNER), unread)
        self.store.receive(self.worker)
        self.assertEqual(exchanges(), expected)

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
