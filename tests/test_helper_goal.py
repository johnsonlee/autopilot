"""Exercise the read-only service goal over a scripted Codex RPC stream."""
import io
import json
import os
from unittest import mock
from uuid import uuid4

from .support import Case, Result
from autopilot.agent_messaging import TOKEN
from autopilot.helper_goal import codex_goal_digest, goal_digest, pending_goal, run_goal
from autopilot.storage import durable_json


class HelperGoalTest(Case):
    def setUp(self):
        super().setUp()
        self.thread = str(uuid4())
        self.state = self.root / "thread.json"
        self.objective = "Review each new brief."
        self.prompt = "Inspect evidence only."
        patch = mock.patch("autopilot.helper_goal.subprocess.Popen")
        self.spawn = patch.start()
        self.addCleanup(patch.stop)
        self.process = self.spawn.return_value.__enter__.return_value

    def goal(self, status):
        return {"goal": {"status": status, "objective": self.objective} if status else None}

    def execute(self, *frames, request=""):
        sequence = []
        index = 0
        for frame in frames:
            if "method" not in frame:
                index += 1
                frame = {"id": index, "result": frame}
            sequence.append(json.dumps(frame) + "\n")
        self.process.stdin = io.StringIO()
        self.process.stdout = io.StringIO("".join(sequence))
        with mock.patch.dict(os.environ, {TOKEN: "sensitive", "CODEX_THREAD_ID": "caller"}):
            result = run_goal(self.root, self.objective, self.prompt, 600, request)
        self.calls = [json.loads(line) for line in self.process.stdin.getvalue().splitlines()]
        self.methods = [call.get("method") for call in self.calls]
        return result

    def item(self, kind="agentMessage", phase=None, text="Answer", turn="new"):
        return {"method": "item/completed", "params": {"threadId": self.thread, "turnId": turn,
                "item": {"type": kind, "phase": phase, "text": text}}}

    def done(self, status="completed"):
        return {"method": "turn/completed", "params": {"threadId": self.thread,
                "turn": {"id": "new", "status": status}}}

    def test_one_goal_one_activation_and_only_the_final_answer(self):
        result = self.execute({}, {"thread": {"id": self.thread}}, {}, {}, {},
                              {"method": "approve", "id": 77},
                              {"method": "turn/completed", "params": {"threadId": "other"}},
                              {"method": "turn/started", "params": {"threadId": self.thread}},
                              self.item("tool"), self.item(phase="commentary"),
                              self.item(phase="final_answer", text="  Verified. "),
                              self.done(), self.goal("complete"), {})
        self.assertEqual(result, Result(0, "Verified."))
        self.assertEqual(json.loads(self.state.read_text()), {"id": self.thread})
        self.assertEqual(self.methods, ["initialize", "initialized", "thread/start", "thread/goal/set",
                                       "thread/inject_items", "thread/goal/set", None, "thread/goal/get",
                                       "thread/goal/set"])
        self.assertEqual(self.calls[2]["params"]["sandbox"], "read-only")
        self.assertEqual(self.calls[2]["params"]["approvalPolicy"], "never")
        self.assertEqual(self.calls[3]["params"]["objective"], self.objective)
        self.assertEqual(self.calls[4]["params"]["items"], [{"type": "message", "role": "user",
                         "content": [{"type": "input_text", "text": self.prompt}]}])
        self.assertEqual([self.calls[n]["params"]["status"] for n in (3, 5, 8)], ["paused", "active", "paused"])
        self.assertIn("error", self.calls[6])
        command = self.spawn.call_args.args[0]
        self.assertEqual(command[-2:], ["--disable", "multi_agent"])
        self.assertNotIn(self.prompt, command)
        for key in (TOKEN, "CODEX_THREAD_ID"):
            self.assertNotIn(key, self.spawn.call_args.kwargs["env"])
        self.process.kill.assert_called_once()

    def test_restore_uses_same_thread_and_parks_before_reopening_an_interrupted_goal(self):
        durable_json(self.state, {"id": self.thread})
        for status in ("active", "paused", "complete"):
            prep = [] if status == "paused" else [{}]
            result = self.execute({}, self.goal(status), *prep, {}, {}, {}, self.item(),
                                  self.done(), self.goal("active"), {})
            self.assertEqual(result, Result(0, "Answer"))
            resume = self.methods.index("thread/resume")
            params = self.calls[resume]["params"]
            self.assertEqual(params["threadId"], self.thread)
            self.assertEqual(params["sandbox"], "read-only")
            self.assertNotIn("thread/start", self.methods)
            self.assertNotIn("turn/start", self.methods)
            if prep:
                self.assertEqual(self.calls[resume - 1]["params"]["status"], "paused")
            self.assertEqual(self.methods[resume + 1], "thread/inject_items")
            self.assertEqual(self.calls[resume + 2]["params"], {"threadId": self.thread, "status": "active"})

    def test_never_overrides_an_operator_or_a_limit(self):
        durable_json(self.state, {"id": self.thread})
        for status in (None, "usageLimited", "blocked", "budgetLimited"):
            self.assertEqual(self.execute({}, self.goal(status)), Result(1))
            self.assertEqual(self.methods[-1], "thread/goal/get")
        self.assertEqual(self.execute({}, {"goal": {"objective": "unrelated"}}), Result(1))
        self.assertNotIn("thread/resume", self.methods)
        self.assertEqual(self.execute({}, self.goal("paused"), {}, {}, {}, self.item(),
                                      self.done(), self.goal("blocked")), Result(1))
        self.assertEqual(self.methods[-1], "thread/goal/get")

    def test_disconnect_and_incomplete_answers_fail_closed(self):
        durable_json(self.state, {"id": self.thread})
        prefix = ({}, self.goal("paused"), {}, {}, {})
        self.assertEqual(self.execute(*prefix), Result(1))
        self.assertEqual(self.execute(*prefix, self.item(turn="other"), self.done(), self.goal("paused")), Result(1))
        self.assertEqual(self.execute(*prefix, self.item(), self.done("interrupted"), self.goal("paused")), Result(1))
        self.spawn.side_effect = OSError("secret details")
        self.assertEqual(run_goal(self.root, self.objective, self.prompt, 600), Result(1))

    def test_long_goals_match_only_original_codex_attachments(self):
        def digest(path):
            return codex_goal_digest(f"Read the Codex goal objective file at {path} before continuing.")
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(self.root)}):
            path = self.root / "attachments" / str(uuid4()) / "goal-objective.md"
            path.parent.mkdir(parents=True)
            brief = "Detailed brief\n" * 500
            path.write_text(brief)
            self.assertEqual(digest(path), goal_digest(brief))
            path.write_text("another task")
            self.assertNotEqual(digest(path), goal_digest(brief))
            self.assertIsNone(digest(path.with_name("other.md")))
            self.assertIsNone(digest(self.state))
            path.unlink()
            self.assertIsNone(digest(path))
            self.state.write_text(brief)
            path.symlink_to(self.state)
            self.assertIsNone(digest(path))

    def test_handoff_replaces_role_before_resuming_the_same_thread(self):
        old = {"goal": {"status": "complete", "objective": "Previous task"}}
        transfer = dict(id=self.thread, handoff=goal_digest("Previous task"))
        for before in (old, self.goal("paused")):  # also recover after changing the objective
            durable_json(self.state, transfer)
            result = self.execute({}, before, {}, {}, {}, {}, {}, self.item(), self.done(),
                                  self.goal("active"), {}, request="new")
            self.assertEqual(result, Result(0, "Answer"))
            self.assertNotIn("thread/start", self.methods)
            self.assertEqual(self.methods[2:6], ["thread/goal/get", "thread/goal/set", "thread/resume",
                                                 "thread/inject_items"])
            self.assertEqual(self.calls[3]["params"], dict(threadId=self.thread, objective=self.objective,
                                                           status="paused"))
            self.assertEqual(self.calls[4]["params"], dict(threadId=self.thread, cwd=str(self.root),
                                                           excludeTurns=True, developerInstructions=self.objective,
                                                           sandbox="read-only", approvalPolicy="never"))
            self.assertEqual(self.calls[5]["params"]["items"][0]["role"], "developer")
            self.assertEqual(json.loads(self.state.read_text()), {"id": self.thread})
        for goal in (self.goal("active"), {"goal": dict(status="complete", objective="Unrelated")}):
            durable_json(self.state, transfer)
            self.assertEqual(self.execute({}, goal), Result(1))
            self.assertNotIn("thread/resume", self.methods)
            self.assertEqual(json.loads(self.state.read_text()), transfer)

    def test_timeout_terminates_the_cli_and_returns_no_output(self):
        with mock.patch("autopilot.helper_goal.threading.Timer") as timer:
            timer.return_value.start.side_effect = lambda: timer.call_args.args[1]()
            self.assertEqual(self.execute(), Result(124))
            self.assertEqual(timer.call_args.args[0], 600)
            self.process.kill.assert_called()
            timer.return_value.cancel.assert_called_once()

    def test_only_durable_request_on_valid_thread_can_resume(self):
        self.assertFalse(pending_goal(self.root, "review-5"))
        for invalid in ({}, {"id": "invalid", "pending": "review-5"}, {"id": self.thread}):
            durable_json(self.state, invalid)
            self.assertFalse(pending_goal(self.root, "review-5"))
        first = ({}, self.goal("paused"), {}, {}, {})
        self.assertEqual(self.execute(*first, self.done("interrupted"), request="review-5"), Result(125))
        self.assertTrue(pending_goal(self.root, "review-5"))
        self.assertFalse(pending_goal(self.root, "review-6"))
        self.assertEqual(self.execute({}, self.goal("active"), {}, {}, {}, self.item(),
                                      self.done(), self.goal("active"), {}, request="review-5"), Result(0, "Answer"))
        self.assertNotIn("thread/start", self.methods)
        self.assertNotIn("thread/inject_items", self.methods)
        self.assertEqual(self.methods.count("thread/resume"), 1)
        self.assertEqual(sum(call.get("params", {}).get("status") == "active" for call in self.calls), 1)
        self.assertFalse(pending_goal(self.root, "review-5"))
        self.assertEqual(json.loads(self.state.read_text()), {"id": self.thread})

    def test_disconnected_activation_cannot_inject_the_same_brief_twice(self):
        self.assertEqual(self.execute({}, {"thread": {"id": self.thread}}, {}, {}, request="first"), Result(125))
        self.assertTrue(pending_goal(self.root, "first"))
        self.assertEqual(self.execute({}, self.goal("paused"), {}, {}, request="first"), Result(125))
        self.assertNotIn("thread/inject_items", self.methods)
        self.assertEqual(self.execute({}, self.goal("paused"), {}, {}, {}, request="next"), Result(125))
        self.assertEqual(self.methods.count("thread/inject_items"), 1)
        self.assertTrue(pending_goal(self.root, "next"))
        self.assertFalse(pending_goal(self.root, "first"))
        self.assertEqual(self.execute({}, self.goal("complete"), request="next"), Result(1))
        self.assertEqual(self.methods[-1], "thread/goal/get")
        self.assertFalse(pending_goal(self.root, "next"))

    def test_terminal_failures_cannot_replay_or_override_limits(self):
        for status in (None, "blocked", "budgetLimited", "usageLimited"):
            durable_json(self.state, {"id": self.thread, "pending": "brief"})
            self.assertEqual(self.execute({}, self.goal(status), request="brief"), Result(1))
            self.assertFalse(pending_goal(self.root, "brief"))
            self.assertNotIn("thread/goal/set", self.methods)
        self.assertEqual(self.execute({}, self.goal("paused"), {}, {}, {}, self.done("failed"),
                                      self.goal("active"), {}, request="brief"), Result(1))
        self.assertFalse(pending_goal(self.root, "brief"))
        durable_json(self.state, {"id": self.thread, "pending": "brief"})
        with mock.patch("autopilot.helper_goal.durable_json", side_effect=OSError):
            self.assertEqual(self.execute({}, self.goal("blocked"), request="brief"), Result(1))
