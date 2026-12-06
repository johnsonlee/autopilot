import json
import re

from tests.support import SKILL, Case

from autopilot import charts
from autopilot.ledger import Ledger
from autopilot.playbook import Entry, LessonBook, Playbook
from autopilot.report import Analysis, Locales, Report, Words, local_language
from autopilot.runner import Result
from autopilot.task import AVOIDED, BLOCKED, INEFFICIENT, Task
from autopilot.tmux import Census

LOCALES = SKILL / "assets" / "locales"
ASSETS = SKILL / "assets" / "report"


class ChartsTest(Case):
    def test_durations_and_numbers(self):
        self.assertEqual([charts.duration(s) for s in (0, 59.4, 60, 3599, 3600, 7325)],
                         ["0s", "59s", "1m 00s", "59m 59s", "1h 00m", "2h 02m"])
        self.assertEqual([charts.number(v) for v in (2.0, 2.5, 10.0)], ["2", "2.5", "10"])
        self.assertEqual([charts.time_unit(s) for s in (30, 600, 7200)], [(1.0, "s"), (60.0, "min"), (3600.0, "h")])

    def test_ticks_are_round_and_cover_the_maximum(self):
        self.assertEqual(charts.nice_ticks(0), [0.0, 1.0])
        self.assertEqual(charts.nice_ticks(2), [0.0, 1.0, 2.0])
        self.assertEqual(charts.nice_ticks(7), [0.0, 2.0, 4.0, 6.0, 8.0])
        self.assertEqual(charts.nice_ticks(95), [0.0, 50.0, 100.0])
        self.assertEqual(charts.nice_ticks(400)[-1], 400.0)

    def test_stacked_bars(self):
        svg = charts.stacked_bars([("R1", [(1, "working", 120.0), (2, "waiting", 0.0)]),
                                   ("R<2>", [(1, "working", 30.0), (2, "waiting", 30.0)])])
        self.assertEqual(svg.count('class="seg'), 3)
        self.assertIn("R1 · working · 2m 00s (100%)", svg)
        self.assertIn("R&lt;2&gt;", svg)
        self.assertIn(">1m 00s</text>", svg)
        self.assertTrue(charts.stacked_bars([]).startswith("<svg"))

    def test_burn_down_by_round_and_by_time(self):
        rounds = charts.burn_down([(1.0, 3), (2.0, 1), (3.0, 0)], [(1.0, "R1"), (2.0, "R2"), (3.0, "R3")],
                                  False, "Open")
        self.assertEqual(rounds.count("<circle"), 3)
        self.assertIn(">R3</text>", rounds)
        steps = charts.burn_down([(0.0, 0), (1.0, 1), (2.0, 0), (3.0, 0)], [(0.0, "0"), (3.0, "3")], True, "Open")
        self.assertEqual(steps.count("<circle"), 2)
        self.assertIn("Open: 0", steps)
        flat = charts.burn_down([(0.0, 0), (0.0, 0)], [(0.0, "0")], True, "Open")
        self.assertIn("<path", flat)

    def test_flight_track(self):
        svg = charts.flight_track(
            [(0, 60, 1, "working"), (60, 60, 2, "waiting"), (60, 200, 1, "working")],
            [(0, "R1"), (200, "R2")],
            [(10, "blocked", "A<b>"), (70, "inefficient", "B"), (199, "avoided", "C")], 200)
        self.assertEqual(svg.count('class="seg'), 2)
        for shape in ("m-blocked", "m-inefficient", "m-avoided", "A&lt;b&gt;", ">R2</text>"):
            self.assertIn(shape, svg)
        self.assertIn('text-anchor="end"', charts.flight_track([], [], [], 240))
        self.assertIn("0 s", charts.flight_track([], [], [], 0))


