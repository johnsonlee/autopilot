"""Review ongoing work without waiting for a retrospective or opening an inbox."""
import json
import threading
from unittest import mock

from .support import Case, Result, TmuxSim

from autopilot.assistants import MARKER
from autopilot.console import Console
from autopilot.messaging import Principal, SUPERVISOR
from autopilot.monitoring import Health
from autopilot.monitor_progress import progress
from autopilot.storage import durable_json
from autopilot.task import Task


class LiveReviewTest(Case):
    def setUp(self):
        super().setUp()
        self.sim = TmuxSim(self.runner)
        self.shared = self.app().shared_supervisor
        self.rsi = self.shared.rsi
        self.live = self.rsi.active
        self.shared.ensure = mock.Mock()
        self.session = self.rsi.command("start")["session"]
        self.worker = self.assign("private-task")
        self.assign("not-dispatched", False)
        self.call = self.patched("service_brief", Result(0, "OK"))
        self.capacity = self.patched("available", True)

    def patched(self, name, value):
        patch = mock.patch("autopilot.rsi_live." + name, return_value=value)
        self.addCleanup(patch.stop)
        return patch.start()

    def assign(self, name, dispatched=True):
        task = Task.create(self.home, "Private title", self.clock(), name)
        task.data.update(shared_supervisor=True, shared_dispatched=dispatched)
        task.start_round("Private goal", self.clock())
        task.save()
        return task

    def sample(self, task=None, reason="", wait="", **changes):
        task = task or self.worker
        def probe(previous):
            view = progress(task, previous, self.clock())
            view["metrics"].update(changes)
            view.update(reason=reason, level="warning" if reason else "ok", summary="Private summary")
            view["state"]["waiting"] = wait
            return view
        Health(self.home, self.clock()).sample(task.id, probe)
        self.live.scan()

    def events(self):
        return [e for e in self.shared.inbox(0)["events"] if e["task"] == "@rsi"]

    def test_live_checks_precede_closure_and_do_not_echo_private_data(self):
        self.live.scan()
        self.assertEqual(self.live.progress(self.live.tasks()), [])
        self.sample()
        self.capacity.return_value = False
        self.rsi.step()
        self.call.assert_not_called()
        self.capacity.return_value = True
        self.call.return_value = Result(0, "CHECK Verify the first receipt.")
        self.rsi.step()
        prompt = self.call.call_args.args[4]
        self.assertNotIn("private", prompt.lower())
        self.assertEqual(json.loads(prompt)["current"]["round"], 1)
        event, = self.events()
        self.assertEqual((event["subject"], event["proposal"]), ("private-task", "Verify the first receipt."))
        self.assertIsNone(self.rsi.event())  # The Telegram bridge gets no task advice.
        console = Console(self.home, self.runner, None, supervisor=self.shared)
        info = console.overview()["supervisor"]["rsi"]["active"]
        self.assertNotIn(event["token"], json.dumps(info))
        self.assertEqual(info[0]["proposal"], event["proposal"])
        self.live.scan()
        self.live.review()
        self.call.assert_called_once()
        self.assertTrue(self.rsi.command("status")["pending"])
        self.assertEqual(self.events(), [event])
        with self.assertRaises(ValueError):
            self.shared.ack("@rsi", "live-other")
        self.shared.ack("@rsi", event["token"])
        self.live.scan()
        self.assertEqual(self.events(), [])
        self.assertTrue(self.rsi.command("status")["active"][0]["acknowledged"])
        with self.assertRaises(ValueError):
            self.shared.ack("@rsi", event["token"])

    def test_model_advice_expires_on_progress(self):
        self.sample()
        self.call.return_value = Result(0, "CHECK Establish a baseline.")
        self.live.review()
        self.assertEqual(len(self.events()), 1)
        self.sample(done=1)
        self.assertFalse(self.events())

    def test_damaged_counters_do_not_enter_a_brief_and_old_receipts_are_rejected(self):
        self.sample(retries=2)
        stale = self.events()[0]["token"]
        self.call.return_value = Result(0, "CHECK Inspect the missing receipt.")
        self.live.review()
        with self.assertRaises(ValueError):
            self.shared.ack("@rsi", stale)
        rows = self.live.records()
        rows[self.worker.id]["prior"]["extra"] = "Private text"
        durable_json(self.live.path, rows)
        self.assertEqual(self.events(), [])
        self.live.scan()
        self.live.review()
        self.assertNotIn("Private text", self.call.call_args.args[4])
        self.assertEqual(self.call.call_count, 2)

    def test_defer_real_waits_prioritize_risk_and_retire_stale_findings(self):
        other = self.assign("other")
        self.sample(wait="CI", seconds=800)
        self.live.review()
        self.call.assert_not_called()
        self.assertEqual(self.events(), [])
        self.sample(reason="long_wait", wait="CI")
        self.assertIn("wait", self.events()[0]["proposal"])
        self.sample(reason="long_wait", wait="user decision", seconds=7380)
        self.assertIn("Check for a reply", self.events()[0]["proposal"])
        self.sample(reason="failed_rounds")
        self.assertIn("rounds", self.events()[0]["proposal"])
        self.sample(seconds=600)
        self.assertIn("10 active minutes", self.events()[0]["proposal"])
        self.sample(other)
        self.sample(retries=2)
        self.live.review()
        self.assertEqual(json.loads(self.call.call_args.args[4])["current"]["retries"], 2)
        event, = self.events()
        self.assertIn("obstacle", event["proposal"])
        self.shared.paused.touch()
        self.assertEqual(self.events(), [])
        self.shared.paused.unlink()
        self.clock.sleep(91)
        self.live.scan()
        self.assertEqual(self.events(), [])
        self.sample(retries=3)
        self.assertEqual(self.events(), [event])
        self.sample()
        with self.assertRaises(ValueError):
            self.shared.ack("@rsi", event["token"])
        self.sample(retries=2)
        self.assertNotEqual(self.events()[0]["token"], event["token"])
        self.worker.data["status"] = "closed"
        self.worker.save()
        self.assertEqual(self.events(), [])
        self.live.scan()
        self.assertNotIn(self.worker.id, self.live.path.read_text())

    def test_model_budget_and_late_results(self):
        self.sample()
        self.live.review()
        for seconds, done in ((60, 1), (600, 0)):
            self.clock.sleep(seconds)
            self.sample(done=done)
            self.live.review()
        self.call.assert_called_once()
        self.sample(done=1)
        self.call.side_effect = OSError("private")
        self.live.review()
        self.assertTrue(self.rsi.command("status")["active"][0]["error"])
        self.assertNotIn("private", str(self.live.progress(self.live.tasks())[0].get("proposal")))
        def changed(*args):
            self.sample(wait="user decision")
            return Result(0, "CHECK Outdated.")
        self.call.side_effect = changed
        self.sample(retries=2)
        self.live.review()
        self.assertEqual(self.events(), [])
        self.assertNotIn("Outdated", self.live.path.read_text())

    def test_scans_continue_during_slow_retrospective_and_publish_blockers(self):
        self.sample()
        self.shared.env[MARKER] = self.session
        entered, release = threading.Event(), threading.Event()
        def slow():
            entered.set()
            release.wait(3)
        def sleep(seconds):
            self.assertEqual(seconds, 60)
            self.assertTrue(entered.wait(2))
            if not self.clock.slept:
                self.shared.messages.todo(Principal(SUPERVISOR), self.worker.id, "Secret", status="blocked")
                self.clock.sleep(seconds)
            else:
                self.assertIn("blocked", self.events()[0]["proposal"])
                release.set()
                self.shared.paused.touch()
        self.rsi.review.step = slow
        self.shared.sleep = sleep
        self.rsi.run()

    def test_serial_review_restarts_after_a_completed_turn(self):
        self.sample()
        self.shared.env[MARKER] = self.session
        self.shared.sleep = mock.Mock()
        def pause_after_two(_):
            if self.shared.sleep.call_count == 2:
                self.shared.paused.touch()
        self.shared.sleep.side_effect = pause_after_two
        with mock.patch("autopilot.rsi.ThreadPoolExecutor") as pool:
            executor = pool.return_value.__enter__.return_value
            self.rsi.run()
            self.assertEqual(executor.submit.call_count, 2)
            executor.submit.return_value.result.assert_called_once()
