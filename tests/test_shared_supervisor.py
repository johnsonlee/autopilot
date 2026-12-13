"""Shared supervision lifecycle, queue and Codex recovery regressions."""
import io
import json
from unittest import mock
from uuid import uuid4

from .support import Case, Result, TmuxSim

from autopilot.checkpoint import Checkpoints
from autopilot.lock import locked
from autopilot.observe import Observation
from autopilot.shared_supervisor import GOAL, Protocol
from autopilot.storage import durable_json
from autopilot.task import Task


def message(method, **params):
    return {"method": method, "params": params}


class FakeProtocol:
    def __init__(self, thread, goal=None, notifications=()):
        self.id = thread
        self.goal = goal
        self.calls = []
        self.notifications = list(notifications)

    def call(self, method, params):
        self.calls.append((method, params))
        if method == "thread/start":
            return {"thread": {"id": self.id}}
        if method == "thread/goal/get":
            return {"goal": self.goal}
        if method == "thread/goal/set":
            self.goal = {**(self.goal or {}), **params}
            return {"goal": self.goal}
        return {}

    def send(self, payload):
        self.calls.append((payload["method"], {}))

    def messages(self):
        return iter(self.notifications)


class SharedSupervisorTest(Case):
    def setUp(self):
        super().setUp()
        self.machine()
        self.sim = TmuxSim(self.runner)
        self.shared = self.app().shared_supervisor
        self.shared.root.mkdir(parents=True)
        self.logs = []

    def task(self, name, dispatched=True, managed=True):
        task = Task.create(self.home, name, self.clock(), name)
        task.data.update(session="autopilot-" + name, shared_supervisor=managed,
                         shared_dispatched=dispatched)
        if dispatched:
            task.start_round(name, self.clock())
        task.save()
        return task

    def cli(self, *argv):
        code, output = self.run_cli("--json", "supervisor", *argv)
        self.assertEqual(code, 0, output)
        return json.loads(output)

    def test_watchdog_restores_exact_session_and_leaves_tasks_in_place(self):
        self.assertEqual(self.shared.tick(), "idle")
        task = self.task("first", dispatched=False)
        self.sim.sessions[task.data["session"]] = "worker"
        self.assertEqual(self.shared.tick(), "started")
        self.task("second", dispatched=False)
        self.assertEqual(self.shared.tick(), "running")
        target = self.shared.session
        self.assertEqual(len(self.runner.argvs("tmux", "new-session")), 1)
        self.sim.sessions.pop(target)
        self.assertEqual(self.shared.tick(), "started")
        self.assertIn(task.data["session"], self.sim.sessions)
        self.assertIn(target, self.sim.sessions)
        self.assertEqual(self.cli("pause")["paused"], True)
        self.assertEqual(self.shared.tick(), "idle")
        self.assertNotIn(target, self.sim.sessions)
        self.assertEqual(self.cli("status")["tasks"], ["first", "second"])
        with mock.patch("autopilot.shared_supervisor.subprocess.Popen") as spawn:
            self.assertFalse(self.cli("resume")["paused"])
            self.assertEqual(spawn.call_count, 1)
        self.assertEqual(self.shared.tick(), "started")

    def test_unknown_tmux_state_never_spawns_or_reports_worker_exit(self):
        self.task("first")
        self.runner.on(["tmux", "list-panes"], Result(124, "", "timed out"))
        self.assertEqual(self.shared.tick(), "unknown")
        self.shared.collect({})
        self.assertEqual(self.cli("inbox", "--timeout", "0")["events"], [])
        self.assertFalse(self.runner.argvs("tmux", "new-session"))

    def test_watchdog_exclusion_and_retry(self):
        with locked(self.shared.root / "watchdog.lock"):
            self.shared.ensure()
            self.assertEqual(self.cli("watchdog"), {})
        self.shared.tick = mock.Mock(side_effect=[RuntimeError("tmux failed"), "running", "idle"])
        self.shared.collect = mock.Mock(side_effect=OSError("capture failed"))
        self.shared.sleep = mock.Mock(side_effect=[None, None, InterruptedError()])
        with self.assertRaises(InterruptedError):
            self.shared.watchdog(self.logs.append)
        self.assertEqual(self.shared.sleep.call_args_list, [mock.call(5), mock.call(2), mock.call(10)])
        self.assertEqual(self.logs, ["tmux failed", "Cannot collect task events: capture failed"])
        with mock.patch.object(self.shared, "watchdog",
                               side_effect=lambda log: log("watchdog log")), \
                mock.patch("autopilot.cli.App.shared_supervisor", self.shared), mock.patch("builtins.print"):
            self.assertEqual(self.cli("watchdog"), {})

    def test_collects_and_replays_two_tasks_and_respects_ack(self):
        first, second = self.task("first"), self.task("second")
        self.task("launching", dispatched=False)
        self.task("manual", managed=False)
        closed = self.task("closed")
        closed.close("failed", self.clock())
        closed.save()
        self.sim.sessions[first.data["session"]] = "worker"
        previous = {}
        self.shared.collect(previous)
        event = self.cli("inbox", "--timeout", "0")["events"][0]
        self.assertEqual((event["task"], event["event"]), ("second", "exited"))
        older = self.cli("inbox", "--timeout", "0")
        self.assertEqual(older["events"], [event])
        self.cli("ack", "second", event["token"])
        self.assertEqual(self.cli("inbox", "--timeout", "0")["events"], [])
        self.clock.sleep(15)
        self.shared.collect(previous)
        queued = self.cli("inbox", "--timeout", "0")["events"]
        self.assertEqual([(item["task"], item["event"]) for item in queued], [("first", "quiet")])
        self.assertEqual(queued[0]["brief"], str(first.prompt_path(1)))
        self.assertEqual(str(second.prompt_path(1)), event["brief"])
        code, output = self.run_cli("supervisor", "ack", "first", "outdated")
        self.assertEqual(code, 2)
        self.assertIn("event has changed", output)
        self.cli("ack", "first", queued[0]["token"])
        self.cli("inbox", "--timeout", "1")
        self.assertEqual(self.clock.slept[-1], 1)
        with mock.patch("autopilot.shared_supervisor.Task.load", side_effect=KeyError("archived")):
            self.assertEqual(list(self.shared.tasks()), [])

    def test_approval_requires_a_settled_prompt_and_checkpoint_takes_priority(self):
        task = self.task("first")
        task.data.update(attention="Allow access?", identity="Allow access", working="working")
        previous = {}
        seen = Observation(True, "", "Allow access?")
        self.assertEqual(self.shared.event(task, seen, previous, self.clock()), {})
        approval = self.shared.event(task, seen, previous, self.clock())
        self.assertEqual(approval["event"], "attention")
        book = Checkpoints(task.work_dir, self.clock, self.clock.sleep)
        book.enter("please review")
        review = self.shared.event(task, seen, previous, self.clock())
        self.assertEqual(review["event"], "checkpoint")
        book.deliver("revise", "needs changes")
        self.assertEqual(self.shared.event(task, seen, previous, self.clock())["event"], "attention")

    def test_reports_startup_and_recovers_original_thread_without_setting_new_goal(self):
        task = self.task("first", dispatched=False)
        def dispatch(_seconds):
            task.data["shared_dispatched"] = True
            task.save()
        self.shared.sleep = mock.Mock(side_effect=dispatch)
        thread = str(uuid4())
        done = message("turn/completed", turn={"status": "completed"})
        interrupted = message("turn/completed", turn={"status": "interrupted"})
        rpc = FakeProtocol(thread, notifications=[message("noise"), done, interrupted])
        self.shared.conversation(rpc, self.logs.append)
        self.assertEqual(self.shared.thread(), {"id": thread, "initialized": True})
        self.assertEqual(rpc.goal["objective"], GOAL)
        self.assertEqual(rpc.goal["status"], "active")
        self.shared.sleep.assert_called_once_with(2)
        self.assertIn("Supervisor turn: interrupted", self.logs)
        resumed = FakeProtocol(str(uuid4()), rpc.goal, [interrupted])
        self.shared.conversation(resumed, self.logs.append)
        self.assertIn(("thread/resume", {"threadId": thread, "excludeTurns": True,
                                        "runtimeWorkspaceRoots": [str(self.home.root), str(self.home.data)]}),
                      resumed.calls)
        self.assertFalse(any(method in {"thread/start", "thread/goal/set"} for method, _ in resumed.calls))
        paused = FakeProtocol(str(uuid4()), {**rpc.goal, "status": "paused"}, [interrupted])
        self.shared.conversation(paused, self.logs.append)
        self.assertIn(("thread/goal/set", {"threadId": thread, "status": "active"}), paused.calls)
        self.assertEqual(paused.goal["objective"], GOAL)
        for goal in (None, {**rpc.goal, "status": "complete"}):
            stopped = FakeProtocol(str(uuid4()), goal)
            self.shared.conversation(stopped, self.logs.append)
            self.assertTrue(self.shared.paused.exists())
            self.assertFalse(any(method == "turn/start" for method, _ in stopped.calls))
        durable_json(self.shared.state, {"id": thread, "initialized": False})
        partial = FakeProtocol(str(uuid4()), paused.goal)
        with self.assertRaisesRegex(RuntimeError, "disconnected"):
            self.shared.conversation(partial, self.logs.append)
        self.assertTrue(self.shared.thread()["initialized"])

    def test_process_cleanup_on_disconnect(self):
        for code in (None, 1):
            process = mock.MagicMock()
            child = process.__enter__.return_value
            child.poll.return_value = code
            with mock.patch("autopilot.shared_supervisor.subprocess.Popen", return_value=process), \
                    mock.patch.object(self.shared, "conversation", side_effect=RuntimeError("disconnected")):
                with self.assertRaisesRegex(RuntimeError, "disconnected"):
                    self.shared.run(self.logs.append)
            self.assertEqual(child.terminate.call_count, int(code is None))
        process = mock.MagicMock()
        child = process.__enter__.return_value
        child.poll.return_value = 0
        with mock.patch("autopilot.shared_supervisor.subprocess.Popen", return_value=process), \
                mock.patch.object(self.shared, "conversation"):
            self.shared.run(self.logs.append)
        child.terminate.assert_not_called()
        with mock.patch.object(self.shared, "run", side_effect=lambda log: log("worker log")), \
                mock.patch("autopilot.cli.App.shared_supervisor", self.shared), mock.patch("builtins.print"):
            self.assertEqual(self.cli("run"), {})

    def test_first_launch_ensures_watchdog_and_manual_launch_does_not(self):
        for name in ("first", "second", "manual", "unavailable"):
            Task.create(self.home, name, self.clock(), name)
        app = self.app()
        app._worker_enabled = True
        with mock.patch.object(app, "_maintenance_tick"), \
                mock.patch("autopilot.shared_supervisor.SharedSupervisor.ensure") as ensure:
            from autopilot.cli import main
            for name in ("first", "second"):
                self.assertEqual(main(["launch", name, "--", "worker"], app), 0)
                self.assertTrue(Task.load(self.home, name).data["shared_supervisor"])
            self.assertEqual(main(["launch", "manual", "--manual-supervisor", "--", "worker"], app), 0)
            self.assertFalse(Task.load(self.home, "manual").data["shared_supervisor"])
            self.runner.missing.add("codex")
            self.assertEqual(main(["launch", "unavailable", "--", "worker"], app), 2)
        self.assertEqual(ensure.call_count, 2)

    def test_protocol_matches_responses_and_declines_server_requests(self):
        incoming = io.StringIO("".join(json.dumps(item) + "\n" for item in [
            {"id": "service", "method": "item/commandExecution/requestApproval"},
            message("turn/started"),
            {"id": 1, "result": {"ok": True}},
            {"id": 2, "error": {"message": "invalid request"}},
        ]))
        outgoing = io.StringIO()
        rpc = Protocol(incoming, outgoing, self.logs.append)
        self.assertEqual(rpc.call("initialize", {}), {"ok": True})
        with self.assertRaisesRegex(RuntimeError, "invalid request"):
            rpc.call("thread/start", {})
        with self.assertRaisesRegex(RuntimeError, "disconnected"):
            rpc.call("thread/resume", {})
        frames = [json.loads(line) for line in outgoing.getvalue().splitlines()]
        self.assertEqual(frames[1]["id"], "service")
        self.assertEqual(frames[1]["error"]["code"], -32601)
