"""Progress observations are independent of agent prose and screen activity."""
import json
from unittest.mock import patch

from .support import Case
from autopilot.git_storage import GitProof
from autopilot.messaging import Messaging, Principal, SUPERVISOR
from autopilot.monitor_progress import progress
from autopilot.storage import MAX_METADATA, Preserve
from autopilot.task import Task


class ProgressTest(Case):
    def setUp(self):
        super().setUp()
        self.task = Task.create(self.home, "Private title", self.clock(), "demo")
        self.task.start_round("Private goal", self.clock())
        self.state = {}

    def sample(self, elapsed=0, pr=None):
        self.clock.sleep(elapsed)
        result = progress(self.task, self.state, self.clock(), pr=pr)
        serialized = json.dumps(result)
        self.assertNotIn("Private", serialized)
        self.assertNotIn(str(self.root), serialized)
        self.state = json.loads(serialized)["state"]
        return result

    def test_time_runs_despite_chatter_and_reopened_todos(self):
        pending = Task.create(self.home, "Waiting", self.clock(), "later")
        self.assertEqual(progress(pending, {}, self.clock())["level"], "unknown")
        store = Messaging(self.home, self.clock)
        owner = Principal(SUPERVISOR)
        store.todo(owner, "demo", "Private cancelled", status="cancelled")
        self.assertEqual(self.sample(5000)["level"], "ok")  # no observations before now
        item = store.todo(owner, "demo", "Private work", status="in_progress")
        self.task.observe("active", self.clock())
        self.assertEqual(self.sample(899)["level"], "ok")
        self.task.timeline.mark("Implementation", self.clock(), 1)
        self.task.data["last_observation"] = {"digest": "Private digest"}
        self.assertEqual(self.sample(1)["level"], "warning")
        self.assertEqual(self.sample(1800)["level"], "critical")

        store.todo(owner, "demo", item=item["id"], status="done")
        result = self.sample(1)
        self.assertEqual(result["level"], "ok")
        self.assertEqual((result["metrics"]["done"], result["metrics"]["total"]), (1, 1))
        store.todo(owner, "demo", item=item["id"], status="pending")
        self.sample(500)
        store.todo(owner, "demo", item=item["id"], status="done")
        self.assertEqual(self.sample(400)["reason"], "stalled")

    def test_retries_are_not_achievements(self):
        self.sample()
        for _ in range(2):
            self.task.finish_round("failed", self.clock())
            self.task.start_round("Retry", self.clock())
            result = self.sample(120)
        self.assertEqual(result["reason"], "failed_rounds")
        self.assertEqual(result["metrics"]["seconds"], 240)
        self.task.finish_round("achieved", self.clock())
        result = self.sample()
        self.assertEqual(result["level"], "ok")
        self.assertEqual(result["metrics"]["accepted"], 1)
        self.assertEqual(result["metrics"]["seconds"], 0)

    def test_repeated_obstacle_suppressed_after_resolution(self):
        for i in range(3):
            self.task.obstacles.sight("private", "inefficient", 1, self.clock(), title="Private", cost=8)
            result = self.sample(1)
        self.assertEqual(result["reason"], "repeated_obstacle")
        self.assertEqual(result["metrics"]["obstacle_seconds"], 24)
        self.task.obstacles.resolve("private", self.clock())
        self.assertEqual(self.sample(2)["level"], "ok")
        self.task.obstacles.sight("private", "blocked", 1, self.clock())
        self.assertEqual(self.sample()["metrics"]["retries"], 1)

    def test_artifact_rewrite_and_revert_are_not_new_output(self):
        path = self.task.work_dir / "Private.txt"
        self.task.data["local_quality_plans"] = {"1": {"check": {"artifact": str(path)}}}
        self.sample()
        path.touch()
        self.assertEqual(self.sample(900)["reason"], "stalled")
        path.write_text("Private A")
        self.assertEqual(self.sample()["level"], "ok")
        path.write_text("Private B")
        self.assertEqual(self.sample(600)["metrics"]["seconds"], 0)
        path.write_text("Private B")
        self.sample(600)
        path.write_text("Private A")
        self.assertEqual(self.sample(300)["reason"], "stalled")
        path.write_bytes(b"x" * (MAX_METADATA + 1))
        self.assertEqual(self.sample()["level"], "ok")
        path.unlink()
        path.symlink_to(self.task.dir / "task.json")
        self.assertEqual(self.sample(900)["reason"], "stalled")

    def test_git_probe_bounded_and_missing_repository_is_not_a_revision(self):
        work = self.task.work_dir
        (work / ".git").touch()
        self.task.data["cwd"] = str(work)
        with patch.object(GitProof, "git", side_effect=[b"a" * 40, Preserve("Private"), b"b" * 40]) as git:
            self.sample()
            git.assert_called_once_with("rev-parse", "--verify", "HEAD", at=work)
            self.task.data["repos"] = [{"path": str(work)}, {"path": str(self.root)}]
            self.assertEqual(self.sample(1000)["level"], "warning")
            self.assertEqual(self.sample()["level"], "ok")

    def test_explicit_waits_pause_only_active_time_and_eventually_need_review(self):
        self.sample()
        for phase, label in (("wait-user", "user decision"), ("waiting for review", "review"),
                             ("wait-ci", "CI")):
            self.task.timeline.mark(phase, self.clock(), 1)
            result = self.sample(1200)
            self.assertIn(label, result["summary"])
            self.assertEqual(result["level"], "ok")
        self.assertEqual(self.sample(4800)["reason"], "long_wait")
        self.task.timeline.mark("working", self.clock(), 1)
        # The first 1200s were observed during an active interval.
        self.assertEqual(self.sample()["metrics"]["seconds"], 1200)

    def test_pending_ci_respects_actionable_blockers_and_never_erases_active_time(self):
        pr = dict(state="OPEN", verdict="not-clean", title="Private", checks={"pending": 2})
        self.assertIn("CI", self.sample(pr=pr)["summary"])
        self.assertEqual(self.sample(3600, pr)["level"], "ok")
        for field in [dict(checks={"pending": 1, "failing": 1}), dict(unresolved=1),
                      dict(merge_state="DIRTY"), dict(blockers=["changes requested by a reviewer"])]:
            self.assertNotIn("CI", self.sample(5, {**pr, **field})["summary"])
        self.sample(700, pr)
        self.sample(500, {**pr, "unresolved": 1})
        self.assertEqual(self.sample(185, {**pr, "unresolved": 1})["reason"], "stalled")
        pr.update(checks=dict(passing=2, pending=0))
        self.assertEqual(self.sample(5, pr)["metrics"]["seconds"], 0)
        self.assertEqual(self.sample(900, pr)["level"], "warning")
        self.assertEqual(self.sample(5, {**pr, "verdict": "clean"})["level"], "ok")
