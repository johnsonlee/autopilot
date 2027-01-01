"""Review false positives against the ledger and follow alerts through recovery."""
import json

from tests.support import Case, TmuxSim
from autopilot.assistants import MARKER
from autopilot.ledger import Ledger
from autopilot.monitor_compounding import compounding
from autopilot.monitoring import COMPOUNDING, Health
from autopilot.playbook import Entry
from autopilot.shared_supervisor import TEAM_DELEGATION
from autopilot.storage import durable_json
from autopilot.task import Obstacles, Task


class CorrectionTest(Case):
    def sample(self, name, when, status, *, closed=True, record=True):
        task = Task.create(self.home, name, when, name)
        task.start_round("", when)
        entry = Entry("drift", "Locked inputs", applies="lockfile", detect="rejected")
        task.apply(1, {entry.id: {"entry": entry.dump(), "revision": "v1"}})
        task.saw_applicable(1, entry.id)
        task.obstacles.sight(entry.id, status, 1, when, title="Drift", by="detector", revision="v1", cost=4)
        if closed:
            task.finish_round("achieved", when)
            task.close("achieved", when)
        task.save()
        if record:
            Ledger(task.dir, self.clock).append("obstacle", dict(key=entry.id, by="detector", status=status,
                                                                 revision="v1", round=1))
        return task

    def dismiss(self, name="hit", evidence="Independent comparison verified the original pins", **kwargs):
        return self.run_cli("dismiss", name, "drift", "--round", "1", "--evidence", evidence, **kwargs)

    def test_correction_preserves_original_chain_and_real_resolved_hits(self):
        first = self.sample("first", 10, "blocked")
        first.obstacles.resolve("drift", 11)
        first.save()
        self.sample("win", 20, "avoided")
        task = self.sample("hit", 30, "blocked")
        ledger = Ledger(task.dir, self.clock)
        original = ledger.entries()
        self.assertEqual(self.run_cli("resolve", "hit", "drift")[0], 0)
        self.assertEqual(self.run_cli("retro", "refresh")[0], 0)
        before = compounding(self.home)
        self.assertEqual(before["reason"], "relapse")
        self.assertEqual(before["metrics"]["repeated"], 1)
        self.assertTrue(self.app().retro.state["synthesis"]["needed"])
        code, output = self.dismiss()
        self.assertEqual(code, 0, output)
        self.assertNotIn("QUEUED", output)
        self.assertFalse(self.app().retro.state["synthesis"]["needed"])
        self.assertEqual(ledger.verify(original[-1]["hash"]), [])
        self.assertEqual(ledger.entries()[0], original[0])
        correction = ledger.entries()[-1]
        self.assertEqual(correction["kind"], "false-positive")
        self.assertEqual(correction["data"]["sighting"], task.obstacles.get("drift")["sightings"][0])
        self.assertIn("original pins", correction["data"]["evidence"])
        self.assertEqual(len(self.app().lessons.sightings("drift")), 2)
        after = compounding(self.home)["metrics"]
        self.assertEqual((after["relapses"], after["repeated"], after["lost_seconds"]), (0, 0, 4))
        self.assertEqual((after["misses"], after["avoided"], after["unverified"]), (1, 1, 1))
        self.assertEqual(self.dismiss()[0], 2)
        self.assertEqual(ledger.entries()[-1], correction)

    def test_only_specific_verified_detector_hits_can_be_dismissed(self):
        for status in ("avoided", "inefficient"):
            task = self.sample(status, 10, status, record=False)
            snapshot = (task.dir / "task.json").read_bytes()
            self.assertEqual(self.dismiss(status)[0], 2)
            self.assertEqual((task.dir / "task.json").read_bytes(), snapshot)
        task = self.sample("hit", 10, "inefficient", closed=False)
        self.assertEqual(self.dismiss(evidence="  ")[0], 2)
        self.assertEqual(self.dismiss(env=dict(self.env, **{MARKER: "helper"}))[0], 2)
        self.assertEqual(self.dismiss()[0], 0)
        supervisor = self.app().supervisor(task.id)
        self.assertEqual(supervisor.finish_round("achieved"), [])
        self.assertEqual(supervisor.task.obstacles.items, [])

    def test_remove_only_the_detector_hit_and_keep_resolution_history_consistent(self):
        for later in (True, False):
            items = Obstacles([])
            item = items.sight("x", "blocked", 1, 1, title="Obstacle")
            items.resolve("x", 2)
            items.sight("x", "blocked", 2, 3, by="detector")
            if later:
                items.sight("x", "blocked", 2, 4)
            items.dismiss("x", 2)
            self.assertEqual(item["resolved_at"], None if later else 2)
            self.assertEqual(item["history"][-1]["at"], 4 if later else 2)
            with self.assertRaises(ValueError):
                items.dismiss("x", 1)
        items.sight("y", "inefficient", 1, 7, title="Other")
        items.sight("y", "blocked", 1, 8, by="detector")
        items.dismiss("y", 1)
        self.assertEqual(items.cell(items.get("y"), 1), "inefficient")

    def test_reopenings_outside_the_reviewed_interval_survive(self):
        items = Obstacles([])
        item = items.sight("x", "blocked", 1, 1, title="Obstacle")
        items.resolve("x", 2)
        items.sight("x", "blocked", 2, 2)
        items.sight("x", "blocked", 2, 3, by="detector")
        items.dismiss("x", 2)
        self.assertIsNone(item["resolved_at"])
        items.resolve("x", 4)
        items.sight("x", "blocked", 3, 5, by="detector")
        items.resolve("x", 6)
        items.sight("x", "blocked", 4, 7)
        items.dismiss("x", 3)
        self.assertEqual([h["at"] for h in item["history"]], [2, 2, 4, 6, 7])
        self.assertIsNone(item["resolved_at"])

    def test_unstarted_tasks_cannot_hide_real_recovery_or_supply_proof(self):
        empty = Task.create(self.home, "Idle", 1, "idle")
        empty.close("partial", 5)
        empty.save()
        self.run_cli("retro", "refresh")
        self.assertEqual(compounding(self.home)["level"], "unknown")
        self.sample("win", 20, "avoided")
        self.run_cli("retro", "refresh")
        result = compounding(self.home)
        self.assertEqual(result["level"], "ok")
        self.assertEqual(result["metrics"]["missing_ledgers"], 1)
        self.sample("missing", 30, "blocked", record=False)
        self.run_cli("retro", "refresh")
        self.assertEqual(compounding(self.home)["level"], "unknown")


