"""Shared supervision lifecycle, queue and Codex recovery regressions."""
import io
import json
from unittest import mock
from uuid import uuid4

from .support import Case, Result, TmuxSim

from autopilot.agent_messaging import DIRECT_GUIDANCE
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

    def direct(self, sender, content="hello"):
        from autopilot.messaging import DIRECT, SUPERVISOR, USER, Principal
        receiver = SUPERVISOR if sender == USER else USER
        return self.shared.messages.send(Principal(sender), DIRECT, receiver, content)

    def test_a_direct_message_brings_the_supervisor_up_without_any_task(self):
        from autopilot.messaging import DIRECT, SUPERVISOR, USER, Principal
        from autopilot.shared_supervisor import DIRECT_LINGER
        target = self.shared.session
        self.assertEqual(self.shared.tick(), "idle")
        self.assertEqual(self.cli("status")["direct"],
                         {"state": "idle", "detail": "", "agent": "codex", "pending": False})
        asked = self.direct(USER, "Can we plan something?")
        self.assertEqual(self.cli("status")["direct"]["state"], "waiting")
        self.assertEqual(list(self.shared.tasks()), [])
        self.shared.wait_for_dispatch()  # returns: the conversation is work enough
        self.assertEqual(self.clock.slept, [])
        self.assertEqual(self.shared.tick(), "started")
        self.assertIn(target, self.sim.sessions)
        with locked(self.shared.root / "direct-session.lock"):
            self.assertEqual(self.cli("status")["direct"]["state"], "running")
        event = {"task": DIRECT, "event": "messages", "unread": 1, "awaiting_reply": True}
        self.assertEqual(self.cli("inbox", "--timeout", "0"), {"tasks": [], "events": [event]})
        # Read and not answered, as after an interruption: still reported, still kept up.
        read = self.shared.messages.receive(Principal(SUPERVISOR), task=DIRECT)
        self.assertEqual([row["id"] for row in read], [asked["id"]])
        self.clock.sleep(DIRECT_LINGER + 1)
        self.assertEqual(self.cli("inbox", "--timeout", "0")["events"], [dict(event, unread=0)])
        self.assertEqual(self.shared.tick(), "running")
        self.direct(SUPERVISOR, "Yes. What should it deliver?")
        self.assertEqual(self.cli("inbox", "--timeout", "0")["events"], [])
        self.assertEqual(self.shared.tick(), "running")  # the next turn is likely: stay up
        self.cli("inbox", "--timeout", "3")  # and wait for it instead of returning at once
        self.assertEqual(self.clock.slept[-3:], [1, 1, 1])
        self.clock.sleep(DIRECT_LINGER)
        self.assertEqual(self.shared.tick(), "idle")
        self.assertNotIn(target, self.sim.sessions)
        slept = len(self.clock.slept)
        self.cli("inbox", "--timeout", "30")  # nothing to wait for
        self.assertEqual(len(self.clock.slept), slept)
        # After the last task closed, the next direct message starts the session again.
        task = self.task("only")
        self.assertEqual(self.shared.tick(), "started")
        task.close("achieved", self.clock())
        task.save()
        self.assertEqual(self.shared.tick(), "idle")
        self.direct(USER, "One more thing")
        self.assertEqual(self.shared.tick(), "started")
        self.assertEqual(self.cli("inbox", "--timeout", "0")["tasks"], [])

    def test_live_direct_support_is_checked_before_wakeup_even_without_a_running_pane(self):
        import fcntl
        status = self.shared.direct_status

        def unavailable(owner):
            frame = status()
            self.assertEqual((frame["state"], frame["direct_capability"]), ("legacy", "unavailable"))
            self.assertEqual(frame["detail"], f"The current supervisor {owner} does not provide direct messaging.")

        with locked(self.shared.root / "watchdog.lock"):
            unavailable("watchdog")
            with locked(self.shared.root / "direct-watchdog.lock"):
                self.assertEqual(status()["state"], "idle")
                with locked(self.shared.root / "session.lock"):
                    unavailable("session")
                    capability = self.shared.root / "direct-session.lock"
                    with capability.open("w") as reader:
                        fcntl.flock(reader, fcntl.LOCK_SH)
                        unavailable("session")
                    capability.unlink()
                    capability.symlink_to("session.lock")
                    frame = status()
                    self.assertEqual((frame["state"], frame["direct_capability"]), ("legacy", "unverified"))
                    self.assertIn("Cannot verify", frame["detail"])
            unavailable("watchdog")
        self.assertEqual(status()["state"], "idle")

    def test_a_paused_or_missing_supervisor_is_not_started_and_is_reported_as_such(self):
        from autopilot.messaging import USER
        with mock.patch.object(self.shared, "ensure") as ensure:
            self.shared.wake_direct()
            self.assertEqual(ensure.call_count, 1)
            self.cli("pause")
            self.shared.wake_direct()
            self.assertEqual(ensure.call_count, 1)
        self.direct(USER)
        self.assertEqual(self.shared.tick(), "idle")
        self.assertFalse(self.runner.argvs("tmux", "new-session"))
        status = self.shared.direct_status()
        self.assertEqual((status["state"], status["pending"]), ("paused", True))
        self.assertIn("supervisor resume", status["detail"])
        self.shared.paused.unlink()
        self.runner.missing.add("codex")
        self.assertEqual(self.shared.tick(), "idle")
        self.assertFalse(self.runner.argvs("tmux", "new-session"))
        status = self.shared.direct_status()
        self.assertEqual(status["state"], "unavailable")
        self.assertIn("codex, which is not installed", status["detail"])
        self.runner.missing.clear()
        self.runner.on(["tmux", "list-panes"], Result(124, "", "timed out"))
        status = self.shared.direct_status()
        self.assertEqual(status["state"], "unknown")
        self.assertIn("timed out", status["detail"])
        self.assertEqual(self.shared.tick(), "unknown")

    def test_reply_does_not_cover_a_question_read_later_even_if_the_user_opens_it(self):
        from autopilot.messaging import DIRECT, SUPERVISOR, USER, Principal
        store = self.shared.messages
        self.direct(USER, "A")
        store.receive(Principal(SUPERVISOR))
        self.direct(USER, "B")
        self.direct(SUPERVISOR, "Reply to A")
        self.clock.now -= 10
        self.assertEqual(store.receive(Principal(SUPERVISOR))[0]["content"], "B")
        event = {"task": DIRECT, "event": "messages", "unread": 0, "awaiting_reply": True}
        self.assertEqual(self.cli("inbox", "--timeout", "0")["events"], [event])
        store.conversation(Principal(USER), DIRECT)
        self.assertEqual(self.cli("inbox", "--timeout", "0")["events"], [event])
        self.direct(SUPERVISOR, "Reply to B")
        store.receive(Principal(USER))
        self.assertEqual(self.cli("inbox", "--timeout", "0")["events"], [])

    def test_interruption_after_publishing_a_direct_task_does_not_create_another(self):
        from autopilot.messaging import USER
        request = self.direct(USER, "Create a task")["id"]
        args = ("--json", "task", "new", "--title", "Planned work", "--agent", "claude",
                "--direct-request", str(request))
        save = Task.save

        def interrupted(task):
            save(task)
            raise KeyboardInterrupt

        with mock.patch.object(Task, "save", interrupted), self.assertRaises(KeyboardInterrupt):
            self.run_cli(*args, "--id", "published")
        # Also emulate a failed SQLite commit after the file rename.
        with self.shared.messages.connect(write=True) as db:
            db.execute("DELETE FROM tasks WHERE id='published'")
        code, result = self.run_cli(*args, "--id", "second")
        self.assertEqual((code, json.loads(result)["task"], json.loads(result)["existing"]), (0, "published", True))
        self.assertEqual(self.home.task_ids(), ["published"])
        with self.shared.messages.connect() as db:
            self.assertEqual(db.execute("SELECT id FROM tasks").fetchone()[0], "published")

    def test_a_direct_request_makes_one_task_through_retries_failures_and_interruptions(self):
        from autopilot.agent_messaging import TOKEN
        from autopilot.assistants import MARKER
        from autopilot.messaging import INNER, SUPERVISOR, USER

        def new(request, *extra, **overrides):
            code, output = self.run_cli("--json", "task", "new", "--title", "Planned work", "--agent", "claude",
                                        "--direct-request", str(request), *extra, **overrides)
            return code, json.loads(output)

        asked = self.direct(USER, "修复刚才讨论的登录问题，补上回归测试。")
        reply = self.direct(SUPERVISOR, "Creating it")
        for unknown in (reply["id"], 999):  # only a message the user sent can ask
            code, result = new(unknown)
            self.assertEqual(code, 2)
            self.assertIn("unknown direct request", result["error"])
        # The command checks who runs it: a worker's or an assistant's session is refused.
        Task.create(self.home, "Worker", self.clock(), "worker")
        worker = self.shared.messages.issue(INNER, "worker")
        for env in ({TOKEN: worker}, {MARKER: "autopilot-assistant-worker-1"}):
            code, result = new(asked["id"], env=dict(self.env, **env))
            self.assertEqual(code, 2)
            self.assertIn("only the supervisor or local operator", result["error"])
        self.assertEqual(self.home.task_ids(), ["worker"])
        # A creation that fails says so and frees the request: before anything is written...
        code, result = new(asked["id"], "--id", "retro")
        self.assertEqual(code, 2)
        self.assertIn("reserved", result["error"])
        # ...and after a record was written, which stays behind closed as failed.
        with mock.patch("autopilot.cli.Ledger.append", side_effect=OSError("disk full")):
            code, result = new(asked["id"])
        self.assertEqual((code, result["error"]), (2, "disk full"))
        failed, = [name for name in self.home.task_ids() if name != "worker"]
        self.assertEqual((Task.load(self.home, failed).data["status"], Task.load(self.home, failed).data["outcome"]),
                         ("closed", "failed"))
        self.clock.sleep(1)
        code, created = new(asked["id"])
        self.assertEqual((code, created["existing"], created["status"], created["launched"]), (0, False, "open", False))
        self.assertNotEqual(created["task"], failed)
        self.assertEqual(Task.load(self.home, created["task"]).data["title"], "Planned work")
        # Asked again, as a supervisor does that was interrupted before it replied: the same task.
        self.clock.sleep(5)
        task = Task.load(self.home, created["task"])
        task.data["session"] = "autopilot-" + task.id
        task.save()
        code, again = new(asked["id"], "--id", "something-else")
        self.assertEqual((code, again["task"], again["existing"], again["launched"]), (0, created["task"], True, True))
        self.assertEqual(len(self.home.task_ids()), 3)
        # Interrupted between the reservation and the record: the reserved id is the one created.
        second = self.direct(USER, "And another one with the same title")
        self.shared.messages.reserve_task(second["id"], "reserved-before-the-crash")
        code, resumed = new(second["id"])
        self.assertEqual((code, resumed["task"], resumed["existing"]), (0, "reserved-before-the-crash", False))
        # A separate request of the same title is a separate task.
        third = self.direct(USER, "Once more, separately")
        self.clock.sleep(1)
        code, separate = new(third["id"])
        self.assertEqual(code, 0)
        self.assertEqual(len({created["task"], resumed["task"], separate["task"]}), 3)
        self.assertEqual(Task.load(self.home, separate["task"]).data["direct_request"], third["id"])
        # The id reserved before an interruption was meanwhile taken by an unrelated task:
        # the request is not answered with that task, it gets one of its own.
        fourth = self.direct(USER, "A fourth")
        self.shared.messages.reserve_task(fourth["id"], "taken-meanwhile")
        Task.create(self.home, "Unrelated", self.clock(), "taken-meanwhile")
        self.clock.sleep(1)
        code, own = new(fourth["id"])
        self.assertEqual((code, own["existing"]), (0, False))
        self.assertNotEqual(own["task"], "taken-meanwhile")
        self.assertNotIn("direct_request", Task.load(self.home, "taken-meanwhile").data)
        self.assertEqual(new(fourth["id"])[1]["task"], own["task"])
        # Cut off after the failed record was written, before the request was freed: the
        # failed record is not returned as the task; the retry creates a working one.
        fifth = self.direct(USER, "A fifth")
        self.clock.sleep(1)
        with mock.patch("autopilot.cli.Ledger.append", side_effect=OSError("disk full")), \
                mock.patch("autopilot.messaging.Messaging.release_task"):
            self.assertEqual(new(fifth["id"])[0], 2)
        left, _new = self.shared.messages.reserve_task(fifth["id"], "unused")
        self.assertTrue(Task.load(self.home, left).data["creation_failed"])
        self.clock.sleep(1)
        code, recovered = new(fifth["id"])
        self.assertEqual((code, recovered["existing"], recovered["status"]), (0, False, "open"))
        self.assertNotEqual(recovered["task"], left)
        self.assertEqual(new(fifth["id"])[1], dict(recovered, existing=True))
        open_tasks = [name for name in self.home.task_ids() if Task.load(self.home, name).data["status"] == "open"]
        # the worker's, the unrelated one and one per request, none for the failed attempts
        self.assertEqual(len(open_tasks), 7)

    def test_direct_guidance_distinguishes_discussion_assignment_and_create_only(self):
        instruction = self.shared.instruction()
        self.assertTrue(instruction.endswith(DIRECT_GUIDANCE))
        self.assertNotIn("Only work on tasks returned by", instruction)
        self.assertNotIn("initial dispatch to the caller", instruction)
        for phrase in ("task=@supervisor", "receiver=user", "belongs to no task",
                       "Answer questions and discuss ideas without creating work",
                       "Continue an existing task for follow-ups", "Ask one focused question only",
                       "When the user assigns new work", "create the task, compose the prompt",
                       "launch the worker and dispatch the task without a separate start command",
                       "or create a task, stop after creation", "Honor any limits",
                       "--direct-request ID", "original user message ID", "Never duplicate a task",
                       "exact task ID", "created only, launched or dispatched", "Report a failed step"):
            self.assertIn(phrase, DIRECT_GUIDANCE)

    def test_saved_supervisor_can_start_direct_assignments_without_changing_custom_policy(self):
        from autopilot.agent_messaging import CALLER_DIRECT_GUIDANCE
        path = self.shared.root / "objective.json"
        prefix = "Leave task startup and initial dispatch to the caller. "  # custom policy
        old = self.shared.instruction().removesuffix(DIRECT_GUIDANCE).replace(
            "for task creation, dispatch, review, acceptance and reporting. Poll ",
            "for intervention, review, acceptance and reporting. Only work on tasks returned by "
        ).replace("For a PR deliverable,", "Leave task startup and initial dispatch to the caller. For a PR deliverable,")
        expected = "/goal " + prefix + self.shared.instruction()
        for suffix in ("", CALLER_DIRECT_GUIDANCE):
            durable_json(path, {"goal": prefix + (old + suffix).rstrip()})
            self.assertEqual(self.shared.cli_goal(), expected)
            self.assertEqual(self.shared.cli_goal(), expected)

    def test_saved_direct_guidance_is_replaced_once_without_changing_custom_instructions(self):
        from autopilot.agent_messaging import SUPERVISOR_GUIDANCE
        from autopilot.shared_supervisor import LEGACY_DIRECT_GUIDANCE
        path = self.shared.root / "objective.json"
        prefix = "Wait for review before merging. " + SUPERVISOR_GUIDANCE + " "
        durable_json(path, {"goal": prefix + LEGACY_DIRECT_GUIDANCE})
        expected = "/goal " + prefix + DIRECT_GUIDANCE
        self.assertEqual(self.shared.cli_goal(), expected)
        self.assertEqual(self.shared.cli_goal(), expected)
        self.assertEqual(self.shared.read_record(path)["goal"], prefix + DIRECT_GUIDANCE)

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
        with mock.patch("autopilot.shared_supervisor.Monitors.schedule"), self.assertRaises(InterruptedError):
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
        from autopilot.prompt import DECISION_POLICY
        self.assertEqual(prompt.count(SUPERVISOR_GUIDANCE), 1)
        self.assertEqual(prompt.count("Check autopilot_messaging inbox"), 1)
        self.assertEqual(prompt.count("Reply to user messages in their task conversation"), 1)
        self.assertEqual(prompt.count(DECISION_POLICY), 1)
        for phrase in ("criterion", "observed evidence", "gaps", "recommendation",
                       "Keep working", "only the user"):
            self.assertIn(phrase, SUPERVISOR_GUIDANCE)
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

    def test_adds_decision_guidance_to_existing_supervision_once(self):
        from autopilot.agent_messaging import SUPERVISOR_GUIDANCE, SUPERVISOR_UPDATES
        path = self.shared.root / "objective.json"
        expected = "/goal Keep this objective. " + SUPERVISOR_GUIDANCE + " " + DIRECT_GUIDANCE
        for suffix in ("", " " + DIRECT_GUIDANCE):
            durable_json(path, {"goal": "Keep this objective. " + SUPERVISOR_UPDATES + suffix})
            self.assertEqual(self.shared.cli_goal(), expected)
            self.assert_user_updates(expected)
            self.assertEqual(self.shared.cli_goal(), expected)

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
        expected = "/goal " + cadence + " " + SUPERVISOR_GUIDANCE + " " + DIRECT_GUIDANCE
        for suffix in (RELEASED_SUPERVISOR_GUIDANCE, TIMED_SUPERVISOR_GUIDANCE, PROGRESS_SUPERVISOR_GUIDANCE):
            old = cadence + " " + suffix
            durable_json(path, {"goal": old})
            self.assertEqual(self.shared.cli_goal(), expected)
            self.assertEqual(self.shared.cli_goal(), expected)
            custom = old + " Keep the original cadence."
            durable_json(path, {"goal": custom})
            self.assertEqual(self.shared.cli_goal(), "/goal " + custom + " " + SUPERVISOR_GUIDANCE + " " + DIRECT_GUIDANCE)

    def test_saved_single_assistant_policy_is_upgraded_once_without_replacing_custom_policy(self):
        from autopilot.agent_messaging import SUPERVISOR_GUIDANCE
        from autopilot.shared_supervisor import RELEASED_SUPERVISOR_GUIDANCE
        path = self.shared.root / "objective.json"
        prefix = "Keep the scope. CI never proves delivery. "
        old = prefix + LEGACY_DELEGATION
        expected = "/goal " + prefix + DELEGATION + " " + SUPERVISOR_GUIDANCE + " " + DIRECT_GUIDANCE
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
        self.assertEqual(self.shared.cli_goal(), "/goal " + custom + " " + DIRECT_GUIDANCE)
        self.assertEqual(self.shared.cli_goal(), "/goal " + custom + " " + DIRECT_GUIDANCE)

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
        self.assertEqual(self.shared.thread()["id"], thread)
        self.assertTrue(self.shared.thread()["initialized"])
        self.assertEqual(rpc.goal["objective"], GOAL)
        self.assertEqual(rpc.goal["status"], "active")
        self.shared.sleep.assert_called_once_with(2)
        self.assertIn("Supervisor turn: interrupted", self.logs)
        resumed = FakeProtocol(str(uuid4()), rpc.goal, [interrupted])
        self.shared.conversation(resumed, self.logs.append)
        for session in (rpc, resumed):
            start, = [params for method, params in session.calls if method in ("thread/start", "thread/resume")]
            self.assert_user_updates(start["developerInstructions"])
            self.assertEqual(start["developerInstructions"], self.shared.instruction())
            self.assertFalse(any(method == "turn/start" for method, _ in session.calls))
        self.assertIn(("thread/resume", {"threadId": thread, "excludeTurns": True,
                                        "developerInstructions": self.shared.instruction(),
                                        "runtimeWorkspaceRoots": [str(self.home.root), str(self.home.data)]}),
                      resumed.calls)
        self.assertFalse(any(method in {"thread/start", "thread/inject_items"} for method, _ in resumed.calls))
        for status in ("paused", "complete", "active"):
            restored = FakeProtocol(str(uuid4()), {**rpc.goal, "status": status}, [interrupted])
            self.shared.conversation(restored, self.logs.append)
            self.assertEqual([p for m, p in restored.calls if m == "thread/goal/set"],
                             [{"threadId": thread, "status": "active"}])
            self.assertEqual(restored.goal["objective"], GOAL)
        for goal in (None, {"status": "blocked"}, {"status": "budgetLimited"}, {"status": "usageLimited"}):
            stopped = FakeProtocol(str(uuid4()), goal)
            self.shared.conversation(stopped, self.logs.append)
            self.assertTrue(self.shared.paused.exists())
            self.assertFalse(any(method == "thread/goal/set" for method, _ in stopped.calls))
            self.shared.paused.unlink()
        durable_json(self.shared.state, {"id": thread, "initialized": False})
        partial = FakeProtocol(str(uuid4()), rpc.goal)
        with self.assertRaisesRegex(RuntimeError, "disconnected"):
            self.shared.conversation(partial, self.logs.append)
        self.assertTrue(self.shared.thread()["initialized"])

        self.assertEqual([p["items"][0]["content"][0]["text"] for m, p in partial.calls
                          if m == "thread/inject_items"], [self.shared.instruction()])
        self.assertLess(partial.calls.index(("thread/goal/set", {"threadId": thread, "status": "paused"})),
                        [m for m, _ in partial.calls].index("thread/resume"))
        durable_json(self.shared.state, {"id": thread, "initialized": False})
        fresh = FakeProtocol(str(uuid4()), None, [interrupted])
        self.shared.conversation(fresh, self.logs.append)
        self.assertEqual(fresh.goal["status"], "active")

    def test_running_session_detects_completion_without_replacing_or_replaying_a_goal(self):
        self.task("first")
        thread = str(uuid4())
        rpc = FakeProtocol(thread)
        def stream():
            for state in ("active", "paused", "complete"):
                yield message("thread/goal/updated", threadId="other", goal={"status": "blocked"})
                rpc.goal["status"] = state
                yield message("thread/goal/updated", threadId=thread, goal=rpc.goal)
            rpc.goal = None
            yield message("thread/goal/cleared", threadId=thread)
        rpc.messages = stream
        self.shared.conversation(rpc, self.logs.append)
        self.assertTrue(self.shared.paused.exists())
        changes = [p for m, p in rpc.calls if m == "thread/goal/set"]
        self.assertEqual(changes[0]["objective"], GOAL)
        self.assertEqual(changes[1:], [{"threadId": thread, "status": "active"}] * 3)
        self.assertFalse(self.shared.activate(rpc, thread, {"status": "complete"}, self.logs.append))
        self.assertEqual(len([p for m, p in rpc.calls if m == "thread/goal/set"]), 4)

    def test_watchdog_keeps_a_standby_session_and_waits_locally(self):
        self.shared.sleep = mock.Mock(side_effect=InterruptedError)
        with mock.patch("autopilot.shared_supervisor.Monitors.schedule", side_effect=lambda _, __, work: work()), \
                self.assertRaises(InterruptedError):
            self.shared.watchdog(self.logs.append)
        self.assertTrue(self.shared.keepalive.exists())
        self.assertEqual(self.shared.tick(), "running")
        self.sim.sessions.clear()
        self.assertEqual(self.shared.tick(), "started")
        rpc = FakeProtocol(str(uuid4()))
        with self.assertRaises(InterruptedError):
            self.shared.conversation(rpc, self.logs.append)
        self.assertEqual([m for m, _ in rpc.calls], ["initialize", "initialized"])
        self.cli("pause")
        self.assertEqual(self.shared.tick(), "idle")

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
        self.assertEqual(self.shared.cli_goal(),
                         "/goal Saved supervisor objective " + SUPERVISOR_GUIDANCE + " " + DIRECT_GUIDANCE)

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
