"""Shared supervision lifecycle, queue and Codex recovery regressions."""
import io
import json
from unittest import mock
from uuid import uuid4

from .support import Case, Result, TmuxSim

from autopilot.checkpoint import Checkpoints
from autopilot.lock import locked
from autopilot.observe import Observation
from autopilot.shared_supervisor import DELEGATION, GOAL, LEGACY_DELEGATION, Protocol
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
            self.shared.import_legacy_tasks()
            self.assertEqual({task.id for task in self.shared.tasks()}, {"first", "second", "launching"})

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

    def assert_user_updates(self, prompt):
        from autopilot.agent_messaging import SUPERVISOR_GUIDANCE
        self.assertEqual(prompt.count(SUPERVISOR_GUIDANCE), 1)
        self.assertEqual(prompt.count("Check autopilot_messaging inbox"), 1)
        self.assertEqual(prompt.count("Reply to user messages in their task conversation"), 1)
        for phrase in ("Read urgent messages first",
                       "autopilot_messaging send with task", "receiver=user",
                       "Keep routine progress in todos", "create one blocked todo with [needs-user]",
                       "Mark it done or cancelled", "requested reporting cadence",
                       "only for a required user decision, a new blocker, a key milestone or task completion",
                       "Check task history across polls and resumes", "Send each change once",
                       "final result before closing", "while idle",
                       "update status by item ID", "[needs-user]", "[progress:2/3]", "[ongoing]",
                       "UTC finish time", "[eta:2026-12-20T16:30Z]", "supported by evidence"):
            self.assertIn(phrase, SUPERVISOR_GUIDANCE)
        self.assertNotIn("Report meaningful progress without being asked", SUPERVISOR_GUIDANCE)
        self.assertNotIn("every five minutes", SUPERVISOR_GUIDANCE)
        self.assertNotIn("even without a new event", SUPERVISOR_GUIDANCE)

    def test_upgrades_saved_messaging_guidance_once(self):
        old = (
            "Check autopilot_messaging inbox before work and whenever supervisor inbox reports messages. "
            "Read urgent messages first and change task plans when warranted. Use autopilot_messaging send "
            "to communicate with the user or inner agent, the task tool for context, and todo for planning. "
            "Reply to user messages in their task conversation. While idle keep monitoring supervisor inbox."
        )
        path = self.shared.root / "objective.json"
        durable_json(path, {"goal": "Keep this objective. " + old})
        upgraded = self.shared.cli_goal()
        self.assertTrue(upgraded.startswith("/goal Keep this objective. "))
        self.assert_user_updates(upgraded)
        self.assertEqual("/goal " + json.loads(path.read_text())["goal"], upgraded)
        self.assertEqual(self.shared.cli_goal(), upgraded)

    def test_replaces_only_generated_notification_suffixes_and_keeps_user_cadence(self):
        from autopilot.agent_messaging import SUPERVISOR_GUIDANCE
        from autopilot.shared_supervisor import (PROGRESS_SUPERVISOR_GUIDANCE, RELEASED_SUPERVISOR_GUIDANCE,
                                                 TIMED_SUPERVISOR_GUIDANCE)
        path = self.shared.root / "objective.json"
        cadence = "Report every five minutes while reviewing."
        expected = "/goal " + cadence + " " + SUPERVISOR_GUIDANCE
        for suffix in (RELEASED_SUPERVISOR_GUIDANCE, TIMED_SUPERVISOR_GUIDANCE, PROGRESS_SUPERVISOR_GUIDANCE):
            old = cadence + " " + suffix
            durable_json(path, {"goal": old})
            self.assertEqual(self.shared.cli_goal(), expected)
            self.assertEqual(self.shared.cli_goal(), expected)
            custom = old + " Keep the original cadence."
            durable_json(path, {"goal": custom})
            self.assertEqual(self.shared.cli_goal(), "/goal " + custom + " " + SUPERVISOR_GUIDANCE)

    def test_saved_single_assistant_policy_is_upgraded_once_without_replacing_custom_policy(self):
        from autopilot.agent_messaging import SUPERVISOR_GUIDANCE
        from autopilot.shared_supervisor import RELEASED_SUPERVISOR_GUIDANCE
        path = self.shared.root / "objective.json"
        prefix = "Keep the scope. CI never proves delivery. "
        old = prefix + LEGACY_DELEGATION
        expected = "/goal " + prefix + DELEGATION + " " + SUPERVISOR_GUIDANCE
        for policy in ("Do not start subagents.", LEGACY_DELEGATION, DELEGATION):
            for guidance in (RELEASED_SUPERVISOR_GUIDANCE, SUPERVISOR_GUIDANCE):
                durable_json(path, {"goal": prefix + policy + " " + guidance})
                self.assertEqual(self.shared.cli_goal(), expected)
                self.assertEqual(self.shared.cli_goal(), expected)
        self.assert_user_updates(expected)
        for phrase in ("two read-only assistant slots", "supervisor assistant list TASK",
                       "[assistant-request] total=N", "supervisor assistant expand TASK --count TOTAL",
                       "supervisor assistant status TASK --slot N", "supervisor ack TASK TOKEN", "owner=worker",
                       "receiver=inner", "assistant action=status"):
            self.assertIn(phrase, DELEGATION)
        custom = old + " Always ask before delegation. " + SUPERVISOR_GUIDANCE
        durable_json(path, {"goal": custom})
        self.assertEqual(self.shared.cli_goal(), "/goal " + custom)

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
        for session in (rpc, resumed):
            turn, = [params for method, params in session.calls if method == "turn/start"]
            self.assert_user_updates(turn["input"][0]["text"])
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

    def test_every_launch_registers_with_the_shared_supervisor_and_ensures_watchdog(self):
        from autopilot.messaging import SUPERVISOR, USER, Principal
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
            with self.assertRaises(SystemExit) as rejected, mock.patch("sys.stderr"):
                main(["launch", "manual", "--manual-supervisor", "--", "worker"], app)
            self.assertEqual(rejected.exception.code, 2)
            self.runner.missing.add("codex")
            self.assertEqual(main(["launch", "unavailable", "--", "worker"], app), 2)
        self.assertEqual(ensure.call_count, 2)
        self.assertEqual({task.id for task in self.shared.tasks()}, {"first", "second"})
        self.assertEqual(set(self.sim.sessions), {"autopilot-first", "autopilot-second"})
        self.shared.messages.send(Principal(USER), "second", SUPERVISOR, "Progress?")
        self.assertEqual(self.cli("inbox", "--timeout", "0")["events"],
                         [{"event": "messages", "task": "second", "unread": 1}])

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

    def test_selects_and_pins_the_supervisor_cli(self):
        self.assertEqual(self.shared.configure("claude"), "claude")
        self.assertEqual(self.shared.configure(""), "claude")
        self.assertEqual(self.cli("status")["agent"], "claude")
        with self.assertRaisesRegex(ValueError, "already uses claude"):
            self.shared.configure("devin")
        with mock.patch.object(self.shared, "claude") as claude:
            self.shared.run(self.logs.append)
        claude.assert_called_once()
        self.shared.config.unlink()
        durable_json(self.shared.state, {"id": str(uuid4()), "initialized": True})
        with self.assertRaisesRegex(ValueError, "already uses codex"):
            self.shared.configure("devin")

    def test_claude_reuses_uuid_and_exact_objective(self):
        self.task("worker")
        process = mock.MagicMock()
        child = process.__enter__.return_value
        def launch(command, **kwargs):
            thread = command[command.index("--session-id") + 1] if "--session-id" in command else (
                command[command.index("--resume") + 1])
            stdout = [{"type": "system", "subtype": "init", "session_id": thread},
                      {"type": "result", "subtype": "success"}]
            child.stdout = [json.dumps(row) for row in stdout]
            return process
        with mock.patch("autopilot.shared_supervisor.subprocess.Popen", side_effect=launch) as run:
            self.shared.claude(self.env, self.logs.append)
            thread = self.shared.thread()["id"]
            self.shared.claude(self.env, self.logs.append)
        before, after = [call.args[0] for call in run.call_args_list]
        self.assertEqual(before[before.index("--session-id") + 1], thread)
        self.assertEqual(after[after.index("--resume") + 1], thread)
        self.assertEqual(before[-1], after[-1])
        self.assertTrue(before[-1].startswith("/goal " + GOAL))
        self.assert_user_updates(before[-1])

    def test_claude_bootstrap_retry_keeps_its_reserved_uuid(self):
        self.task("worker")
        thread = str(uuid4())
        for initialized in (False, True):
            durable_json(self.shared.state, {"id": thread, "initialized": initialized})
            with mock.patch.object(self.shared, "claude_turn", return_value=True) as turn:
                self.shared.claude(self.env, self.logs.append)
            expected = [mock.call(self.env, thread, True, self.logs.append)]
            if not initialized:
                expected.append(mock.call(self.env, thread, False, self.logs.append))
            self.assertEqual(turn.call_args_list, expected)
        process = mock.MagicMock()
        child = process.__enter__.return_value
        child.stdout = [json.dumps({"type": "result", "subtype": "error_during_execution",
                                    "errors": [f"No conversation found with session ID: {thread}"]})]
        with mock.patch("autopilot.shared_supervisor.subprocess.Popen", return_value=process):
            self.assertTrue(self.shared.claude_turn(self.env, thread, True, self.logs.append))
            child.stdout = [json.dumps({"type": "system", "subtype": "init", "session_id": str(uuid4())})]
            with self.assertRaisesRegex(RuntimeError, "different supervisor session"):
                self.shared.claude_turn(self.env, thread, True, self.logs.append)
        child.terminate.assert_called_once()

    def test_devin_persists_session_before_goal_and_loads_it_by_id(self):
        self.task("worker")
        self.shared.configure("devin")
        self.runner.on(["devin", "list"], Result(0, "[]"))
        process = mock.MagicMock()
        child = process.__enter__.return_value
        child.stdout = [
            json.dumps({"id": 1, "result": {"protocolVersion": 1}}),
            json.dumps({"id": 2, "result": {"sessionId": "saved-devin"}}),
        ]
        child.stdin = io.StringIO()
        with mock.patch("autopilot.shared_supervisor.subprocess.Popen", return_value=process) as run:
            self.shared.run(self.logs.append)
            self.shared.run(self.logs.append)
        self.assertEqual(self.shared.thread()["id"], "saved-devin")
        create, first, second = (call.args[0] for call in run.call_args_list)
        self.assertEqual(create[:2], ["devin", "acp"])
        self.assertEqual(first, second)
        self.assertEqual(first[first.index("--resume") + 1], "saved-devin")
        self.assertTrue(first[-1].startswith("/goal " + GOAL))
        self.assert_user_updates(first[-1])

    def test_devin_recovers_only_from_its_own_workspace(self):
        cwd = self.shared.root / "devin"
        cwd.mkdir()
        own = {"id": "saved-devin", "working_directory": str(cwd)}
        other = {"id": "decoy", "working_directory": str(self.shared.root)}
        self.runner.on(["devin", "list"], Result(0, json.dumps([own, other])))
        self.assertEqual(self.shared.devin_session(cwd, self.env, self.logs.append), "saved-devin")
        self.runner.on(["devin", "list"], Result(0, json.dumps([own, own])))
        with self.assertRaisesRegex(RuntimeError, "multiple Devin sessions"):
            self.shared.devin_session(cwd, self.env, self.logs.append)
        durable_json(self.shared.state, {"id": "--continue", "initialized": True})
        with self.assertRaisesRegex(ValueError, "invalid Devin"):
            self.shared.devin(self.env, self.logs.append)

    def pr_view(self, *, state="OPEN", draft=False):
        url = "https://github.com/acme/demo/pull/7"
        self.runner.on(["gh", "pr", "view"], Result(0, json.dumps({
            "url": url, "title": "Result", "state": state, "isDraft": draft, "mergeCommit": {"oid": "a" * 40},
            "mergeable": "MERGEABLE", "mergeStateStatus": "DRAFT" if draft else "CLEAN",
            "statusCheckRollup": [{"conclusion": "SUCCESS"}],
        })))
        self.runner.on(["gh", "api", "graphql"], Result(0, json.dumps({
            "data": {"repository": {"pullRequest": {"reviewThreads": {
                "nodes": [], "pageInfo": {"hasNextPage": False},
            }}}},
        })))
        return url

    def test_pr_inbox_watches_an_open_clean_pr_after_acknowledgement(self):
        self.task("worker")

        def events():
            self.shared.observe_pr("worker")  # PR polling now happens in the watchdog.
            return self.cli("inbox", "--timeout", "0")["events"]

        url = self.pr_view(draft=True)
        self.cli("track", "worker", url)
        draft = events()[0]
        self.assertIn("is a draft", draft["pr"]["blockers"])
        self.cli("ack", "worker", draft["token"])
        self.pr_view()
        clean = events()[0]
        self.assertEqual(clean["pr"]["verdict"], "clean")
        self.cli("ack", "worker", clean["token"])
        self.assertEqual(events(), [])
        self.runner.on(["gh", "pr", "view"], Result(1, "", "temporarily unavailable"))
        unknown = events()[0]
        self.assertEqual(unknown["pr"]["verdict"], "unknown")
        self.cli("ack", "worker", unknown["token"])
        self.pr_view(state="MERGED")
        merged = events()[0]
        self.assertEqual(merged["pr"]["verdict"], "merged")

    def test_pr_acceptance_requires_a_live_merge_for_round_and_stop(self):
        task = Task.create(self.home, "review", self.clock(), "review")
        code, out = self.run_cli("prompt", task.id, "--goal", "deliver", "--accept", "works", "--pr")
        self.assertEqual(code, 0, out)
        task = Task.load(self.home, task.id)
        self.assertTrue(task.data["requires_merge"])
        task.start_round("review", self.clock())
        task.save()
        self.assertIn("requires --pr", self.run_cli("stop", task.id, "--outcome", "achieved")[1])
        self.assertIn("full GitHub pull request URL",
                      self.run_cli("stop", task.id, "--outcome", "achieved", "--pr", "7")[1])
        url = self.pr_view(draft=True)
        for state, draft in (("OPEN", True), ("OPEN", False), ("CLOSED", False)):
            self.pr_view(state=state, draft=draft)
            for command in (["stop", task.id, "--outcome", "achieved"], ["round", task.id, "achieved"]):
                code, out = self.run_cli(*command, "--pr", url)
                self.assertEqual(code, 2, out)
                self.assertIn("until MERGED", out)
            self.assertEqual(Task.load(self.home, task.id).data["status"], "open")
        self.pr_view(state="MERGED")
        wrong = self.authority_response("verify", task, task.round)
        wrong["receipt"]["merge_commit"] = "b" * 40
        with mock.patch("autopilot.cli.authority", return_value=wrong):
            self.assertIn("merged revision", self.run_cli("round", task.id, "achieved", "--quality-review",
                                                         self.quality_review(task.id))[1])
        code, out = self.run_cli("round", task.id, "achieved", "--quality-review", self.quality_review(task.id))
        self.assertEqual(code, 0, out)
        code, out = self.run_cli("stop", task.id, "--outcome", "achieved", "--quality-review", self.quality_review(task.id))
        self.assertEqual(code, 0, out)

    def test_legacy_pr_brief_is_gated_and_cannot_use_an_unrelated_repo(self):
        task = self.task("legacy")
        task.data["repos"] = [{"slug": "other/project"}]
        task.save()
        prompt = task.prompt_path(1)
        prompt.parent.mkdir()
        prompt.write_text("## Acceptance criteria\n- The pull request is a deliverable: keep watching")
        self.assertIn("requires --pr", self.run_cli("round", task.id, "achieved")[1])
        url = self.pr_view(state="MERGED")
        self.assertIn("outside the task's repositories",
                      self.run_cli("round", task.id, "achieved", "--pr", url)[1])

    def test_managed_worker_launch_and_dispatch_register_messaging(self):
        from autopilot.cli import main
        from autopilot.agent_messaging import WORKER_GUIDANCE
        task = Task.create(self.home, "Messaging task", self.clock(), "managed")
        app = self.app()
        app._worker_enabled = True
        main(["prompt", task.id, "--goal", "Use the inbox", "--accept", "Receipt"], app)
        with mock.patch.object(app, "_maintenance_tick"), \
                mock.patch("autopilot.shared_supervisor.SharedSupervisor.ensure"):
            self.assertEqual(main(["launch", task.id, "--", "codex"], app), 0)
        self.assertTrue(Task.load(self.home, task.id).data["messaging"])
        launch = self.runner.argvs("tmux", "new-session")[-1]
        self.assertTrue(any("messaging worker managed -- codex" in arg for arg in launch))
        self.sim.screens = ["idle", "goal pasted", "working"]
        self.assertEqual(main(["dispatch", task.id], app), 0)
        note = task.prompt_path(1).read_text()
        self.assertEqual(note.count(WORKER_GUIDANCE), 1)
        task.prompt_path(2).write_text(note)
        self.assertEqual(main(["dispatch", task.id], app), 2)  # an unfinished round stays open
        self.assertEqual(task.prompt_path(2).read_text(), note)
        self.assertEqual(main(["messaging", "worker", task.id], app), 2)
        with mock.patch("autopilot.cli.run_worker") as run:
            self.assertEqual(main(["messaging", "worker", task.id, "--", "codex"], app), 0)
        self.assertEqual(run.call_args.args[1], ["codex"])

    def test_legacy_shared_task_is_imported_into_the_schedule(self):
        from autopilot.agent_messaging import SUPERVISOR_GUIDANCE
        task = Task.create(self.home, "Legacy", self.clock(), "legacy", persist=False)
        task.data["shared_supervisor"] = True
        task.dir.mkdir(parents=True)
        (task.dir / "task.json").write_text(json.dumps(task.data))
        self.assertEqual(list(self.shared.tasks()), [])
        self.shared.import_legacy_tasks()
        self.assertEqual([task.id for task in self.shared.tasks()], ["legacy"])
        durable_json(self.shared.root / "objective.json", {"goal": "Saved supervisor objective"})
        self.assertEqual(self.shared.cli_goal(), "/goal Saved supervisor objective " + SUPERVISOR_GUIDANCE)

    def test_a_message_wakes_an_idle_worker_and_the_supervisor_inbox(self):
        from autopilot.agent_messaging import WAKE
        from autopilot.messaging import INNER, SUPERVISOR, USER, Principal
        task = self.task("worker")
        task.data["messaging"] = True
        task.save()
        store = self.shared.messages
        store.send(Principal(USER), task.id, SUPERVISOR, "Question", "high")
        first = self.cli("inbox", "--timeout", "5")["events"][0]
        self.assertEqual((first["event"], first["task"], first["unread"]), ("messages", task.id, 1))
        self.sim.sessions[task.data["session"]] = "worker"
        store.send(Principal(SUPERVISOR), task.id, INNER, "Priority correction")
        previous = {}
        self.shared.collect(previous)
        self.clock.sleep(15)
        self.shared.collect(previous)
        self.assertIn(["<paste>", WAKE], self.sim.sent)
        self.assertIn(["Enter"], self.sim.sent)
        sent = list(self.sim.sent)
        self.shared.collect(previous)
        self.assertEqual(self.sim.sent, sent)
        kinds = [event["event"] for event in self.cli("inbox", "--timeout", "0")["events"]]
        self.assertEqual(kinds, ["messages", "quiet"])
