"""Exercise the monitor against published reports, without any model, tmux or network."""
import json

from tests.test_retro import RetroCase, render

from autopilot.ledger import Ledger
from autopilot.monitor_compounding import compounding
from autopilot.playbook import Entry
from autopilot.task import Task


class CompoundingMonitorTest(RetroCase):
    def sample(self, name, when, *, kind="tip", outcome="achieved", key="private-lesson",
               selected=True, applicable=True, status="", by="detector", revision="v1", note=""):
        task = Task.create(self.home, "private task", when - 3, name)
        task.start_round("", when - 2)
        if selected:
            entry = Entry(key, "private title", kind=kind)
            task.apply(1, {key: {"entry": entry.dump(), "revision": "v1"}})
        if applicable:
            task.saw_applicable(1, key)
        if status:
            task.obstacles.sight(key, status, 1, when - 1, title="private obstacle", by=by,
                                 note=note, revision=revision if selected else "", cost=3)
        task.finish_round(outcome, when)
        task.close(outcome, when)
        task.save()
        Ledger(task.dir, self.clock).append("stop")
        return task

    def read(self):
        self.refresh()
        return compounding(self.home)

    def test_empty_pending_and_stale_history_never_appears_healthy_or_writes(self):
        self.assertEqual(compounding(self.home)["level"], "unknown")
        self.assertFalse(self.home.retro.exists())
        self.assertEqual(self.read()["reason"], "no_sample")
        self.retro().queue("stop", "pending", False)
        self.assertEqual(compounding(self.home)["reason"], "pending")
        task = self.sample("real", 10, status="avoided")
        self.assertEqual(self.read()["level"], "ok")
        before = self.tree()
        response = compounding(self.home)
        self.assertEqual(before, self.tree())
        self.assertNotIn("private", json.dumps(response))
        (task.dir / "task.json").write_text("private")
        self.assertEqual(compounding(self.home)["reason"], "unavailable")

    def test_selection_and_unstarted_rounds_do_not_imply_applicability(self):
        self.sample("prompt", 10, applicable=False)
        task = self.sample("unused", 20, applicable=False)
        task.start_round("", 21)
        task.data["rounds"][-1]["started"] = None
        task.saw_applicable(2, "private-lesson")
        task.save()
        result = self.read()
        self.assertEqual(result["reason"], "no_sample")
        self.assertEqual(result["metrics"]["started"], 2)
        self.assertEqual(result["metrics"]["applicable"], 0)

    def test_real_avoidance_requires_verified_round_attribution_and_script_evidence(self):
        self.sample("unconfirmed", 10)
        self.sample("partial", 20, status="avoided", outcome="partial")
        self.sample("old-script", 30, status="avoided", kind="script")
        self.sample("no-note", 40, status="avoided", by="supervisor", kind="script")
        self.sample("wrong-revision", 50, status="avoided", revision="v2")
        self.sample("not-applicable", 60, status="avoided", applicable=False)
        self.sample("unknown-revision", 70, status="blocked", revision="v2")
        self.sample("unselected", 80, selected=False)
        result = self.read()
        self.assertEqual(result["reason"], "incomplete")
        self.assertEqual(result["metrics"]["unverified"], 8)
        self.assertEqual(result["metrics"]["misses"], 0)
        self.assertEqual(result["metrics"]["avoided"], 0)
        task = self.sample("script", 90, status="avoided", kind="script", by="supervisor",
                           note="private evidence", applicable=False)
        ledger = Ledger(task.dir, self.clock)
        for kind in ("script", "script", "tip"):
            ledger.append("lesson", {"kind": kind, "key": "private-" + kind})
        result = self.read()
        self.assertNotIn("private", json.dumps(result))
        metrics = result["metrics"]
        self.assertEqual((metrics["applicable"], metrics["covered"], metrics["avoided"]), (9, 8, 1))
        self.assertEqual(metrics["scripts"], 1)
        self.assertIsNone(metrics["saved_seconds"])

    def test_streak_requires_misses_in_distinct_tasks_and_stops_on_a_confirmed_win(self):
        task = self.sample("first", 10, status="blocked")
        task.obstacles.sight("private-lesson", "avoided", 1, 10, by="supervisor",
                             revision="v1", note="contradicted")
        task.save()
        self.sample("unrelated", 20, status="blocked", selected=False, applicable=False, by="supervisor", key="new")
        self.assertEqual(self.read()["level"], "unknown")
        self.sample("second", 30, status="inefficient", selected=False, applicable=False, key="other")
        result = self.read()
        self.assertEqual((result["level"], result["reason"]), ("warning", "misses"))
        metrics = result["metrics"]
        self.assertEqual((metrics["streak"], metrics["misses"], metrics["uncovered_hits"]), (2, 2, 1))
        self.assertEqual(metrics["avoided"], 0)
        self.assertEqual(metrics["lost_seconds"], 9)
        self.sample("win", 40, status="avoided")
        result = self.read()
        self.assertEqual(result["level"], "ok")
        self.assertEqual(result["metrics"]["streak"], 0)

    def test_recurrence_and_relapse_use_obstacle_identity_and_time(self):
        for number in (10, 20):
            self.sample("new-%d" % number, number, selected=False, applicable=False,
                        status="blocked", by="supervisor")
        self.assertEqual(self.read()["reason"], "repeated")
        self.sample("helped", 30, status="avoided")
        self.sample("returned", 40, status="blocked")
        result = self.read()
        self.assertEqual(result["reason"], "relapse")
        self.assertEqual((result["metrics"]["repeated"], result["metrics"]["relapses"]), (1, 1))

    def test_window_is_latest_ten_even_with_custom_scope_excludes_open_and_fixtures(self):
        self.sample("older", 10, status="avoided")
        for i in range(10):
            self.sample("real-%d" % i, 20 + i, applicable=False)
        self.sample("fixture", 40, status="avoided")
        Task.create(self.home, "still running", 60, "open")
        retro = self.retro()
        retro.fixture(["fixture"])
        retro.scope("all", window=2)
        retro.refresh(render)
        result = compounding(self.home)
        self.assertEqual(result["reason"], "no_sample")
        self.assertEqual(result["metrics"]["tasks"], 10)

    def test_unverified_ledgers_do_not_count_or_bridge_a_streak(self):
        self.sample("first", 10, status="blocked")
        task = self.sample("bad", 20, status="avoided")
        self.sample("last", 30, status="blocked", key="other")
        task2 = self.close("closed", 50, rounds=0)
        (task2.dir / "ledger.jsonl").unlink()
        self.refresh()
        (task.dir / "ledger.jsonl").write_text("private")
        result = compounding(self.home)
        self.assertEqual(result["level"], "unknown")
        self.assertEqual(result["metrics"]["streak"], 1)
        self.assertEqual(result["metrics"]["missing_ledgers"], 2)
        self.assertEqual(result["metrics"]["benefited"], 0)

    def test_invalid_metadata_is_not_published(self):
        task = self.sample("invalid", 10, status="avoided")
        path = task.dir / "task.json"
        for change in ({"id": "another"}, {"rounds": [dict(task.data["rounds"][0], n=2)]},
                       {"applied": {"1": {"private-lesson": {"revision": "v1",
                                                              "entry": Entry("another", "Other").dump()}}}},
                       {"closed": -1}):
            path.write_text(json.dumps(dict(task.data, **change)))
            self.assertEqual(self.read()["reason"], "unavailable")
