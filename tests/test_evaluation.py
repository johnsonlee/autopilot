"""Closed tasks yield evidence even when no one writes a retrospective by hand."""
import io
import json
from unittest.mock import patch

from tests.support import BUSY, IDLE
from tests.test_cli import CliCase

from autopilot.acceptance import authority
from autopilot.evaluation import evidence
from autopilot.ledger import Ledger
from autopilot.task import Task

COHORT = ("--cohort", "manifest", "single-file", "format-v2")
PAIR = {"input": "empty file", "expected": "reject", "evidence": "spec section 2", "reviewer": "maintainer"}
FAILURE = {"approach": "substring", "conditions": "two entries", "reason": "accepted duplicates",
           "evidence": "regression test 7"}


class EvaluationTest(CliCase):
    def query(self, *args):
        return json.loads(self.ok("--json", "eval", *args))

    def record(self, task_id, data, *args):
        return self.run_cli("eval", "record", task_id, "--file", "-", *args,
                            stdin=io.StringIO(json.dumps(data)))

    def create(self, task_id):
        self.ok("task", "new", "--id", task_id, "--agent", "codex", "--title", "Export",
                "--model", "model-1", *COHORT)
        return Task.load(self.home, task_id)

    def test_rejected_revision_then_success_and_recheck_cannot_erase_the_first_decision(self):
        with patch("autopilot.cli.authority", authority):
            self.create("real")
            artifact = self.root / "manifest"
            artifact.write_text("incorrect")
            self.ok("prompt", "real", "--goal", "Ship the manifest", "--accept", "One exact release line",
                    "--check", "grep -Fx release=4", "--artifact", str(artifact))
            self.ok("launch", "real", "--", "codex")
            self.sim.screens = [IDLE, "pasted", BUSY]
            self.ok("dispatch", "real")
            self.assertIn("failed its pre-dispatch check", self.run_cli("round", "real", "achieved")[1])
            artifact.write_text("release=4\n")
            self.ok("round", "real", "achieved")
            self.ok("stop", "real", "--outcome", "achieved")
        item, = self.query("search", "ship", "exact")["matches"]
        self.assertEqual(item["what"]["briefs"], [
            {"goal": "Ship the manifest", "criteria": ["One exact release line"], "round": 1}])
        result = item["how_well"]
        self.assertEqual(result["outcome"], "achieved")
        self.assertIs(result["first_pass"], False)
        self.assertEqual([row["accepted"] for row in result["checks"]], [False, True, True])
        self.assertNotEqual(result["checks"][0]["revision"], result["checks"][1]["revision"])
        self.assertIsNone(result["tools"])
        self.assertIsNone(result["tokens"])
        self.assertIsNone(result["cost_usd"])
        self.assertIn("first 0/1", self.ok("eval", "compare"))
        group, = self.query("compare")["groups"]
        self.assertEqual(group["current"]["first_pass"], {"passed": 0, "known": 1, "rate": 0})
        self.assertEqual(group["current"]["tasks"], 1)

    def test_checker_errors_are_unscored_and_a_clean_first_decision_counts(self):
        with patch("autopilot.cli.authority", authority):
            self.create("clean")
            artifact = self.root / "manifest"
            artifact.write_text("correct")
            checker = self.root / "check.py"
            checker.write_text('import sys\nsys.exit(0 if sys.stdin.read() == "correct" else 1)')
            self.ok("prompt", "clean", "--goal", "Export", "--accept", "Confirm contents",
                    "--check", 'python3 "' + str(checker) + '"', "--artifact", str(artifact))
            self.ok("launch", "clean", "--", "codex")
            self.sim.screens = [IDLE, "pasted", BUSY]
            self.ok("dispatch", "clean")
            with patch("autopilot.local_acceptance.subprocess.run", side_effect=[
                    type("Result", (), {"returncode": code}) for code in (1, 2)]):
                self.assertIn("failed to score", self.run_cli("stop", "clean", "--outcome", "achieved")[1])
            self.ok("stop", "clean", "--outcome", "achieved")
        record, = self.query("search")["matches"]
        self.assertIs(record["how_well"]["first_pass"], True)
        self.assertEqual(len(record["how_well"]["checks"]), 1)

    def test_search_recovers_conditions_and_scoped_reviewed_cases_but_never_credits_a_tool_for_exposure(self):
        task = self.create("older")
        task.obstacles.sight("stale", "blocked", 1, 50, title="Stale cache", cause="stale index",
                             cost=53, note="cross-platform run for user@example.com")
        task.obstacles.sight("avoided", "avoided", 1, 55, title="unrelated")
        task.save()
        self.clock.now += 42
        self.ok("stop", task.id, "--outcome", "partial")
        old, = self.query("search", "cache")["matches"]
        hit, = old["why"]["obstacles"]
        self.assertEqual(hit["cause"], "stale index")
        self.assertNotIn("user@example.com", hit["note"])
        self.assertEqual(old["how_well"]["seconds"], 42)
        self.assertIsNone(old["how_well"]["cost_usd"])
        self.assertEqual(self.record(task.id, {"approach": "parser", "tools": ["parse-v1"],
                                               "cost_usd": 0.002, "tokens": 42, "usage_source": "receipt-5",
                                               "goldens": [PAIR], "failures": [FAILURE]})[0], 0)
        self.create("newer")
        self.clock.now += 24
        self.ok("stop", "newer", "--outcome", "failed")
        self.assertEqual(self.record("newer", {"cost_usd": 0, "usage_source": "offline", "tools": []})[0], 0)
        self.assertEqual(self.query("search", "reject")["matches"], [])
        self.assertNotIn("empty file", self.ok("eval", "search", "duplicates"))
        self.assertIn("accepted duplicates", self.ok("eval", "search", "duplicates"))
        self.assertIn("empty file", self.ok("eval", "search", "--golden"))
        self.assertIn("newer  failed", self.ok("eval", "search"))
        reviewed, = self.query("search", "--golden", "REJECT")["matches"]
        self.assertEqual(reviewed["goldens"], [PAIR])
        self.assertEqual(reviewed["why"]["failures"], [FAILURE])
        self.assertEqual(reviewed["how_well"]["tokens"], 42)
        self.assertEqual(self.query("search", "--limit", "1")["matches"][0]["task"], "newer")
        self.assertIn("positive", self.run_cli("eval", "search", "--limit", "0")[1])
        group, = self.query("compare", "--window", "1")["groups"]
        self.assertEqual(group["baseline"]["cost_usd"], {"known": 1, "median": 0.002})
        self.assertEqual(group["current"]["seconds"], {"known": 1, "median": 24})
        self.assertEqual(group["current"]["first_pass"]["known"], 0)
        self.assertEqual(len(group["variants"]), 2)
        self.assertIn("0 USD (1)", self.ok("eval", "compare", "--window", "1"))
        self.assertEqual(self.query("compare", "--repo", "absent")["tasks"], 0)
        report = json.loads((self.home.retro / "all" / "facts.json").read_text())
        self.assertEqual(self.query("compare"), report["evaluation"])
        self.assertNotIn("empty file", json.dumps(report))
        self.ok("retro", "fixture", "older")
        self.assertEqual(self.query("search", "--golden")["matches"], [])
        self.assertEqual(self.query("compare")["tasks"], 1)

    def test_supplement_cannot_edit_the_verdict_or_cohort_and_a_correction_is_a_complete_record(self):
        task = self.create("one")
        self.assertEqual(self.record("one", {"tools": ["tool"]})[0], 0)
        self.assertEqual(self.query("search")["matches"], [])
        task.start_round("legacy", self.clock())
        task.save()
        self.ok("stop", "one", "--outcome", "failed")
        self.assertIn("before work", self.record("one", dict(zip(("family", "difficulty", "rubric"), COHORT[1:])))[1])
        self.assertIn("unknown evaluation", self.record("one", {"first_pass": True})[1])
        self.assertIn("--replace", self.record("one", {"goldens": [PAIR]})[1])
        self.assertEqual(self.record("one", {"goldens": [PAIR]}, "--replace")[0], 0)
        item, = self.query("search", "--golden")["matches"]
        self.assertNotIn(PAIR["expected"], self.ok("ledger", "one"))
        self.assertNotIn(PAIR["evidence"], self.home.report("one").read_text())
        self.assertEqual(self.query("search", "usage_source")["matches"], [])
        self.assertIsNone(item["how_well"]["tools"])
        self.assertEqual(item["how_well"]["outcome"], "failed")
        ledger = Ledger(task.dir, self.clock)
        self.assertEqual(ledger.verify(), [])
        ledger.path.write_text(ledger.path.read_text().replace("maintainer", "outsider"))
        self.assertIn("broken ledger", self.record("one", {"tools": []}, "--replace")[1])
        self.assertEqual(self.query("search", "--golden")["matches"], [])
        self.assertEqual(self.query("compare")["unclassified"], 1)

    def test_sighting_keeps_its_original_cause_when_the_same_obstacle_recurs(self):
        task = self.create("repeat")
        task.obstacles.sight("cache", "blocked", 1, 70, title="Stale", cause="late invalidation")
        task.obstacles.sight("cache", "inefficient", 2, 95, cause="key collision")
        task.save()
        self.ok("stop", task.id, "--outcome", "partial")
        item, = self.query("search", "invalidation")["matches"]
        self.assertEqual([hit["cause"] for hit in item["why"]["obstacles"]],
                         ["late invalidation", "key collision"])

    def test_archive_is_searchable_but_a_contradictory_raw_chain_cannot_supply_results(self):
        task = self.create("archived")
        self.ok("stop", task.id, "--outcome", "partial")
        self.assertEqual(self.record(task.id, {"goldens": [PAIR]})[0], 0)
        archive = self.app().archive
        archive.store(task.id, {})
        match, = self.query("search", "--golden")["matches"]
        self.assertEqual(match["goldens"], [PAIR])
        alternate = Ledger(self.root / "different", self.clock)
        alternate.append("task", {"cohort": {"family": "new", "difficulty": "low", "rubric": "r1"}})
        alternate.append("evaluation", {"goldens": [PAIR]})
        for path in (alternate.path, alternate.head):
            (task.dir / path.name).write_bytes(path.read_bytes())
        self.assertEqual(self.query("search", "--golden")["matches"], [])
        self.assertEqual(self.query("compare")["unclassified"], 1)
        self.assertIsNotNone(archive.entry(task.id))

    def test_archived_legacy_round_uses_only_verified_dispatch_goal_and_criteria(self):
        task = Task.create(self.home, "Legacy", 30, "legacy")
        ledger = Ledger(task.dir, self.clock)
        ledger.append("task")
        task.start_round("", 31)
        ledger.append("dispatch", {"round": 1}, evidence="unstructured prompt")
        task.start_round("", 32)
        entry = ledger.append("dispatch", {"round": 2}, evidence=(
            "Check inventory\n## Policy\nnever-surface-this-policy\n## Tips\nprivate-tip\n"
            "## Acceptance criteria\n- Match warehouse"))
        task.close("achieved", 50)
        task.save()
        with self.assertRaisesRegex(ValueError, "changed"):
            ledger.dispatch_text(entry["seq"], "wrong")
        self.app().archive.store(task.id, {})
        legacy, = self.query("search", "warehouse")["matches"]
        self.assertEqual(legacy["what"]["briefs"], [
            {"round": 2, "goal": "Check inventory", "criteria": ["- Match warehouse"]}])
        self.assertIsNone(legacy["how_well"]["first_pass"])
        self.assertEqual(self.query("search", "private-tip")["matches"], [])
        self.assertFalse(ledger.path.exists())

    def test_missing_ledger_is_never_replaced_by_an_evaluation(self):
        Task.create(self.home, "lost ledger", self.clock(), "lost")
        self.assertIn("missing", self.record("lost", {"tools": []})[1])

    def test_legacy_reviews_and_discontinuous_history_have_no_first_score(self):
        start = {"kind": "task", "data": {}}
        old_review = {"kind": "quality_review", "data": {"round": 1}}
        success = {"kind": "quality_review", "seq": 9, "data": {"round": 2, "revision": {}, "accepted": True}}
        self.assertIsNone(evidence([start, old_review, success])["first_pass"])
        start["data"]["track_checks"] = True
        self.assertIsNone(evidence([start, {"kind": "recovery", "data": {}}, success])["first_pass"])
