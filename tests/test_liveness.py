"""A task is shown as what it is now: running, session ended and not closed, or closed.

Whether a session is alive is asked of tmux each time; what it was last seen
doing is history, shown as last seen with its age.  `status`, the console's
data, the report's header and the preflight say the same thing, and looking
changes nothing: no session is stopped, no task closed, no ledger written.
"""
import json
from unittest import mock

from tests.support import BUSY, IDLE, SKILL, Case
from tests.test_cli import CliCase

from autopilot.console import Console
from autopilot.ledger import Ledger
from autopilot.liveness import CLOSED, NOT_LAUNCHED, ORDER, Standing, age
from autopilot.report import Report
from autopilot.runner import Result
from autopilot.task import Task
from autopilot.tmux import ENDED, GONE, KEPT, RUNNING, UNKNOWN, Census, census

CLOSE = "close it with `autopilot stop t1 --outcome achieved|partial|failed`"
RELAUNCH = ", or relaunch it with `autopilot launch t1 -- <cli> <arguments>`"
SEEN = "active, 2d 3h ago (2027-01-15T08:00:03Z)"
NO_TMUX = Result(127, "", "tmux: command not found")


class CensusTest(Case):
    def test_one_command_tells_running_kept_and_gone_sessions_by_their_exact_names(self):
        self.runner.on(["tmux", "list-panes"], Result(0, "0 autopilot-a $0\t/s/default\n1 autopilot-b $1\t/s/default\n"
                                                         "1 autopilot-a $0\t/s/default\n0 someone else $2\t/s/default\n"
                                                         "0 autopilot-a-2 $3\t/s/default\n"))
        found = census(self.runner)
        self.assertEqual((found.known, dict(found.panes), found.kept),
                         (True, {"autopilot-a": ("/s/default", "$0"), "autopilot-a-2": ("/s/default", "$3")},
                          frozenset(["autopilot-b"])))
        self.assertEqual([found.state(name) for name in ("autopilot-a", "autopilot-b", "autopilot-a-2",
                                                         "autopilot-a-3", "autopilot")],
                         [(RUNNING, ""), (ENDED, KEPT), (RUNNING, ""), (ENDED, GONE), (ENDED, GONE)])
        self.assertEqual(len(self.runner.argvs("tmux")), 1)  # however many sessions are asked about

    def test_no_server_means_no_session_and_that_is_known(self):
        # both as tmux 3.4 printed them: before a first session, and after the last one ended
        for said in ("error connecting to /private/tmp/tmux-501/default (No such file or directory)\n",
                     "no server running on /private/tmp/tmux-501/default\n"):
            self.runner.on(["tmux", "list-panes"], Result(1, "", said))
            found = census(self.runner)
            self.assertEqual((found.known, dict(found.panes), found.state("autopilot-a")), (True, {}, (ENDED, GONE)))

    def test_when_tmux_cannot_be_asked_nothing_is_called_alive_or_ended(self):
        for result, reason in ((NO_TMUX, "tmux: command not found"),
                               (Result(124, "", "tmux: timed out after 2.0s"), "tmux: timed out after 2.0s"),
                               (Result(1, "", "error connecting to /tmp/x (Permission denied)\nmore\n"),
                                "error connecting to /tmp/x (Permission denied)"),
                               (Result(1), "tmux exited 1")):
            self.runner.on(["tmux", "list-panes"], result)
            found = census(self.runner)
            self.assertEqual((found.known, found.state("autopilot-a")), (False, (UNKNOWN, reason)))


