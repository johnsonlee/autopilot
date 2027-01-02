"""The shared improvement reviewer has a separate, revocable session."""
import json
import shlex
from unittest import mock

from .support import Case, Result, TmuxSim

from autopilot.agent_messaging import TOKEN
from autopilot.assistants import MARKER
from autopilot.console import Console
from autopilot.lock import locked
from autopilot.messaging import SUPERVISOR, Principal, USER, DIRECT
from autopilot.storage import durable_json


class RSITest(Case):
    def setUp(self):
        super().setUp()
        self.sim = TmuxSim(self.runner)
        self.shared = self.app().shared_supervisor
        self.rsi = self.shared.rsi
        patch = mock.patch("autopilot.shared_supervisor.SharedSupervisor.ensure")
        self.ensure = patch.start()
        self.addCleanup(patch.stop)

    def cli(self, *args):
        code, out = self.run_cli("--json", "supervisor", *args)
        self.assertEqual(code, 0, out)
        return json.loads(out)

    def test_console_reuses_census_without_opening_or_starting_a_session(self):
        console = Console(self.home, self.runner, None, supervisor=self.shared)
        def status():
            before = len(self.runner.argvs("tmux", "list-panes"))
            info = console.overview()["supervisor"]["rsi"]
            self.assertEqual(len(self.runner.argvs("tmux", "list-panes")), before + 1)
            return info["state"], info["phase"]
        self.assertEqual(status(), ("disabled", "disabled"))
        self.assertFalse(self.rsi.root.exists())
        name = self.cli("rsi", "start")["session"]
        self.assertEqual(status(), ("running", "idle"))
        self.assertNotIn(name, json.dumps(console.overview()["supervisor"]))
        self.sim.sessions.pop(name)
        self.assertEqual(status(), ("ended", "offline"))
        self.assertFalse(self.sim.sessions)
        self.shared.paused.touch()
        self.assertEqual(status(), ("ended", "paused"))
        self.shared.paused.unlink()
        self.runner.on(["tmux", "list-panes"], Result(1, "", "timeout"))
        self.assertEqual(status(), ("unknown", "unknown"))
        self.rsi.config.write_text("{")
        self.assertEqual(status(), ("unknown", "unknown"))
        self.assertEqual(len(self.runner.argvs("tmux", "new-session")), 1)

    def test_explicit_stop_and_start_are_independent_of_tasks_and_credentials(self):
        self.assertEqual(self.cli("rsi")["state"], "disabled")
        self.assertIsNone(self.rsi.event())
        self.assertEqual(self.cli("rsi", "stop")["state"], "disabled")
        self.shared.configure("claude")
        token = self.shared.messages.issue(SUPERVISOR)
        self.env.update({TOKEN: token, "CODEX_THREAD_ID": "private-thread"})
        first = self.cli("rsi", "start")
        self.assertEqual(first["agent"], "claude")
        self.assertEqual(first["state"], "running")
        self.assertFalse(first["pending"])
        self.assertEqual(self.cli("rsi", "start"), first)
        self.assertEqual(self.cli("rsi"), first)
        self.assertEqual(self.home.task_ids(), [])
        self.assertNotEqual(first["session"], self.shared.session)
        command, = self.runner.argvs("tmux", "new-session")
        shell = shlex.split(command[-1])
        self.assertNotIn(token, command[-1])
        self.assertNotIn("private-thread", command[-1])
        for name in (TOKEN, "CODEX_THREAD_ID"):
            self.assertEqual(shell[shell.index(name)-1], "-u")
        self.assertIn(MARKER + "=" + first["session"], shell)
        self.assertEqual(shell[-3:], ["supervisor", "rsi", "run"])
        self.assertEqual(self.shared.messages.principal(token).role, SUPERVISOR)
        self.assertEqual(self.sim.sent, [])
        self.assertEqual(self.cli("rsi", "stop")["state"], "disabled")
        self.assertFalse(self.sim.sessions)
        self.rsi.ensure()
        self.assertFalse(self.sim.sessions)

    def test_pause_recovers_same_session_only_on_confirmed_exit(self):
        self.cli("pause")
        paused = self.cli("rsi", "start")
        self.assertTrue(paused["paused"])
        self.assertFalse(self.sim.sessions)
        self.ensure.assert_not_called()
        self.cli("resume")
        deputy, = self.shared.deputies.status()
        self.assertEqual(set(self.sim.sessions), {paused["session"], deputy["session"]})
        self.cli("pause")
        self.assertFalse(self.sim.sessions)
        self.rsi.ensure()
        self.assertFalse(self.sim.sessions)
        self.runner.on(["tmux", "list-panes"], Result(1, "", "timeout"))
        self.cli("resume")
        self.rsi.ensure()
        self.assertFalse(self.sim.sessions)
        self.runner.on(["tmux", "list-panes"], self.sim._panes)
        self.shared.sleep = mock.Mock(side_effect=InterruptedError)
        with mock.patch("autopilot.shared_supervisor.Monitors.schedule") as schedule:
            with self.assertRaises(InterruptedError):
                self.shared.watchdog(self.fail)
            schedule.assert_has_calls([mock.call("rsi", 30, self.rsi.ensure),
                                       mock.call("deputies", 30, self.shared.deputies.ensure)])
        self.rsi.ensure()
        self.assertEqual(set(self.sim.sessions), {self.shared.session, paused["session"]})
        self.runner.on(["tmux", "kill-session"], Result(1, "", "unavailable"))
        with self.assertRaisesRegex(RuntimeError, "cannot confirm"):
            self.rsi.command("stop")
        self.assertTrue(self.rsi.config.exists())

    def test_replaces_only_the_exact_retained_dead_pane(self):
        name = self.cli("rsi", "start")["session"]
        self.sim.sessions[name + "-other"] = []
        self.sim.dead = 1
        self.rsi.ensure()
        self.sim.dead = None
        self.assertEqual(self.cli("rsi")["state"], "running")
        self.assertEqual(self.runner.argvs("tmux", "kill-session"), [["tmux", "kill-session", "-t", "=" + name]])
        self.rsi.config.write_text("{")
        self.rsi.ensure()
        self.assertFalse(self.rsi.session())

    def test_session_identity_and_exclusive_runner(self):
        self.runner.missing.add("codex")
        with self.assertRaisesRegex(ValueError, "unavailable"):
            self.rsi.command("start")
        self.runner.missing.clear()
        with self.assertRaises(PermissionError):
            self.rsi.command("run")
        session = self.cli("rsi", "start")["session"]
        self.shared.env[MARKER] = session
        with self.assertRaises(PermissionError):
            self.rsi.command("start")
        with locked(self.rsi.root / "run.lock"), self.assertRaises(BlockingIOError):
            self.rsi.run()
        self.shared.sleep = mock.Mock(side_effect=lambda _: self.shared.paused.touch())
        with mock.patch.object(self.rsi.review, "step") as step:
            self.assertEqual(self.rsi.command("run"), {})
            step.assert_called_once_with()
        self.assertFalse(self.runner.argvs("codex"))
        durable_json(self.rsi.config, {"key": "another-session"})
        self.assertFalse(self.rsi.session())
        self.rsi.suspend(disable=True)
        self.assertIn(session, self.sim.sessions)

    def test_review_wakes_supervisor_once_even_after_last_task(self):
        self.cli("rsi", "start")
        token = "abc123456789"
        self.home.retro.mkdir(parents=True, exist_ok=True)
        durable_json(self.home.retro / "state.json", dict(pending=None, synthesis=dict(
            needed=True, id=token, reasons=["repeated:test:2"])))
        durable_json(self.rsi.root / (token + ".json"), {"proposal": "Check delivery."})
        self.assertTrue(self.cli("rsi")["pending"])
        self.assertEqual(self.shared.tick(), "started")
        self.shared.wait_for_dispatch()
        event, = self.cli("inbox", "--timeout", "0")["events"]
        self.assertEqual((event["task"], event["proposal"]), ("@rsi", "Check delivery."))
        self.assertFalse(self.shared.messages.history(Principal(USER), DIRECT))
        self.assertEqual(self.home.task_ids(), [])
        with self.assertRaises(ValueError):
            self.shared.ack("@rsi", "wrong")
        self.cli("ack", "@rsi", token)
        self.assertFalse(self.cli("rsi")["pending"])
        self.assertFalse(self.shared.demand())
        self.assertEqual(self.shared.tick(), "idle")
        self.assertIn(self.rsi.session(), self.sim.sessions)
