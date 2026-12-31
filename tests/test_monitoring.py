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
        self.assertEqual(self.run_cli("supervisor", "ack", SYSTEM, first["token"])[0], 0)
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
        self.shared.ack(task.id, events[2]["token"])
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
        self.assertEqual([item["event"] for item in self.inbox()], ["exited", "health"])
        self.clock.sleep(900)
        self.assertEqual([item["event"] for item in self.inbox()], ["exited"])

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
        with mock.patch("autopilot.shared_supervisor.Monitors.tick") as tick:
            with self.assertRaises(InterruptedError):
                self.shared.watchdog(self.logs.append)
            tick.assert_not_called()
            self.shared.paused.unlink()
            tick.side_effect = RuntimeError("private")
            self.shared.sleep = mock.Mock(side_effect=InterruptedError)
            with self.assertRaises(InterruptedError):
                self.shared.watchdog(self.logs.append)
        self.assertEqual(self.shared.collect.call_count, 3)
        self.assertEqual(self.logs, ["Cannot schedule health checks: RuntimeError"])