class WordsTest(Case):
    def words(self, *codes):
        locales = Locales(LOCALES, self.root / "extra")
        return Words([(code, locales.load(code)) for code in codes])

    def test_every_locale_has_every_key(self):
        locales = Locales(LOCALES)
        english = locales.load("en")
        self.assertIn("en", locales.available())
        for code in locales.available():
            strings = locales.load(code)
            self.assertEqual(sorted(strings), sorted(english), code)
            for key, text in english.items():
                self.assertEqual(sorted(re.findall(r"{(\w+)}", text)),
                                 sorted(re.findall(r"{(\w+)}", strings[key])), "%s %s" % (code, key))

    def test_supervisor_locales_extend_the_bundled_ones(self):
        extra = self.root / "extra"
        extra.mkdir()
        (extra / "xx.json").write_text(json.dumps({"_name": "Xx", "title": "Rapport"}))
        (extra / "en.json").write_text(json.dumps({"title": "Run report"}))
        locales = Locales(LOCALES, extra)
        self.assertIn("xx", locales.available())
        self.assertEqual(locales.load("en")["title"], "Run report")
        self.assertIsNone(locales.load("nope"))
        words = Words([("en", locales.load("en")), ("xx", locales.load("xx"))])
        self.assertEqual(words.t("title"), '<span data-l="en">Run report</span><span data-l="xx">Rapport</span>')
        self.assertEqual(words.t("s1.title"), "Executive summary")
        self.assertEqual(words.t("no.such.key"), "no.such.key")

    def test_single_language_needs_no_switch(self):
        words = self.words("en")
        self.assertEqual((words.language_css(), words.language_switch()), ("", ""))
        self.assertEqual(words.t("kpi.duration.detail", rounds=2), "2 round(s)")
        self.assertEqual(words.say({"zh": "只有中文"}), "只有中文")
        self.assertEqual(words.say(None), "")

    def test_two_languages_render_both_and_switch_in_css(self):
        words = self.words("en", "zh")
        self.assertEqual(words.t("theme.dark"), '<span data-l="en">Dark</span><span data-l="zh">深色</span>')
        self.assertEqual(words.say("x<y `a&b`"), "x&lt;y <code>a&amp;b</code>")
        self.assertEqual(words.say({"en": "Hi", "zh": "你好"}),
                         '<span data-l="en">Hi</span><span data-l="zh">你好</span>')
        self.assertEqual(words.say({"en": "Only"}), "Only")
        self.assertEqual(words.prose({"en": "One.\n\nTwo.", "zh": "一。"}),
                         '<div data-l="en"><p>One.</p><p>Two.</p></div><div data-l="zh"><p>一。</p></div>')
        self.assertIn(':root:has(#lang-zh:checked) [data-l]:not([data-l="zh"]) { display: none; }',
                      words.language_css())
        self.assertIn('id="lang-en" checked>English', words.language_switch())
        self.assertIn('id="lang-zh">中文', words.language_switch())
        self.assertEqual(words.phase("verify"), '<span data-l="en">Verifying</span><span data-l="zh">验证</span>')
        self.assertEqual(words.phase("ci <wait>"), "ci &lt;wait&gt;")

    def test_local_language(self):
        self.assertEqual(local_language({"LANG": "zh_CN.UTF-8"}, self.runner), "zh")
        self.assertEqual(local_language({"LC_ALL": "C", "LC_MESSAGES": "ja-JP"}, self.runner), "ja")
        self.runner.on(["defaults"], Result(0, '(\n    "ko-KR",\n    "en-US"\n)\n'))
        self.assertEqual(local_language({"LANG": "POSIX"}, self.runner), "ko")
        self.runner.on(["defaults"], Result(1))
        self.assertEqual(local_language({}, self.runner), "en")
        self.runner.on(["defaults"], Result(0, "()"))
        self.assertEqual(local_language({}, self.runner), "en")