class StandingTest(Case):
    def test_an_age_is_said_in_its_two_largest_units(self):
        self.assertEqual([age(seconds) for seconds in (-5, 0, 59, 60, 3599, 3600, 86399, 86400, 183600)],
                         ["0s", "0s", "59s", "1m", "59m", "1h 00m", "23h 59m", "1d 0h", "2d 3h"])

    def test_words_for_every_standing(self):
        task = Task.create(self.home, "Demo", self.clock(), "t1")
        now, alive = self.clock() + 90, Census(True, {"autopilot-t1": ("/s", "$0")})
        fresh = Standing.of(task, alive, now)
        self.assertEqual((fresh.liveness, fresh.words, fresh.line, fresh.last_seen, fresh.next, fresh.seen_age),
                         (NOT_LAUNCHED, "not launched", "not launched", "", "", None))
        self.assertEqual(fresh.to_dict(), {"task": "t1", "status": "open", "liveness": "not launched",
                                           "standing": "not launched", "session": "", "detail": "", "next": "",
                                           "last_seen": None})
        task.data["session"] = "autopilot-t1"
        task.observe("quiet", self.clock())
        running = Standing.of(task, alive, now)
        self.assertEqual((running.words, running.line, running.next),
                         ("running", "running (last seen: quiet, 1m ago (2027-01-15T08:00:00Z))", ""))
        ended = Standing.of(task, Census(True, {}), now)
        self.assertEqual((ended.words, ended.line, ended.next),
                         ("session ended, not closed",
                          "SESSION ENDED, NOT CLOSED (last seen: quiet, 1m ago (2027-01-15T08:00:00Z))", CLOSE + RELAUNCH))
        kept = Standing.of(task, Census(True, {}, frozenset(["autopilot-t1"])), now)
        self.assertEqual(kept.next, CLOSE + " (`autopilot peek t1` still shows its last screen)")
        unknown = Standing.of(task, Census(False, {}, reason="tmux exited 1"), now)
        self.assertEqual((unknown.liveness, unknown.words, unknown.next),
                         (UNKNOWN, "session state unknown (tmux exited 1)", ""))
        self.assertEqual(unknown.to_dict()["last_seen"], {"state": "quiet", "at": self.clock(), "age_seconds": 90.0})
        task.close("achieved", now)
        closed = Standing.of(task, alive, now)
        self.assertEqual((closed.liveness, closed.words, closed.line, closed.last_seen, closed.seen),
                         (CLOSED, "closed, achieved", "achieved", "", ""))
        task.data["outcome"] = ""  # a record closed by hand
        bare = Standing.of(task, alive, now)
        self.assertEqual((bare.words, bare.line), ("closed, no outcome recorded", "no outcome recorded"))
        self.assertEqual(sorted(ORDER), sorted([RUNNING, ENDED, UNKNOWN, NOT_LAUNCHED, CLOSED]))

    def test_a_state_is_history_with_the_time_of_the_look_or_marked_as_having_none(self):
        task = Task.create(self.home, "Demo", self.clock(), "t1")
        self.assertEqual(task.last_seen(), ("", None))
        task.observe("quiet", 100.0, seen=160.0)  # still since 100, looked at 160
        self.assertEqual(task.last_seen(), ("quiet", 160.0))
        del task.data["state_at"]  # written before the time of a look was kept
        task.data["session"] = "autopilot-t1"
        self.assertEqual(Standing.of(task, Census(True, {}), 200.0).last_seen, "quiet (time not recorded)")
        task.data["last_observation"] = {"at": 150.0, "event": "peek"}
        self.assertEqual(task.last_seen(), ("quiet", 150.0))


class AbandonedCase(CliCase):
    """A task that was launched and worked on, whose session then went away without `stop`."""

    def setUp(self):
        super().setUp()
        self.launched()
        self.ok("prompt", "t1", "--goal", "Do it", "--accept", "done")
        self.sim.screens = [IDLE, "pasted", BUSY]
        self.ok("dispatch", "t1", "--label", "ENG-1")  # last seen: active
        self.clock.now += 2 * 86400 + 3 * 3600

    def html(self):
        return self.home.report("t1").read_text(encoding="utf-8")

    def records(self):
        """The task's own records, byte for byte: looking must leave them as they are."""
        folder = self.home.supervision("t1")
        return {name: (folder / name).read_bytes() for name in ("ledger.jsonl", "ledger.head", "task.json")}

    def live(self):
        return self.html().split('<div class="live"')[1].split("</div>")[0]


