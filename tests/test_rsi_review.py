"""Exercise the RSI reviewer with published retrospectives and a scripted CLI."""
import json
from unittest import mock

from tests.support import Result
from tests.test_retro import RetroCase

from autopilot.rsi_review import LIMIT, Review
from autopilot.storage import durable_json


class ReviewTest(RetroCase):
    def setUp(self):
        super().setUp()
        self.machine()
        def goal(cwd, objective, prompt, timeout, request):
            self.assertEqual(cwd, self.review.root)
            self.assertEqual(timeout, 600)
            self.assertIn("measurable test", objective)
            return self.runner.run(["codex", "app-server"], input=prompt)
        patch = mock.patch("autopilot.assistants.run_goal", side_effect=goal)
        patch.start()
        self.addCleanup(patch.stop)
        for patch in (mock.patch("autopilot.rsi_review.platform.system", return_value="Darwin"),
                      mock.patch("autopilot.resources.shutil.disk_usage", return_value=mock.Mock(free=64 * 2**30))):
            patch.start()
            self.addCleanup(patch.stop)
        self.shared = self.app().shared_supervisor
        self.review = Review(self.shared)
        self.review.root.mkdir(parents=True)
        self.state = self.home.retro / "state.json"

    def publish(self, number):
        self.close("private-task-%d" % number, 1000 + number,
                   sightings=[("private-key", "blocked", 10, "")])
        return self.refresh()[1]["synthesis"]["id"]

    def cover(self, token):
        durable_json(self.home.retro / "analysis.json", {"covers": token})
        self.assertFalse(self.refresh()[1]["synthesis"]["needed"])

    def test_retrospective_coverage_does_not_acknowledge_a_review(self):
        self.publish(1)
        token = self.publish(2)
        self.runner.on(["codex"], Result(0, "Check the ledger."))
        self.review.step()
        event, progress = self.review.event(), self.review.progress()
        self.cover(token)
        restarted = Review(self.shared)
        restarted.step()
        self.assertEqual(restarted.event(), event)
        self.assertEqual(restarted.progress(), progress)
        restarted.ack(token)
        self.assertIsNone(restarted.event())
        self.assertEqual(restarted.progress()["latest"], dict(progress["latest"], acknowledged=True))
        restarted.step()
        self.assertEqual(len(self.runner.argvs("codex")), 1)

    def test_synthesis_finished_before_start_or_during_a_review(self):
        self.publish(1)
        self.cover(self.publish(2))
        self.review.step()
        self.assertFalse(self.runner.argvs("codex"))
        self.assertEqual(self.review.progress()["phase"], "idle")
        token = self.publish(3)

        def finish(*args):
            self.cover(token)
            self.assertEqual(self.review.progress()["phase"], "reviewing")
            return Result(0, "Check again.")

        self.runner.on(["codex"], finish)
        self.review.step()
        self.assertEqual(self.review.event()["proposal"], "Check again.")
        self.assertEqual(self.review.progress()["phase"], "pending")
        self.publish(4)
        self.assertIsNone(self.review.event())
        with self.assertRaises(ValueError):
            self.review.ack(token)

    def test_covered_legacy_review_uses_only_its_public_result(self):
        self.publish(1)
        token = self.publish(2)
        self.cover(token)
        path = self.review.root / (token + ".json")
        durable_json(path, {"proposal": "Measure retries. token=private", "debug": "private"})
        result = self.review.progress()
        self.assertEqual(result["phase"], "pending")
        self.assertIsNone(result["signals"])
        self.assertNotIn("private", json.dumps(result))
        self.assertEqual(result["latest"]["proposal"], self.review.event()["proposal"])
        self.review.ack(token)
        self.assertTrue(self.review.progress()["latest"]["acknowledged"])
        self.assertFalse(self.runner.argvs("codex"))

    def test_review_progress_is_read_only_and_keeps_one_redacted_receipt(self):
        self.assertEqual(self.review.progress(), dict(phase="idle", latest=None, started_at=None, signals=None))
        self.publish(1)
        token = self.publish(2)
        queued = self.review.progress()
        self.assertEqual(queued["phase"], "queued")
        self.assertEqual(queued["signals"], dict(repeated=1, relapsed=0, validated=0))
        def review(*args):
            progress = self.review.progress()
            self.assertEqual(progress["phase"], "reviewing")
            self.assertEqual(progress["started_at"], self.shared.clock())
            return Result(0, "Verify twice. token=private-value")
        self.runner.on(["codex"], review)
        self.review.step()
        event = self.review.event()
        pending = self.review.progress()
        self.assertEqual(pending["phase"], "pending")
        self.assertEqual(pending["latest"], dict(proposal=event["proposal"], acknowledged=False,
                                                  at=self.shared.clock(), signals=queued["signals"]))
        self.assertEqual(event, self.review.event())
        self.review.ack(token)
        ack = Review(self.shared).progress()
        self.assertEqual(ack["phase"], "acknowledged")
        self.assertEqual(ack["latest"], dict(pending["latest"], acknowledged=True))
        for snapshot in (queued, pending, ack):
            self.assertNotIn("private", json.dumps(snapshot))
            self.assertNotIn(token, json.dumps(snapshot))
        self.assertIsNone(self.review.event())
        self.publish(3)
        self.assertEqual(self.review.progress()["latest"], ack["latest"])
        self.runner.on(["codex"], Result(1, "private failure"))
        self.review.step()
        failure = self.review.progress()
        self.assertEqual(failure["phase"], "error")
        self.assertNotIn("private", failure["latest"]["error"])
        self.review.ack(self.review.event()["token"])
        self.state.unlink()
        self.assertEqual(self.review.progress()["latest"], dict(failure["latest"], acknowledged=True))

    def test_missing_or_malformed_review_metadata_cannot_leak_into_progress(self):
        self.publish(1)
        token = self.publish(2)
        path = self.review.root / (token + ".json")
        durable_json(self.review.receipt, dict(proposal="Retry token=private", at="private",
                                               signals={"repeated": "private"}, debug="private"))
        self.assertNotIn("private", json.dumps(self.review.progress()))
        path.write_text("{")
        self.assertEqual(self.review.progress()["phase"], "unknown")
        durable_json(path, {})
        self.assertEqual(self.review.progress()["phase"], "acknowledged")
        self.assertIsNone(self.review.progress()["latest"])
        durable_json(path, {"proposal": "Legacy result"})
        self.assertIsNone(self.review.progress()["latest"]["at"])
        self.review.ack(token)
        self.assertEqual(self.review.progress()["latest"]["proposal"], "Legacy result")

    def test_only_new_evidence_runs_once_and_yields_one_advisory_event(self):
        self.review.step()
        self.publish(1)
        self.review.step()
        self.assertFalse(self.runner.calls)
        token = self.publish(2)
        snapshot = self.tree()
        self.runner.on(["codex"], Result(0, "Check twice. token=private-value " + "x" * LIMIT))
        self.review.step()
        command, prompt = self.runner.calls[-1]
        self.assertEqual(command, ["codex", "app-server"])
        self.assertIn('"repeated": 1', prompt)
        self.assertIn('"lost_seconds": 20', prompt)
        self.assertNotIn("private", prompt)
        self.assertEqual(snapshot, self.tree())
        event = self.review.event()
        self.assertEqual((event["task"], event["event"], event["token"]), ("@rsi", "improvement", token))
        self.assertNotIn("private", json.dumps(event))
        self.assertIn("[REDACTED]", event["proposal"])
        self.assertEqual(len(event["proposal"]), LIMIT)
        self.assertIn("supervisor ack @rsi " + token, event["next"])
        with self.assertRaises(ValueError):
            self.review.ack("../wrong")
        restarted = Review(self.shared)
        self.assertEqual(restarted.event(), event)
        restarted.ack(token)
        self.assertIsNone(self.review.event())
        with self.assertRaises(ValueError):
            restarted.ack(token)
        restarted.step()
        self.assertEqual(len(self.runner.argvs("codex")), 1)
        for n in (3, 4):
            self.publish(n)
            restarted.step()
            self.assertIn("Check twice.", self.runner.calls[-1][1])
            self.assertNotIn("private", self.runner.calls[-1][1])
        self.assertEqual(len(json.loads(self.review.history.read_text())["text"]), 2 * LIMIT)

    def test_corrupt_pending_or_incomplete_evidence_is_ignored(self):
        self.publish(1)
        token = self.publish(2)
        state = json.loads(self.state.read_text())
        for bad in ("[", "[]", '{"pending":null}', '{"pending":null,"synthesis":{"needed":true,"id":"../bad"}}',
                    json.dumps(dict(state, synthesis={"needed": True, "id": token, "reasons": []})),
                    json.dumps(dict(state, synthesis={"needed": False, "id": token, "reasons": ["repeated:k"]})),
                    json.dumps(dict(state, synthesis={"needed": True, "id": token, "reasons": ["unknown"]})),
                    json.dumps(dict(state, pending={"reason": "refresh"}))):
            self.state.write_text(bad)
            self.review.step()
            self.assertIsNone(self.review.event())
        self.assertFalse(self.runner.calls)
        durable_json(self.state, state)
        (self.home.retro / "index.json").unlink()
        self.review.step()
        self.assertFalse(self.runner.argvs("codex"))
        path = self.review.root / (token + ".json")
        for bad in ("{", "[]", '{"proposal":1}'):
            path.write_text(bad)
            self.assertIsNone(self.review.event())

    def test_pressure_defers_and_changed_evidence_discards_stale_response(self):
        self.publish(1)
        self.publish(2)
        with mock.patch("autopilot.rsi_review.ResourceProbe.snapshot", side_effect=OSError):
            self.review.step()
        self.machine(load=50)
        self.review.step()
        self.machine(load=13)
        self.review.step()
        self.assertFalse(self.runner.argvs("codex"))
        self.machine()

        def changed(*args):
            self.publish(3)
            return Result(0, "stale proposal")

        self.runner.on(["codex"], changed)
        self.review.step()
        self.assertIsNone(self.review.event())
        self.assertFalse(self.review.history.exists())
        self.runner.on(["codex"], Result(0, "fresh proposal"))
        self.review.step()
        self.assertEqual(self.review.event()["proposal"], "fresh proposal")
        self.publish(4)
        self.assertIsNone(self.review.event())

    def test_print_cli_receives_the_goal_and_evidence_on_stdin(self):
        self.shared.configure("claude")
        self.publish(1)
        self.publish(2)
        self.runner.on(["claude"], Result(0, "Measure retries."))
        self.review.step()
        command, prompt = self.runner.calls[-1]
        self.assertTrue(prompt.startswith("/goal Review Autopilot"))
        self.assertIn('"repeated": 1', prompt)
        self.assertNotIn(prompt, command)
        self.assertEqual(self.review.event()["proposal"], "Measure retries.")

    def test_interrupted_claim_is_reported_once_and_never_replayed(self):
        self.publish(1)
        token = self.publish(2)
        durable_json(self.review.root / (token + ".json"), {"running": True})
        self.assertIsNone(self.review.event())
        self.review.step()
        self.assertIn("interrupted", self.review.event()["error"])
        self.review.ack(token)
        self.review.step()
        self.assertFalse(self.runner.argvs("codex"))
        self.assertIsNone(self.review.event())

    def test_interrupted_native_review_resumes_its_evidence_id(self):
        self.publish(1)
        token = self.publish(2)
        durable_json(self.review.root / (token + ".json"), {"running": True})
        durable_json(self.review.root / "thread.json",
                     {"id": "e6400122-6032-423c-86bd-7b776ddd00c0", "pending": token})
        with mock.patch("autopilot.assistants.run_goal", return_value=Result(0, "Measure again.")) as goal:
            self.review.step()
            self.review.step()
        goal.assert_called_once()
        self.assertEqual(goal.call_args.args[-1], token)
        self.assertEqual(self.review.event()["proposal"], "Measure again.")

    def test_failed_reviews_never_publish_cli_output_or_retry_the_same_signal(self):
        self.publish(1)
        for number, failure in enumerate((Result(1, "secret diagnostic"), Result(0, " "),
                                          mock.Mock(side_effect=OSError("secret"))), 2):
            self.publish(number)
            self.runner.on(["codex"], failure)
            self.review.step()
            self.assertNotIn("secret", self.review.event()["error"])
            Review(self.shared).step()
            self.assertEqual(len(self.runner.argvs("codex")), number - 1)
