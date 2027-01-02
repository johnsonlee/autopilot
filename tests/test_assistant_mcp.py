"""Worker delegation uses the task capability, including when requesting more slots."""
import io
import json
from unittest import mock

from .support import Case, Result, TmuxSim
from autopilot.agent_messaging import TOKEN
from autopilot.assistants import MARKER, Assistants
from autopilot.messaging import INNER, SUPERVISOR, Principal
from autopilot.task import Task


class AssistantMCPTest(Case):
    def setUp(self):
        super().setUp()
        self.machine()
        self.sim = TmuxSim(self.runner)
        self.store = self.app().shared_supervisor.messages
        for name in ("build", "review"):
            task = Task.create(self.home, name, self.clock(), name)
            task.data.update(shared_supervisor=True, shared_dispatched=True, session="autopilot-" + name)
            task.save()
            self.sim.sessions[task.data["session"]] = "worker"
        self.worker = {**self.env, TOKEN: self.store.issue(INNER, "build")}

    def invoke(self, action=None, task="build", env=None, error=False, **fields):
        request = {"jsonrpc": "2.0", "method": "tools/list", "id": 1}
        if action:
            request.update(method="tools/call", params={"name": "assistant", "arguments":
                           {"task": task, "action": action, **fields}})
        code, output = self.run_cli("messaging", "mcp", env=env or self.worker, stdin=io.StringIO(json.dumps(request)))
        self.assertEqual(code, 0, output)
        result = json.loads(output)["result"]
        if not action:
            return {tool["name"]: tool["inputSchema"] for tool in result["tools"]}
        self.assertEqual(result.get("isError", False), error, result)
        text = result["content"][0]["text"]
        return text if error else json.loads(text)

    def test_each_worker_can_ask_for_its_own_team_and_only_one_grant_takes_effect(self):
        review = {**self.env, TOKEN: self.store.issue(INNER, "review")}
        for task, env in (("build", self.worker), ("review", review)):
            self.invoke("request", task=task, env=env, count=4, brief="Two more independent reviews")
        supervisor = self.app().shared_supervisor
        events = supervisor.inbox(0)["events"]
        self.assertEqual({e["task"] for e in events if e["event"] == "messages"}, {"build", "review"})
        self.assertEqual(self.run_cli("supervisor", "assistant", "expand", "review", "--count", "4")[0], 0)
        self.assertEqual(self.invoke("list", task="review", env=review)["limit"], 4)
        self.assertEqual(self.invoke("list")["limit"], 2)
        self.assertFalse(self.runner.argvs("tmux", "new-session"))

    def test_two_independent_assignments_and_request_for_another_do_not_grant_capacity(self):
        schema = self.invoke()["assistant"]
        self.assertEqual(set(schema["properties"]["action"]["enum"]), {"list", "submit", "status", "request"})
        self.assertEqual(self.invoke("list")["limit"], 2)
        self.assertFalse(self.runner.argvs("tmux", "new-session"))
        for slot in (1, 2):
            self.assertEqual(self.invoke("submit", slot=slot, brief="Inspect %d" % slot)["state"], "busy")
            self.assertEqual(self.invoke("status", slot=slot)["state"], "busy")
        self.assertIn("busy", self.invoke("submit", slot=1, brief="Replace", error=True))
        receipt = self.invoke("request", count=3, brief="Check CI in parallel. token=private")
        self.assertEqual(receipt["requested"], 3)
        message, = self.store.receive(Principal(SUPERVISOR))
        self.assertEqual((message["id"], message["task_id"], message["sender"]), (receipt["message"], "build", INNER))
        self.assertEqual(message["content"], "[assistant-request] total=3\nCheck CI in parallel. token=[REDACTED]")
        self.assertEqual(self.invoke("list")["limit"], 2)
        self.invoke("submit", slot=3, brief="Extra", error=True)
        self.assertEqual(len(self.runner.argvs("tmux", "new-session")), 2)
        self.assertEqual(self.run_cli("supervisor", "assistant", "expand", "build", "--count", "3")[0], 0)
        self.assertEqual(self.invoke("list")["limit"], 3)
        self.assertEqual(self.invoke("submit", slot=3, brief="Extra")["state"], "busy")
        self.assertEqual(Assistants(self.app().shared_supervisor).team("review")["limit"], 2)

    def test_worker_reads_own_result_but_cannot_see_or_reuse_supervisor_context(self):
        app = self.app()
        helpers = Assistants(app.shared_supervisor)
        helpers.submit("build", "Private notes", app.probe, start=True)
        team = self.invoke("list")
        self.assertEqual(team["available"], 1)
        self.assertNotIn("Private notes", str(team))
        self.invoke("status", slot=1, error=True)
        self.invoke("submit", slot=1, brief="Take over", error=True)
        self.assertEqual(self.invoke("status", slot=2)["state"], "stopped")
        session = self.invoke("submit", slot=2, brief="Check fixture")["session"]

        def inspect(_seconds):
            own = self.invoke("status", slot=2)
            self.assertEqual(own["answer"], "Result token=[REDACTED]")
            self.assertNotIn("token", own)
            self.assertNotIn("history", own)
            event, = helpers.events(["build"])
            self.assertNotIn(event["token"], str(self.invoke("list")))
            app.shared_supervisor.ack("build", event["token"])
            if own["turn"] == 1:
                second = self.invoke("submit", slot=2, brief="Check again")
                self.assertEqual((second["session"], second["turn"]), (session, 2))
            else:
                helpers.stop("build", 2)

        child = self.app(env={**self.env, MARKER: session}, sleep=inspect)
        with mock.patch("autopilot.assistants.run_goal", return_value=Result(0, "Result token=redact-me")) as goal:
            Assistants(child.shared_supervisor).run("build", 2)
            self.assertEqual([call.args[4] for call in goal.call_args_list], ["1", "2"])
            self.assertEqual({call.args[0] for call in goal.call_args_list}, {helpers.root / session})
        self.assertEqual(helpers.status("build")["brief"], "Private notes")

    def test_only_workers_can_use_the_tool_and_only_for_their_own_task(self):
        for env in ({**self.env, TOKEN: self.store.issue(SUPERVISOR)}, {**self.worker, MARKER: "child"}):
            self.assertNotIn("assistant", self.invoke(env=env))
            self.invoke("submit", env=env, slot=1, brief="Forbidden", error=True)
        for action in ("list", "status", "submit", "request"):
            self.assertIn("assigned task", self.invoke(action, task="review", error=True))
        self.assertFalse(self.runner.argvs("tmux", "new-session"))
        self.assertFalse(self.store.unread(SUPERVISOR))

    def test_malformed_requests_and_privileged_arguments_never_launch_or_expand(self):
        for action, fields in [
            ("expand", {"count": 4}), ("status", {}), ("status", {"slot": 0}),
            ("submit", {"slot": True, "brief": "Forged"}), ("submit", {"slot": 1, "brief": 42}),
            ("submit", {"slot": 1, "brief": "Forged", "worker": False}), ("request", {"count": 3, "brief": " "}),
            ("request", {"count": "3", "brief": "Malformed"}), ("request", {"count": 2, "brief": "No change"}),
        ]:
            with self.subTest(action=action, fields=fields):
                self.invoke(action, error=True, **fields)
        self.assertFalse(self.runner.argvs("tmux", "new-session"))
        self.assertFalse(self.store.unread(SUPERVISOR))
