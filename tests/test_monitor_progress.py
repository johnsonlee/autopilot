"""Progress observations are independent of agent prose and screen activity."""
import json
import os
from unittest.mock import patch

from .support import Case
from autopilot.git_storage import GitProof
from autopilot.messaging import INNER, Messaging, Principal, SUPERVISOR
from autopilot.monitor_progress import progress
from autopilot.progress_evidence import validate_probes
from autopilot.storage import MAX_METADATA, Preserve
from autopilot.task import Task
from autopilot.worker_progress import report


class ProgressTest(Case):
    def setUp(self):
        super().setUp()
        self.task = Task.create(self.home, "Private title", self.clock(), "demo")
        self.task.start_round("Private goal", self.clock())
        self.state = {}

    def register(self, **fields):
        self.task.data.update(shared_supervisor=True, shared_dispatched=True)
        self.task.save()
        report(Messaging(self.home, self.clock), Principal(INNER, self.task.id), task=self.task.id, **fields)

    def sample(self, elapsed=0, pr=None, *, pressure=None):
        self.clock.sleep(elapsed)
        result = progress(self.task, self.state, self.clock(), pr=pr, pressure=pressure)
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

    def test_verified_ids_advance_once_across_retries_chatter_and_log_rotation(self):
        log = self.task.work_dir / "Private.log"
        self.register(outputs=[dict(kind="verified", path=log.name)])
        log.write_text("".join(f"verified Private-{i} passed\n" for i in range(39)))
        self.assertIn("39 verified", self.sample()["summary"])
        batch = "".join(f"verified Private-{i} passed\n" for i in range(43))
        log.write_text(batch)
        result = self.sample(909)
        self.assertEqual((result["level"], result["metrics"]["verified"]), ("ok", 43))

        noisy = batch + "heartbeat\nverified Private-1 retried\nwas verified other\nverified  \nverified new-id"
        log.write_text(noisy)
        log.touch()
        self.assertEqual(self.sample(900)["reason"], "stalled")
        log.write_text(noisy + "\n")
        self.assertEqual(self.sample()["metrics"]["verified"], 44)
        log.write_text("verified Private-1\n")
        self.sample(400)
        log.write_text(noisy + "\n")
        self.assertEqual(self.sample(500)["reason"], "stalled")

    def test_directory_growth_requires_more_nonempty_direct_files(self):
        directory = self.task.work_dir / "Private"
        directory.mkdir()
        self.register(outputs=[dict(kind="directory", path=directory.name)])
        for i in range(39):
            (directory / str(i)).write_bytes(b"data")
        self.assertEqual(self.sample()["metrics"]["files"], 39)
        (directory / "tmp").touch()
        (directory / "sub").mkdir()
        (directory / "sub" / "data").write_bytes(b"ignored")
        (directory / "link").symlink_to(self.task.dir / "task.json")
        self.assertEqual(self.sample(900)["reason"], "stalled")
        for i in range(39, 41):
            (directory / str(i)).write_bytes(b"data")
        self.assertIn("41 output files", self.sample()["summary"])
        (directory / "1").unlink()
        self.sample(600)
        (directory / "2").touch()
        (directory / "replacement").write_text("Private data")
        self.assertEqual(self.sample(300)["reason"], "stalled")

    def test_output_registration_is_a_baseline_with_bounded_history(self):
        work = self.task.work_dir
        self.sample()
        for i in range(35):
            (work / str(i)).write_text("Private same")
            self.register(outputs=[dict(kind="file", path=str(i))])
            result = self.sample(30)
        self.assertEqual(result["reason"], "stalled")
        self.assertEqual(len(self.state["probes"]), 32)
        (work / "34").write_text("Private different")
        self.assertEqual(self.sample()["level"], "ok")
        self.register(outputs=[])
        self.sample(300)
        self.register(outputs=[dict(kind="file", path="34")])
        (work / "34").write_text("Private same")
        self.sample(300)
        self.register(outputs=[dict(kind="file", path="34")])
        (work / "34").touch()
        self.assertEqual(self.sample(300)["reason"], "stalled")

    def test_probe_validation_rejects_unknown_unsafe_and_duplicate_paths(self):
        output = dict(kind="file", path="artifact")
        paths = [None, "/outside", "..", ".", "x/../y", "x//y", "x\x00", "JOURNAL.md", "Journal.MD", "a" * 256,
                 "a/" * 16 + "b", ("a" * 250 + "/") * 5 + "b"]
        for invalid in [None, [output] * 9, [output, output], [{}], [dict(output, kind="unknown")],
                        *[[dict(output, path=p)] for p in paths]]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_probes(invalid)

    def test_unavailable_outputs_and_links_do_not_produce_evidence(self):
        work = self.task.work_dir
        outside = self.root / "Private"
        outside.write_bytes(b"x" * (MAX_METADATA + 1))
        (work / "link").symlink_to(outside)
        (work / "nested").symlink_to(self.root)
        os.link(outside, work / "hard")
        (work / "log").write_bytes(b"x" * (MAX_METADATA + 1))
        (work / "many").mkdir()
        for index in range(1025):
            (work / "many" / str(index)).touch()
        self.register(outputs=[dict(kind="file", path="link"), dict(kind="file", path="nested/Private"),
                               dict(kind="file", path="hard"), dict(kind="verified", path="log"),
                               dict(kind="directory", path="nested"), dict(kind="directory", path="many"),
                               dict(kind="verified", path="missing")])
        result = self.sample()
        self.assertEqual(result["metrics"]["unavailable"], 7)
        self.assertEqual(result["metrics"]["files"], 0)
        (work / "random").write_text("verified Private\n")
        self.assertEqual(self.sample(900)["reason"], "stalled")
        (work / "missing").write_text("verified HTTP-70-of-70\n")
        self.assertEqual(self.sample()["level"], "ok")

    def test_wait_expires_between_samples_and_resumes_prior_active_time(self):
        self.sample()
        self.register(wait="build", seconds=1200)
        self.assertIn("Waiting for build", self.sample(600)["summary"])
        result = self.sample(900)
        self.assertEqual(result["reason"], "stalled")
        self.assertEqual(result["metrics"]["seconds"], 900)
        self.assertEqual(self.state["paused"], 600)
        self.register(wait="dependency", seconds=600)
        self.assertIn("dependency", self.sample()["summary"])
        self.register(wait="none")
        self.assertEqual(self.sample(200)["reason"], "stalled")

    def test_resource_wait_needs_a_declaration_and_releases_once(self):
        self.assertFalse(self.sample(pressure=True)["state"]["waiting"])
        self.register(wait="resources", seconds=1800)
        self.assertIn("system resources", self.sample(600, pressure=True)["summary"])
        self.assertIn("system resources", self.sample(600)["summary"])
        self.assertFalse(self.sample(pressure=False)["state"]["waiting"])
        self.assertEqual(self.sample(300, pressure=True)["reason"], "stalled")
        self.register(wait="resources", seconds=1200)
        self.assertIn("system resources", self.sample(pressure=True)["summary"])

    def test_wait_renewals_do_not_hide_stalls_or_indefinite_waits(self):
        self.register(wait="external", seconds=7200)
        self.assertIn("external service", self.sample()["summary"])
        self.sample(3600)
        self.register(wait="build", seconds=7200)
        self.assertEqual(self.sample(3600)["reason"], "long_wait")
        expired = self.sample(3600)
        self.assertEqual(expired["reason"], "long_wait")
        self.assertIn("expired build", expired["summary"])
        self.assertFalse(expired["state"]["waiting"])
        self.assertEqual(self.sample(2700)["level"], "critical")

    def test_wait_cannot_hide_failed_work_or_carry_to_the_next_round(self):
        self.register(wait="build", seconds=7200)
        self.assertIn("build", self.sample()["summary"])
        pr = dict(state="OPEN", checks=dict(pending=1, failing=1))
        self.assertFalse(self.sample(pr=pr)["state"]["waiting"])
        self.assertEqual(self.sample(900, pr)["reason"], "stalled")
        self.task.observe("exited", self.clock())
        self.assertFalse(self.sample()["state"]["waiting"])
        self.task.observe("active", self.clock())
        for _ in range(3):
            self.task.obstacles.sight("private", "blocked", 1, self.clock(), title="Private")
        self.assertEqual(self.sample()["reason"], "repeated_obstacle")
        self.task.finish_round("failed", self.clock())
        self.task.start_round("Retry", self.clock())
        self.assertFalse(self.sample()["state"]["waiting"])
        self.task.finish_round("failed", self.clock())
        self.task.start_round("Retry", self.clock())
        self.register(wait="build", seconds=7200)
        self.assertEqual(self.sample()["reason"], "failed_rounds")

    def test_invalid_wait_metadata_never_pauses_progress(self):
        for wait in [dict(reason="Private", until=self.clock() + 10), dict(reason="build", until="never"),
                     dict(reason="build", until=self.clock() + 7201)]:
            with patch("autopilot.monitor_progress.registration", return_value={"wait": wait}):
                self.assertFalse(self.sample()["state"]["waiting"])

    def test_large_partial_verified_line_is_excluded_until_complete(self):
        log = self.task.work_dir / "Private.log"
        self.register(outputs=[dict(kind="verified", path=log.name)])
        log.write_bytes(b"verified Private-a\nverified " + b"b" * (MAX_METADATA - 40))
        self.assertEqual(self.sample()["metrics"]["verified"], 1)
        with log.open("ab") as stream:
            stream.write(b"\n")
        self.assertEqual(self.sample(900)["metrics"]["verified"], 2)
        self.assertEqual(self.state["active"], 0)

    def test_retry_rebaselines_counts_without_erasing_stall_time(self):
        log = self.task.work_dir / "Private.log"
        probe = [dict(kind="verified", path=log.name)]
        self.register(outputs=probe)
        log.write_text("verified a\nverified b\nverified c\n")
        self.assertEqual(self.sample()["metrics"]["verified"], 3)
        self.task.finish_round("failed", self.clock())
        self.task.start_round("Retry", self.clock())
        self.register(outputs=probe)
        log.write_text("verified a\n")
        self.assertEqual(self.sample(900)["reason"], "stalled")
        log.write_text("verified a\nverified b\n")
        self.assertEqual(self.sample(30)["level"], "ok")
