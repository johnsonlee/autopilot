"""The task report is kept current while the task runs.

No one runs `report` in these tests unless the test says so: every other command
that changes a task's records leaves `supervisor/<task>/reports/index.html` showing
the new state, without a ledger entry of its own, and a refresh that fails never
changes what the command did or how it ended.
"""
import json
import os
import unittest
from pathlib import Path
from unittest import mock

from tests.support import BUSY, DONE, IDLE
from tests import test_cli  # by module: a test class imported by name would run here a second time
from tests.test_cli import CliCase
from tests.test_compounding import make_skill

from autopilot.ledger import Ledger

RUNNING = "This task was running at this refresh: its session was alive."
OPEN = "This task is open. No session has been launched for it yet."
PENDING = "Not written yet. The supervisor adds this part as rounds are verified"


class LiveReportCase(CliCase):
    def html(self, task="t1"):
        return self.home.report(task).read_text(encoding="utf-8")

    def kinds(self, task="t1"):
        return [entry["kind"] for entry in Ledger(self.home.supervision(task), self.clock).entries()]

    def step(self, *argv, code=0):
        """One command a moment later: its output, and the report as it left it."""
        self.clock.now += 60
        got, out = self.run_cli(*argv)
        self.assertEqual(got, code, out)
        return out, self.html()


class EveryStateChangeTest(LiveReportCase):
    def test_the_report_exists_from_the_first_command_and_follows_every_change(self):
        out = self.new_task("--model", "fable")
        report = self.home.report("t1")
        self.assertIn("report: %s\n" % report, out)  # the path, to give to the user at the start
        html = self.html()
        for expected in ("<title>Demo · Evolution report</title>", OPEN, "In progress",
                         "Last refreshed 2027-01-15T08:00:00Z (UTC).", "<td>task</td>"):
            self.assertIn(expected, html)
        self.assertEqual(html.count(PENDING), 3)

        out, html = self.step("prompt", "t1", "--goal", "Do it", "--accept", "done")
        self.assertIn("<td>prompt</td>", html)
        out, html = self.step("launch", "t1", "--working", "esc to interrupt", "--attention", "Goal achieved",
                              "--", "claude")
        self.assertIn("<td>launch</td>", html)
        self.assertIn("<dd>autopilot-t1</dd>", html)
        self.assertIn("Last refreshed 2027-01-15T08:02:", html)
        self.assertIn(RUNNING, html)
        self.assertNotIn(OPEN, html)

        self.sim.screens = [IDLE, "pasted", BUSY]
        out, html = self.step("dispatch", "t1", "--label", "ENG-1")
        self.assertIn("<td>dispatch</td>", html)
        self.assertIn(">ENG-1</text>", html)  # the round on the flight track
        self.assertIn("1 round(s)", html)

        out, html = self.step("phase", "t1", "verify")
        self.assertIn("Verifying", html)
        out, html = self.step("obstacle", "t1", "slow-ci", "--status", "blocked", "--title", "Slow CI",
                              "--scope", "common", "--cause", "The queue is shared", "--cost", "90")
        for expected in ("Slow CI", "The queue is shared", "1m 30s lost", "1 blocked · 0 inefficient"):
            self.assertIn(expected, html)
        self.assertNotIn("No obstacles were recorded.", html)
        out, html = self.step("resolve", "t1", "slow-ci", "--how", "cached")
        self.assertIn("<td>resolve</td>", html)
        out, html = self.step("note", "t1", "CI", "is", "shared", "--kind", "decision")
        self.assertIn("text=CI is shared", html)
        out, html = self.step("lesson", "add", "slow-ci", "--title", "Cache deps", "--body", "Cache.",
                              "--task", "t1")
        self.assertIn("Lesson recorded for later tasks", html)
        self.sim.screens = [BUSY, BUSY + "\nstep", DONE]
        out, html = self.step("watch", "t1", "--timeout", "60", "--interval", "5")
        self.assertIn("<td>observation</td>", html)
        self.sim.screens = [BUSY]
        out, html = self.step("send", "t1", "keep", "going", "--now")
        self.assertIn("<td>send</td>", html)
        out, html = self.step("round", "t1", "achieved", "checked", "it", "--quality-review", self.quality_review("t1"))
        self.assertIn("outcome=achieved", html)
        self.assertEqual(out, "round: 1\noutcome: achieved\nobstacles avoided, by the lesson applied:\n")

        self.assertIn(RUNNING, html)
        out, html = self.step("stop", "t1", "--outcome", "achieved", "--quality-review", self.quality_review("t1"))
        self.assertIn("<td>stop</td>", html)
        self.assertIn("Ended", html)
        self.assertNotIn(RUNNING, html)
        self.assertNotIn("report:", out)
        # the closure's cross-task update read the report that `stop` had just rendered
        self.assertIn("unreconciled:\n  (none: every source cursor is current)", self.ok("retro", "status"))
        # a refresh is no event of the task: nothing but the commands is in the chain
        self.assertNotIn("report", self.kinds())
        self.assertIn("chain: intact", self.ok("ledger", "t1"))

    def test_a_command_that_changed_nothing_renders_nothing(self):
        self.launched()
        before = self.html()
        self.clock.now += 60
        for argv in (["status", "t1"], ["ledger", "t1"], ["phase", "t1", "verify"], ["resolve", "t1", "unknown"]):
            self.run_cli(*argv)
            self.assertEqual(self.html(), before, argv)
        self.assertEqual(self.run_cli("task", "new", "--title", "Again", "--id", "t1", "--agent", "claude"),
                         (2, "error: task t1 already exists\n"))
        self.assertEqual(self.html(), before)

    def test_a_refused_action_is_an_entry_and_shows(self):
        self.launched()
        code, out = self.run_cli("send", "t1", "hello")  # no --working: refused, and on record
        self.assertEqual(code, 2)
        self.assertNotIn("report:", out)
        self.assertIn("<td>refused</td>", self.html())

    def test_a_peek_moves_the_timeline_and_the_report_with_it(self):
        self.launched()
        before = self.html()
        self.clock.now += 60
        self.ok("peek", "t1")
        self.assertNotEqual(self.html(), before)
        self.assertNotIn("observation", self.kinds())