class StatusTest(AbandonedCase):
    def test_a_live_session_is_shown_as_running_with_what_was_last_seen(self):
        self.assertEqual(self.ok("status"), "tasks:\n  t1  open  running (last seen: %s)  Demo\n"
                         "summary: 1 running, 0 session ended and not closed, 0 session state unknown, "
                         "0 not launched, 0 closed\n" % SEEN)
        status = self.ok("status", "t1")
        for expected in ("status: open\n", "standing: running\n", "session: autopilot-t1 (running)\n",
                         "last_seen: %s\n" % SEEN, "phase: working\n"):
            self.assertIn(expected, status)
        for absent in ("next:", "last_phase", "\nstate:", "ended", "facts"):
            self.assertNotIn(absent, status)
        self.assertEqual(json.loads(self.ok("--json", "status", "t1"))["facts"], {
            "task": "t1", "status": "open", "liveness": "running", "standing": "running",
            "session": "autopilot-t1", "detail": "", "next": "",
            "last_seen": {"state": "active", "at": 1800000003.8, "age_seconds": 183600.0}})

    def test_a_session_that_is_gone_is_shown_as_ended_and_not_closed_never_as_active_or_running(self):
        before = self.records()
        self.sim.sessions.clear()  # killed outside autopilot: `stop` never ran
        listing = self.ok("status")
        self.assertEqual(listing, "tasks:\n  t1  open  SESSION ENDED, NOT CLOSED (last seen: %s)  Demo\n"
                         "summary: 0 running, 1 session ended and not closed, 0 session state unknown, "
                         "0 not launched, 0 closed\nended:\n  t1: %s%s\n" % (SEEN, CLOSE, RELAUNCH))
        status = self.ok("status", "t1")
        for expected in ("status: open\n", "standing: session ended, not closed\n",
                         "session: autopilot-t1 (ended: session gone)\n", "last_seen: %s\n" % SEEN,
                         "next: %s%s\n" % (CLOSE, RELAUNCH), "last_phase: working\n"):
            self.assertIn(expected, status)
        for absent in ("running", "alive", "\nstate:", "\nphase:"):
            self.assertNotIn(absent, status)
        facts = {"task": "t1", "status": "open", "liveness": "ended", "standing": "session ended, not closed",
                 "session": "autopilot-t1", "detail": "session gone", "next": CLOSE + RELAUNCH,
                 "last_seen": {"state": "active", "at": 1800000003.8, "age_seconds": 183600.0}}
        self.assertEqual(json.loads(self.ok("--json", "status", "t1"))["facts"], facts)
        payload = json.loads(self.ok("--json", "status"))
        self.assertEqual(payload["facts"], [dict(facts, title="Demo")])
        self.assertEqual(payload["ended"], ["t1: %s%s" % (CLOSE, RELAUNCH)])
        # nothing was stopped, closed or written to the ledger by looking
        self.assertEqual(self.records(), before)
        self.assertEqual(self.sim.sessions, {})
        self.assertEqual(self.runner.argvs("tmux", "kill-session"), [])

    def test_a_command_that_exited_with_its_screen_kept_is_ended_and_offers_only_to_close(self):
        self.sim.dead = 0
        status = self.ok("status", "t1")
        self.assertIn("session: autopilot-t1 (ended: command exited, last screen kept)\n", status)
        self.assertIn("next: %s (`autopilot peek t1` still shows its last screen)\n" % CLOSE, status)
        self.assertNotIn("relaunch", status)

    def test_when_tmux_cannot_say_the_display_says_unknown(self):
        before = self.records()
        self.runner.on(["tmux", "list-panes"], NO_TMUX)
        row = "t1  open  session state unknown (tmux: command not found) (last seen: %s)  Demo" % SEEN
        listing = self.ok("status")
        self.assertEqual(listing, "tasks:\n  %s\nsummary: 0 running, 0 session ended and not closed, 1 session state "
                         "unknown, 0 not launched, 0 closed\n" % row)
        status = self.ok("status", "t1")
        for expected in ("standing: session state unknown (tmux: command not found)\n",
                         "session: autopilot-t1 (unknown: tmux: command not found)\n", "last_seen: %s\n" % SEEN,
                         "last_phase: working\n"):
            self.assertIn(expected, status)
        for absent in ("running", "alive", "ended", "next:", "\nphase:"):
            self.assertNotIn(absent, status)
        self.assertEqual(json.loads(self.ok("--json", "status", "t1"))["facts"]["liveness"], "unknown")
        self.assertIn('data-session="unknown"><b>This task is open. Whether its session is alive could not be '
                      "determined at this refresh (tmux: command not found).</b>", self.html())
        self.assertEqual(self.records(), before)

    def test_tasks_of_every_standing_are_told_apart_in_one_listing(self):
        self.ok("task", "new", "--title", "Fresh", "--id", "t2", "--agent", "claude")
        self.ok("task", "new", "--title", "Left", "--id", "t3", "--agent", "claude")
        self.ok("launch", "t3", "--", "claude")
        self.ok("task", "new", "--title", "Done", "--id", "t4", "--agent", "claude")
        self.ok("launch", "t4", "--", "claude")
        self.ok("stop", "t4", "--outcome", "achieved", "--quality-review", self.quality_review("t4"))
        del self.sim.sessions["autopilot-t3"]
        self.assertEqual(self.ok("status").splitlines(), [
            "tasks:",
            "  t1  open  running (last seen: %s)  Demo" % SEEN,
            "  t2  open  not launched  Fresh",
            "  t3  open  SESSION ENDED, NOT CLOSED (last seen: quiet, 2s ago (2027-01-17T11:00:05Z))  Left",
            "  t4  closed  achieved  Done",
            "summary: 1 running, 1 session ended and not closed, 0 session state unknown, 1 not launched, 1 closed",
            "ended:",
            "  t3: close it with `autopilot stop t3 --outcome achieved|partial|failed`, or relaunch it with "
            "`autopilot launch t3 -- <cli> <arguments>`"])
        fresh = self.ok("status", "t2")
        self.assertIn("standing: not launched\nagent: claude (model CLI default, effort medium)\n"
                      "session: - (not launched)\nlast_phase: -\n", fresh)
        self.assertNotIn("last_seen", fresh)
        # one look at tmux for the whole listing, however many tasks it has
        self.runner.calls.clear()
        self.ok("status")
        self.assertEqual(len(self.runner.argvs("tmux")), 1)


