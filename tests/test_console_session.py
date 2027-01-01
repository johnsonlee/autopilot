"""The detached console reports only the URL of its own bound foreground process."""
import json
import os
import shlex
from http.server import ThreadingHTTPServer
from unittest import mock

from .support import Case, Result, TmuxSim
from autopilot.agent_messaging import TOKEN
from autopilot.assistants import MARKER
from autopilot.console_session import CHILD, READY, session_name


class ConsoleSessionTest(Case):
    def setUp(self):
        super().setUp()
        self.sim = TmuxSim(self.runner)
        self.shared = self.app().shared_supervisor
        self.name = session_name(self.shared, 8765)

    @mock.patch("webbrowser.open")
    def test_wait_for_the_bound_port_and_reuse_only_the_matching_console(self, browser):
        name = session_name(self.shared, 0)
        self.env.update({TOKEN: "example-private-token", MARKER: "example-private-token", "CODEX_THREAD_ID": "example-private-token"})
        waiting = Result(0, name + " 0 12 \n")
        ready = Result(0, name + " 0 12 12:31234\n")
        self.runner.on(["tmux", "list-panes"], mock.Mock(side_effect=[waiting, ready, ready]))
        url = "http://127.0.0.1:31234/"
        self.assertEqual(self.run_cli("serve", "--port", "0", "--agent", "claude"), (0, url + "\n"))
        self.assertEqual(self.shared.agent, "claude")
        browser.assert_not_called()
        self.assertEqual(self.clock.slept, [0.1])
        command, = self.runner.argvs("tmux", "new-session")
        self.assertEqual(command[2:5], ["-d", "-s", name])
        self.assertIn("HOME=" + self.env["HOME"], command)
        self.assertNotIn("example-private-token", str(command))
        shell = shlex.split(command[-1])
        for key in (TOKEN, MARKER, "CODEX_THREAD_ID", "CODEX_HOME"):
            self.assertEqual(shell[shell.index(key) - 1], "-u")
        self.assertIn(CHILD + "=" + name, shell)
        self.assertEqual(shell[-5:], [str(self.shared.launcher), "serve", "--foreground", "--port", "0"])
        code, out = self.run_cli("--json", "serve", "--port", "0", "--open")
        self.assertEqual((code, json.loads(out)), (0, {"session": name, "url": url}))
        browser.assert_called_once_with(url)
        self.assertEqual(list(self.sim.sessions), [name])
        self.assertFalse(self.runner.argvs("tmux", "kill-session"))

    def test_foreground_announces_a_successful_bind_only_in_the_requested_session(self):
        name = session_name(self.shared, 0)
        with mock.patch.object(ThreadingHTTPServer, "serve_forever"):
            self.env[CHILD] = "someone-else"
            self.assertEqual(self.run_cli("serve", "--foreground", "--port", "0")[0], 0)
            self.assertFalse(self.runner.argvs("tmux"))
            self.env[CHILD] = name
            code, url = self.run_cli("serve", "--foreground", "--port", "0")
            self.assertEqual(code, 0)
            bound = int(url.strip().rstrip("/").split(":")[-1])
            self.assertGreater(bound, 0)
            self.assertEqual(self.runner.argvs("tmux"), [
                ["tmux", "set-option", "-p", "-t", "=" + name + ":", READY, f"{os.getpid()}:{bound}"]])

    @mock.patch("webbrowser.open")
    def test_conflict_stale_or_unverified_console_never_opens_or_kills_a_session(self, browser):
        name = self.name
        self.sim.sessions[name] = "unrelated"
        for status in (Result(1, "", "not found"), Result(0, ""), Result(0, name + " 1 42 42:8765"),
                       Result(0, "wrong 0 42 42:8765"), Result(0, name + " 0 42 41:8765"),
                       Result(0, name + " 0 42 42:8764"), Result(0, name + " 0 42 42:0"),
                       Result(0, name + " 0 42 42:bogus"), Result(0, name + " 0 42")):
            self.runner.on(["tmux", "list-panes"], status)
            code, error = self.run_cli("serve", "--open")
            self.assertEqual(code, 2, error)
            self.assertNotIn("http://", error)
        self.assertGreaterEqual(sum(self.clock.slept), 8)
        browser.assert_not_called()
        self.assertEqual(self.sim.sessions[name], "unrelated")
        self.assertFalse(self.runner.argvs("tmux", "kill-session"))

    @mock.patch("webbrowser.open")
    def test_invalid_announced_port_fails_immediately_even_for_an_ephemeral_port(self, browser):
        name = session_name(self.shared, 0)
        self.runner.on(["tmux", "list-panes"], Result(0, name + " 0 42 42:65536"))
        code, error = self.run_cli("serve", "--open", "--port", "0")
        self.assertEqual(code, 2, error)
        self.assertIn("process or port mismatch", error)
        self.assertEqual(self.clock.slept, [])
        browser.assert_not_called()

    def test_bad_port_missing_tmux_and_start_failure(self):
        self.assertEqual(self.run_cli("serve", "--port", "65536")[0], 2)
        self.runner.missing.add("tmux")
        code, message = self.run_cli("serve")
        self.assertEqual(code, 2)
        self.assertIn("--foreground", message)
        self.assertFalse(self.runner.argvs("tmux"))
        self.runner.missing.clear()
        self.runner.on(["tmux", "new-session"], Result(1, "", "cannot create session"))
        code, message = self.run_cli("serve")
        self.assertEqual(code, 2)
        self.assertIn("cannot create session", message)
        self.assertFalse(self.runner.argvs("tmux", "list-panes"))