class PromotionTest(LiveReportCase):
    def test_a_promotion_shows_in_the_report_of_every_task_that_is_its_evidence(self):
        make_skill(self.clone)
        self.ok("lesson", "add", "plain", "--title", "Plain", "--body", "Run plain commands.")
        test_cli.CompoundingCliTest.avoided_in(self, "a", "b")
        test_cli.CompoundingCliTest.upstream(self, push="true")
        self.assertFalse(self.home.report("a").exists())  # made without the CLI: nothing rendered yet
        out = self.ok("playbook", "promote", "plain")
        self.assertNotIn("report:", out)
        for task in ("a", "b"):
            self.assertIn("Written back into the skill; it ships with the next release", self.html(task))
            self.assertEqual(self.kinds(task), ["promotion"])


class InterimAnalysisTest(LiveReportCase):
    def test_an_interim_analysis_is_shown_by_the_next_command(self):
        self.launched()
        self.assertEqual(self.html().count(PENDING), 3)
        (self.home.supervision("t1") / "analysis.json").write_text(json.dumps({
            "verdict": "running", "summary": "Round 1 is verified; round 2 is under way.",
            "plans": [{"title": "Cache the dependencies", "leverage": "high"}]}))
        out, html = self.step("note", "t1", "round 1 verified")
        for expected in ("Round 1 is verified; round 2 is under way.", "Cache the dependencies", RUNNING,
                         "In progress", "Interim: written by the supervisor while the task runs"):
            self.assertIn(expected, html)
        self.assertEqual(html.count(PENDING), 1)  # the attribution is still to come

    def test_the_languages_of_the_last_report_command_are_kept(self):
        self.new_task()
        self.assertNotIn('id="lang-zh"', self.html())
        self.ok("report", "t1", "--lang", "zh")
        self.assertEqual(self.kinds(), ["task", "report"])
        out, html = self.step("note", "t1", "still bilingual")
        self.assertIn('id="lang-zh"', html)
        self.assertIn("text=still bilingual", html)
        self.assertIn("该任务尚未关闭，也还没有为它启动过会话。", html)

    def test_a_locale_without_a_dictionary_does_not_stop_a_refresh(self):
        self.env["LANG"] = "fr_FR.UTF-8"
        self.new_task()
        self.assertIn(OPEN, self.html())
        self.env["LANG"] = "ja_JP.UTF-8"
        out, html = self.step("note", "t1", "now in two languages")
        self.assertIn('id="lang-ja"', html)


