"""The Telegram bridge runs on its own, never as an agent or with its credentials."""
import shlex
from unittest import mock

from .support import Case, Result, SKILL, Task, TmuxSim
from autopilot.agent_messaging import TOKEN
from autopilot.console import Console
from autopilot.lock import locked
from autopilot.shared_supervisor import ON_DEMAND
from autopilot.storage import durable_json
from autopilot.telegram_session import MARKER


class TelegramSessionTest(Case):
    def setUp(self):
        super().setUp()
        self.sim = TmuxSim(self.runner)
        self.shared = self.app().shared_supervisor
        self.bridge = self.shared.telegram
        patch = mock.patch("autopilot.shared_supervisor.subprocess.Popen")
        self.spawn = patch.start()
        self.addCleanup(patch.stop)

    def configure(self):
        self.bridge.root.mkdir(parents=True, mode=0o700)
        durable_json(self.bridge.config, {"token": "secret-bot-token"})

    def test_telegram_lives_with_supervisor_data_and_is_not_a_task(self):
        self.configure()
        self.assertEqual(self.bridge.root, self.home.supervisor / "telegram")
        self.assertFalse((self.shared.root / "telegram").exists())
        with self.assertRaisesRegex(ValueError, "reserved"):
            Task.create(self.home, "New task", self.clock(), "telegram")
        self.assertNotIn("telegram", self.home.task_ids())

    def test_existing_task_named_telegram_keeps_its_directory(self):
        # Simulate an installation that created this task before bot support.
        with mock.patch.object(self.home, "RESERVED_FOR_CREATION", self.home.RESERVED):
            task = Task.create(self.home, "Bot", self.clock(), "telegram")
        bridge = self.app().shared_supervisor.telegram
        self.assertEqual(bridge.root, self.home.supervisor / "@telegram")
        bridge.root.mkdir(mode=0o700)
        self.assertEqual(Task.load(self.home, "telegram").id, "telegram")
        self.assertFalse((task.dir / "files").exists())
        task.dir.rename(self.root / "retired")
        self.assertEqual(self.app().shared_supervisor.telegram.root, bridge.root)

    def test_opt_in_and_scoped_shutdown(self):
        self.assertEqual(self.bridge.status()["state"], "disabled")
        self.assertEqual(self.bridge.stop()["state"], "disabled")
        self.assertFalse(self.bridge.root.exists())
        with self.assertRaisesRegex(ValueError, "Set up"):
            self.bridge.start()
        self.configure()
        self.runner.missing.add("tmux")
        with self.assertRaisesRegex(RuntimeError, "tmux"):
            self.bridge.start()
        self.spawn.assert_not_called()
        self.assertFalse(self.bridge.enabled.exists())
        self.runner.missing = {"codex"}
        self.shared.env.update({TOKEN: "secret-message-token", "CODEX_THREAD_ID": "secret-thread",
                                "PATH": "/test path:/bin", "HOME": "/test 'home'",
                                "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1/bus", "XDG_RUNTIME_DIR": "/run/user/1"})
        first = self.bridge.start()
        self.assertEqual(first["state"], "running")
        name = first["session"]
        self.assertEqual(self.bridge.start(), first)
        self.assertEqual(len(self.runner.argvs("tmux", "new-session")), 1)
        self.assertEqual(list(self.sim.sessions), [name])
        command = shlex.split(self.sim.sessions[name][-1])
        self.assertEqual(command[:3], ["exec", "env", "-i"])
        self.assertIn("PATH=/test path:/bin", command)
        self.assertIn("HOME=/test 'home'", command)
        self.assertIn("XDG_STATE_HOME=" + self.env["XDG_STATE_HOME"], command)
        self.assertIn("DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1/bus", command)
        self.assertIn("XDG_RUNTIME_DIR=/run/user/1", command)
        self.assertEqual(command[-4:], [MARKER + "=" + name, str(self.shared.launcher), "telegram", "run"])
        self.assertNotIn("secret", repr(self.runner.calls))
        self.assertNotIn("secret", repr(self.spawn.call_args))
        self.assertNotIn("secret", repr(first) + self.bridge.enabled.read_text())
        self.sim.sessions[self.shared.session] = []
        self.sim.sessions[name + "-other"] = []
        self.assertEqual(self.bridge.stop()["state"], "disabled")
        self.assertEqual(set(self.sim.sessions), {self.shared.session, name + "-other"})
        self.assertTrue(self.bridge.config.is_file())
        self.bridge.ensure()
        self.assertEqual(len(self.runner.argvs("tmux", "new-session")), 1)
        self.assertNotEqual(self.bridge.start()["session"], name)

    def test_recover_only_a_confirmed_dead_pane(self):
        self.configure()
        name = self.bridge.start()["session"]
        self.runner.on(["tmux", "list-panes"], Result(124, "", "timeout"))
        self.bridge.ensure()
        self.assertEqual(self.bridge.status()["state"], "unknown")
        self.assertEqual(len(self.runner.argvs("tmux", "new-session")), 1)
        self.runner.on(["tmux", "list-panes"], self.sim._panes)
        self.sim.dead = 1
        self.assertEqual(self.bridge.status()["state"], "ended")
        self.bridge.ensure()
        self.assertEqual(len(self.runner.argvs("tmux", "new-session")), 2)
        self.assertEqual(self.runner.argvs("tmux", "kill-session"), [["tmux", "kill-session", "-t", "=" + name]])
        self.sim.sessions.clear()
        self.sim.dead = None
        self.bridge.ensure()
        self.assertEqual(self.bridge.status()["state"], "running")
        self.sim.sessions.clear()
        self.bridge.config.unlink()
        self.bridge.ensure()
        self.assertFalse(self.sim.sessions)

    def test_child_exclusion_and_revocation_even_when_tmux_fails(self):
        self.configure()
        with self.assertRaises(PermissionError), self.bridge.running():
            self.fail()
        name = self.bridge.start()["session"]
        self.shared.env[MARKER] = name
        with self.bridge.running() as active:
            self.assertTrue(active())
            with self.assertRaises(BlockingIOError), self.bridge.running():
                self.fail()
            self.sim.sessions.clear()
            self.bridge.ensure()
            self.assertFalse(self.sim.sessions)
            self.sim.sessions[name] = []
            self.runner.on(["tmux", "kill-session"], Result(1, "", "timeout"))
            with self.assertRaisesRegex(RuntimeError, "Cannot confirm"):
                self.bridge.stop()
            self.assertFalse(active())
        with self.assertRaises(PermissionError), self.bridge.running():
            self.fail()
        self.assertFalse(self.bridge.enabled.exists())

    def test_bad_marker_cannot_select_another_session(self):
        self.configure()
        self.sim.sessions[self.shared.session] = []
        durable_json(self.bridge.enabled, {"key": self.shared.session})
        self.bridge.ensure()
        self.bridge.stop()
        self.assertEqual(list(self.sim.sessions), [self.shared.session])
        self.assertFalse(self.runner.argvs("tmux", "kill-session"))

    def test_watchdog_does_not_enable_standby_and_repairs_even_while_paused(self):
        self.configure()
        self.bridge.start()
        child = self.spawn.call_args.kwargs["env"]
        self.assertEqual(child[ON_DEMAND], "1")
        self.shared.env = child
        self.shared.sleep = mock.Mock(side_effect=InterruptedError)
        for paused in (False, True):
            if paused:
                self.shared.paused.touch()
            with mock.patch("autopilot.shared_supervisor.Monitors.schedule") as schedule:
                with self.assertRaises(InterruptedError):
                    self.shared.watchdog(self.fail)
                schedule.assert_called_once_with("telegram", 30, self.bridge.ensure)
            self.assertFalse(self.shared.keepalive.exists())
            self.assertEqual(list(self.sim.sessions), [self.bridge.session()])

    def test_console_can_recover_with_a_legacy_watcher_or_no_watcher(self):
        self.configure()
        name = self.bridge.start()["session"]
        console = Console(self.home, self.runner, SKILL / "assets" / "console", supervisor=self.shared)
        self.spawn.reset_mock()
        self.sim.sessions.clear()
        with locked(self.shared.root / "watchdog.lock"):
            console.recover_watchdog()
            self.spawn.assert_not_called()
            self.assertEqual(list(self.sim.sessions), [name])
        self.shared.paused.touch()
        self.sim.sessions.clear()
        console.recover_watchdog()
        self.spawn.assert_called_once()
        self.assertEqual(self.spawn.call_args.kwargs["env"][ON_DEMAND], "1")
        self.assertEqual(list(self.sim.sessions), [name])