class AnalysisTest(Case):
    def test_missing_file_is_an_empty_analysis(self):
        analysis = Analysis.load(self.root / "analysis.json")
        self.assertEqual((analysis.data, analysis.plans, analysis.problems(["en"])), ({}, [], []))

    def test_plans_rank_by_leverage(self):
        analysis = Analysis({"plans": [{"title": "c", "leverage": "low"}, {"title": "a", "leverage": "high"},
                                       {"title": "?", "leverage": "x"}, "junk", {"title": "b", "leverage": "medium"}]})
        self.assertEqual([plan["title"] for plan in analysis.plans], ["a", "b", "c", "?"])

    def test_problems_name_every_defect(self):
        path = self.root / "analysis.json"
        path.write_text(json.dumps({
            "summary": {"en": "ok"}, "attribution": 5, "verdict": "great", "extra": 1,
            "obstacles": {"k": {"title": {"zh": "标题"}, "cause": "plain"}},
            "plans": [{"title": "", "leverage": "huge", "status": "done"}, {"title": "fine", "leverage": "low"}],
            "compounded": "nope"}))
        problems = Analysis.load(path).problems(["en", "zh"])
        self.assertEqual(problems, [
            "unknown key 'extra'", "summary has no 'zh' text", "attribution must be text or {language: text}",
            "obstacles.k.title has no 'en' text", "verdict must be one of achieved, partial, failed, running",
            "plans[0].title is required", "plans[0].leverage must be one of high, medium, low",
            "plans[0].status must be one of proposed, trial, validated, promoted",
            "compounded must be a list of objects"])
        self.assertEqual(Analysis({"obstacles": ["x"]}).problems(["en"]),
                         ["obstacles must map an obstacle key to {title, cause}"])
        self.assertEqual(Analysis({"obstacles": {"k": "x"}, "plans": ["x"]}).problems(["en"]),
                         ["obstacles must map an obstacle key to {title, cause}", "plans must be a list of objects"])

    def test_a_complete_analysis_has_no_problems(self):
        analysis = Analysis({"summary": "s", "verdict": "achieved", "plans": [{"title": "t", "leverage": "low"}],
                             "compounded": [{"title": {"en": "t", "zh": "题"}, "detail": "d"}]})
        self.assertEqual(analysis.problems(["en", "zh"]), [])

    def test_obstacle_text_prefers_the_translation(self):
        analysis = Analysis({"obstacles": {"k": {"title": {"en": "T"}}}})
        item = {"key": "k", "title": "raw", "cause": "why"}
        self.assertEqual((analysis.obstacle(item, "title"), analysis.obstacle(item, "cause")), ({"en": "T"}, "why"))


