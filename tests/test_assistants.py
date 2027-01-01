"""The supervisor keeps handling messages while assistants do the slow work."""
import io
import json
from unittest import mock

from .support import Case, Result, TmuxSim

from autopilot.agent_messaging import SUPERVISOR_GUIDANCE, TOKEN
from autopilot.assistants import MARKER, PREFIX, Assistants
from autopilot.lock import locked
from autopilot.messaging import INNER, SUPERVISOR, USER, Principal
from autopilot.shared_supervisor import DELEGATION, LEGACY_SUPERVISOR_GUIDANCE
from autopilot.storage import durable_json, lease
from autopilot.task import Task
from autopilot.tmux import Census


class AssistantTest(Case):
    def setUp(self):
        super().setUp()
        self.machine()
        def goal(cwd, objective, prompt, timeout, request):
            self.assertEqual(timeout, 1800)
            self.assertIn("read-only", objective)
            self.assertTrue(cwd.is_dir())
            return self.runner.run(["codex", "app-server"], input=prompt)
        patch = mock.patch("autopilot.assistants.run_goal", side_effect=goal)
        patch.start()
        self.addCleanup(patch.stop)
        self.sim = TmuxSim(self.runner)
        self.shared = self.app().shared_supervisor
        probe = mock.patch("autopilot.assistants.ResourceProbe", return_value=self.app().probe)
        probe.start()
        self.addCleanup(probe.stop)
        self.shared.root.mkdir(parents=True)
        self.helpers = Assistants(self.shared)
        self.task = Task.create(self.home, "review", self.clock(), "review")
        self.task.data.update(shared_supervisor=True, shared_dispatched=True, session="autopilot-review")
        self.task.save()
        self.sim.sessions["autopilot-review"] = "worker"

    def command(self, operation, *options, text=None, env=None, error="", **kwargs):
        args = ["--json", "supervisor", "assistant", operation, self.task.id, *options]
        if text is not None:
            args += ["--file", "-"]
            kwargs["stdin"] = io.StringIO(text)
        with mock.patch.object(self, "out", io.StringIO()):
            code, output = self.run_cli(*args, env=env or self.env, **kwargs)
        self.assertEqual(code, 2 if error else 0, output)
        if error:
            self.assertIn(error, output)
        return json.loads(output)

    def events(self):
        return self.app().shared_supervisor.inbox(0)["events"]

    def test_slots_are_lazy_grants_are_task_local_and_stale_writers_preserve_them(self):
        self.assertEqual(self.task.data["assistant_limit"], 2)
        self.assertEqual(self.command("list"), dict(task="review", limit=2, available=2, assistants=[]))
        # A task from before managed slots has the same defaults.
        self.task.data.pop("assistant_limit")
        self.task.save()
        self.assertEqual(self.command("list")["limit"], 2)
        self.command("start", "--slot", "0", text="Invalid", error="positive integer")
        self.command("start", "--slot", "3", text="Extra", error="ask the supervisor")
        self.command("expand", "--count", "2", error="must exceed")
        self.shared.paused.touch()
        self.command("expand", "--count", "3", error="active, dispatched")
        self.shared.paused.unlink()
        worker = dict(self.env, **{TOKEN: self.shared.messages.issue(INNER, "review")})
        self.command("expand", "--count", "3", env=worker, error="only the supervisor")
        for args in (("inbox", "--timeout", "0"), ("ack", "review", "not-a-token")):
            self.assertIn("only the supervisor", self.run_cli("supervisor", *args, env=worker)[1])
        grant = self.command("expand", "--count", "3",
                             env={**self.env, TOKEN: self.shared.messages.issue(SUPERVISOR)})
        self.assertEqual((grant["previous"], grant["limit"]), (2, 3))
        self.task.data["attention"] = "Concurrent update"
        self.task.save()
        self.assertEqual(self.command("list")["available"], 3)
        self.command("expand", "--count", "2", error="must exceed")
        self.assertFalse(self.runner.argvs("tmux", "new-session"))
        self.command("start", "--slot", "3", text="Extra")
        self.assertEqual(self.command("status", "--slot", "3")["brief"], "Extra")
        self.command("stop", "--slot", "3")
        self.task.data["assistant_limit"] = True
        self.task.save()
        self.command("list", error="invalid task assistant limit")

    def test_independent_slots_keep_separate_events_and_survive_legacy_upgrade(self):
        first = self.command("start", text="First")
        path = self.helpers.path("review")
        legacy = json.loads(path.read_text())
        del legacy["slot"], legacy["owner"]
        durable_json(path, legacy)
        second = self.command("start", "--slot", "2", text="Second")
        self.assertNotEqual(first["session"], second["session"])
        self.assertIn("--slot 2", self.runner.argvs("tmux", "new-session")[-1][-1])
        self.assertEqual(self.command("list")["available"], 0)
        for item in (first, second):
            self.sim.sessions.pop(item["session"])
        self.shared.collect({})
        events = {e["slot"]: e for e in self.events()}
        self.assertEqual(set(events), {1, 2})
        self.assertEqual(events[1]["owner"], SUPERVISOR)
        self.assertNotEqual(events[1]["token"], events[2]["token"])
        self.shared.ack("review", events[2]["token"])
        self.assertEqual(self.events(), [events[1]])
        self.command("stop", "--slot", "2")
        self.assertEqual(self.command("status")["brief"], "First")
        self.command("start", "--slot", "2", text="New")
        self.shared.ack("review", events[1]["token"])
        self.assertEqual(self.command("send", text="New first")["session"], first["session"])
        self.assertEqual(self.run_cli("stop", "review", "--outcome", "partial")[0], 0)
        self.assertFalse(self.sim.sessions)
        self.assertFalse(list(self.helpers.root.glob("review*.json")))

    def test_an_ack_racing_with_a_new_event_cannot_consume_it(self):
        started = self.command("start", "--slot", "2", text="Inspect")
        self.sim.sessions.pop(started["session"])
        self.shared.collect({})
        token = self.command("status", "--slot", "2")["token"]
        path = self.helpers.path("review", 2)
        read = self.helpers.read
        def changed(target, **kwargs):
            item = read(target, **kwargs)
            if target == path and kwargs.get("quiet"):
                durable_json(path, dict(item, token="a" * 32))
            return item
        with mock.patch.object(self.helpers, "read", changed):
            self.assertFalse(self.helpers.ack("review", token))
        self.assertEqual(self.events()[0]["token"], "a" * 32)

    def test_corrupt_slot_cannot_terminate_a_sibling_or_suppress_its_event(self):
        first = self.command("start", text="First")
        self.command("start", "--slot", "2", text="Second")
        path = self.helpers.path("review", 2)
        durable_json(path, dict(json.loads(path.read_text()), session=first["session"]))
        self.command("stop", "--slot", "2", error="invalid assistant record")
        self.assertIn(first["session"], self.sim.sessions)
        self.sim.sessions.pop(first["session"])
        self.shared.collect({})
        event, = self.events()
        self.assertEqual(event["slot"], 1)
        self.shared.ack("review", event["token"])
        self.assertFalse(self.events())

    def test_busy_assistant_does_not_block_user_or_worker_and_follow_up_reuses_session(self):
        capability = self.shared.messages.issue(SUPERVISOR)
        env = dict(self.env, **{TOKEN: capability})
        brief = "Inspect fixture $(exit 1) token=do-not-pass"
        started = self.command("start", text=brief, env=env)
        session = started["session"]
        self.assertEqual(started["state"], "busy")
        self.assertTrue(session.startswith(PREFIX))
        argv, = self.runner.argvs("tmux", "new-session")
        self.assertNotIn(capability, str(argv))
        self.assertNotIn(brief, str(argv))
        self.assertIn("-u " + TOKEN, argv[-1])
        self.assertNotIn("do-not-pass", self.helpers.path("review").read_text())
        self.assertEqual(self.events(), [])
        self.command("send", text="replace it", error="busy")
        self.assertEqual(self.command("status")["turn"], 1)
        self.shared.messages.send(Principal(USER), "review", SUPERVISOR, "Are you there?")
        turn = []

        def reply(argv, prompt):
            self.assertNotIn("do-not-pass", prompt)
            if not turn:
                event, = self.events()
                self.assertEqual(event["event"], "messages")
                self.shared.messages.receive(Principal(SUPERVISOR), task="review")
                turn.append(1)
                return Result(0, "First finding secret=never-repeat")
            self.assertIn("First finding", prompt)
            self.assertNotIn("never-repeat", prompt)
            self.assertIn("Inspect fixture", prompt)
            if "Retry brief" in prompt:
                self.assertNotIn("Next brief", prompt)
                return Result(0, "Final answer")
            self.assertIn("Next brief", prompt)
            return Result(1, "do not expose stdout on failure", "do not expose stderr")

        def inspect(_seconds):
            event, = self.events()
            self.assertEqual(event["event"], "assistant")
            self.assertEqual(self.events(), [event])
            self.assertNotIn("answer", event)
            self.assertFalse(self.helpers.ack("review", "stale"))
            self.command("send", text="early", error="acknowledgement")
            self.shared.ack("review", event["token"])
            self.assertEqual(self.events(), [])
            if event["turn"] == 1:
                self.assertEqual(event["state"], "ready")
                self.command("start", text="duplicate", error="already started")
                self.assertEqual(self.command("send", text="Next brief")["session"], session)
            elif event["turn"] == 2:
                self.assertEqual(event["state"], "failed")
                self.assertIn("exit 1", self.command("status")["answer"])
                self.assertNotIn("do not expose", self.helpers.path("review").read_text())
                self.command("send", text="Retry brief " + "A" * 15980)
            else:
                self.assertEqual(event["state"], "ready")
                status = self.command("status")
                self.assertEqual(status["answer"], "Final answer")
                self.assertNotIn("history", status)
                saved = json.loads(self.helpers.path("review").read_text())
                self.assertEqual(len(saved["history"]), 16000)
                self.assertNotIn("First finding", saved["history"])
                self.command("stop")

        self.runner.on(["codex", "app-server"], reply)
        self.command("run", env=dict(self.env, **{MARKER: session}), sleep=inspect)
        self.assertEqual(list(self.sim.sessions), ["autopilot-review"])
        self.assertEqual(len(self.runner.argvs("tmux", "new-session")), 1)
        self.assertEqual(self.command("status")["state"], "stopped")
        self.assertFalse(self.task.data["allow_subagents"])

    def test_exit_during_follow_up_restores_the_slot_without_replaying_the_brief(self):
        started = self.command("start", text="First")
        self.runner.on(["codex", "app-server"], Result(0, "First answer"))
        def inspect(_seconds):
            self.shared.ack("review", self.events()[0]["token"])
            self.command("send", text="Follow-up")
            self.assertFalse(self.command("status")["answer"])
            self.sim.sessions.pop(started["session"])
            raise InterruptedError

        self.shared.env[MARKER] = started["session"]
        self.shared.sleep = inspect
        with self.assertRaises(InterruptedError):
            self.helpers.run("review")
        self.command("status")
        self.command("list")
        self.assertFalse(self.events())
        self.shared.collect({})
        status = self.command("status")
        self.assertEqual((status["turn"], status["state"], status["session"]), (2, "failed", started["session"]))
        self.assertIn("new brief", status["answer"])
        self.assertNotIn("First answer", status["answer"])
        self.assertEqual(status["token"], self.events()[0]["token"])
        self.assertIn("First answer", self.helpers.read(self.helpers.path("review"))["history"])
        self.command("run", env={**self.env, MARKER: started["session"]}, sleep=lambda _: self.command("stop"))
        self.assertEqual(len(self.runner.argvs("codex", "app-server")), 1)

    def test_interrupted_native_goal_resumes_only_the_same_pending_turn(self):
        started = self.command("start", text="Check the fixture")
        name = started["session"]
        self.shared.env[MARKER] = name
        with mock.patch("autopilot.assistants.run_goal", return_value=Result(125)) as call:
            with self.assertRaisesRegex(RuntimeError, "Interrupted goal"):
                self.helpers.run("review")
            self.assertEqual(call.call_args.args[-1], "1")
        durable_json(self.helpers.root / name / "thread.json",
                     {"id": "fd2a62da-9547-42a7-a3ce-543a6ae438b6", "pending": "1"})
        self.sim.sessions.pop(name)
        self.shared.collect({})
        self.assertIn(name, self.sim.sessions)
        self.assertEqual(self.command("status")["state"], "busy")
        self.assertEqual(self.events(), [])
        self.runner.on(["codex"], Result(0, "Verified"))
        self.shared.sleep = mock.Mock(side_effect=InterruptedError)
        with self.assertRaises(InterruptedError):
            self.helpers.run("review")
        self.assertEqual(self.command("status")["answer"], "Verified")
        self.assertEqual(len(self.events()), 1)

    def test_restore_preserves_unread_results_and_limits_repeated_restarts(self):
        started = self.command("start", text="Inspect")
        name = started["session"]
        self.runner.on(["codex", "app-server"], Result(0, "Evidence"))
        self.shared.env[MARKER] = name
        self.shared.sleep = mock.Mock(side_effect=InterruptedError)
        with self.assertRaises(InterruptedError):
            self.helpers.run("review")
        event, = self.events()
        self.sim.dead = 1
        self.helpers.recover("review", Census(True, {}))
        self.sim.dead = None
        self.assertIn(name, self.sim.sessions)
        self.assertEqual(self.runner.argvs("tmux", "kill-session"), [["tmux", "kill-session", "-t", "=" + name]])
        for delay in (30, 60, 120, 240, 300, 300):
            self.sim.sessions.pop(name)
            self.clock.sleep(delay - 1)
            self.helpers.recover("review", Census(True, {}))
            self.assertNotIn(name, self.sim.sessions)
            self.clock.sleep(1)
            self.helpers.recover("review", Census(True, {}))
            self.assertIn(name, self.sim.sessions)
            self.assertEqual(self.events(), [event])
        status = self.command("status")
        self.assertEqual((status["state"], status["token"], status["answer"]), ("ready", event["token"], "Evidence"))
        self.assertEqual(len(self.runner.argvs("codex", "app-server")), 1)

    def test_recovery_respects_pause_locks_capacity_ownership_and_stop(self):
        name = self.command("start", text="Check")["session"]
        missing = Census(True, {})
        self.helpers.recover("review", Census(False, {}))
        self.helpers.recover("review", missing)  # stale census before launch
        self.sim.sessions.pop(name)
        self.shared.paused.touch()
        self.helpers.recover("review", missing)
        self.shared.paused.unlink()
        with lease(self.home, "launch:review", exclusive=True):
            self.helpers.recover("review", missing)
        with locked(self.helpers.path("review").with_suffix(".run")):
            self.helpers.recover("review", missing)
        with mock.patch.object(self.helpers, "limit", return_value=0):
            self.helpers.recover("review", missing)
        self.machine(load=25)
        self.helpers.recover("review", missing)
        self.machine()
        self.assertNotIn(name, self.sim.sessions)
        self.command("stop")
        self.command("stop")
        self.clock.sleep(30)
        self.helpers.recover("review", missing)
        self.assertNotIn(name, self.sim.sessions)
        other = self.helpers.submit("review", "Worker brief", self.app().probe, start=None, worker=True)
        self.sim.sessions.pop(other["session"])
        self.helpers.recover("review", missing)
        self.assertEqual(self.events()[0]["state"], "exited")
        self.assertEqual(len(self.runner.argvs("tmux", "new-session")), 2)

    def test_failed_restart_is_reported_once(self):
        name = self.command("start", text="Inspect")["session"]
        self.sim.sessions.pop(name)
        self.runner.on(["tmux", "new-session"], Result(1, "", "failed"))
        self.shared.collect({})
        self.shared.collect({})
        event, = self.events()
        self.assertEqual(event["state"], "failed")
        self.shared.ack("review", event["token"])
        self.command("send", text="Later", error="awaiting recovery")
        self.assertEqual(len(self.runner.argvs("tmux", "new-session")), 2)
        self.runner.missing.add("codex")
        self.clock.sleep(30)
        self.helpers.recover("review", Census(True, {}))
        self.assertNotIn(name, self.sim.sessions)
        self.runner.missing.clear()
        self.runner.on(["tmux", "new-session"], self.sim._new)
        self.clock.sleep(60)
        self.helpers.recover("review", Census(True, {}))
        self.assertIn(name, self.sim.sessions)
        self.assertFalse(self.events())

    def test_stop_while_working_fences_late_response(self):
        started = self.command("start", text="Check")
        def interrupted(argv, prompt):
            self.command("stop")
            return Result(0, "Late")
        self.runner.on(["codex", "app-server"], interrupted)
        self.command("run", env=dict(self.env, **{MARKER: started["session"]}))
        self.assertEqual(self.events(), [])
        self.assertEqual(self.command("status")["state"], "stopped")

    def test_unknown_session_and_unexpected_exit(self):
        started = self.command("start", text="Check")
        self.helpers.observe("review", Census(False, {}))
        self.helpers.observe("review", Census(True, {}))  # census predates launch
        self.shared.collect({})
        self.assertFalse(self.events())
        self.sim.sessions.pop(started["session"])
        self.helpers.observe("review", Census(True, {}))  # legacy monitoring only
        event, = self.events()
        self.assertEqual(event["state"], "exited")
        self.shared.ack("review", event["token"])
        self.shared.collect({})
        self.assertEqual(self.events(), [])
        self.command("send", text="Missing", error="no running assistant")
        new = self.command("start", text="Retry")
        self.assertNotEqual(new["session"], started["session"])
        code, output = self.run_cli("stop", "review", "--outcome", "partial")
        self.assertEqual(code, 0, output)
        self.assertFalse(self.sim.sessions)
        self.command("start", text="Too late", error="dispatched task")

    def test_defer_on_capacity_unavailability_or_wrong_scope(self):
        worker = self.shared.messages.issue(INNER, "review")
        for context in ({MARKER: "child"}, {TOKEN: worker}):
            self.command("start", text="No", env={**self.env, **context}, error="only the supervisor")
        self.command("start", text="  ", error="brief must contain")
        self.shared.paused.touch()
        self.command("start", text="No", error="dispatched task")
        self.shared.paused.unlink()
        self.runner.missing.add("codex")
        self.command("start", text="Need Codex", error="unavailable")
        self.runner.missing.clear()
        self.sim.sessions.update({PREFIX + str(i): "other" for i in range(9)})
        self.command("start", text="No room", error="resource pressure")
        self.sim.sessions.clear()
        self.machine(load=25)
        self.command("start", text="Overloaded", error="resource pressure")
        self.runner.on(["tmux", "list-panes"], Result(124, "", "timeout"))
        self.command("start", text="Unclear", error="cannot confirm")
        self.assertFalse(self.runner.argvs("tmux", "new-session"))

    def test_stop_protects_worker_and_keeps_record_on_failure(self):
        self.shared.configure("devin")
        started = self.command("start", text="Review")
        path = self.helpers.root / started["session"] / ".devin" / "config.local.json"
        self.assertFalse(json.loads(path.read_text())["subagents_enabled"])
        self.runner.on(["tmux", "kill-session"], Result(1))
        self.command("stop", error="could not be stopped")
        self.assertEqual(self.command("status")["state"], "busy")
        durable_json(self.helpers.path("review"), dict(self.command("status"), session="autopilot-review"))
        self.command("stop", error="invalid assistant record")
        self.shared.messages.send(Principal(USER), "review", SUPERVISOR, "Still available?")
        self.shared.collect({})
        event, = self.events()
        self.assertEqual(event["event"], "messages")
        self.assertEqual(len(self.runner.argvs("tmux", "kill-session")), 1)

    def test_supervisor_delegation_applies_to_new_and_resumed_goals(self):
        self.assertIn(DELEGATION, self.shared.instruction())
        for guidance in (LEGACY_SUPERVISOR_GUIDANCE, SUPERVISOR_GUIDANCE):
            path = self.shared.root / "objective.json"
            durable_json(path, {"goal": "Custom. CI never proves delivery. Do not start subagents. " + guidance})
            current = self.shared.cli_goal()
            self.assertTrue(current.startswith("/goal Custom. CI never proves delivery. "))
            self.assertIn(DELEGATION, current)
            self.assertNotIn("Do not start subagents.", current)
            self.assertEqual(self.shared.cli_goal(), current)
        durable_json(path, {"goal": "User policy. Do not start subagents. " + SUPERVISOR_GUIDANCE})
        self.assertNotIn(DELEGATION, self.shared.cli_goal())
        process = mock.MagicMock()
        with mock.patch("autopilot.shared_supervisor.subprocess.Popen", return_value=process) as run:
            with mock.patch.object(self.shared, "conversation"):
                self.shared.run(lambda _: None)
            self.assertEqual(run.call_args.args[0][-2:], ["--enable", "multi_agent"])
            self.shared.claude_turn(self.env, "thread", False, lambda _: None)
            self.assertIn("Agent", run.call_args.args[0])
            self.assertNotIn("--disallowedTools", run.call_args.args[0])
