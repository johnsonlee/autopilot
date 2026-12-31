"""Resource limits are private requests. Only worker reports are replies."""
from unittest import mock

from autopilot.coordination import coordinate
from autopilot.messaging import INNER, SUPERVISOR, USER, Principal
from autopilot.monitor_system import system
from autopilot.resources import GIB, GREEN, RED, YELLOW, ResourceProbe
from autopilot.task import Task
from .support import Case, Result, TmuxSim


class CoordinationTest(Case):
    def setUp(self):
        super().setUp()
        self.home.ensure()
        self.machine()
        self.shared = self.app().shared_supervisor
        self.sim = TmuxSim(self.runner)
        self.sim.sessions[self.shared.session] = "running"
        os_name = mock.patch("autopilot.monitor_system.platform.system", return_value="Darwin")
        os_name.start()
        self.addCleanup(os_name.stop)

    def assign(self, name, **overrides):
        task = Task.create(self.home, name, self.clock(), name)
        task.data.update(shared_supervisor=True, shared_dispatched=True, messaging=True,
                         session=f"autopilot-{name}")
        task.data.update(overrides)
        task.start_round(name, self.clock())
        task.save()
        self.sim.sessions[task.data["session"]] = "running"
        return task

    def tick(self, load=1, *, disk=30, after=30, tasks=None):
        self.clock.sleep(after)
        if tasks is None:
            tasks = list(self.shared.tasks())
        with mock.patch("os.getloadavg", return_value=(load, 1, 1)), mock.patch(
                "shutil.disk_usage", return_value=mock.Mock(free=disk * GIB)):
            reading = system(self.shared, {}, tasks=tasks)
        return coordinate(self.shared, tasks, reading, self.clock())

    def receive(self, task):
        return [m["content"] for m in self.shared.messages.receive(Principal(INNER, task))]

    def reply(self, task, text):
        self.shared.messages.send(Principal(INNER, task), task, SUPERVISOR, text)

    def test_only_local_pressure_and_valid_readings_change_limits(self):
        self.assign("worker")
        with mock.patch("os.cpu_count", return_value=None):
            with self.assertRaises(OSError):
                self.tick()
        with mock.patch("autopilot.resources.tcp_rtt", return_value=None):
            self.assertEqual(self.tick()["state"]["pressure"], GREEN)
        with mock.patch("autopilot.resources.tcp_rtt", return_value=900):
            self.assertEqual(self.tick(15)["state"]["pressure"], YELLOW)
        self.sim.sessions.pop(self.shared.session)
        self.assertEqual(self.tick()["level"], "critical")
        self.assertFalse(self.receive("worker"))
        self.runner.on(["tmux", "list-panes"], Result(124))
        self.assertNotIn("limits", self.tick(40)["state"])
        self.assertFalse(self.receive("worker"))

    def test_capacity_reason_survives_measurement_changes(self):
        self.machine(free_pages=400_000)
        first = self.tick(disk=8)
        self.machine(free_pages=500_000)
        second = self.tick(disk=6)
        self.assertNotEqual(first["summary"], second["summary"])
        self.assertEqual(first["reason"], "disk,memory")
        self.assertEqual(first["reason"], second["reason"])

    def test_unavailable_memory_is_neither_pressure_nor_recovery(self):
        self.assign("worker")
        self.machine(free_pages=0)
        self.assertEqual(self.tick()["state"]["pressure"], RED)
        self.assertIn("limit 0", self.receive("worker")[0])
        for response in (Result(0, "no page counters"), Result(1, "Pages free: 0.")):
            self.runner.on(["vm_stat"], response)
            self.assertIsNone(self.tick()["state"]["pressure"])
        self.assertFalse(self.receive("worker"))
        self.assertEqual(self.tick(disk=1)["state"]["pressure"], RED)
        probe = ResourceProbe(self.runner, system="Linux", sleep=self.clock.sleep,
                              read=lambda _: "MemTotal: 1000 kB")
        self.assertEqual(probe.snapshot("/", sample=0).memory_total, 0)

    def test_partial_reading_cannot_relax_a_red_limit(self):
        self.assign("worker")
        self.machine(free_pages=0)
        self.tick()
        self.assertIn("limit 0", self.receive("worker")[0])
        self.runner.on(["vm_stat"], Result(1))
        for _ in range(2):
            self.assertEqual(self.tick(15)["state"]["limits"], {"worker": "hold"})
        self.machine()
        self.assertEqual(self.tick(15)["state"]["limits"], {"worker": "hold"})
        self.assertFalse(self.receive("worker"))
        self.assertEqual(self.tick(15)["state"]["limits"], {"worker": "serial"})
        self.assertIn("-j1", self.receive("worker")[0])

    def test_stable_yellow_across_restart_and_membership_changes(self):
        self.assign("two")
        self.assign("one")
        self.assign("manual", messaging=False)
        self.assign("pending", shared_dispatched=False)
        self.assign("inactive")
        self.sim.sessions.pop("autopilot-inactive")
        for after in (30, 0, 90):
            self.assertEqual(self.tick(14, after=after)["state"]["limits"], {})
        limits = self.tick(15)["state"]["limits"]
        self.assertEqual(limits, {"one": "serial", "two": "hold"})
        self.assertIn("-j1", self.receive("one")[0])
        self.assertIn("limit 0", self.receive("two")[0])
        self.shared = self.app().shared_supervisor
        self.assertEqual(self.tick(16)["state"]["limits"], limits)
        self.assign("earlier")
        self.assertEqual(self.tick(15)["state"]["limits"], dict(limits, earlier="hold"))
        self.assertEqual(len(self.receive("earlier")), 1)
        self.assertFalse(self.shared.messages.unread(INNER))
        self.sim.sessions.pop("autopilot-one")
        self.assertEqual(self.tick(15)["state"]["limits"], {"earlier": "serial", "two": "hold"})
        self.assertIn("-j1", self.receive("earlier")[0])
        self.assertFalse(self.shared.messages.unread(USER))
        self.assertFalse(self.sim.sent)

    def test_resumed_worker_cannot_reclaim_its_old_slot(self):
        self.assign("second")
        self.assign("first")
        self.tick(15)
        self.tick(15)
        self.receive("second")
        self.receive("first")
        self.sim.sessions.pop("autopilot-first")
        self.assertEqual(self.tick(15)["state"]["limits"], {"second": "serial"})
        self.sim.sessions["autopilot-first"] = "running"
        self.assertEqual(self.tick(15)["state"]["limits"], {"second": "serial", "first": "hold"})
        self.assertIn("limit 0", self.receive("first")[0])
        self.assertEqual(len(self.receive("second")), 1)

    def test_escalation_staggered_release_and_late_resume(self):
        self.assign("one")
        self.assign("two")
        self.tick(15)
        self.tick(15)
        self.tick(disk=1)
        self.assertEqual(len(self.receive("one")), 2)
        self.assertEqual(len(self.receive("two")), 1, "already held")
        self.assign("third")
        self.assertEqual(self.tick(15)["metrics"]["workers_limited"], 3)
        self.assertIn("progress(wait=resources", self.receive("third")[0])
        self.sim.sessions.pop("autopilot-third")
        self.assertEqual(self.tick()["reason"], "release_pending")
        self.assertEqual(self.tick(after=120)["level"], "warning")
        self.assertFalse(self.shared.messages.unread(INNER))
        released = self.tick()
        self.assertEqual(released["level"], "ok")
        self.assertEqual(released["state"]["limits"], {})
        self.assertIn("Wait 0s", self.receive("one")[0])
        self.assertIn("Wait 30s", self.receive("two")[0])
        self.assertFalse(self.receive("third"))
        self.sim.sessions["autopilot-third"] = "running"
        self.tick()
        self.assertIn("wait=none", self.receive("third")[0])
        self.tick()
        self.assertFalse(self.shared.messages.unread(INNER))

    def test_only_matching_worker_reports_count_and_never_consume_inbox(self):
        self.assign("first")
        self.assign("second")
        self.tick(15)
        self.tick(15)
        first = self.receive("first")[0].split()[0]
        second = self.receive("second")[0].split()[0]
        self.reply("second", f"{first} applied jobs=0")
        self.reply("first", f"{first} applied")
        self.shared.messages.send(Principal(USER), "first", SUPERVISOR, f"{first} applied jobs=0")
        overdue = self.tick(15, after=180)
        self.assertEqual(overdue["metrics"]["coordination_pending"], 2)
        self.assertIn("unconfirmed", overdue["reason"])
        self.reply("first", f"{first} applied jobs=1")
        self.reply("second", f"{second} blocked jobs=1 private reason")
        result = self.tick(15)
        self.assertEqual(result["metrics"]["coordination_pending"], 0)
        self.assertEqual(result["metrics"]["coordination_blocked"], 1)
        self.assertNotIn("private reason", str(result))
        self.reply("second", f"{second} applied jobs=1")
        self.assertEqual(self.tick(15)["metrics"]["coordination_blocked"], 1)
        self.reply("second", f"{second} applied jobs=0")
        self.assertEqual(self.tick(15)["metrics"]["coordination_blocked"], 0)
        self.assertEqual(len(self.shared.messages.receive(Principal(SUPERVISOR))), 7)
        self.tick(40)
        self.reply("first", f"{first} applied jobs=0")
        self.assertEqual(self.tick(40)["metrics"]["coordination_pending"], 1)

    def test_closed_task_does_not_block_others_and_failed_release_retries(self):
        closed = self.assign("closed")
        self.assign("open")
        snapshot = list(self.shared.tasks())
        closed.close("partial", self.clock())
        closed.save()
        self.assertEqual(self.tick(30, tasks=snapshot)["metrics"]["coordination_failed"], 1)
        self.assertFalse(self.receive("closed"))
        self.assertEqual(len(self.receive("open")), 1)
        self.tick()
        with mock.patch.object(self.shared.messages, "send_in", side_effect=PermissionError()):
            self.assertEqual(self.tick()["reason"], "release_pending")
        self.assertEqual(self.tick()["level"], "ok")
        self.assertEqual(len(self.receive("open")), 1)

    def test_pause_or_interrupted_commit_cannot_leave_half_a_plan(self):
        self.assign("first")
        self.assign("second")
        self.shared.root.mkdir(parents=True, exist_ok=True)
        self.shared.paused.touch()
        self.tick(40)
        self.assertFalse(self.shared.messages.unread(INNER))
        self.shared.paused.unlink()
        with mock.patch("autopilot.coordination._reply", side_effect=OSError()):
            with self.assertRaises(OSError):
                self.tick(40)
        self.assertFalse(self.shared.messages.unread(INNER))
        self.assertEqual(self.tick(40)["metrics"]["workers_limited"], 2)
        self.assertEqual(len(self.receive("first")), 1)
        self.assertEqual(len(self.receive("second")), 1)