class ReportTest(Case):
    def build(self, task, analysis=None, codes=("en",), chain=(), census=Census(True, {})):
        locales = Locales(LOCALES)
        ledger = Ledger(task.dir, self.clock)
        report = Report(task, ledger.entries(), list(chain), Analysis(analysis or {}),
                        Words([(code, locales.load(code)) for code in codes]),
                        LessonBook(self.home), Playbook(self.root / "skill-playbook"), "0.1.0", self.clock(),
                        census)
        return report.render((ASSETS / "template.html").read_text(), (ASSETS / "report.css").read_text())

    def test_empty_single_round_report(self):
        task = Task.create(self.home, "Quiet <task>", self.clock(), "quiet")
        html = self.build(task)
        self.assertIn("<title>Quiet &lt;task&gt; · Evolution report</title>", html)
        for expected in ("In progress", "No obstacles were recorded.", "Nothing has compounded in this task yet.",
                         "hash chain intact", "Obstacle burn-down", "theme-auto"):
            self.assertTrue(expected in html, expected)
        for absent in ("Time per round", 'name="lang"', 'class="track"', "$version"):
            self.assertFalse(absent in html, absent)
        # One inline script, which only remembers language and theme (tests/test_report_prefs.py).
        self.assertEqual((html.count("<script>"), html.count("<script")), (1, 1))

    PENDING = "Not written yet. The supervisor adds this part as rounds are verified"
    INTERIM = "Interim: written by the supervisor while the task runs"

    def test_a_running_task_without_an_analysis_says_so_and_states_no_finding(self):
        task = Task.create(self.home, "Long run", self.clock(), "long")
        html = self.build(task)
        # never launched: open, and not called running
        self.assertIn('<div class="live" data-session="not launched"><b>This task is open. No session has been '
                      'launched for it yet.</b><span>Last refreshed 2027-01-15T08:00:00Z (UTC).</span>', html)
        self.assertNotIn("running", html.split('class="live"')[1].split("</div>")[0])
        # sections 1, 3 and 4 are the supervisor's: each says it is not written, none states a finding
        self.assertEqual(html.count(self.PENDING), 3)
        for finding in ("No compounding plan has been proposed yet.",
                        "The supervisor has not written this part yet.", self.INTERIM):
            self.assertNotIn(finding, html)

    def test_a_running_task_shows_its_interim_analysis_marked_as_interim(self):
        task = Task.create(self.home, "Long run", self.clock(), "long")
        html = self.build(task, {"verdict": "running", "summary": "Round 1 is verified.",
                                 "attribution": "The queue is shared.",
                                 "plans": [{"title": "Cache", "leverage": "high"}]})
        for expected in ("In progress", "This task is open.", "Round 1 is verified.",
                         "The queue is shared.", "Cache"):
            self.assertIn(expected, html)
        self.assertEqual((html.count(self.INTERIM), html.count(self.PENDING)), (3, 0))
        # an analysis that proposes no plan says so itself; the parts it lacks are still unwritten
        partial = self.build(task, {"verdict": "running", "summary": "Round 1 is verified."})
        self.assertIn("No compounding plan has been proposed yet.", partial)
        self.assertEqual((partial.count(self.INTERIM), partial.count(self.PENDING)), (1, 1))

    def test_a_closed_task_is_not_called_running_and_keeps_its_wording(self):
        task = Task.create(self.home, "Done", self.clock(), "done")
        task.close("achieved", self.clock())
        html = self.build(task)
        for expected in ("No compounding plan has been proposed yet.",
                         "The supervisor has not written this part yet."):
            self.assertIn(expected, html)
        for absent in ('class="live"', self.PENDING, self.INTERIM):
            self.assertNotIn(absent, html)
        closed = self.build(task, {"summary": "Went well.", "plans": [{"title": "Cache", "leverage": "low"}]})
        self.assertNotIn(self.INTERIM, closed)

    def test_an_analysis_that_is_not_a_json_object_is_refused_by_name(self):
        path = self.root / "analysis.json"
        path.write_text("{ not json")
        with self.assertRaisesRegex(ValueError, r"analysis\.json is not valid JSON \("):
            Analysis.load(path)
        path.write_text("[1]")
        with self.assertRaisesRegex(ValueError, r"analysis\.json must hold a JSON object"):
            Analysis.load(path)

    def task_with_history(self, rounds=2):
        task = Task.create(self.home, "Ship the fix", self.clock(), "ship")
        task.data.update(agent="claude", model="fable", effort="medium", session="autopilot-ship")
        ledger = Ledger(task.dir, self.clock)
        task.start_round("ENG-1", self.clock())
        self.clock.now += 100
        task.obstacles.sight("slow-ci", BLOCKED, 1, self.clock(), title="Slow CI", scope="common",
                             cause="Queue", cost=90)
        task.obstacles.sight("typo", INEFFICIENT, 1, self.clock(), title="Typo loop")
        task.timeline.observe("quiet", self.clock(), 1)
        ledger.append("send", {"text": "hint"})
        ledger.append("lesson", {"key": "slow-ci", "title": "Cache deps"})
        ledger.append("promotion", {"key": "old", "version": "0.2.0"})
        ledger.append("promotion", {"key": "older"})
        self.clock.now += 100
        if rounds > 1:
            task.start_round("ENG-2", self.clock())
            task.timeline.mark("verify", self.clock() + 10, 2)
            task.obstacles.sight("slow-ci", AVOIDED, 2, self.clock() + 20)
            task.obstacles.sight("unknown-lesson", AVOIDED, 2, self.clock() + 30, title="Raw title")
            self.clock.now += 400
        task.obstacles.resolve("typo", self.clock())
        task.save()
        return task

    def test_multi_round_bilingual_report(self):
        task = self.task_with_history()
        task.close("achieved", self.clock())
        task.save()
        LessonBook(self.home).candidates.put(Entry(id="slow-ci", title="Cache deps", tags=["always"], body="b"))
        analysis = {
            "verdict": "achieved", "summary": {"en": "Went well.", "zh": "很顺利。"},
            "attribution": {"en": "CI is shared.", "zh": "CI 是共享的。"},
            "obstacles": {"slow-ci": {"title": {"en": "Slow CI", "zh": "CI 很慢"}}},
            "plans": [{"title": "Later", "leverage": "low", "status": "mystery"},
                      {"title": {"en": "Cache", "zh": "缓存"}, "detail": "d", "leverage": "high",
                       "status": "trial", "obstacles": ["slow-ci"]},
                      {"title": "Odd", "leverage": "weird"}],
            "compounded": [{"title": "Reused script", "detail": "saved 2m", "evidence": "#00003"}, {"title": "Bare"}]}
        html = self.build(task, analysis, codes=("en", "zh"))
        for expected in ('<span data-l="zh">目标达成</span>', '<table class="matrix">', "<th>ENG-1</th>",
                         'data-l="zh">CI 很慢', "Time per round", "Obstacles hit in each round",
                         '<span data-l="en">Seen in ENG-1, ENG-2</span>', "Addresses", "slow-ci · #00002",
                         "Written back into the skill; it ships with the next release", "older · #",
                         "Reused script", "#00003",
                         'class="chip st-clear"', "Flight track", 'id="lang-zh"', "Ended", "mystery",
                         "Cache deps", "Raw title", "On trial", "m-avoided", "Verifying", 'class="track"'):
            self.assertTrue(expected in html, expected)
        self.assertLess(html.index("Cache</span>"), html.index("Later"))
        self.assertEqual(html.count('<b class="on">'), 3 + 1)

    def test_single_round_list_and_broken_chain(self):
        task = self.task_with_history(rounds=1)
        html = self.build(task, {"plans": []}, chain=["entry 2: content does not match its hash"], census=self.ALIVE)
        for expected in ('<ul class="rows">', "1m 30s lost", "hash chain broken", "entry 2: content does not match",
                         "Obstacles still open, by minutes since the start", "In progress"):
            self.assertTrue(expected in html, expected)
        self.assertFalse("Time per round" in html)
        task.close("failed", self.clock())
        self.assertTrue("Partly achieved" in self.build(task))

    ALIVE = Census(True, {"autopilot-ship": ("/sim/default", "$0")})
    SEEN = "<span>Last seen working at 2027-01-13T05:03:20Z (UTC), 2d 3h before this refresh.</span>"

    def seen_two_days_ago(self):
        task = self.task_with_history(rounds=1)
        task.observe("active", self.clock(), seen=self.clock() - 2 * 86400 - 3 * 3600)
        return task

    def test_a_live_session_is_called_running_as_of_the_refresh_with_what_was_last_seen(self):
        html = self.build(self.seen_two_days_ago(), census=self.ALIVE)
        self.assertIn('<div class="live" data-session="running"><b>This task was running at this refresh: its '
                      'session was alive.</b>' + self.SEEN + "<span>Last refreshed ", html)
        self.assertIn("In progress", html)
        self.assertEqual(Report.stated(html), "running")
        for absent in ("Close it with", "Session ended, not closed"):
            self.assertNotIn(absent, html)

    def test_a_session_that_ended_without_a_stop_is_named_with_its_last_sighting_and_the_way_to_close_it(self):
        task = self.seen_two_days_ago()
        html = self.build(task)  # tmux answers, and has no such session
        live = html.split('<div class="live"')[1].split("</div>")[0]
        self.assertEqual(live, ' data-session="ended"><b>This task&#x27;s session has ended, but the task was never '
                         "closed.</b>" + self.SEEN + "<span>Close it with <code>autopilot stop ship --outcome "
                         "achieved|partial|failed</code>.</span><span>Or relaunch it with <code>autopilot launch ship "
                         "-- &lt;cli&gt; &lt;arguments&gt;</code>.</span><span>Last refreshed 2027-01-15T08:03:20Z "
                         "(UTC).</span><span>The report is rendered again after every command that changes the "
                         "task&#x27;s records; reload the page for the newer state.</span>")
        self.assertEqual(Report.stated(html), "ended")
        self.assertIn('<span class="state chip st-ended"><i></i>Session ended, not closed</span>', html)
        for absent in ("In progress", "was running", "still running", "its session was alive"):
            self.assertNotIn(absent, html)
        # what the supervisor concluded stands; the header still says the task was never closed
        concluded = self.build(task, {"verdict": "achieved"})
        self.assertIn("Goal achieved", concluded)
        self.assertEqual(Report.stated(concluded), "ended")
        # the command exited and tmux keeps its last screen: `launch` would refuse, so only closing is offered
        kept = self.build(task, census=Census(True, {}, frozenset(["autopilot-ship"])))
        self.assertIn("Close it with <code>autopilot stop ship", kept)
        self.assertNotIn("Or relaunch it", kept)
        both = self.build(task, codes=("en", "zh"))
        for expected in ("该任务的会话已结束，但任务从未关闭。", "会话已结束，任务未关闭",
                         "用 <code>autopilot stop ship --outcome achieved|partial|failed</code> 关闭它。"):
            self.assertIn(expected, both)

    def test_when_tmux_cannot_say_the_header_says_unknown_and_neither_alive_nor_ended(self):
        task = self.seen_two_days_ago()
        html = self.build(task, census=Census(False, {}, reason="tmux: command not found"))
        live = html.split('<div class="live"')[1].split("</div>")[0]
        self.assertTrue(live.startswith(' data-session="unknown"><b>This task is open. Whether its session is alive '
                                        "could not be determined at this refresh (tmux: command not found).</b>"
                                        + self.SEEN), live)
        for absent in ("was running", "has ended", "Close it with"):
            self.assertNotIn(absent, live)
        self.assertIn("In progress", html)

    def test_a_state_without_its_time_is_not_shown_and_a_closed_report_states_no_session(self):
        task = self.seen_two_days_ago()
        del task.data["state_at"]  # a record from before the time of a look was kept
        self.assertNotIn("Last seen", self.build(task, census=self.ALIVE))
        task.close("achieved", self.clock())
        closed = self.build(task, census=self.ALIVE)
        self.assertEqual(Report.stated(closed), "")
        for absent in ("Last seen", 'class="live"', "running"):
            self.assertNotIn(absent, closed.split("<body")[1].split("<main")[0])

    def test_validated_and_promoted_lessons_are_labelled(self):
        first = self.task_with_history()
        lessons = LessonBook(self.home)
        lessons.candidates.put(Entry(id="slow-ci", title="Cache deps", tags=["always"], body="b"))
        revision = lessons.revision("slow-ci")
        self.assertTrue(">On trial<" in self.build(first))
        for sighting in first.obstacles.get("slow-ci")["sightings"]:
            sighting["revision"] = revision
        first.save()
        other = Task.create(self.home, "Other", self.clock(), "other")
        other.obstacles.sight("slow-ci", AVOIDED, 1, self.clock() + 500, title="Slow CI", revision=revision)
        other.save()
        self.assertTrue(">Validated<" in self.build(first))
        Playbook(self.root / "skill-playbook").put(Entry(id="slow-ci", title="Cache deps", tags=["always"], body="b"))
        self.assertTrue(">In the skill<" in self.build(first))

    def test_the_report_prints_the_chain_tip_as_an_anchor(self):
        task = self.task_with_history(rounds=1)
        tip = Ledger(task.dir, self.clock).tip()
        self.assertTrue("Chain tip %s" % tip[:16] in self.build(task))
        self.assertFalse("Chain tip" in self.build(Task.create(self.home, "Empty", self.clock(), "empty")))

    def test_more_than_eight_phases_fold_into_other(self):
        task = Task.create(self.home, "Many", self.clock(), "many")
        task.start_round("A", self.clock())
        for index in range(10):
            task.timeline.mark("phase-%d" % index, self.clock() + 10 * (index + 1), 1)
        task.start_round("B", self.clock() + 200)
        html = self.build(task)
        self.assertTrue(">Other<" in html)
        self.assertEqual(html.count('class="sw s8"'), 2)
        self.assertFalse('sw s0' in html)
        task.timeline.observe("quiet", self.clock() + 300, 2)
        self.assertEqual(self.build(task).count('class="sw s0"'), 2)
        self.assertFalse("sw s9" in html)
