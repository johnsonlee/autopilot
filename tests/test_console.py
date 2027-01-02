import json
import threading
import time
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from unittest import mock

from .support import Case, Result, SKILL
from autopilot.cli import build_parser
from autopilot.console_redact import agent_message
from autopilot.console import Console, handler, serve
from autopilot.lock import locked
from autopilot.monitoring import Monitors
from autopilot.task import Task


class ConsoleWatchdogTest(Case):
    @mock.patch("autopilot.shared_supervisor.subprocess.Popen")
    def test_recover_only_for_unpaused_existing_work_or_enabled_sessions(self, spawn):
        shared = self.app().shared_supervisor
        console = Console(self.home, self.runner, SKILL / "assets" / "console", supervisor=shared)
        console.recover_watchdog()
        self.assertFalse(self.home.root.exists())
        task = Task.create(self.home, "Unassigned", self.clock(), "work")
        console.recover_watchdog()
        spawn.assert_not_called()
        task.data.update(shared_supervisor=True, shared_dispatched=True)
        task.save()
        console.recover_watchdog()
        spawn.assert_called_once()
        self.assertEqual(spawn.call_args.args[0][-2:], ["supervisor", "watchdog"])
        task.close("partial", self.clock())
        task.save()
        spawn.reset_mock()
        console.recover_watchdog()
        spawn.assert_not_called()
        for marker in (shared.keepalive, shared.rsi.config):
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.touch()
            shared.paused.touch()
            console.recover_watchdog()
            shared.paused.unlink()
            with locked(shared.root / "watchdog.lock"):
                console.recover_watchdog()
            spawn.assert_not_called()
            console.recover_watchdog()
            spawn.assert_called_once()
            spawn.reset_mock()
            marker.unlink()

    @mock.patch("autopilot.console.ThreadingHTTPServer")
    def test_periodic_recovery_without_requests_and_after_a_failed_check(self, http):
        shared = self.app().shared_supervisor
        listener = http.return_value.__enter__.return_value
        serve(Console(self.home, self.runner, None), 0, False, self.out)
        self.assertNotIn("service_actions", vars(listener))
        console = Console(self.home, self.runner, None, supervisor=shared)
        console.recover_watchdog = mock.Mock(side_effect=[OSError("private"), None])
        serve(console, 0, False, self.out)
        with mock.patch.object(Monitors, "schedule", autospec=True, side_effect=Monitors.schedule) as schedule:
            for elapsed, calls in ((0, 1), (14, 1), (1, 2)):
                self.clock.sleep(elapsed)
                listener.service_actions()
                checks = schedule.call_args.args[0]
                checks.jobs["watchdog"][0].join(2)
                self.assertEqual(console.recover_watchdog.call_count, calls)
        self.assertIn("OSError", self.out.getvalue())
        self.assertNotIn("private", self.out.getvalue())