class FailedRefreshTest(LiveReportCase):
    def setUp(self):
        super().setUp()
        self.launched()
        self.before = self.html()
        self.entries = len(self.kinds())

    def noted(self, text, as_json=False):
        """A note whose refresh is expected to fail: the command still does all of its own work."""
        self.clock.now += 60
        code, out = self.run_cli(*(["--json"] if as_json else []), "note", "t1", text)
        self.entries += 1
        self.assertEqual((code, len(self.kinds()), self.kinds()[-1]), (0, self.entries, "note"), out)
        self.assertEqual(self.html(), self.before)  # the last report that rendered stays
        self.assertIn("chain: intact", self.ok("ledger", "t1"))
        return out

    def test_a_malformed_analysis_is_reported_and_changes_nothing_else(self):
        analysis = self.home.supervision("t1") / "analysis.json"
        analysis.write_text("{ not json")
        out = self.noted("one")
        self.assertRegex(out, r"^noted: #\d{5}\nreport: NOT refreshed \(\S+analysis\.json is not valid JSON ")
        self.assertIn("`autopilot report t1` says more", out)
        analysis.write_text(json.dumps({"verdict": "soon", "sumary": "typo"}))
        payload = json.loads(self.noted("two", as_json=True))
        self.assertRegex(payload["noted"], r"^#\d{5}$")
        self.assertIn("NOT refreshed (analysis.json needs fixing: unknown key 'sumary'; verdict must be one of",
                      payload["report"])
        analysis.write_text(json.dumps({"verdict": "running", "summary": "Fixed."}))
        out, html = self.step("note", "t1", "three")
        self.assertNotIn("report:", out)
        self.assertIn("Fixed.", html)
        self.assertIn("text=two", html)  # what happened meanwhile is all there

    @unittest.skipIf(os.geteuid() == 0, "root writes into a read-only directory")
    def test_an_unwritable_report_directory_is_reported_and_changes_nothing_else(self):
        reports = self.home.report("t1").parent
        os.chmod(reports, 0o500)
        self.addCleanup(os.chmod, reports, 0o700)
        out = self.noted("one")
        self.assertRegex(out, r"report: NOT refreshed \(\[Errno 13\] Permission denied: \S+\): %s still shows "
                              r"the task as it was before" % self.home.report("t1"))

    def test_a_stop_whose_refresh_fails_still_closes_the_task(self):
        (self.home.supervision("t1") / "analysis.json").write_text("[]")
        code, out = self.run_cli("stop", "t1", "--outcome", "partial")
        self.assertEqual(code, 0, out)
        self.assertIn("outcome: partial", out)
        self.assertIn("retro: refreshed all", out)
        self.assertIn("report: NOT refreshed (", out)
        self.assertIn("analysis.json must hold a JSON object", out)
        self.assertEqual(self.kinds()[-1], "stop")
        self.assertEqual(self.html(), self.before)

    def test_a_new_task_whose_first_report_fails_is_still_created(self):
        with mock.patch("autopilot.cli.Report.render", side_effect=RuntimeError("template broken")):
            code, out = self.run_cli("task", "new", "--title", "Two", "--id", "t2", "--agent", "claude")
        self.assertEqual(code, 0, out)
        self.assertIn("task: t2\n", out)
        self.assertIn("report: NOT refreshed (template broken)", out)
        self.assertFalse(self.home.report("t2").exists())
        self.assertEqual(self.kinds("t2"), ["task"])


class AtomicReplaceTest(LiveReportCase):
    def test_the_report_is_replaced_whole_by_one_rename(self):
        self.launched()
        report = self.home.report("t1")
        old = report.read_bytes()
        seen = []
        replace = os.replace

        def watched(source, target):
            if Path(target) == report:
                # at the only moment the file changes: the old one is whole, the new one is whole
                seen.append((Path(source).parent == report.parent, Path(source).name != report.name,
                             report.read_bytes() == old, Path(source).read_bytes()))
            return replace(source, target)

        with mock.patch("autopilot.archive.os.replace", side_effect=watched):
            self.clock.now += 60
            self.ok("note", "t1", "mid-run")
        self.assertEqual(len(seen), 1)
        beside, scratch, intact, written = seen[0]
        self.assertEqual((beside, scratch, intact), (True, True, True))
        self.assertTrue(written.startswith(b"<!doctype html>") and written.rstrip().endswith(b"</html>"))
        self.assertEqual(report.read_bytes(), written)
        self.assertEqual(sorted(path.name for path in report.parent.iterdir()), ["index.html"])

    def test_a_rename_that_fails_leaves_the_old_report_and_no_scratch_file(self):
        self.launched()
        report = self.home.report("t1")
        old = report.read_bytes()
        replace = os.replace

        def full_disk(source, target):
            # the ledger's head and task.json are put in place by a rename too: only the report's fails
            if Path(target) == report:
                raise OSError(28, "No space left on device")
            return replace(source, target)

        with mock.patch("autopilot.archive.os.replace", side_effect=full_disk):
            self.clock.now += 60
            code, out = self.run_cli("note", "t1", "mid-run")
        self.assertEqual(code, 0, out)
        self.assertIn("report: NOT refreshed ([Errno 28] No space left on device)", out)
        self.assertEqual(report.read_bytes(), old)
        self.assertEqual(sorted(path.name for path in report.parent.iterdir()), ["index.html"])
        self.assertEqual(self.kinds()[-1], "note")
