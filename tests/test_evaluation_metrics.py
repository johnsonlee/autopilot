"""Comparable work and independent coverage for every evaluation metric."""
import unittest

from tests import support  # load the checkout
from autopilot.evaluation_metrics import compare


def task(**evidence):
    return {"agent": "codex", "model": "model", "effort": "high", "outcome": "achieved",
            "created": 100, "closed": 160, "duration": 20, "rounds": 1,
            "evaluation": {"family": "parse", "difficulty": "small", "rubric": "v1", **evidence}}


class EvaluationMetricsTest(unittest.TestCase):
    def test_matches_all_three_labels_and_preserves_old_and_new_variants(self):
        old = task(tools=["parser"], first_pass=False, cost_usd=0.4, tokens=400)
        old["model"] = "former"
        current = [task(approach="stream", tools=["parser", "fmt"], first_pass=True, cost_usd=0, tokens=0),
                   dict(task(approach="stream", tools=["fmt", "parser", "fmt"], first_pass=False,
                             cost_usd=0.2, tokens=99), closed=100, outcome="partial"),
                   task(family="other")]
        baseline = [old, task(family="write"), task(difficulty="large"), task(rubric="v2")]
        result = compare(current, baseline)
        self.assertEqual(result, compare(current[::-1], baseline[::-1]))
        other, parse = result["groups"]
        self.assertEqual((other["family"], other["baseline"]["tasks"]), ("other", 0))
        self.assertEqual((parse["family"], parse["difficulty"], parse["rubric"]), ("parse", "small", "v1"))
        self.assertEqual(parse["current"], {
            "tasks": 2, "achieved": 1, "first_pass": {"known": 2, "passed": 1, "rate": 0.5},
            "seconds": {"known": 2, "median": 30}, "cost_usd": {"known": 2, "median": 0.1},
            "tokens": {"known": 2, "median": 49.5}})
        self.assertEqual(parse["baseline"]["tasks"], 1)
        self.assertEqual(parse["baseline"]["first_pass"]["rate"], 0)
        previous, latest = parse["variants"]
        self.assertEqual(previous["baseline"], parse["baseline"])
        self.assertEqual(previous["current"]["tasks"], 0)
        self.assertEqual(latest, {"agent": "codex", "model": "model", "effort": "high", "approach": "stream",
                                  "tools": ["fmt", "parser"], "current": parse["current"],
                                  "baseline": other["baseline"]})

    def test_unknown_does_not_mean_failed_or_free_or_no_tools(self):
        current = [dict(task(), outcome="failed", closed=99), task(tools=[]),
                   dict(task(cost_usd=-1, tokens=False, first_pass=1), created=None),
                   dict(task(cost_usd=float("nan"), tokens=2.5, first_pass="yes"), closed=float("inf")),
                   dict(task(cost_usd=True, tokens=-1), closed=1e308, created=-1e308)]
        group, = compare(current, [])["groups"]
        unknown, none = group["variants"]
        self.assertIsNone(unknown["tools"])
        self.assertEqual(none["tools"], [])
        self.assertEqual(unknown["current"], {
            "tasks": 4, "achieved": 3, "first_pass": {"known": 0, "passed": 0, "rate": None},
            "seconds": {"known": 0, "median": None}, "cost_usd": {"known": 0, "median": None},
            "tokens": {"known": 0, "median": None}})
        self.assertEqual(group["current"]["seconds"], {"known": 1, "median": 60})

    def test_no_guesses_from_old_or_incomplete_records(self):
        self.assertEqual(compare([{}, task(family=" "), task(rubric=None)], [task(difficulty="")]),
                         {"tasks": 3, "unclassified": 3, "baseline_unclassified": 1, "groups": []})