class AlertCommandTest(Case):
    def setUp(self):
        super().setUp()
        self.machine()
        self.sim = TmuxSim(self.runner)
        self.shared = self.app().shared_supervisor
        self.shared.root.mkdir(parents=True)
        task = Task.create(self.home, "review", self.clock(), "review")
        task.data.update(shared_supervisor=True, shared_dispatched=True, session="autopilot-review")
        task.save()
        self.sim.sessions["autopilot-review"] = "worker"
        self.sim.sessions[self.shared.session] = "supervisor"

    def sample(self, scope, level):
        health = Health(self.home, self.clock())
        health.sample(scope, lambda _: dict(level=level, summary="Test", reason="test", details=[], metrics={}))
        return health.events(["review"])[0]["token"]

    def test_delegation_tied_to_live_supervisor_slot_and_independent_verification(self):
        token = self.sample(COMPOUNDING, "warning")
        follow = ("--json", "supervisor", "follow", COMPOUNDING, token, "--action", "Check locked inputs")
        self.assertEqual(self.run_cli(*follow, env=dict(self.env, **{MARKER: "helper"}))[0], 2)
        self.assertEqual(self.run_cli(*follow, "--assistant", "review:1")[0], 2)
        brief = self.root / "brief"
        brief.write_text("Compare original pins")
        code, text = self.run_cli("supervisor", "assistant", "start", "review", "--file", str(brief))
        self.assertEqual(code, 0, text)
        code, text = self.run_cli(*follow, "--assistant", "review:1")
        self.assertEqual(code, 0, text)
        self.assertEqual(json.loads(text)["incident"]["status"], "delegated")
        self.clock.sleep(10)
        latest = self.sample(COMPOUNDING, "ok")
        resolve = ("--json", "supervisor", "resolve", COMPOUNDING, latest, "--evidence", "Reran the comparison")
        self.assertEqual(self.run_cli(*resolve, env=dict(self.env, **{MARKER: "helper"}))[0], 2)
        code, text = self.run_cli(*resolve)
        self.assertEqual(code, 0, text)
        self.assertEqual(json.loads(text)["incident"]["status"], "verified")
        self.assertFalse(Health(self.home, self.clock()).events(["review"]))

    def test_success_cannot_orphan_progress_before_verification(self):
        self.sample("review", "warning")
        self.clock.sleep(1)
        self.sample("review", "ok")
        event, = Health(self.home, self.clock()).events(["review"])
        self.assertEqual(event["incident"]["previous_reason"], "test")
        code, error = self.run_cli("stop", "review", "--outcome", "achieved")
        self.assertEqual(code, 2)
        self.assertIn("progress alert", error)
        self.assertEqual(Task.load(self.home, "review").data["status"], "open")
        self.assertEqual(self.run_cli("stop", "review", "--outcome", "failed")[0], 0)

    def test_progress_is_task_scoped_and_builtin_policy_is_upgraded(self):
        token = self.sample("review", "warning")
        follow = ("supervisor", "follow", "review", token, "--action", "Recheck test output")
        self.assertEqual(self.run_cli(*follow, "--assistant", "other:1")[0], 2)
        self.assertEqual(self.run_cli(*follow)[0], 0)
        path = self.shared.root / "objective.json"
        durable_json(path, {"goal": "CI never proves delivery. " + TEAM_DELEGATION})
        updated = self.shared.cli_goal()
        self.assertIn("supervisor follow", updated)
        self.assertIn("Never ack a health alert", updated)
        self.assertEqual(self.shared.cli_goal(), updated)