class ReportAgreesTest(AbandonedCase):
    def test_a_look_renders_the_report_again_only_when_its_header_no_longer_says_what_is(self):
        self.assertIn(' data-session="running"><b>This task was running at this refresh', self.live())
        stale = self.html()
        self.ok("status")  # the session is alive, as the report says: nothing is rendered
        self.assertEqual(self.html(), stale)
        self.sim.sessions.clear()
        before = self.records()
        self.assertNotIn("report", self.ok("status", "t1").replace("report: %s" % self.home.report("t1"), ""))
        live = self.live()
        self.assertTrue(live.startswith(
            ' data-session="ended"><b>This task&#x27;s session has ended, but the task was never closed.</b>'
            "<span>Last seen working at 2027-01-15T08:00:03Z (UTC), 2d 3h before this refresh.</span>"
            "<span>Close it with <code>autopilot stop t1 --outcome achieved|partial|failed</code>.</span>"
            "<span>Or relaunch it with <code>autopilot launch t1 -- &lt;cli&gt; &lt;arguments&gt;</code>.</span>"
            "<span>Last refreshed 2027-01-17T11:00:03Z (UTC).</span>"), live)
        for absent in ("was running", "still running", "In progress"):
            self.assertNotIn(absent, self.html())
        self.assertIn("Session ended, not closed", self.html())
        # a refresh is no event of the task: the ledger and the task are byte for byte what they were
        self.assertEqual(self.records(), before)
        self.assertIn("chain: intact", self.ok("ledger", "t1"))
        agreed = self.html()
        self.clock.now += 3600
        for argv in (["status"], ["status", "t1"], ["doctor", "--agent", "claude"]):
            self.ok(*argv)
            self.assertEqual(self.html(), agreed, argv)
        self.assertEqual(self.records(), before)

    def test_the_listing_and_the_preflight_bring_a_stale_report_up_to_date_too(self):
        self.sim.sessions.clear()
        self.ok("status")
        self.assertEqual(Report.stated(self.html()), "ended")
        self.ok("launch", "t1", "--", "claude")  # relaunched: its report says running again
        self.assertEqual(Report.stated(self.html()), "running")
        self.sim.sessions.clear()
        self.ok("doctor", "--agent", "claude")
        self.assertEqual(Report.stated(self.html()), "ended")

    def test_a_report_that_is_missing_unreadable_or_cannot_be_rendered_never_fails_the_look(self):
        self.sim.sessions.clear()
        report = self.home.report("t1")
        report.unlink()
        self.assertNotIn("report_refresh", self.ok("status", "t1"))
        self.assertEqual(Report.stated(self.html()), "ended")
        report.write_bytes(b"\xff\xfe not text")
        self.assertNotIn("report_refresh", self.ok("status"))
        self.assertEqual(Report.stated(self.html()), "ended")
        self.ok("launch", "t1", "--", "claude")
        self.sim.sessions.clear()
        (self.home.supervision("t1") / "analysis.json").write_text("{ not json")
        for argv in (["status", "t1"], ["status"]):
            code, out = self.run_cli(*argv)
            self.assertEqual(code, 0, out)
            self.assertRegex(out, r"report_refresh: NOT refreshed \(\S+analysis\.json is not valid JSON ")
            self.assertIn("ENDED, NOT CLOSED" if len(argv) == 1 else "standing: session ended, not closed", out)
        self.assertEqual(Report.stated(self.html()), "running")  # the last report that rendered stays


