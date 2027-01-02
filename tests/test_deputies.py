"""Global service ownership and verified role changes."""
import io
import json
import shlex
from unittest import mock
from uuid import uuid4

from .support import Case, Result, TmuxSim
from autopilot.agent_messaging import TOKEN
from autopilot.assistants import MARKER, POLICY, Assistants
from autopilot.deputies import worker_thread
from autopilot.helper_goal import goal_digest
from autopilot.lock import locked
from autopilot.messaging import INNER, SUPERVISOR
from autopilot.shared_supervisor import ON_DEMAND, WORKLOAD_DELEGATION, DELEGATION
from autopilot.storage import durable_json
from autopilot.task import Task
from autopilot.tmux import Census


class DeputyTest(Case):
    def setUp(self):
        super().setUp()
        self.machine()
        self.sim = TmuxSim(self.runner)
        self.shared = self.app().shared_supervisor
        self.team = self.shared.deputies
        patch = mock.patch("autopilot.shared_supervisor.SharedSupervisor.ensure")
        self.watch = patch.start()
        self.addCleanup(patch.stop)

    def cli(self, *args, text=None, error="", **options):
        if text is not None:
            args = (*args, "--file", "-")
            options["stdin"] = io.StringIO(text)
        code, out = self.run_cli("--json", "supervisor", *args, **options)
        self.assertEqual(code, 2 if error else 0, out)
        self.assertIn(error, out)
        return json.loads(out)

    def test_defaults_require_an_active_supervisor_and_recover_exactly_once(self):
        shared = self.shared
        shared.sleep = mock.Mock(side_effect=InterruptedError)
        def tick():
            with mock.patch("autopilot.shared_supervisor.Monitors.schedule",
                            side_effect=lambda name, _, fn: fn()), mock.patch("autopilot.shared_supervisor.Monitors.tick"):
                with self.assertRaises(InterruptedError):
                    shared.watchdog(self.fail)
        shared.env[ON_DEMAND] = "1"
        tick()
        self.assertFalse(self.sim.sessions)
        del shared.env[ON_DEMAND]
        tick()
        deputy, = self.cli("status")["deputies"]
        rsi = shared.rsi.session()
        name = deputy["session"]
        self.assertEqual(set(self.sim.sessions), {shared.session, rsi, name})
        self.assertEqual((deputy["state"], deputy["turn"], deputy["live"]), ("idle", 0, "running"))
        self.assertEqual(self.home.task_ids(), [])
        self.assertFalse(self.runner.argvs("codex"))
        del self.sim.sessions[name], self.sim.sessions[rsi]
        self.runner.on(["tmux", "list-panes"], Result(1, "", "unavailable"))
        self.team.ensure()
        self.assertEqual(list(self.sim.sessions), [shared.session])
        self.runner.on(["tmux", "list-panes"], self.sim._panes)
        tick()
        tick()
        self.assertEqual(set(self.sim.sessions), {shared.session, rsi, name})
        self.assertEqual(len(self.runner.argvs("tmux", "new-session")), 5)
        self.cli("rsi", "stop")
        self.cli("pause")
        self.team.ensure()
        self.assertEqual(list(self.sim.sessions), [shared.session])
        self.cli("resume")
        tick()
        self.assertEqual(set(self.sim.sessions), {shared.session, name})
        self.sim.dead = 1
        self.team.ensure()
        self.assertEqual(self.runner.argvs("tmux", "kill-session")[-1][-1], "=" + name)

    def run_one(self, slot, result, **options):
        name = self.team.session(self.team.read(slot))
        env = {**self.env, MARKER: name}
        with mock.patch("autopilot.deputies.service_brief", return_value=result, **options) as call:
            self.cli("deputy", "run", "--slot", str(slot), env=env, sleep=lambda _: self.shared.paused.touch())
        self.shared.paused.unlink()
        return call

    def test_independent_slots_exact_ack_and_retirement(self):
        token = self.shared.messages.issue(SUPERVISOR)
        self.env.update({TOKEN: token, "CODEX_THREAD_ID": "caller-id"})
        self.cli("deputy", "send", text="Review token=private-value")
        self.cli("deputy", "send", text="overwrite", error="busy")
        other = self.cli("deputy", "start", text="Another question")
        self.assertEqual(other["slot"], 2)
        self.assertEqual(self.team.next_slot(), 3)
        first, second = self.cli("deputy", "list")["deputies"]
        self.assertEqual(first["state"], "queued")
        self.assertNotIn("brief", str(first))
        self.assertNotEqual(first["session"], second["session"])
        argv = shlex.split(self.sim.sessions[first["session"]][-1])
        for variable in (TOKEN, "CODEX_THREAD_ID"):
            self.assertEqual(argv[argv.index(variable) - 1], "-u")
        self.assertNotIn(token, str(argv))
        self.assertNotIn("private-value", str(self.team.read(1)))
        self.cli("deputy", "stop", "--slot", "2", error="idle")
        call = self.run_one(1, Result(0, "Evidence token=private"))
        self.assertIn("read-only deputy", call.call_args.args[3])
        self.run_one(2, Result(1, "no raw error"))
        self.assertTrue(self.shared.demand())
        self.shared.wait_for_dispatch()
        events = self.cli("inbox", "--timeout", "0")["events"]
        self.assertEqual(events, self.team.events())
        self.assertEqual([e["state"] for e in events], ["ready", "failed"])
        self.assertEqual(events[0]["answer"], "Evidence token=[REDACTED]")
        self.assertNotIn("no raw error", str(events))
        self.cli("deputy", "send", text="follow up", error="acknowledgement")
        self.cli("ack", "@deputy", events[1]["token"])
        self.cli("ack", "@deputy", events[1]["token"], error="stale")
        self.assertEqual(self.team.events(), events[:1])
        self.cli("deputy", "stop", "--slot", "2")
        self.cli("deputy", "stop", "--slot", "1", error="idle")
        self.cli("ack", "@deputy", events[0]["token"])
        self.assertFalse(self.team.events())
        self.assertEqual(self.cli("deputy", "send", text="follow up")["turn"], 2)
        self.assertEqual(self.team.session(self.team.read(1)), first["session"])
        self.assertEqual(list(self.sim.sessions), [first["session"]])

    def test_admission_identity_and_interruption(self):
        self.cli("deputy", "send", text=" ", error="brief must")
        self.cli("deputy", "send", "--slot", "0", text="x", error="positive")
        self.cli("deputy", "list", env={**self.env, MARKER: "helper"}, error="only the supervisor")
        self.cli("deputy", "stop", "--slot", "9", error="invalid deputy")
        self.cli("pause")
        self.cli("deputy", "start", text="x", error="paused")
        self.cli("resume")
        self.cli("deputy", "run", "--slot", "1", error="only the assigned")
        with mock.patch("autopilot.deputies.Capacity.of", return_value=mock.Mock(level="red")):
            self.cli("deputy", "send", text="x", error="pressure")
        self.cli("deputy", "send", text="first")
        item = self.team.read(1)
        item["state"] = "busy"
        self.team.save(item)
        call = self.run_one(1, Result(0, "ignored"))
        call.assert_not_called()
        self.assertEqual(self.team.read(1)["state"], "failed")
        self.team.ack(item["request"])
        self.cli("deputy", "send", text="second")
        with mock.patch("autopilot.assistants.run_goal", return_value=Result(125)):
            self.cli("deputy", "run", "--slot", "1", error="Interrupted goal",
                     env={**self.env, MARKER: self.team.session(self.team.read(1))})
        item = self.team.read(1)
        self.assertEqual(item["state"], "busy")
        cwd = self.team.root / item["key"]
        durable_json(cwd / "thread.json", {"id": str(uuid4()), "pending": item["request"]})
        call = self.run_one(1, Result(0, "Resumed"))
        self.assertEqual(call.call_args.args[-1], item["request"])
        self.assertEqual(self.team.events()[0]["answer"], "Resumed")
        self.team.path(2).write_text("{")
        self.assertEqual(len(self.team.status()), 1)
        self.run_one(1, Result(0)).assert_not_called()
        self.runner.on(["tmux", "kill-session"], Result(1))
        with self.assertRaisesRegex(RuntimeError, "cannot confirm"):
            self.team.stop()

    def test_no_late_writes_and_bounded_context_for_print_clients(self):
        self.shared.configure("claude")
        self.cli("deputy", "send", text="first")
        self.run_one(1, Result(0, "first answer"))
        event, = self.team.events()
        self.team.ack(event["token"])
        self.cli("deputy", "send", text="next")
        def replace(*_):
            self.team.create(1, "claude")
            return Result(0, "old answer")
        call = self.run_one(1, None, side_effect=replace)
        self.assertIn("first answer", call.call_args.args[4])
        self.assertEqual(self.team.read(1)["state"], "idle")
        self.shared.env[MARKER] = self.team.session(self.team.read(1))
        with mock.patch.object(self.team, "read", side_effect=[self.team.read(1), dict(key="other")]):
            self.team.run(1)
        self.assertFalse(self.team.events())

    def task(self):
        task = Task.create(self.home, "Review", self.clock(), "work")
        task.start_round("Test", self.clock())
        task.data.update(agent="codex", shared_supervisor=True, shared_dispatched=True, session="autopilot-work",
                         cwd=str(task.work_dir), dispatched_goal=dict(digest=goal_digest("Build"), since=100,
                                                                    pane=["/sim/default", "$0"]))
        task.save()
        self.sim.sessions["autopilot-work"] = ["worker"]
        return task

    def stop(self, task, source, *, success=True):
        command = ["--json", "stop", task.id, "--outcome", "achieved", "--promote", source]
        code, output = self.run_cli(*command, "--quality-review", self.quality_review(task.id))
        self.assertEqual(code, 0 if success else 2, output)
        return json.loads(output)

    def test_assistant_retains_original_thread_only_on_verified_closure(self):
        task = self.task()
        team = Assistants(self.shared)
        token = self.shared.messages.issue(INNER, task.id)
        session = team.submit(task.id, "Inspect", self.app().probe, True, 2, worker=True)["session"]
        self.assertIn("acknowledge", str(self.stop(task, "assistant:2", success=False)))
        self.assertIn(session, self.sim.sessions)
        self.assertNotIn("promotion", Task.load(self.home, task.id).data)
        record = team.read(team.path(task.id, 2))
        durable_json(team.path(task.id, 2), dict(record, state="ready"))
        self.assertIn("completed assistant", str(self.stop(task, "assistant:2", success=False)))
        thread = str(uuid4())
        durable_json(team.root / session / "thread.json", dict(id=thread))
        refused = self.run_cli("stop", task.id, "--outcome", "achieved", "--promote", "assistant:2")
        self.assertIn("--quality-review", refused[1])
        self.assertEqual(len(self.sim.sessions), 2)
        result = self.stop(task, "assistant:2")
        self.assertEqual(result["deputy"], 2)
        self.assertNotIn(session, self.sim.sessions)
        self.assertNotIn("autopilot-work", self.sim.sessions)
        with self.assertRaises(PermissionError):
            self.shared.messages.principal(token)
        slot = self.team.read(2)
        self.assertEqual(slot["source"], "work/assistant:2")
        self.assertEqual(slot["state"], "idle")
        self.assertEqual(json.loads((self.team.root / slot["key"] / "thread.json").read_text()),
                         dict(id=thread, handoff=goal_digest(POLICY)))
        self.assertEqual(len(self.sim.sessions), 2)
        self.assertEqual(Task.load(self.home, task.id).data["status"], "closed")
        self.assertFalse(team.path(task.id, 2).exists())
        self.assertTrue(self.run_cli("stop", task.id, "--outcome", "achieved", "--promote", "assistant:2")[0])
        self.assertEqual(len(self.sim.sessions), 2)
        self.cli("deputy", "send", "--slot", "2", text="Follow up")
        (self.team.root / slot["key"] / "thread.json").unlink()
        self.run_one(2, Result(0)).assert_not_called()
        self.assertIn("Original Codex thread unavailable", self.team.events()[0]["answer"])

    def test_matching_worker_thread_only_and_never_an_unfinished_turn(self):
        task = self.task()
        thread = str(uuid4())
        page = dict(data=[dict(id=thread)])
        goal = dict(goal=dict(objective="Build", status="complete", createdAt=100))
        turns = dict(data=[dict(status="completed")])
        for replies in ([dict(data=[])], [page, dict(goal=None)], [page, dict(goal=dict(objective="Other", createdAt=100))],
                        [page, dict(goal=dict(goal["goal"], createdAt=99))],
                        [dict(data=page["data"] * 2), goal, goal], [dict(page, nextCursor="more"), goal],
                        [page, goal, dict(data=[])], [page, goal, dict(data=[dict(status="inProgress")])],
                        [page, dict(goal=dict(goal["goal"], status="active")), turns]):
            rpc = mock.Mock()
            rpc.call.side_effect = replies
            with self.assertRaises(ValueError):
                worker_thread(rpc, task.data)
        with mock.patch("autopilot.deputies.server") as service:
            rpc = service.return_value.__enter__.return_value
            rpc.call.side_effect = [page, goal, turns]
            result = self.stop(task, "worker")
            self.assertEqual(result["deputy"], 2)
            self.assertEqual(rpc.call.call_args_list[0].args[1]["cwd"], task.data["cwd"])
            self.assertEqual(rpc.call.call_args_list[0].args[1]["sourceKinds"], ["cli"])
        slot = self.team.read(2)
        self.assertEqual(slot["source"], "work/worker")
        self.assertEqual(json.loads((self.team.root / slot["key"] / "thread.json").read_text())["id"], thread)

    def test_refuse_wrong_source_and_no_partial_transfer(self):
        task = self.task()
        helpers = Assistants(self.shared)
        with self.assertRaisesRegex(ValueError, "success"):
            self.team.promote(self.app().supervisor("work"), "failed", "worker")
        with self.assertRaisesRegex(ValueError, "assistant:N"):
            self.team.source(task, "another", helpers)
        with mock.patch("autopilot.deputies.census", return_value=Census(False, {})):
            with self.assertRaisesRegex(ValueError, "matching live"):
                self.team.source(task, "worker", helpers)
        live = Census(True, {"autopilot-work": ("/sim/default", "$0")})
        with mock.patch("autopilot.deputies.census", side_effect=[live, Census(True, {})]), \
                mock.patch("autopilot.deputies.server"), mock.patch("autopilot.deputies.worker_thread"):
            with self.assertRaisesRegex(ValueError, "changed"):
                self.team.source(task, "worker", helpers)
        self.team.ensure()
        with locked(self.team.lock):
            item = self.team.create(2, "codex", "work/worker", dict(id=str(uuid4()), handoff=goal_digest("Build")))
        for key, state, outcome in (("other", "closed", "achieved"), (item["key"], "open", "achieved"),
                                    (item["key"], "closed", "partial")):
            durable_json(task.dir / "task.json", dict(task.data, promotion=key, status=state, outcome=outcome))
            self.team.ensure()
            self.assertEqual(len(self.sim.sessions), 2)
            self.assertEqual(self.team.read(2)["state"], "handoff")

    def test_failed_closure_never_launches_a_deputy_from_the_open_task(self):
        task = self.task()
        sup = self.app().supervisor(task.id)
        thread = dict(id=str(uuid4()), handoff=goal_digest("Build"))
        with mock.patch.object(self.team, "source", return_value=thread), \
                mock.patch.object(sup, "stop", side_effect=RuntimeError("still running")):
            with self.assertRaisesRegex(RuntimeError, "still running"):
                self.team.promote(sup, "achieved", "worker")
        self.assertFalse(self.team.path(2).exists())
        self.assertEqual(list(self.sim.sessions), ["autopilot-work"])

    def test_lost_return_after_closure_recovers_exactly_one_handoff(self):
        task = self.task()
        sup = self.app().supervisor(task.id)
        stop = sup.stop

        def lost_return(*args, **kwargs):
            stop(*args, **kwargs)
            raise RuntimeError("lost return")

        thread = dict(id=str(uuid4()), handoff=goal_digest("Build"))
        with mock.patch.object(self.team, "source", return_value=thread), \
                mock.patch.object(sup, "stop", side_effect=lost_return):
            with self.assertRaisesRegex(RuntimeError, "lost return"):
                self.team.promote(sup, "achieved", "worker")
        self.team.ensure()
        self.team.ensure()
        self.assertEqual(self.team.read(2)["thread"], thread["id"])
        self.assertEqual(len(self.sim.sessions), 2)
        self.assertEqual(self.team.read(2)["state"], "idle")

    def test_upgrade_defaults_without_rewriting_custom_policies(self):
        self.shared.root.mkdir(parents=True)
        path = self.shared.root / "objective.json"
        durable_json(path, {"goal": "Custom. CI never proves delivery. " + WORKLOAD_DELEGATION})
        self.assertIn(DELEGATION, self.shared.cli_goal())
        durable_json(path, {"goal": "My policy."})
        self.assertNotIn(DELEGATION, self.shared.cli_goal())
