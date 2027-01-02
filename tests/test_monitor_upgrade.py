"""In-place upgrades must preserve both PR polling and a single tmux owner."""
from contextlib import ExitStack
from unittest import mock

from .support import Case, TmuxSim
from autopilot.agent_messaging import TOKEN
from autopilot.assistants import Assistants
from autopilot.lock import locked
from autopilot.messaging import Principal, SUPERVISOR, USER
from autopilot.monitoring import Health, Monitors
from autopilot.task import Task


class MonitorUpgradeTest(Case):
    def setUp(self):
        super().setUp()
        self.shared = self.app().shared_supervisor
        self.shared.root.mkdir(parents=True)
        self.legacy = self.shared.root / "watchdog.lock"
        self.monitors = self.shared.root / "monitors.lock"
        self.logs = []

    def assign(self):
        task = Task.create(self.home, "Review", self.clock(), "review")
        task.data.update(shared_supervisor=True, shared_dispatched=True, session="autopilot-review")
        task.start_round("review", self.clock())
        task.save()
        return task

    @mock.patch("autopilot.shared_supervisor.subprocess.Popen")
    def test_inbox_only_supplements_an_active_old_watchdog(self, spawn):
        with locked(self.legacy):
            self.shared.inbox(0)  # no assignment
            self.assign()
            self.shared.paused.touch()
            self.shared.inbox(0)
            self.shared.paused.unlink()
            with locked(self.monitors):
                self.shared.inbox(0)
                self.assertEqual(self.run_cli("--json", "supervisor", "watchdog")[0], 0)
                with self.assertRaises(BlockingIOError):
                    self.shared.watchdog(self.logs.append)
        self.shared.inbox(0)  # a stale file is not a watchdog
        self.legacy.unlink()
        self.shared.inbox(0)
        spawn.assert_not_called()

        self.shared.env.update({TOKEN: "private", "CODEX_THREAD_ID": "parent"})
        with locked(self.legacy):
            self.shared.inbox(3)
            spawn.assert_called_once()
            self.assertEqual(spawn.call_args.args[0][-2:], ["supervisor", "watchdog"])
            self.assertTrue(spawn.call_args.kwargs["start_new_session"])
            self.assertNotIn(TOKEN, spawn.call_args.kwargs["env"])
            self.assertNotIn("CODEX_THREAD_ID", spawn.call_args.kwargs["env"])
            spawn.side_effect = OSError("upgrade interrupted")
            self.shared.messages.send(Principal(USER), "review", SUPERVISOR, "Still available?")
            self.assertEqual(self.shared.inbox(0)["events"][0]["event"], "messages")

    def test_legacy_owner_keeps_all_session_control_while_pr_polling_resumes(self):
        self.machine()
        task = self.assign()
        jobs = Monitors(self.shared, self.logs.append)
        self.shared.observe_pr = mock.Mock()
        self.shared.tick = mock.Mock()
        self.shared.collect = mock.Mock()

        def finish(_):
            for job, _ in jobs.jobs.values():
                job.join(3)
                self.assertFalse(job.is_alive())
            task.close("partial", self.clock())
            task.save()

        self.shared.sleep = finish
        with locked(self.legacy), mock.patch("autopilot.shared_supervisor.Monitors", return_value=jobs):
            self.shared.watchdog(self.logs.append)
        self.assertEqual(self.logs, [])
        self.shared.observe_pr.assert_called_once_with("review")
        self.shared.tick.assert_not_called()
        self.shared.collect.assert_not_called()
        health = Health(self.home, self.clock()).snapshot(["review"])
        self.assertEqual(health["progress"][0]["level"], "ok")
        with locked(self.monitors, blocking=False):
            pass  # the monitor-only process retires after the last task

    def test_legacy_watchdog_gets_helper_exit_events_without_a_second_worker_observer(self):
        self.machine()
        sim = TmuxSim(self.runner)
        task = self.assign()
        sim.sessions[task.data["session"]] = "worker"
        pending = Task.create(self.home, "Waiting for dispatch", self.clock(), "waiting")
        pending.data.update(shared_supervisor=True)
        pending.save()
        helpers = Assistants(self.shared)
        helpers.submit(task.id, "Review", self.app().probe, start=True)
        started = helpers.submit(task.id, "Evidence", self.app().probe, start=None, slot=2, worker=True)
        sim.sessions.pop(started["session"])
        remaining = sim.sessions.copy()
        self.shared.sleep = mock.Mock(side_effect=InterruptedError())
        self.shared.collect = mock.Mock()
        before = len(self.runner.argvs("tmux", "list-panes"))
        with locked(self.legacy), mock.patch.object(Monitors, "tick"), self.assertRaises(InterruptedError):
            self.shared.watchdog(self.logs.append)
        self.assertEqual(len(self.runner.argvs("tmux", "list-panes")), before + 1)
        self.shared.collect.assert_not_called()
        self.assertEqual(self.logs, [])
        self.assertEqual(sim.sessions, remaining)
        self.assertFalse(sim.sent)
        event, = self.shared.inbox(0)["events"]
        self.assertEqual((event["event"], event["task"], event["state"]), ("assistant", task.id, "exited"))
        self.assertEqual((event["owner"], event["slot"]), ("worker", 2))
        self.shared.ack(task.id, event["token"])
        self.assertFalse(self.shared.inbox(0)["events"])

    def test_pause_and_handoff_to_new_owner(self):
        self.assign()
        self.shared.paused.touch()
        self.shared.tick = mock.Mock(return_value="running")
        self.shared.collect = mock.Mock()
        with ExitStack() as legacy, mock.patch.object(Monitors, "tick") as sample, \
                mock.patch.object(Monitors, "schedule") as schedule:
            legacy.enter_context(locked(self.legacy))

            def handoff(_):
                if self.shared.paused.exists():
                    self.shared.tick.assert_not_called()
                    sample.assert_not_called()
                    schedule.assert_not_called()
                    legacy.close()
                    self.shared.paused.unlink()
                else:
                    with self.assertRaises(BlockingIOError), locked(self.legacy, blocking=False):
                        self.fail("lost ownership during supervision")
                    raise InterruptedError()

            self.shared.sleep = handoff
            with self.assertRaises(InterruptedError):
                self.shared.watchdog(self.logs.append)
            self.shared.tick.assert_called_once()
            self.shared.collect.assert_called_once()
            sample.assert_called_once()
            self.assertEqual([call.args[0] for call in schedule.call_args_list], ["rsi", "deputies"])
