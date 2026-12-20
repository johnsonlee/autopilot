"""Matched task metrics within the existing comparison section."""
from tests.test_retro import RetroCase

from autopilot.crossreport import CrossReport
from autopilot.report import Words


class EvaluationReportTest(RetroCase):
    def section(self, current, previous):
        for index in range(len(previous) + len(current)):
            self.close("t%d" % index, 1000 + index)
        retro = self.retro()
        retro.scope("all", window=len(current))
        retro.reconcile()
        for task, fields in zip(retro.closed(), previous + current):
            if fields is not None:
                task["evaluation"] = dict(fields, family="<fix>", difficulty="M", rubric="r&1")
        summary = retro.summarize("all")
        locales = self.app()._locales()
        words = Words([(code, locales.load(code)) for code in ("en", "zh", "ja", "ko")])
        return CrossReport(summary, {}, words, "1", "")._baseline()

    def test_comparison_shows_denominators_and_distinguishes_measured_zero_from_unknown(self):
        html = self.section([{"first_pass": True, "tokens": 20, "cost_usd": 0},
                             {"first_pass": False, "tokens": 21}, {}, None],
                            [{"cost_usd": 0.0015}, {}])
        for fragment in ("首次验收通过率", "初回合格率", "첫 검수 통과율", "First pass",
                         "&lt;fix&gt;<small>M · r&amp;1</small>", "current 1, previous 0",
                         "50.0%<small>1/2</small>", "1m 40s<small>3/3</small>",
                         "0<small>1/3</small>", "20.5<small>2/3</small>",
                         "0.0015<small>1/2</small>", "st-unknown", "<small>0/2</small>"):
            self.assertIn(fragment, html)
        self.assertNotIn("<fix>", html)
        self.assertNotIn("0/0", html)
        self.assertLess(html.index("n=3"), html.index("n=2"))

    def test_first_window_has_no_synthetic_previous_row(self):
        html = self.section([{"first_pass": False}], [])
        self.assertIn("0.0%<small>0/1</small>", html)
        self.assertIn("no baseline to compare", html)
        self.assertNotIn("n=0", html)

    def test_legacy_tasks_do_not_add_an_empty_table(self):
        self.assertNotIn("First pass", self.section([None], []))