class PreflightTest(AbandonedCase):
    def doctor(self):
        code, out = self.run_cli("doctor", "--agent", "claude")
        self.assertEqual(code, 0, out)  # an unclosed task is pointed out, and never fails the preflight
        return out

    def test_the_preflight_names_open_tasks_whose_session_has_ended(self):
        self.assertIn("ok       open tasks: 1, none with a session that ended unclosed\n", self.doctor())
        self.ok("task", "new", "--title", "Left", "--id", "t2", "--agent", "claude")
        self.ok("launch", "t2", "--", "claude")
        before = self.records()
        self.sim.sessions.clear()
        out = self.doctor()
        self.assertIn("UNCLOSED open tasks: 2 with a session that ended and never closed: t1 (last seen: %s); "
                      "t2 (last seen: quiet, " % SEEN, out)
        self.assertIn(" ago (2027-01-17T11:00:05Z)) -> close each one that is yours with `autopilot stop <task> "
                      "--outcome achieved|partial|failed`, or relaunch it; `autopilot status` says more\n", out)
        self.assertEqual(self.records(), before)
        self.runner.on(["tmux", "list-panes"], NO_TMUX)
        self.assertIn("UNKNOWN  open tasks: 2 whose session state is unknown (tmux: command not found) -> "
                      "`autopilot status` asks again\n", self.doctor())

    def test_closed_tasks_are_not_the_preflights_business(self):
        self.ok("stop", "t1", "--outcome", "achieved", "--quality-review", self.quality_review("t1"))
        self.assertNotIn("open tasks", self.doctor())


class ConsoleDataTest(AbandonedCase):
    def setUp(self):
        super().setUp()
        self.console = Console(self.home, self.runner, SKILL / "assets" / "console", self.app().refresh_report)
        patcher = mock.patch("autopilot.console.time.time", self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def get(self, path):
        return json.loads(self.console.route(path)[1])

    def test_the_console_says_what_status_says_and_changes_nothing(self):
        row = self.get("/api/tasks")["tasks"][0]
        self.assertEqual((row["liveness"], row["standing"], row["session"], row["next"]),
                         ("running", "running", "autopilot-t1", ""))
        self.assertEqual(row["last_seen"], {"state": "active", "at": 1800000003.8, "age_seconds": 183600.0})
        before = self.records()
        self.sim.sessions.clear()
        row = self.get("/api/tasks")["tasks"][0]
        facts = json.loads(self.ok("--json", "status", "t1"))["facts"]
        self.assertEqual({key: row[key] for key in facts if key != "session"},
                         {key: value for key, value in facts.items() if key != "session"})
        self.assertEqual((row["liveness"], row["standing"], row["session"], row["attention"]),
                         ("ended", "session ended, not closed", "", False))
        self.assertEqual(row["next"], CLOSE + RELAUNCH)
        view = self.get("/api/tasks/t1")
        self.assertEqual({key: view[key] for key in facts}, facts)
        # the report the console serves was rendered again for what was found
        served = self.console.route("/reports/t1")[1].decode()
        self.assertEqual(Report.stated(served), "ended")
        self.assertIn("has ended, but the task was never closed.", served)
        self.assertNotIn("was running", served)
        self.assertEqual(self.records(), before)
        self.assertEqual(self.runner.argvs("tmux", "kill-session"), [])
        self.assertNotIn("report", [entry["kind"] for entry in Ledger(self.home.supervision("t1"), self.clock).entries()])

    def test_a_closed_task_shows_its_outcome_and_no_execution_state(self):
        self.sim.screens = [BUSY]
        self.ok("peek", "t1", "--record")
        self.assertEqual(self.get("/api/tasks/t1")["observed"]["event"], "peek")
        self.ok("stop", "t1", "--outcome", "partial")
        view = self.get("/api/tasks/t1")
        self.assertEqual((view["status"], view["liveness"], view["standing"], view["outcome"], view["observed"]),
                         ("closed", "closed", "closed, partial", "partial", None))
        for absent in ("last_seen", "session", "next", "detail"):
            self.assertNotIn(absent, view)
        self.assertEqual(self.get("/api/tasks")["tasks"], [])
