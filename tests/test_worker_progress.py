"""Worker evidence through the actual MCP, CLI and watchdog against a shared inbox."""
import io
import json
import sqlite3
from unittest import mock

from .support import Case, TmuxSim
from autopilot.agent_messaging import TOKEN
from autopilot.assistants import MARKER
from autopilot.messaging import INNER, SUPERVISOR
from autopilot.monitoring import SYSTEM, Health, Monitors
from autopilot.task import Task


class WorkerProgressTest(Case):
    def setUp(self):
        super().setUp()
        self.machine()
        self.shared = self.app().shared_supervisor
        self.sim = TmuxSim(self.runner)
        self.sim.sessions[self.shared.session] = "supervisor"
        self.task = Task.create(self.home, "Long build", self.clock(), "build")
        self.task.start_round("verify", self.clock())
        self.task.data.update(shared_supervisor=True, shared_dispatched=True, messaging=True, session="autopilot-build")
        self.task.save()
        self.sim.sessions["autopilot-build"] = "worker"
        self.worker = {**self.env, TOKEN: self.shared.messages.issue(INNER, "build")}
        self.logs = []
        self.jobs = Monitors(self.shared, self.logs.append)

    def mcp(self, env=None, *, error=False, **arguments):
        request = {"jsonrpc": "2.0", "method": "tools/list", "id": 1}
        if arguments:
            request.update(method="tools/call", params={"name": "progress", "arguments": arguments})
        code, data = self.run_cli("messaging", "mcp", env=env or self.worker, stdin=io.StringIO(json.dumps(request)))
        self.assertEqual(code, 0, data)
        result = json.loads(data)["result"]
        if not arguments:
            return {t["name"]: t["inputSchema"] for t in result["tools"]}
        self.assertEqual(result.get("isError", False), error, result)
        text = result["content"][0]["text"]
        return text if error else json.loads(text)

    def cli(self, *args, env=None, error=False):
        code, data = self.run_cli("--json", "progress", "build", *args, env=env or self.worker)
        self.assertEqual(code, 2 if error else 0, data)
        return json.loads(data)

    def tick(self):
        with mock.patch("autopilot.monitor_system.platform.system", return_value="Darwin"):
            self.jobs.tick()
            for thread, _ in self.jobs.jobs.values():
                thread.join(3)
                self.assertFalse(thread.is_alive())
        self.assertEqual(self.logs, [])
        return Health(self.home, self.clock()).snapshot(["build"])

    def test_worker_and_operator_share_a_round_specific_contract(self):
        self.assertEqual(self.cli(), {"task": "build", "round": 1})
        self.assertEqual(self.mcp()["progress"]["required"], ["task"])
        outputs = [dict(kind="file", path="report"), dict(kind="directory", path="results"),
                   dict(kind="verified", path="writer.log")]
        data = self.mcp(task="build", outputs=outputs, wait="dependency", seconds=90)
        self.assertEqual(data["wait"], dict(reason="dependency", until=self.clock() + 90))
        self.assertEqual(self.cli(env=self.env), data)
        self.task.save()
        self.assertEqual(self.cli("--wait", "none")["outputs"], outputs)
        self.assertNotIn("wait", self.mcp(task="build"))
        self.cli("--clear-outputs", "--file", "bad", error=True)
        self.assertEqual(self.cli("--clear-outputs")["outputs"], [])
        self.assertEqual(self.cli("--file", "report", "--directory", "results", "--verified", "writer.log")["outputs"],
                         outputs)
        self.task.finish_round("partial", self.clock())
        self.task.save()
        self.cli("--wait", "build", "--seconds", "10", error=True)
        self.task.start_round("next", self.clock())
        self.task.save()
        self.assertEqual(self.cli(), {"task": "build", "round": 2})
        self.assertFalse(self.shared.messages.unread(SUPERVISOR))

    def test_only_assigned_workers_can_register_well_formed_probes_and_bounded_waits(self):
        other = Task.create(self.home, "Other", self.clock(), "other")
        self.mcp(task=other.id, outputs=[], error=True)
        self.cli(env={**self.worker, TOKEN: self.shared.messages.issue(INNER, other.id)}, error=True)
        helper = {**self.worker, MARKER: "1"}
        self.cli("--file", "results", env=helper, error=True)
        self.assertNotIn("progress", self.mcp(env=helper))
        self.assertNotIn("progress", self.mcp(env={**self.env, TOKEN: self.shared.messages.issue(SUPERVISOR)}))
        for fields in (dict(seconds=100), dict(wait="none", seconds=1), dict(wait="forever", seconds=60),
                       dict(wait="build"), dict(wait="resources", seconds=True), dict(wait="dependency", seconds=0),
                       dict(wait="external", seconds=7201), dict(outputs=[dict(path="../secret", kind="file")])):
            self.mcp(task="build", error=True, **fields)
        self.assertEqual(self.cli(), dict(task="build", round=1))

    def test_watchdog_observes_actual_work_and_a_bounded_build_wait(self):
        self.task.work_dir.mkdir(parents=True, exist_ok=True)
        path = self.task.work_dir / "private.log"
        self.cli("--verified", path.name)
        path.write_text("verified one\n")
        self.tick()
        for _ in range(10):
            self.clock.sleep(90)
            path.write_text("verified one\nverified two\n" if _ == 9 else "verified one\n")
            frame = self.tick()
        progress = frame["progress"][0]
        self.assertEqual(progress["metrics"]["verified"], 2)
        self.assertEqual(progress["metrics"]["seconds"], 0)
        self.assertNotIn(path.name, json.dumps(frame))
        self.mcp(task="build", wait="build", seconds=990)
        for _ in range(11):
            self.clock.sleep(90)
            frame = self.tick()
            self.assertEqual(frame["progress"][0]["level"], "ok")
        self.assertNotIn("Waiting", frame["progress"][0]["summary"])
        for _ in range(10):
            self.clock.sleep(90)
            frame = self.tick()
        self.assertEqual(frame["progress"][0]["reason"], "stalled")
        self.assertEqual(self.shared.inbox(0)["events"][0]["reason"], "stalled")

    def test_system_event_identifies_affected_workers_and_excludes_private_replies(self):
        with mock.patch("os.getloadavg", return_value=(105.8, 25.1, 1)):
            system = self.tick()["system"]
            worker = dict(task="build", limit="hold", reply="pending")
            self.assertEqual(system["workers"], [worker])
            self.assertNotIn("workers", Health(self.home, self.clock()).snapshot(["other"])["system"])
            self.assertEqual(self.shared.inbox(0)["events"][0]["workers"], [worker])
            store = self.shared.messages
            actor = store.principal(self.worker[TOKEN])
            tag = store.receive(actor)[0]["content"].split()[0]
            store.send(actor, "build", SUPERVISOR, tag + " blocked jobs=1 private detail")
            self.clock.sleep(30)
            self.tick()
            events = self.shared.inbox(0)["events"]
            self.assertEqual(events[0]["event"], "messages")
            self.assertEqual(events[1]["workers"], [dict(worker, reply="blocked")])
            self.assertNotIn("private detail", json.dumps(events))
            self.clock.sleep(91)
            self.assertNotIn("workers", self.shared.inbox(0)["events"][1])

    def test_unavailable_inbox_does_not_hide_critical_load(self):
        with mock.patch("os.getloadavg", return_value=(105.8, 25.1, 1)), mock.patch(
                "autopilot.monitoring.coordinate", side_effect=sqlite3.OperationalError("busy")):
            system = self.tick()["system"]
        self.assertEqual(system["level"], "critical")
        self.assertEqual(system["reason"], "load,coordination")
        self.assertEqual(system["metrics"]["load"], 105.8)

    def test_release_needs_a_fresh_working_coordinator_and_failures_keep_the_measurement(self):
        self.cli("--wait", "resources", "--seconds", "300")
        with mock.patch("autopilot.monitoring.coordinate", side_effect=sqlite3.OperationalError("private")):
            frame = self.tick()
            self.assertEqual(frame["system"]["level"], "warning")
            self.assertIn("load", frame["system"]["metrics"])
            self.assertNotIn("private", json.dumps(frame))
            self.assertIn("system resources", frame["progress"][0]["summary"])
        self.clock.sleep(30)
        self.tick()
        self.clock.sleep(30)
        self.assertNotIn("Waiting", self.tick()["progress"][0]["summary"])
        self.assertTrue((self.shared.root / "health" / SYSTEM).exists())