class ConsoleTest(Case):
    def setUp(self):
        super().setUp()
        self.console = Console(self.home, self.runner, SKILL / "assets" / "console")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler(self.console))
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def request(self, path, code=200, method="GET", headers=None, body=None):
        conn = HTTPConnection("127.0.0.1", self.server.server_port)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            response = conn.getresponse()
            body = response.read()
            self.assertEqual(response.status, code)
            return body, response.headers
        finally:
            conn.close()

    def snapshot(self):
        return json.loads(self.request("/api/tasks")[0])

    def test_queue_and_exact_owner(self):
        self.assertEqual(self.snapshot()["tasks"], [])
        task = Task.create(self.home, "<img> token=example", 10, "live")
        task.data["session"] = "autopilot-live-2"
        task.save()
        self.runner.on(["tmux"], Result(127))
        self.assertFalse(self.snapshot()["tasks"][0]["session"])
        self.runner.on(["tmux"], Result(0, "0 autopilot-live-2 $7\t/server\n0 autopilot-other $8\t/server"))
        self.assertEqual(self.console.resolve("live"), ("/server", "$7"))
        self.assertEqual(self.snapshot()["tasks"][0]["title"], "<img> token=[REDACTED]")
        task.data["session"] = "autopilot-other"
        task.save()
        self.assertIsNone(self.console.resolve("live"))
        task.close("partial", 30)
        task.save()
        self.assertEqual(self.snapshot()["tasks"], [])
        self.assertIsNone(self.console.resolve("live"))

    def test_open_tasks_are_listed_by_what_their_session_is_now(self):
        now = time.time()
        for name, session, state, at in (("live", "autopilot-live", "quiet", now - 60), ("gone", "autopilot-gone", "active", now - 7200),
                                         ("fresh", "", "", None), ("old", "autopilot-old", "active", None)):
            task = Task.create(self.home, name.title(), 10, name)
            task.data.update(session=session, state=state, reported="a prompt")
            if at:
                task.data["state_at"] = at
            task.save()
        done = Task.create(self.home, "Done", 10, "done")
        done.close("achieved", 20)
        done.save()
        self.runner.on(["tmux"], Result(0, "0 autopilot-live $1\t/server\n1 autopilot-old $2\t/server"))
        rows = self.snapshot()["tasks"]
        self.assertEqual([(r["id"], r["liveness"], r["session"], r["attention"]) for r in rows], [
            ("live", "running", "autopilot-live", True), ("fresh", "not launched", "", False),
            ("gone", "ended", "", False), ("old", "ended", "", False)])
        gone, old = rows[2], rows[3]
        self.assertEqual((gone["standing"], gone["detail"], gone["last_seen"]["state"], gone["last_seen"]["at"]),
                         ("session ended, not closed", "session gone", "active", now - 7200))
        self.assertGreaterEqual(gone["last_seen"]["age_seconds"], 7200)
        self.assertIn("autopilot stop gone --outcome achieved|partial|failed", gone["next"])
        self.assertEqual((old["detail"], old["last_seen"]), ("command exited, last screen kept",
                                                             {"state": "active", "at": None, "age_seconds": None}))
        self.assertIsNone(rows[1]["last_seen"])
        # tmux cannot say: nothing is called alive or ended, and no terminal is offered
        self.runner.on(["tmux"], Result(1, "", "error connecting to /server (Permission denied)"))
        rows = self.snapshot()["tasks"]
        self.assertEqual([(r["id"], r["liveness"], r["session"], r["attention"]) for r in rows], [
            ("gone", "unknown", "", False), ("live", "unknown", "", False), ("old", "unknown", "", False),
            ("fresh", "not launched", "", False)])
        self.assertEqual(rows[0]["detail"], "error connecting to /server (Permission denied)")
        detail = json.loads(self.request("/api/tasks/gone")[0])
        self.assertEqual((detail["liveness"], detail["next"]), ("unknown", ""))
        closed = json.loads(self.request("/api/tasks/done")[0])
        self.assertEqual((closed["liveness"], closed["outcome"], closed["observed"]), ("closed", "achieved", None))
        # a time that is no time makes the record unreadable, as a bad creation time does
        task.data["state_at"] = float("nan")
        task.save()
        self.assertEqual((len(self.snapshot()["tasks"]), self.snapshot()["skipped"]), (3, 1))

    def test_sidebar_decisions_follow_open_questions_independently_of_unread_messages(self):
        from autopilot.messaging import Principal, SUPERVISOR, USER
        Task.create(self.home, "Review", 10, "review").save()
        store, boss = self.console.messages, Principal(SUPERVISOR)
        store.send(boss, "review", USER, "A result")
        item = store.todo(boss, "review", "[NEEDS-USER] Publish?", status="blocked")
        store.todo(boss, "review", "[needs-user] Resolved", status="done")
        long = store.todo(boss, "review", "[needs-user] Rotate token?\n" + "Details. " * 150, status="blocked")
        store.todo(boss, "review", "<think>[needs-user] private</think>", status="blocked")
        store.todo(boss, "review", "[wait-ci] Running", status="blocked")
        store.todo(boss, "review", "External dependency", status="blocked")
        row = self.snapshot()["tasks"][0]
        self.assertEqual((row["decisions"], row["unread"]), (2, 1))
        store.todo(boss, "review", item=item["id"], status="done")
        self.assertEqual(self.snapshot()["tasks"][0]["decisions"], 1)
        store.todo(boss, "review", item=long["id"], status="done")
        row = self.snapshot()["tasks"][0]
        self.assertEqual((row["decisions"], row["unread"]), (0, 1))

    def test_a_report_is_rendered_again_once_when_it_no_longer_says_what_the_session_is(self):
        task = Task.create(self.home, "Left", 10, "left")
        task.data.update(session="autopilot-left", state="active")
        task.save()
        report = self.home.report(task.id)
        report.parent.mkdir()
        calls = []
        console = Console(self.home, self.runner, SKILL / "assets" / "console", calls.append)
        self.runner.on(["tmux"], Result(0, "0 autopilot-left $1\t/server"))
        console.overview()  # no report to read: one attempt, and no more while nothing changes
        console.overview()
        self.assertEqual(calls, ["left"])
        report.write_text('<div class="live" data-session="running">')
        console.overview()
        self.assertEqual(calls, ["left"])  # the report agrees
        self.runner.on(["tmux"], Result(1, "", "no server running on /server"))
        console.overview()
        console.detail(console.task("left"), {})
        self.assertEqual(calls, ["left", "left"])  # the session ended: once
        report.write_text('<div class="live" data-session="ended">')
        console.overview()
        self.assertEqual(calls, ["left", "left"])
        self.console.overview()  # a console without the means renders nothing
        self.assertEqual(report.read_text(), '<div class="live" data-session="ended">')

    def test_inline_report_version_and_embedding_policy(self):
        task = Task.create(self.home, "Inline", 10, "inline")
        report = self.home.report(task.id)
        report.parent.mkdir()
        report.write_text("one")
        version = self.snapshot()["tasks"][0]["report_version"]
        self.assertEqual(self.snapshot()["tasks"][0]["report_version"], version)
        report.write_text("another version")
        self.assertNotEqual(self.snapshot()["tasks"][0]["report_version"], version)
        policy = self.request("/")[1]["Content-Security-Policy"].split("; ")
        self.assertIn("frame-src 'self'", policy)
        self.assertIn("frame-ancestors 'none'", policy)
        body, headers = self.request("/reports/inline")
        empty, head = self.request("/reports/inline", method="HEAD")
        self.assertEqual(empty, b"")
        self.assertEqual(int(head["Content-Length"]), len(body))
        self.assertEqual(headers["Content-Security-Policy"], head["Content-Security-Policy"])
        self.assertEqual(set(head["Content-Security-Policy"].split("; ")), {
            "sandbox", "default-src 'none'", "style-src 'unsafe-inline'", "img-src data:",
            "base-uri 'none'", "form-action 'none'", f"frame-ancestors http://127.0.0.1:{self.server.server_port}"})
        self.request("/reports/inline", 403, "HEAD", {"Host": "untrusted"})
        report.write_bytes(b"")
        self.assertEqual(self.request("/reports/inline", method="HEAD")[1]["Content-Length"], "0")
        report.unlink()
        self.request("/reports/inline", 404, "HEAD")
        self.request("/terminal/inline", 405, "HEAD")

    def test_isolation_and_partial_records(self):
        task = Task.create(self.home, "Sample", 10, "sample")
        self.assertEqual(json.loads(self.request("/api/tasks/sample")[0])["events"], [])
        (task.dir / "ledger.jsonl").write_text(json.dumps(dict(kind="observation", at=5, data={"event": "quiet"})))
        task.journal.write_text("Checking")
        self.assertEqual(json.loads(self.request("/api/tasks/sample")[0])["journal"], ["Checking"])
        task.journal.unlink()
        for path in ["/api/tasks/../archive", "/api/tasks/%2e%2e", "/reports/sample/../task.json",
                     "/api/tasks/missing", "/reports/sample", "/api/tasks/retro", "/task.json"]:
            self.request(path, 404)
        self.request("/", 403, headers={"Host": "elsewhere.invalid"})
        self.request("/api/tasks", 403, method="POST")
        for path in ["/", "/console.js", "/console.css"]:
            self.assertTrue(self.request(path)[0])
        report = self.home.report(task.id)
        report.parent.mkdir()
        report.write_text("<script>alert(1)</script><p>token=example</p>")
        self.assertTrue(self.snapshot()["tasks"][0]["report"])
        body, headers = self.request("/reports/sample")
        self.assertNotIn(b"example", body)
        policy = headers["Content-Security-Policy"]
        self.assertIn("sandbox;", policy)
        self.assertIn("default-src 'none'", policy)
        self.assertNotIn("allow-scripts", policy)
        report.unlink()
        report.symlink_to(self.root / "external")
        (self.root / "external").write_text("outside")
        self.request("/reports/sample", 404)
        self.assertFalse(self.snapshot()["tasks"][0]["report"])
        task.journal.symlink_to(self.root / "external")
        (task.dir / "ledger.jsonl").write_text("broken")
        detail = json.loads(self.request("/api/tasks/sample")[0])
        self.assertEqual(len(detail["warnings"]), 2)
        self.assertEqual(detail["journal"], [])
        (self.home.supervisor / "alias").symlink_to(task.dir)
        bad = Task.create(self.home, "Bad", 12, "bad")
        (bad.dir / "task.json").write_text(json.dumps(dict(bad.data, id="different")))
        (self.home.supervisor / "corrupt").mkdir()
        (self.home.supervisor / "corrupt/task.json").write_text("[")
        self.request("/api/tasks/alias", 404)
        self.assertGreaterEqual(self.snapshot()["skipped"], 2)
        with self.assertRaisesRegex(RuntimeError, "not a readable record of task bad"):
            bad.save()  # a record of another task is never written over
        (bad.dir / "task.json").write_text(json.dumps(dict(bad.data, created="yesterday")))
        self.assertEqual(len(self.snapshot()["tasks"]), 1)
        (task.dir / "task.json").unlink()
        self.request("/api/tasks/sample", 404)

    def test_archived_history_without_restore(self):
        task = Task.create(self.home, "Archived", 10, "history")
        task.close("partial", 20)
        task.save()
        report = self.home.report(task.id)
        report.parent.mkdir()
        report.write_text("<p>Saved report</p>")
        ledger = task.dir / "ledger.jsonl"
        ledger.write_text(json.dumps(dict(at=12, kind="note", data={"text": "Progress"})))
        archive = self.console.archive
        archive.store(task.id, {})
        self.assertEqual(self.snapshot()["tasks"], [])
        self.assertIn(b"Saved report", self.request("/reports/history")[0])
        self.assertIn(b"Progress", self.request("/api/tasks/history")[0])
        self.assertFalse(ledger.exists())
        self.assertFalse(report.exists())
        archive.index.write_text("{")
        self.assertTrue(self.snapshot()["warning"])
        self.request("/reports/history", 404)

    def test_only_frozen_criteria_and_task_round_supervisor_reports_are_displayable(self):
        from autopilot.acceptance import frozen_bar
        from autopilot.console_context import acceptance
        from autopilot.messaging import Principal, INNER, SUPERVISOR
        task = Task.create(self.home, "Work", 10, "work")
        Task.create(self.home, "Other", 10, "other")
        task.data["rounds"] = [{"n": 1}]
        plan = dict(minimum="Check", comparison="Verify", deliverable="Output",
                    sources=[dict(kind="brief", reference="Brief", observation="secret=bad")],
                    criteria=["First", "Second", "secret=bad"])
        task.data["local_quality_plans"] = {"1": plan}
        task.data["quality_bars"] = {"1": frozen_bar({"contract": plan})[1]}
        store = self.console.messages
        boss = Principal(SUPERVISOR)
        for text in ("[acceptance:1:1] old", "[acceptance:1:1] latest", "[acceptance:1:2] secret=bad",
                     "[acceptance:2:1] future", "[acceptance:1:99] foreign", "[acceptance:1:x] malformed"):
            store.send(boss, "work", INNER, text)
        store.send(boss, "other", INNER, "[acceptance:1:1] unrelated")
        report = dict(status="met", evidence='Confirmed token="two hidden words"\nTests passed')
        store.send(boss, "work", INNER, "[acceptance:1:3] " + json.dumps(report))
        store.send(Principal(INNER, "work"), "work", SUPERVISOR, "[acceptance:1:1] untrusted")
        with store.connect() as db:
            items = acceptance(task, db, agent_message)["items"]
            self.assertEqual(items[0]["report"], "latest")
            self.assertEqual(items[1]["report"], "secret=[REDACTED]")
            self.assertEqual(items[2]["criterion"], "secret=[REDACTED]")
            self.assertEqual(json.loads(items[2]["report"]),
                             dict(status="met", evidence="Confirmed token=[REDACTED]\nTests passed"))
            plan["criteria"] = ["new"]
            self.assertIsNone(acceptance(task, db, agent_message))
            for criteria in (None, [], [None]):
                plan["criteria"] = criteria
                task.data["quality_bars"]["1"] = frozen_bar({"contract": plan})[1]
                self.assertIsNone(acceptance(task, db, agent_message))

    def test_live_preview_pages_by_revision_without_acknowledging_or_mixing_channels(self):
        from autopilot.messaging import Principal, INNER, SUPERVISOR, USER
        task = Task.create(self.home, "Live", 10, "live")
        Task.create(self.home, "Other", 10, "other")
        store = self.console.messages
        boss = Principal(SUPERVISOR)

        def preview(after):
            path = "/api/preview/live?after=" + str(after)
            return json.loads(self.request(path, headers={"X-Autopilot-Console": "1"})[0])

        self.assertEqual(preview(0)["messages"], [])
        mine = store.send(Principal(USER), task.id, SUPERVISOR, "Check #8")
        first = preview(0)
        self.assertEqual(first["messages"][0]["status"], "unread")
        store.receive(boss)
        store.send(boss, "other", USER, "Other task")
        store.send(boss, task.id, INNER, "Worker only")
        for i in range(54):
            store.send(boss, task.id, USER, "Reply " + str(i))
        second = preview(first["cursor"])
        third = preview(second["cursor"])
        rows = second["messages"] + third["messages"]
        self.assertEqual(len(second["messages"]), 50)
        self.assertEqual((rows[0]["id"], rows[0]["status"]), (mine["id"], "read"))
        self.assertEqual([r["content"] for r in rows[1:]], ["Reply " + str(i) for i in range(54)])
        self.assertTrue(all(r["status"] == "unread" for r in rows[1:]))
        self.assertEqual(preview(third["cursor"])["messages"], [])
        self.assertEqual(store.unread(USER)[task.id][0], 54)
        channel = json.loads(self.request("/api/channel/live?after=0", headers={"X-Autopilot-Console": "1"})[0])
        self.assertEqual([m["text"] for m in channel["messages"]], ["Worker only"])

    def test_dispatch_is_scoped_read_only_and_uses_only_valid_snapshots(self):
        from autopilot.messaging import Principal, INNER, SUPERVISOR, USER
        task = Task.create(self.home, "Queue", 10, "work")
        Task.create(self.home, "Other", 10, "other")
        path = "/api/dispatch/work"
        headers = {"X-Autopilot-Console": "1"}
        self.request(path, 403)
        self.request(path, 403, headers=dict(headers, Origin="https://elsewhere.invalid"))
        self.request(path + "?task=other", 404, headers=headers)
        self.request("/api/dispatch/missing", 404, headers=headers)

        def read():
            return json.loads(self.request(path, headers=headers)[0])
        self.assertIsNone(read()["phase"])
        task.data["repos"] = [{"slug": "owner/project"}]
        task.timeline.mark("wait-ci", 11, 1)
        task.data["obstacles"] = [
            dict(title="Blocked #55", cause="Waiting for review", resolved_at=None, sightings=[dict(status="blocked")]),
            dict(title="Old", cause="Done", resolved_at=3, sightings=[dict(status="blocked")])]
        task.save()
        self.assertIsNone(read()["queue"])
        store = self.console.messages
        boss, worker = Principal(SUPERVISOR), Principal(INNER, "work")
        store.todo(boss, "other", "unrelated #55")
        for i in range(24):
            store.todo(worker, "work", "Check #55")
        store.todo(worker, "work", "secret=bad")
        extra = store.todo(worker, "work", "Future")
        with store.connect(write=True) as db:
            db.execute("UPDATE todos SET status='future' WHERE id=?", (extra["id"],))
        store.send(boss, "work", USER, "Unread")
        store.send(boss, "work", INNER, "Assignment")
        before = store.history(boss, "work")
        self.request("/api/preview/work", 403)
        self.request("/api/preview/work?after=1&before=2", 404, headers=headers)
        self.assertEqual(json.loads(self.request("/api/preview/work?before=1", headers=headers)[0])["messages"], [])
        preview = json.loads(self.request("/api/preview/work", headers=headers)[0])
        self.assertEqual([m["content"] for m in preview["messages"]], ["Unread"])
        export = task.dir / "open.tsv"
        export.write_text("55\tReview\n56\tsecret=bad\n")
        root = self.home.root / "shared-supervisor"
        tracked, event = root / "tracked-prs/work", root / "pr-events/work"
        for file in (tracked, event):
            file.parent.mkdir(parents=True, exist_ok=True)
        url = "https://github.com/owner/project/pull/57"
        tracked.write_text(json.dumps({"url": url}))
        pr = dict(url=url, state="OPEN", merge_state="DRAFT", unresolved=1,
                  checks=dict(passing=2, pending=1, failing=0), error="secret=bad")

        def observe(name):
            event.write_text(json.dumps(dict(task=name, event="pr", pr=pr)))
            return read()["pr"]
        self.assertIsNone(observe("other"))
        self.assertEqual(observe("work")["topic"], "#57")
        facts = read()
        self.assertEqual(facts["phase"]["name"], "wait-ci")
        self.assertEqual(len(facts["todos"]), 25)
        self.assertEqual(facts["todos"][-1]["topics"], ["#55"])
        self.assertEqual(len(facts["blocks"]), 1)
        self.assertEqual(facts["blocks"][0]["reason"], "Waiting for review")
        self.assertEqual(facts["queue"]["issues"], {"55": "Review", "56": "secret=[REDACTED]"})
        self.assertEqual(facts["pr"]["checks"]["pending"], 1)
        self.assertNotIn("unrelated", str(facts))
        self.assertNotIn("secret=bad", str(facts))
        self.assertNotIn("Future", str(facts))
        pr["blockers"] = ["changes requested by a reviewer", "is a draft"]
        pr["merge_state"] = "BLOCKED"
        self.assertTrue(observe("work")["changes"])
        self.assertTrue(observe("work")["draft"])
        pr["state"] = "BAD"
        self.assertIsNone(observe("work"))
        export.write_text("1\tone\n1\ttwo")
        self.assertIsNone(read()["queue"])
        export.unlink()
        export.symlink_to(tracked)
        self.assertIsNone(read()["queue"])
        self.assertEqual(before, store.history(boss, "work"))
        def replace(file, limit):
            file.unlink()
            file.write_text("changed size")
            return b"payload"
        with mock.patch("autopilot.console_context.read_regular", side_effect=replace):
            from autopilot.console_context import snapshot
            with self.assertRaises(ValueError):
                snapshot(event)

    def test_summary_and_topic_history_do_not_acknowledge_either_channel(self):
        from autopilot.messaging import Principal, INNER, SUPERVISOR, USER
        from autopilot.shared_supervisor import session_name
        task = Task.create(self.home, "Queue", 10, "work")
        Task.create(self.home, "Other", 10, "other")
        task.data.update(shared_supervisor=True, repos=[{"slug": "owner/project"}])
        for at, phase in enumerate(("working", "quiet", "wait-ci", "blocked", "idle", "verify"), 11):
            task.timeline.mark(phase, at, 1, overlay=phase == "quiet")
        task.save()
        session = session_name(self.home.root.resolve() / "shared-supervisor")
        self.runner.on(["tmux"], Result(0, f"0 {session} $7\t/server"))
        self.assertEqual(next(row for row in self.snapshot()["tasks"] if row["id"] == "work")["supervisor"], "running")
        headers = {"X-Autopilot-Console": "1"}
        for path in ("/api/summary/work", "/api/topics/work"):
            self.request(path, 403)
            self.request(path, 403, headers=dict(headers, Origin="http://elsewhere.invalid"))
            self.request(path.replace("work", "missing"), 404, headers=headers)
        self.request("/api/summary/work?task=other", 404, headers=headers)
        store = self.console.messages
        boss, worker = Principal(SUPERVISOR), Principal(INNER, "work")
        store.send(boss, "other", USER, "#55 unrelated")
        store.todo(boss, "other", "#55 unrelated", status="done")
        extra = store.todo(worker, "work", "Unknown status")
        with store.connect(write=True) as db:
            db.execute("UPDATE todos SET status='future' WHERE id=?", (extra["id"],))
        todo = store.todo(worker, "work", "Review #55", status="blocked")
        store.send(boss, "work", INNER, "Review https://github.com/OWNER/project/issues/55 and #60")
        store.send(worker, "work", SUPERVISOR, f"todo #{todo['id']} verified #55")
        store.send(worker, "work", SUPERVISOR, "Private analysis #123")
        store.send(boss, "work", USER, "[topic:#55] [topic:release] Decision refers also to #999")
        store.send(Principal(USER), "work", SUPERVISOR, "Unrelated feedback")
        before = store.history(boss, "work")
        facts = json.loads(self.request("/api/summary/work", headers=headers)[0])
        self.assertEqual(facts["counts"]["blocked"], 1)
        self.assertEqual(facts["counts"]["done"], 0)
        self.assertNotIn("future", facts["counts"])
        self.assertEqual(set(facts["last"]), {"supervisor", "inner"})
        for key in ("execution", "ci", "blocked", "idle"):
            self.assertEqual(facts["time"][key], 1)
        self.assertEqual(facts["time"]["unknown"], facts["time"]["elapsed"] - 4)
        frame = json.loads(self.request("/api/topics/work", headers=headers)[0])
        self.assertEqual([row["topics"] for row in frame["messages"]],
                         [[], ["#55", "release"], [], [f"todo-{todo['id']}", "#55"], ["#55", "#60"]])
        self.assertEqual(frame["todos"][0]["topics"], [f"todo-{todo['id']}", "#55"])
        self.assertNotIn("Private", json.dumps(frame))
        self.assertEqual(before, store.history(boss, "work"))
        self.assertEqual(store.unread(USER)["work"][0], 1)
        self.assertEqual(json.loads(self.request("/api/messages/work", headers=headers)[0])["messages"][0]["topics"],
                         ["#55", "release"])
        origin = f"http://127.0.0.1:{self.server.server_port}"
        post = self.request("/api/messages/work", 201, "POST", {**headers, "Origin": origin,
                            "Content-Type": "application/json"}, '{"content":"[topic:release] OK"}')
        self.assertEqual(json.loads(post[0])["topics"], ["release"])

    def test_evidence_limits_and_ambiguous_references(self):
        from autopilot.console_context import timing, topics
        task = Task.create(self.home, "Queue", 10, "work")
        self.assertEqual(timing(task, 20), {"elapsed": 10, "unknown": 10})
        task.timeline.mark("working", 11, 1)
        task.timeline.mark("idle", 13, 2)
        task.close("partial", 15)
        self.assertEqual(timing(task, 30), {"elapsed": 5, "unknown": 5})
        task.data["marks"][0]["at"] = 99
        self.assertEqual(timing(task, 30)["unknown"], 5)
        self.assertEqual(topics(task, "See #12, #12 or todo #9"), ["#12", "todo-9"])
        task.data["repos"] = [{"slug": "a/b"}, {"slug": "x/y"}]
        self.assertEqual(topics(task, "#12 a/b#12 https://github.com/X/y/pull/12 https://other.org/#44"),
                         ["a/b#12", "x/y#12"])
        self.assertEqual(topics(task, "No identifier"), [])
        self.assertEqual(topics(task, "[topic:Build] [topic:a/b#12] #13"), ["build", "a/b#12"])

    def test_activity_is_scoped_read_only_and_independent_of_receipts(self):
        from autopilot.messaging import Principal, INNER, SUPERVISOR, USER
        task = Task.create(self.home, "Activity", 10, "work")
        Task.create(self.home, "Other", 10, "other")
        path = "/api/activity/work"
        headers = {"X-Autopilot-Console": "1"}
        self.request(path, 403)
        self.request(path, 403, headers=dict(headers, Origin="http://evil.invalid"))
        self.request(path, 403, headers=dict(headers, Host="elsewhere"))
        origin = f"http://127.0.0.1:{self.server.server_port}"
        self.request(path, 404, "POST", dict(headers, Origin=origin))
        for suffix in ("?before=0", "?after=-1", "?after=1&after=2", "?after=1&before=2", "?task=other"):
            self.request(path + suffix, 404, headers=headers)
        self.request("/api/activity/missing", 404, headers=headers)

        def read(query=""):
            return json.loads(self.request(path + query, headers=headers)[0])

        self.assertEqual(read()["messages"], [])
        store = self.console.messages
        supervisor, worker = Principal(SUPERVISOR), Principal(INNER, task.id)
        store.send(supervisor, "other", INNER, "Unrelated")
        store.send(supervisor, task.id, USER, "User reply")
        store.send(supervisor, task.id, INNER, "Check build")
        for i in range(30):
            store.send(worker, task.id, SUPERVISOR, f"Step {i}")
        store.todo(worker, task.id, "Investigate token=hidden", status="blocked")
        task.obstacles.sight("build", "blocked", 1, 11, title="Missing dependency")
        task.obstacles.resolve("build", 12)
        task.obstacles.items[0]["history"].append({"at": 13, "event": "unknown"})
        task.save()
        before = store.history(supervisor, task.id, limit=100)
        page = read()
        self.assertTrue(page["more"])
        self.assertEqual([item["status"] for item in page["obstacles"]], ["resolved", "blocked"])
        self.assertEqual(page["todos"][0]["text"], "Investigate token=[REDACTED]")
        self.assertEqual(len(page["messages"]), 30)
        latest, oldest = page["messages"][0], page["messages"][-1]
        self.assertEqual(latest["sender"], INNER)
        self.assertEqual(latest["text"], "Step 29")
        self.assertEqual(set(latest), {"sender", "receiver", "id", "text", "at", "topics"})
        older = read(f'?before={oldest["id"]}')
        self.assertFalse(older["more"])
        self.assertEqual([item["text"] for item in older["messages"]], ["Check build"])
        self.assertEqual(store.history(supervisor, task.id, limit=100), before)
        self.assertEqual(store.unread(USER)[task.id][0], 1)
        self.assertEqual(store.receive(worker)[0]["content"], "Check build")
        for text in ("Private reasoning", "$ cat log\noutput", "ghp_" + "a" * 30, "INFO raw log", "Fixed <build>"):
            store.send(supervisor, task.id, INNER, text)
        task.close("partial", 20)
        task.save()
        updates = read(f'?after={latest["id"]}')["messages"]
        self.assertEqual([item["text"] for item in updates],
                         ["Content withheld"] * 2 + ["[REDACTED:github-token]", "Content withheld", "Fixed <build>"])

    def test_localhost_console_and_conversation(self):
        Task.create(self.home, "Chat", 10, "chat")
        port = self.server.server_port
        host = f"localhost:{port}"
        ip = f"127.0.0.1:{port}"
        self.assertIn(b"Message to supervisor", self.request("/", headers={"Host": host})[0])
        path = "/api/messages/chat"
        headers = {"Host": host, "X-Autopilot-Console": "1", "Content-Type": "application/json"}
        self.request(path, headers=headers)
        self.request(path, 403, "POST", headers)
        self.request(path, 403, headers={"Host": host})
        for method in ("GET", "POST"):
            self.request(path, 403, method, dict(headers, Origin="http://" + ip))
            self.request(path, 403, method, dict(headers, Host=ip, Origin="http://" + host))
        headers["Origin"] = "http://" + host
        self.request(path, 201, "POST", headers, '{"content":"from localhost"}')
        frame = json.loads(self.request(path, headers=headers)[0])
        self.assertEqual(frame["messages"][0]["content"], "from localhost")

    def test_requires_one_exact_loopback_host(self):
        port = self.server.server_port
        for host in ("localhost", f"localhost:{port - 1}", f"localhost.example:{port}",
                     f"[::1]:{port}", f"localhost:{port}, 127.0.0.1:{port}"):
            self.request("/", 403, headers={"Host": host})
        for hosts in ([], ["localhost", "localhost"], ["localhost", "127.0.0.1"]):
            conn = HTTPConnection("127.0.0.1", port)
            try:
                conn.putrequest("GET", "/", skip_host=True)
                for host in hosts:
                    conn.putheader("Host", f"{host}:{port}")
                conn.endheaders()
                self.assertEqual(conn.getresponse().status, 403)
            finally:
                conn.close()

    def test_messages_are_scoped_and_reject_unrecognized_routes(self):
        from autopilot.messaging import Principal, INNER, SUPERVISOR
        task = Task.create(self.home, "Chat", 10, "chat")
        path = "/api/messages/chat"
        origin = f"http://127.0.0.1:{self.server.server_port}"
        headers = {"X-Autopilot-Console": "1", "Origin": origin, "Content-Type": "application/json"}
        self.request(path, 403)
        self.request(path, 403, method="POST", headers=dict(headers, Origin="http://evil.invalid"))
        self.request(path, 403, method="POST", headers=dict(headers, Host="elsewhere"))
        self.request(path, 400, method="POST", headers=headers, body="{}")
        self.request(path, 400, method="POST", headers=headers, body='{"content":"hello","receiver":"inner"}')
        self.request(path, 400, method="POST", headers={**headers, "Content-Type": "text/plain"}, body="hello")
        self.request(path, 400, method="POST", headers=headers, body="")
        self.request(path + "/stray", 404, method="POST", headers=headers, body='{"content":"hello"}')
        body, _ = self.request(path, 201, method="POST", headers=headers, body='{"content":"Hello supervisor"}')
        self.assertEqual(json.loads(body)["receiver"], SUPERVISOR)
        store = self.console.messages
        store.send(Principal(INNER, task.id), task.id, SUPERVISOR, "Private worker update")
        store.send(Principal(SUPERVISOR), task.id, "user", "Visible reply")
        self.assertEqual(self.snapshot()["tasks"][0]["unread"], 1)
        content, _ = self.request(path, headers=headers)
        frame = json.loads(content)
        self.assertEqual([item["content"] for item in frame["messages"]], ["Hello supervisor", "Visible reply"])
        self.assertEqual(frame["messages"][-1]["status"], "read")
        self.assertEqual(self.snapshot()["tasks"][0]["unread"], 0)
        store.receive(Principal(SUPERVISOR), task=task.id)
        content, _ = self.request(path + f"?after={frame['cursor']}", headers=headers)
        self.assertEqual(json.loads(content)["messages"][0]["status"], "read")
        for suffix in ("?unknown=1", "?before=2&before=3", "?after=invalid"):
            self.request(path + suffix, 404, headers=headers)
        for old in ("/terminal/chat", "/api/history/chat", "/vendor/xterm.js"):
            self.request(old, 404)
        self.assertIn(b"Message to supervisor", self.request("/")[0])
        task.close("partial", 20)
        task.save()
        self.assertEqual(self.snapshot()["tasks"][0]["status"], "closed")
        self.assertIn(b"Visible reply", self.request(path, headers=headers)[0])
        self.request(path, 400, method="POST", headers=headers, body='{"content":"late"}')

    def test_closed_worktrees_share_the_inactive_page_and_reach_deletion_without_a_user_chat(self):
        from autopilot.messaging import Principal, SUPERVISOR, USER
        self.runner.on(["tmux"], Result(0, "0 autopilot-live $2\t/server"))
        store = self.console.messages

        def closed(name, *, chat=False):
            task = Task.create(self.home, name, 1, name)
            path = self.home.worktree(name, "project")
            task.data["repos"].append(dict(path=str(path), branch="review", slug="local/project"))
            if chat:
                store.send(Principal(SUPERVISOR), name, USER, "reply")
            task.close("partial", 2)
            task.save()
            return path

        closed("both", chat=True).mkdir(parents=True)
        keep = closed("silent")
        keep.mkdir(parents=True)
        other = closed("other")
        other.mkdir(parents=True)
        closed("missing").with_name("extra").mkdir(parents=True)
        closed("link").parent.mkdir(parents=True)
        self.home.worktree("link", "project").symlink_to(keep, target_is_directory=True)
        with mock.patch("autopilot.task_worktrees.GitProof") as git, \
                mock.patch("autopilot.task_worktrees.require_unused") as unused:
            first = json.loads(self.request("/api/tasks?closed=1")[0])
            self.assertTrue(first["older"])
            self.assertEqual([row["projects"] for row in first["tasks"]], [["local/project"], ["local/project"]])
            for query in ("?closed=0", "?closed=10001", "?unexpected=2", "?closed=10&closed=11"):
                self.request("/api/tasks" + query, 404)
            self.assertEqual([(row["id"], row["unread"]) for row in first["tasks"]],
                             [("both", 1), ("other", 0)])
            self.assertCountEqual([row["id"] for row in self.snapshot()["tasks"]], ["both", "other", "silent"])
            git.assert_not_called()
            unused.assert_not_called()

            headers = {"X-Autopilot-Console": "1", "Origin": f"http://127.0.0.1:{self.server.server_port}"}
            preview = json.loads(self.request("/api/deletion/silent?check=worktrees", headers=headers)[0])
            self.assertEqual(preview["worktrees"][0]["path"], str(keep))
            git.return_value.inspect_worktree.assert_called_once_with(keep, expected_branch="review")

        # A deleted task can retain its checkout. Neither it nor a vanished checkout belongs here.
        self.console.deletion.confirm("silent", "silent", remove_worktrees=False)
        self.assertTrue(keep.is_dir())
        other.rmdir()
        self.assertEqual([row["id"] for row in self.snapshot()["tasks"]], ["both"])

    def test_deletion_preview_and_confirmation_are_separate_origin_checked_operations(self):
        from autopilot.messaging import Principal, SUPERVISOR, USER
        task = Task.create(self.home, "Finished", 10, "finished")
        task.data["session"] = "autopilot-finished"
        task.save()
        store = self.console.messages
        store.send(Principal(SUPERVISOR), task.id, USER, "Preserve unread until confirmation")
        self.runner.on(["tmux"], Result(0, "0 autopilot-live $2\t/server"))
        path = "/api/deletion/finished"
        origin = f"http://127.0.0.1:{self.server.server_port}"
        headers = {"X-Autopilot-Console": "1", "Origin": origin, "Content-Type": "application/json"}
        body = json.dumps({"confirmation": task.id, "remove_worktrees": False})
        self.request(path, 403)
        self.request(path + "?yes=1", 404, headers=headers)
        check = path + "?check=worktrees"
        self.request(check, 403)
        self.request(check, 403, headers=dict(headers, Origin="https://example.com"))
        self.request(check + "&force=1", 404, headers=headers)
        self.request(check, 404, "POST", headers, body)
        with mock.patch("autopilot.task_deletion.task_worktrees", return_value=[]) as probe:
            self.assertEqual(json.loads(self.request(check, headers=headers)[0])["task"], task.id)
            self.assertEqual(probe.call_args.kwargs, {"check": True})
        self.request(path, 403, "POST", dict(headers, Origin="https://example.com"), body)
        self.request(path, 403, "POST", {"Origin": origin}, body)
        self.request(path, 400, "POST", headers, "{")
        result = json.loads(self.request(path, headers=headers)[0])
        self.assertEqual((result["task"], result["worktrees"]), (task.id, []))
        for invalid in [None, {}, {"confirmation": "other", "remove_worktrees": True},
                        {"confirmation": task.id, "worktrees": None},
                        {"confirmation": task.id, "worktrees": [{}]},
                        {"confirmation": task.id, "worktrees": [], "remove_worktrees": False},
                        {"confirmation": task.id, "remove_worktrees": "false"},
                        {"confirmation": task.id, "remove_worktrees": False, "force": True}]:
            self.request(path, 409, "POST", headers, json.dumps(invalid))
        self.runner.on(["tmux"], Result(0, "0 autopilot-finished $2\t/server"))
        self.request(check, 409, headers=headers)
        self.request(path, 409, "POST", headers, body)
        self.assertEqual(store.unread(USER)[task.id][0], 1)
        self.runner.on(["tmux"], Result(0, "0 autopilot-live $2\t/server"))
        body = json.dumps({"confirmation": task.id, "worktrees": result["worktrees"]})
        result = json.loads(self.request(path, 200, "POST", headers, body)[0])
        self.assertTrue(result["deleted"])
        self.assertFalse(task.dir.exists())
        self.assertEqual(self.snapshot()["tasks"], [])
        self.request(path, 409, headers=headers)

    def test_deletion_requires_explicit_worktree_removal_to_discard_local_changes(self):
        task = Task.create(self.home, "Discard", 10, "discard")
        self.runner.on(["tmux"], Result(0, "0 autopilot-live $2\t/server"))
        path = "/api/deletion/discard"
        headers = {"X-Autopilot-Console": "1", "Origin": f"http://127.0.0.1:{self.server.server_port}",
                   "Content-Type": "application/json"}
        body = dict(confirmation=task.id, remove_worktrees=True, discard_local=True)
        with mock.patch("autopilot.task_deletion.task_worktrees", return_value=[]) as clean:
            for invalid in (dict(confirmation=task.id, discard_local=True), dict(body, force=True),
                            dict(confirmation=task.id, remove_worktrees=True, backup_ignored=True),
                            dict(body, confirmation="other"), dict(body, remove_worktrees=False),
                            dict(body, remove_worktrees=1),
                            dict(body, discard_local="true"), dict(body, discard_local=1),
                            dict(body, discard_local=None)):
                with self.subTest(body=invalid):
                    self.request(path, 409, "POST", headers, json.dumps(invalid))
            self.runner.on(["tmux"], Result(0, "0 autopilot-discard $2\t/server"))
            self.request(path, 409, "POST", headers, json.dumps(body))
            clean.assert_not_called()
            self.assertTrue(task.dir.exists())
            self.runner.on(["tmux"], Result(0, "0 autopilot-live $2\t/server"))
            result = json.loads(self.request(path, 200, "POST", headers, json.dumps(body))[0])
            self.assertTrue(result["deleted"])
            clean.assert_called_once_with(self.home, mock.ANY, remove=True, discard_local=True)
            self.assertEqual(clean.call_args.args[1].id, task.id)

            clean.reset_mock()
            Task.create(self.home, "Reviewed", 10, "reviewed")
            reviewed = json.dumps(dict(confirmation="reviewed", remove_worktrees=True, discard_local=False))
            self.request("/api/deletion/reviewed", 200, "POST", headers, reviewed)
            clean.assert_called_once_with(self.home, mock.ANY, remove=True, discard_local=False)

            # The original request still authorizes clean worktrees only.
            clean.reset_mock()
            Task.create(self.home, "Clean", 10, "clean")
            legacy = json.dumps(dict(confirmation="clean", remove_worktrees=True))
            self.request("/api/deletion/clean", 200, "POST", headers, legacy)
            clean.assert_called_once_with(self.home, mock.ANY, remove=True, discard_local=None)

    def test_monitoring_is_separate_from_finished_and_finite_work(self):
        from autopilot.messaging import Principal, SUPERVISOR
        task = Task.create(self.home, "Monitoring", 10, "monitor")
        for text, status in (("[ongoing] Monitor", "in_progress"), ("复核，并持续核对新问题", "in_progress"),
                             ("[topic:example/project#300] 持续跟进新问题", "in_progress"),
                             ("Continuous monitoring", "done"), ("Check one release", "in_progress")):
            self.console.messages.todo(Principal(SUPERVISOR), task.id, text, status=status)
        summary = self.console.summary(task.id, "")
        self.assertEqual((summary["counts"]["in_progress"], summary["ongoing"]), (4, 3))
        self.assertEqual(sum(t["ongoing"] for t in self.console.dispatch(task.id, "")["todos"]
                             if t["status"] == "in_progress"), 3)

    def test_regular_console_launch_uses_the_same_address_across_sessions(self):
        port = build_parser().parse_args(["serve"]).port
        self.assertEqual(port, 8765)
        guide = (SKILL / "references" / "supervision.md").read_text()
        self.assertIn("http://localhost:%d/" % port, guide)
        self.assertIn("`AP serve`", guide)
        self.assertNotIn("AP serve --port 0", guide)

    def test_direct_post_requires_live_support_without_breaking_task_messages(self):
        from autopilot.lock import locked
        from autopilot.messaging import DIRECT, USER, Principal
        shared = self.app().shared_supervisor
        self.console.direct_status = shared.direct_status
        self.console.wake = mock.Mock()
        self.runner.on(["tmux"], Result(0, f"0 {shared.session} $1\t/server"))
        task = Task.create(self.home, "Project", 12, "example")
        path = "/api/supervisor/messages"
        origin = f"http://127.0.0.1:{self.server.server_port}"
        headers = {"X-Autopilot-Console": "1", "Origin": origin, "Content-Type": "application/json"}
        data = '{"content":"Please set up a task.","request":"create-1"}'
        def blocked(capability, detail):
            frame = self.snapshot()["supervisor"]
            self.assertEqual((frame["state"], frame["direct_capability"]), ("legacy", capability))
            self.assertIn(detail, frame["detail"])
            response = self.request(path, 409, "POST", headers, data)[0]
            self.assertEqual(json.loads(response), {"error": frame["detail"], "direct_capability": capability})
            self.console.wake.assert_not_called()
            self.assertEqual(self.console.messages.history(Principal(USER), DIRECT), [])

        with locked(shared.root / "session.lock"):
            blocked("unavailable", "current supervisor session")
            with mock.patch.object(shared, "_held", side_effect=PermissionError("private path")):
                blocked("unverified", "Cannot verify")
            self.request("/api/messages/" + task.id, 201, "POST", headers, '{"content":"Task update"}')
            with locked(shared.root / "direct-session.lock"):
                self.assertEqual(self.snapshot()["supervisor"]["state"], "running")
                self.request(path, 201, "POST", headers, data)
                self.console.wake.assert_called_once_with()
            # A leftover capability file does not prove a later session supports chat.
            self.assertEqual(self.snapshot()["supervisor"]["state"], "legacy")
        self.assertEqual(len(self.console.messages.history(Principal(USER), DIRECT)), 1)
        self.assertEqual(len(self.console.messages.history(Principal(USER), task.id)), 1)

    def test_supervisor_conversation_without_any_task(self):
        from autopilot.messaging import DIRECT, SUPERVISOR, USER, Principal
        path = "/api/supervisor/messages"
        origin = f"http://127.0.0.1:{self.server.server_port}"
        headers = {"X-Autopilot-Console": "1", "Origin": origin, "Content-Type": "application/json"}
        frame = self.snapshot()
        self.assertEqual(frame["tasks"], [])
        self.assertEqual(frame["supervisor"], {"state": "unknown", "detail": "", "agent": "", "pending": False,
                                               "id": DIRECT, "unread": 0})
        shared = self.app().shared_supervisor
        self.console.direct_status = shared.direct_status
        self.console.wake = mock.Mock(side_effect=[None, OSError("cannot spawn"), None, None])
        self.runner.on(["tmux"], Result(1, "", "no server running on /server"))
        self.assertEqual(json.loads(self.request(path, headers=headers)[0])["messages"], [])
        # The same guards as a task conversation.
        self.request(path, 403)
        self.request(path, 403, "POST", dict(headers, Origin="http://evil.invalid"), '{"content":"hello"}')
        for body in ("{}", '{"content":"hello","receiver":"inner"}', '{"content":"hello","request":"short"}', "[]"):
            self.request(path, 400, "POST", headers, body)
        self.request(path + "/stray", 404, "POST", headers, '{"content":"hello"}')
        self.request(path + "?unknown=1", 404, headers=headers)
        self.console.wake.assert_not_called()
        first = json.dumps({"content": "Can we talk before any task exists?", "request": "retry-key-1"})
        sent = json.loads(self.request(path, 201, "POST", headers, first)[0])
        self.assertEqual((sent["task_id"], sent["receiver"], sent["tasks"]), (DIRECT, SUPERVISOR, []))
        self.assertNotIn("request", sent)
        # The same submission again, as after a lost answer, and with the supervisor failing to start.
        self.assertEqual(json.loads(self.request(path, 201, "POST", headers, first)[0])["id"], sent["id"])
        self.assertEqual(self.console.wake.call_count, 2)
        store = self.console.messages
        self.assertEqual(store.direct_state()["unread"], 1)
        frame = self.snapshot()
        self.assertEqual((frame["tasks"], frame["supervisor"]["state"], frame["supervisor"]["pending"]),
                         ([], "waiting", True))
        self.assertEqual(self.home.task_ids(), [])
        with store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM tasks").fetchone()[0], 0)
        # A task named like the conversation, and another: neither sees it, nor it them.
        named = Task.create(self.home, "Named supervisor", 10, "supervisor")
        other = Task.create(self.home, "Other", 11, "other")
        self.request("/api/messages/supervisor", 201, "POST", headers, '{"content":"inside the task"}')
        store.send(Principal(SUPERVISOR), other.id, USER, "task reply")
        store.receive(Principal(SUPERVISOR), task=DIRECT)
        store.send(Principal(SUPERVISOR), DIRECT, USER, "Created other; ghost-task and supervisors do not exist.")
        frame = self.snapshot()
        self.assertEqual(frame["supervisor"]["unread"], 1)
        self.assertEqual({row["id"]: row["unread"] for row in frame["tasks"]}, {"other": 1, "supervisor": 0})
        direct = json.loads(self.request(path, headers=headers)[0])
        self.assertEqual([(row["sender"], row["status"], row["tasks"]) for row in direct["messages"]],
                         [(USER, "read", []), (SUPERVISOR, "read", ["other"])])
        frame = self.snapshot()
        self.assertEqual(frame["supervisor"]["unread"], 0)
        self.assertEqual({row["id"]: row["unread"] for row in frame["tasks"]}, {"other": 1, "supervisor": 0})
        inside = json.loads(self.request("/api/messages/supervisor", headers=headers)[0])
        self.assertEqual([row["content"] for row in inside["messages"]], ["inside the task"])
        self.assertEqual(inside["messages"][0]["status"], "unread")  # the supervisor read only the direct one
        self.assertEqual(json.loads(self.request(path + f"?after={direct['cursor']}", headers=headers)[0])["messages"], [])
        # Closing every task leaves the conversation open for writing.
        for task in (named, other):
            task.close("achieved", 30)
            task.save()
        self.request(path, 201, "POST", headers, '{"content":"still here","priority":"high"}')
        self.assertEqual(len(json.loads(self.request(path, headers=headers)[0])["messages"]), 3)

    def test_serve_agent_selects_one_supervisor_and_reuses_it(self):
        with mock.patch("autopilot.cli.serve") as serve:
            for options in (("--agent", "devin"), ()):
                self.assertEqual(self.run_cli("serve", "--foreground", *options)[0], 0)
                self.assertEqual(self.app().shared_supervisor.agent, "devin")
            code, output = self.run_cli("serve", "--foreground", "--agent", "claude")
            self.assertEqual(code, 2)
            self.assertIn("already uses devin", output)
            self.assertEqual(self.app().shared_supervisor.agent, "devin")
            self.assertEqual(serve.call_count, 2)

    def test_serve_agent_preserves_a_saved_codex_thread_without_a_config(self):
        shared = self.app().shared_supervisor
        shared.root.mkdir(parents=True, exist_ok=True)
        record = {"id": "cc0cda61-4611-449d-b9fe-2c7dd1be672c", "initialized": True}
        shared.state.write_text(json.dumps(record))
        with mock.patch("autopilot.cli.serve") as serve:
            code, output = self.run_cli("serve", "--foreground", "--agent", "claude")
            self.assertEqual(code, 2)
            self.assertIn("already uses codex", output)
            serve.assert_not_called()
            self.assertEqual(self.run_cli("serve", "--foreground", "--agent", "codex")[0], 0)
            serve.assert_called_once()
        self.assertEqual(shared.thread(), record)
        self.assertFalse(shared.config.exists())

    def test_serve_lifecycle(self):
        with mock.patch.object(ThreadingHTTPServer, "serve_forever"):
            self.assertEqual(self.run_cli("serve", "--foreground", "--port", "0", "--agent", "claude")[0], 0)
        self.assertEqual(self.app().shared_supervisor.agent, "claude")
        self.assertEqual(self.run_cli("serve", "--foreground", "--port", "-1")[0], 2)
        code, message = self.run_cli("serve", "--foreground", "--port", str(self.server.server_port))
        self.assertEqual(code, 2)
        self.assertIn("in use", message.lower())
        for interrupt, options in [(None, []), (KeyboardInterrupt, ["--open"])]:
            with mock.patch.object(ThreadingHTTPServer, "serve_forever", side_effect=interrupt), \
                    mock.patch("webbrowser.open") as launch:
                code, output = self.run_cli("serve", "--foreground", "--port", "0", *options)
                self.assertEqual(code, 0)
                self.assertRegex(output, r"^http://127\.0\.0\.1:\d+/\n$")
                self.assertEqual(launch.called, bool(options))
