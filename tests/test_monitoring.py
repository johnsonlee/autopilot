"""Supervisor alerts, watchdog isolation and the same read model in the console."""
import json
import threading
from unittest import mock

from .support import Case, Result, SKILL, TmuxSim
from autopilot.console import Console
from autopilot.lock import locked
from autopilot.monitoring import COMPOUNDING, SYSTEM, Health, Monitors
from autopilot.monitor_system import system
from autopilot.task import Task


def reading(level="ok", reason="", summary="Normal"):
    return dict(level=level, reason=reason, summary=summary, details=["Evidence"],
                metrics={"count": 1, "time": None, "unsupported": "private"}, state={"raw": "private"})


class MonitoringTest(Case):
    def setUp(self):
        super().setUp()
        self.machine()
        self.home.ensure()
        self.shared = self.app().shared_supervisor
        self.sim = TmuxSim(self.runner)
        self.sim.sessions[self.shared.session] = "running"
        self.logs = []
        self.jobs = Monitors(self.shared, self.logs.append)
        platform = mock.patch("autopilot.monitor_system.platform.system", return_value="Darwin")
        platform.start()
        self.addCleanup(platform.stop)

    def assign(self, name="worker", dispatched=True):
        task = Task.create(self.home, name.title(), self.clock(), name)
        task.data.update(shared_supervisor=True, shared_dispatched=dispatched, session="autopilot-" + name)
        task.start_round(name, self.clock())
        task.save()
        return task

    def join(self):
        for thread, _ in self.jobs.jobs.values():
            thread.join(3)
            self.assertFalse(thread.is_alive())

    def inbox(self):
        return self.shared.inbox(0)["events"]

    def health(self):
        return Health(self.home, self.clock())

    def test_no_samples_distinguish_legacy_stopped_starting_paused_and_idle(self):
        health = self.health()
        lock = self.shared.root / "monitors.lock"
        self.jobs.tick()
        self.assertFalse(self.jobs.jobs)
        self.assertEqual(health.snapshot([])["system"]["reason"], "idle")
        self.assertFalse(self.shared.root.exists())
        task = self.assign()

        def signals():
            frame = health.snapshot([task.id])
            return frame["system"], frame["compounding"], frame["progress"][0]

        with locked(self.shared.root / "watchdog.lock"):
            for signal in signals():
                self.assertEqual(signal["reason"], "collector_stopped")
                self.assertIn("inbox", signal["details"][0])
                self.assertIsNone(signal["at"])
            self.assertFalse(lock.exists())
            self.assertFalse(health.root.exists())
            with locked(lock):
                self.assertEqual({r["reason"] for r in signals()}, {"starting"})
                self.shared.paused.touch()
                self.assertEqual({r["reason"] for r in signals()}, {"paused"})
                self.shared.paused.unlink()
                self.assertEqual({r["summary"] for r in signals()}, {"Awaiting first sample"})
            self.assertEqual({r["reason"] for r in signals()}, {"collector_stopped"})

    def test_unreadable_lock_or_sample_never_implies_a_live_collector(self):
        health = self.health()
        lock = self.shared.root / "monitors.lock"
        with locked(self.shared.root / "watchdog.lock"):
            lock.symlink_to("watchdog.lock")
            self.assertEqual(health.snapshot(["worker"])["system"]["reason"], "unavailable")
            lock.unlink()
            lock.mkdir()
            self.assertEqual(health.snapshot(["worker"])["system"]["summary"], "Collector status unavailable")
            lock.rmdir()
        health.sample(SYSTEM, lambda _: reading())
        (health.root / COMPOUNDING).write_text("[")
        frame = health.snapshot(["worker"])
        self.assertEqual(frame["system"]["level"], "ok")
        self.assertEqual(frame["compounding"]["summary"], "Sample unavailable")
        self.assertEqual(frame["progress"][0]["reason"], "collector_stopped")
        self.clock.sleep(91)
        self.assertIn("expired", self.health().snapshot(["worker"])["system"]["summary"])

    def test_network_degrades_recovers_and_can_be_disabled(self):
        self.assertEqual(system(self.shared, {})["level"], "ok")
        self.assertFalse(self.runner.argvs("ps"))
        with mock.patch("autopilot.resources.tcp_rtt", return_value=None) as tcp:
            warning = system(self.shared, {})
            self.assertEqual(warning["level"], "warning")
            tcp.assert_called_once_with("github.com")
            self.assertEqual(system(self.shared, warning["state"])["level"], "critical")
            self.shared.env["AUTOPILOT_MONITOR_HOST"] = ""
            off = system(self.shared, {})
            self.assertEqual(off["metrics"]["failures"], 0)
            self.assertEqual(off["level"], "ok")
            self.assertEqual(tcp.call_count, 2)
        self.runner.on(["sysctl"], Result(1))
        self.assertEqual(system(self.shared, {})["level"], "warning")
        self.sim.sessions.clear()
        self.assertIn("supervisor offline", system(self.shared, {})["summary"])
        self.runner.on(["tmux", "list-panes"], Result(124, "", "private"))
        with mock.patch("os.getloadavg", return_value=(40, 30, 20)):
            sample = system(self.shared, {})
            self.assertIn("tmux unavailable", sample["summary"])
            self.assertIn("load", sample["reason"])
            self.assertEqual(sample["level"], "critical")

    def test_replay_ack_recurrence_and_no_false_recovery(self):
        health = self.health()
        health.sample(SYSTEM, lambda _: reading("warning", "load"))
        self.assertFalse(self.inbox())
        self.assign()
        first, = self.inbox()
        self.assertEqual((first["event"], first["task"], first["change"]), ("health", SYSTEM, "raised"))
        self.assertNotIn("private", json.dumps(first))
        self.assertEqual(first["metrics"], {"count": 1, "time": None})
        self.assertNotEqual(self.run_cli("supervisor", "ack", SYSTEM, first["token"])[0], 0)
        (health.root / "@system.ack").write_text(json.dumps(dict(token=first["token"])))
        self.assertEqual(self.inbox(), [first], "an old receipt cannot retire a health alert")
        health.follow(SYSTEM, first["token"], "Reduce concurrency")
        self.clock.sleep(30)
        self.health().sample(SYSTEM, lambda _: reading("warning", "load", "Updated load"))
        self.assertFalse(self.inbox())
        self.health().sample(SYSTEM, lambda _: reading("critical", "load"))
        critical, = self.inbox()
        self.assertEqual(critical["change"], "escalated")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.shared.ack(SYSTEM, first["token"])
        self.health().sample(SYSTEM, lambda _: reading("critical", "disk"))
        self.assertEqual(self.inbox()[0]["change"], "changed")
        self.health().sample(SYSTEM, lambda _: reading())
        self.assertEqual(self.inbox()[0]["change"], "recovered")
        self.health().sample(SYSTEM, lambda _: reading("warning", "load"))
        self.assertNotEqual(self.inbox()[0]["token"], first["token"])
        self.health().sample(SYSTEM, lambda _: reading("unknown"))
        self.assertEqual(self.inbox()[0]["change"], "inconclusive")

    def test_follow_until_verified_even_after_restart_escalation_and_unknown(self):
        self.assign()
        self.health().sample(COMPOUNDING, lambda _: reading("warning", "relapse"))
        alert, = self.inbox()
        token = alert["token"]
        self.assertIn("supervisor follow", alert["next"])
        with self.assertRaisesRegex(ValueError, "action"):
            self.health().follow(COMPOUNDING, token, " ")
        with self.assertRaisesRegex(ValueError, "follow"):
            self.health().resolve(COMPOUNDING, token, "Read the notification")
        case = self.health().follow(COMPOUNDING, token, "Recheck the lockfile", "worker:1")
        self.assertEqual(case["status"], "delegated")
        self.clock.sleep(299)
        self.assertFalse(self.inbox())
        self.clock.sleep(1)
        self.health().sample(COMPOUNDING, lambda _: reading("warning", "relapse"))
        reminder, = self.inbox()
        self.assertEqual(reminder["token"], token)
        self.assertEqual(reminder["incident"]["assistant"], "worker:1")
        with self.assertRaisesRegex(ValueError, "fresh"):
            self.health().resolve(COMPOUNDING, token, "Still red")
        self.health().sample(COMPOUNDING, lambda _: reading("unknown", "pending"))
        unknown, = self.inbox()
        with self.assertRaisesRegex(ValueError, "fresh"):
            self.health().resolve(COMPOUNDING, unknown["token"], "Missing report")
        self.health().sample(COMPOUNDING, lambda _: reading())
        recovery, = self.inbox()
        self.assertIn("supervisor resolve", recovery["next"])
        self.assertEqual(recovery["incident"]["action"], case["action"])
        with self.assertRaisesRegex(ValueError, "changed"):
            self.health().follow(COMPOUNDING, token, "Late update")
        with self.assertRaisesRegex(ValueError, "evidence"):
            self.health().resolve(COMPOUNDING, recovery["token"], "  ")
        self.health().sample(COMPOUNDING, lambda _: reading("unknown", "pending"))
        self.assertEqual(self.inbox()[0]["change"], "inconclusive")
        self.health().sample(COMPOUNDING, lambda _: reading())
        token = self.inbox()[0]["token"]
        self.clock.sleep(901)
        with self.assertRaisesRegex(ValueError, "fresh"):
            self.health().resolve(COMPOUNDING, token, "From yesterday")
        self.health().sample(COMPOUNDING, lambda _: reading())
        verified = self.health().resolve(COMPOUNDING, token, "Lockfile matched token=private")
        self.assertEqual(verified["status"], "verified")
        self.assertNotIn("private", verified["evidence"])
        with self.assertRaisesRegex(ValueError, "closed"):
            self.health().resolve(COMPOUNDING, token, "Duplicate close")
        self.health().sample(COMPOUNDING, lambda _: reading())
        self.assertFalse(self.inbox())
        public = self.health().snapshot([])["compounding"]["incident"]
        self.assertEqual(public["status"], "verified")
        self.assertNotIn("Lockfile", str(public))
        self.health().sample(COMPOUNDING, lambda _: reading("unknown", "pending"))
        self.assertFalse(self.inbox())
        self.health().sample(COMPOUNDING, lambda _: reading("warning", "relapse"))
        self.assertEqual(self.inbox()[0]["incident"], {"status": "open"})

    def test_follow_on_recovery_requires_another_sample_and_cannot_clear_new_risk(self):
        task = self.assign()
        sample = lambda level: self.health().sample(task.id, lambda _: reading(level))
        sample("warning")
        sample("ok")
        token = self.inbox()[0]["token"]
        self.health().follow(task.id, token, "Check recent output")
        with self.assertRaisesRegex(ValueError, "fresh"):
            self.health().resolve(task.id, token, "No later sample")
        self.assertFalse(self.inbox())
        self.clock.sleep(30)
        sample("ok")
        self.assertIn("resolve", self.inbox()[0]["next"])
        sample("warning")
        sample("critical")
        sample("ok")
        latest, = self.inbox()
        self.assertEqual(latest["incident"], {"status": "open"})
        with self.assertRaisesRegex(ValueError, "changed"):
            self.health().resolve(task.id, token, "No stalls")
        with self.assertRaisesRegex(ValueError, "follow"):
            self.health().resolve(task.id, latest["token"], "No ownership")

    def test_legacy_watchdog_losing_transitions_cannot_drop_the_follow_up(self):
        self.assign()
        self.health().sample(SYSTEM, lambda _: reading("warning", "load"))
        path = self.health().root / SYSTEM
        token = self.inbox()[0]["token"]
        for broken in ({"status": "working"}, {"status": "verified", "token": token}):
            path.with_suffix(".case").write_text(json.dumps(broken))
            self.assertEqual(self.inbox()[0]["incident"], {"status": "open"})
        self.health().follow(SYSTEM, token, "Pause heavy probes")
        self.clock.sleep(30)
        path.write_text(json.dumps(dict(reading("unknown"), at=self.clock())))
        event, = self.inbox()
        self.assertEqual(event["incident"]["status"], "working")
        self.health().follow(SYSTEM, event["token"], "Check the watchdog")
        self.clock.sleep(30)
        path.write_text(json.dumps(dict(reading("unknown"), at=self.clock())))
        self.assertFalse(self.inbox(), "no reminder on every unchanged legacy sample")
        path.write_text(json.dumps(dict(reading(), at=self.clock())))
        event, = self.inbox()
        self.health().resolve(SYSTEM, event["token"], "Capacity restored")
        self.assertFalse(self.inbox())

    def test_upgrade_keeps_claim_across_legacy_inconclusive_transition(self):
        self.assign()
        self.health().sample(COMPOUNDING, lambda _: reading("warning", "relapse"))
        token = self.inbox()[0]["token"]
        self.health().follow(COMPOUNDING, token, "Compare revisions")
        self.clock.sleep(30)
        path = self.health().root / COMPOUNDING
        legacy = dict(token="old", change="inconclusive", since=self.clock())
        path.write_text(json.dumps(dict(reading("unknown"), at=self.clock(), transition=legacy)))
        self.clock.sleep(30)
        self.health().sample(COMPOUNDING, lambda _: reading())
        recovered, = self.inbox()
        self.assertEqual(recovered["incident"]["action"], "Compare revisions")
        self.health().resolve(COMPOUNDING, recovered["token"], "Confirmed original revisions")
        self.assertFalse(self.inbox())

    def test_malformed_verification_is_not_proof(self):
        self.assign()
        self.health().sample(SYSTEM, lambda _: reading("warning"))
        token = self.inbox()[0]["token"]
        case = self.health().follow(SYSTEM, token, "Recheck")
        self.clock.sleep(30)
        self.health().sample(SYSTEM, lambda _: reading())
        case.update(token=self.inbox()[0]["token"], status="verified",
                    sample_at=self.clock(), verified_at=self.clock())
        path = self.health().root / "@system.case"
        path.write_text(json.dumps(case))
        self.assertEqual(self.inbox()[0]["incident"], {"status": "open"})

    def test_late_probe_and_stale_verification_cannot_retire_a_concurrent_alert(self):
        self.jobs.tick()
        self.assertFalse(self.jobs.jobs)
        self.assign()
        self.health().sample(SYSTEM, lambda _: reading("warning", "load"))
        self.health().follow(SYSTEM, self.inbox()[0]["token"], "Reduce jobs")
        self.clock.sleep(30)
        self.health().sample(SYSTEM, lambda _: reading())
        token = self.inbox()[0]["token"]
        waiting, release = threading.Event(), threading.Event()

        def delayed(_):
            waiting.set()
            release.wait(5)
            return reading()

        slow = threading.Thread(target=self.health().sample, args=(SYSTEM, delayed))
        slow.start()
        try:
            self.assertTrue(waiting.wait(3))
            self.clock.sleep(30)
            self.health().sample(SYSTEM, lambda _: reading("critical", "disk"))
        finally:
            release.set()
            slow.join(3)
        self.assertFalse(slow.is_alive())
        with self.assertRaisesRegex(ValueError, "changed"):
            self.health().resolve(SYSTEM, token, "No load")
        self.assertEqual(self.inbox()[0]["reason"], "disk")

    def test_gap_breaks_consecutive_network_failures(self):
        with mock.patch("autopilot.resources.tcp_rtt", return_value=None):
            for gap, failures in ((0, 1), (30, 2), (300, 1)):
                self.clock.sleep(gap)
                health = self.health()
                health.sample(SYSTEM, lambda old: system(self.shared, old))
                self.assertEqual(health.snapshot([])["system"]["metrics"]["failures"], failures)

    def test_parallel_scopes_console_and_ack_isolation(self):
        task = self.assign()
        self.assign("not-dispatched", dispatched=False)
        health = self.health()
        for scope in (task.id, SYSTEM, COMPOUNDING):
            health.sample(scope, lambda _: reading("warning", "miss", "token=private"))
        events = self.inbox()
        self.assertEqual([event["monitor"] for event in events], ["system", "compounding", "progress"])
        self.shared.collect({})
        with self.assertRaisesRegex(ValueError, "follow"):
            self.shared.ack(task.id, events[2]["token"])
        health.follow(task.id, events[2]["token"], "Check worker logs token=private")
        self.assertEqual([item["event"] for item in self.inbox()], ["exited", "health", "health"])
        code, out = self.run_cli("--json", "supervisor", "health")
        self.assertEqual(code, 0, out)
        frame = json.loads(out)
        self.assertEqual([item["task"] for item in frame["progress"]], [task.id])
        self.assertNotIn("private", out)
        console = Console(self.home, self.runner, SKILL / "assets" / "console")
        with mock.patch("autopilot.console.time.time", self.clock):
            self.assertEqual(console.overview()["health"], frame)
        self.assertEqual(len(self.inbox()), 3)
        self.clock.sleep(91)
        self.assertEqual(self.health().snapshot([])["system"]["level"], "unknown")
        self.assertEqual([item["event"] for item in self.inbox()], ["exited", "health", "health"])
        self.clock.sleep(900)
        events = self.inbox()
        self.assertEqual([item["event"] for item in events], ["exited", "health", "health", "health"])
        self.assertEqual([item["level"] for item in events[1:]], ["unknown"] * 3)
        self.assertNotIn("private", json.dumps(events[1:]))

    def test_progress_waits_publish_only_active_codes_independent_of_summary(self):
        health = self.health()
        for label, code in (("CI", "ci"), ("review", "review"), ("user decision", "user"),
                            ("system resources", "resources"), ("build", "build"),
                            ("dependency", "dependency"), ("external service", "external")):
            with self.subTest(code=code):
                sample = reading(summary="Unrelated text")
                sample["state"]["waiting"] = label
                if code in ("resources", "build", "dependency", "external"):
                    sample["state"]["wait_until"] = self.clock() + 30
                health.sample("worker", lambda _: sample)
                public, = health.snapshot(["worker"])["progress"]
                self.assertEqual(public["wait_reason"], code)
                self.assertNotIn("state", public)
                self.assertNotIn("private", json.dumps(public))
        self.clock.sleep(30)
        self.assertNotIn("wait_reason", self.health().snapshot(["worker"])["progress"][0])

    def test_wait_is_hidden_on_expiry_release_or_failed_sampling(self):
        health = self.health()
        sample = dict(reading("warning", "long_wait"), at=self.clock())
        until = self.clock() + 60
        sample["state"] = dict(waiting="build", wait_until=until)
        self.assertEqual(health.view("worker", sample)["wait_reason"], "build")
        for scope in (SYSTEM, COMPOUNDING):
            self.assertNotIn("wait_reason", health.view(scope, sample))
        for state in (dict(waiting="system resources", wait_until=until, released=until),
                      dict(waiting="external service"), dict(waiting="dependency", wait_until="never"),
                      dict(waiting="build", wait_until=self.clock() + 7201), dict(waiting="unknown"),
                      dict(waiting="", wait_until=until)):
            self.assertNotIn("wait_reason", health.view("worker", dict(sample, state=state)))
        health.sample("worker", lambda _: sample)
        health.sample("worker", mock.Mock(side_effect=OSError("private")))
        public, = health.snapshot(["worker"])["progress"]
        self.assertEqual(public["reason"], "probe_failed")
        self.assertNotIn("wait_reason", public)
        self.clock.sleep(91)
        self.assertNotIn("wait_reason", self.health().view("worker", dict(sample, state=dict(waiting="CI"))))

    def test_bad_snapshot_and_failed_probe_do_not_poison_other_samples(self):
        health = self.health()
        self.assertIsNone(health.snapshot([])["system"]["at"])
        health.sample(SYSTEM, lambda _: reading())
        health.sample(SYSTEM, mock.Mock(side_effect=ValueError("private")))
        self.assertEqual(health.snapshot([])["system"]["reason"], "probe_failed")
        self.assertNotIn("private", json.dumps(health.snapshot([])))
        previous = []
        health.sample(SYSTEM, lambda old: previous.append(old) or reading())
        self.assertEqual(previous, [{"raw": "private"}])
        path = health.root / SYSTEM
        for value in ("[", "[]", '{"at":1,"transition":true}', json.dumps(dict(at=self.clock(), level="bad"))):
            path.write_text(value)
            self.assertEqual(health.snapshot([])["system"]["level"], "unknown")
            self.assertEqual(health.events(["worker"]), [])

    def test_slow_pr_does_not_block_watchdog_inbox_or_other_monitors(self):
        self.assign()
        self.assign("second")
        waiting, release = threading.Event(), threading.Event()

        def blocked(task):
            waiting.set()
            release.wait(5)
            raise ValueError("private")

        self.shared.observe_pr = mock.Mock(side_effect=blocked)
        try:
            self.jobs.tick()
            self.assertTrue(waiting.wait(3))
            self.jobs.tick()
            self.assertEqual(self.shared.observe_pr.call_count, 1)
            self.assertEqual(self.inbox(), [])
        finally:
            release.set()
            self.join()
        self.assertEqual(self.logs, ["Cannot update PR: ValueError"] * 2)
        frame = self.health().snapshot(["worker", "second"])
        self.assertEqual(frame["system"]["level"], "ok")
        self.assertEqual(len(frame["progress"]), 2)
        self.assertEqual(frame["compounding"]["level"], "unknown")
        self.clock.sleep(3600)
        self.jobs.tick()
        self.join()
        self.assertFalse(self.inbox(), "a machine asleep for an hour has not observed an hour-long stall")
        for _ in range(10):
            self.clock.sleep(90)
            self.jobs.tick()
            self.join()
        self.assertEqual([item["reason"] for item in self.inbox()], ["stalled", "stalled"])
        self.jobs.schedule("error", 0, mock.Mock(side_effect=OSError("private")))
        self.join()
        self.assertEqual(self.logs[-1], "Cannot update error: OSError")

    def test_untracked_task_never_contacts_github_for_pr_state(self):
        task = self.assign()
        self.jobs.tick()
        self.join()
        self.assertFalse(self.runner.argvs("gh"))
        self.assertEqual(self.inbox(), [])
        task.close("partial", self.clock())
        task.save()
        self.jobs.tick()
        self.join()
        self.assertFalse(self.logs)
        self.assertFalse(self.inbox())

    def test_watchdog_pause_and_monitor_failure_leave_collection_independent(self):
        self.shared.root.mkdir(parents=True, exist_ok=True)
        self.shared.paused.touch()
        self.shared.tick = mock.Mock(return_value="running")
        self.shared.collect = mock.Mock()
        self.shared.sleep = mock.Mock(side_effect=[None, InterruptedError()])
        with mock.patch("autopilot.shared_supervisor.Monitors", return_value=self.jobs), \
                mock.patch.object(self.jobs, "tick") as tick:
            with self.assertRaises(InterruptedError):
                self.shared.watchdog(self.logs.append)
            tick.assert_not_called()
            self.assertFalse(self.jobs.jobs)
            self.shared.paused.unlink()
            tick.side_effect = RuntimeError("private")
            self.shared.sleep = mock.Mock(side_effect=InterruptedError)
            with self.assertRaises(InterruptedError):
                self.shared.watchdog(self.logs.append)
        self.join()
        self.assertEqual(set(self.jobs.jobs), {"rsi", "deputies"})
        self.assertEqual(self.shared.collect.call_count, 3)
        self.assertEqual(self.logs, ["Cannot schedule health checks: RuntimeError"])
