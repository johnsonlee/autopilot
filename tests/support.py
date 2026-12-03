"""Shared fakes: a scripted command runner, a tmux simulator and a clock."""
import io
import os
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "autopilot"
sys.path.insert(0, str(SKILL / "lib"))

from autopilot.cli import App, main  # noqa: E402
from autopilot.home import Home  # noqa: E402
from autopilot.runner import CommandError, Result, Runner  # noqa: E402

IDLE = "\u276f \n  bypass permissions on (shift+tab to cycle)"
BUSY = "\u2722 Working\n\u276f \n  esc to interrupt"
DONE = "\u2714 Goal achieved (7s)\n\u276f \n  bypass permissions on"
TRUST = " \u276f No, exit\n   Yes, I trust this folder\n Enter to confirm \u00b7 Esc to cancel"
TRUSTED = "   No, exit\n \u276f Yes, I trust this folder\n Enter to confirm \u00b7 Esc to cancel"
ASK = "Do you want to proceed?\n \u276f 1. Yes\n   2. No\n Esc to cancel"
# Claude Code's dialog for a directory given at launch, as task n13-devin-cli's screen showed it
ADD_DIRECTORY = ("\u2500" * 40 + "\n Adding a new directory:\n ~/.claude\n"
                 " This session hasn't worked here before. Is this a directory you created or one you trust?\n"
                 " Security guide\n \u276f No, exit\n   Yes, add it\n Enter to confirm \u00b7 Esc to cancel")


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now
        self.slept = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


class FakeRunner(Runner):
    """Answers commands from rules matched on the leading argv tokens."""

    def __init__(self):
        self.calls = []
        self.rules = []
        self.missing = set()

    def on(self, prefix, result=None):
        self.rules.append((list(prefix), result if result is not None else Result(0)))
        return self

    def argvs(self, *prefix):
        return [argv for argv, _ in self.calls if argv[:len(prefix)] == list(prefix)]

    def run(self, argv, *, input=None, cwd=None, check=False, timeout=None):
        argv = list(argv)
        self.calls.append((argv, input))
        result = Result(0)
        for prefix, handler in reversed(self.rules):
            if argv[:len(prefix)] == prefix:
                result = handler(argv, input) if callable(handler) else handler
                break
        if check and not result.ok:
            raise CommandError(argv, result)
        return result

    def which(self, name):
        return None if name in self.missing else "/usr/bin/" + name


class TmuxSim:
    """A tmux server with scripted screens: each capture shows the next one."""

    def __init__(self, runner, screens=(IDLE,)):
        self.runner = runner
        self.sessions = {}
        self.screens = list(screens)
        self.dead = None
        self.sent = []
        runner.on(["tmux", "has-session"], self._has)
        runner.on(["tmux", "new-session"], self._new)
        runner.on(["tmux", "display-message"], self._display)
        runner.on(["tmux", "capture-pane"], self._capture)
        runner.on(["tmux", "send-keys"], self._keys)
        runner.on(["tmux", "paste-buffer"], self._paste)
        runner.on(["tmux", "kill-session"], self._kill)
        runner.on(["tmux", "list-sessions"], lambda argv, _: Result(0, "\n".join(self.sessions) + "\n"))

    @staticmethod
    def _name(argv):
        return argv[argv.index("-t") + 1].lstrip("=").rstrip(":")

    def _has(self, argv, _):
        return Result(0 if self._name(argv) in self.sessions else 1)

    def _new(self, argv, _):
        name = argv[argv.index("-s") + 1]
        if name in self.sessions:
            return Result(1, "", "duplicate session: " + name)
        self.sessions[name] = argv
        return Result(0)

    def _display(self, argv, _):
        if self._name(argv) not in self.sessions:
            return Result(1, "", "can't find session")
        return Result(0, "1 %d\n" % self.dead if self.dead is not None else "0 \n")

    def _capture(self, argv, _):
        screen = self.screens.pop(0) if len(self.screens) > 1 else self.screens[0]
        return Result(0, screen + "\n")

    def _keys(self, argv, _):
        self.sent.append(argv[argv.index("--") + 1:])
        return Result(0)

    def _paste(self, argv, _):
        text = next(data for call, data in reversed(self.runner.calls) if call[:2] == ["tmux", "load-buffer"])
        self.sent.append(["<paste>", text])
        return Result(0)

    def _kill(self, argv, _):
        self.sessions.pop(self._name(argv), None)
        return Result(0)


class Case(unittest.TestCase):
    """A temp Autopilot Home plus an App wired to fakes."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.home = Home(self.root / "home")
        self.clock = Clock()
        self.runner = FakeRunner()
        self.out = io.StringIO()
        self.env = {"AUTOPILOT_HOME": str(self.home.root)}
        self.machine_set = False

    def app(self, **overrides):
        options = dict(env=self.env, runner=self.runner, clock=self.clock, sleep=self.clock.sleep,
                       out=self.out, stdin=io.StringIO(""), system="Darwin")
        options.update(overrides)
        return App(**options)

    def run_cli(self, *argv, **overrides):
        self.out.seek(0)
        self.out.truncate()
        code = main(list(argv), app=self.app(**overrides))
        return code, self.out.getvalue()

    def machine(self, load=1.0, free_pages=2_000_000):
        """A healthy 16-core, 64 GiB Mac unless told otherwise."""
        self.machine_set = True
        self.runner.on(["sysctl"], Result(0, str(64 * 2 ** 30)))
        self.runner.on(["vm_stat"], Result(0, "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
                                              "Pages free: %d.\nPages inactive: 0.\n" % free_pages))
        self.runner.on(["netstat"], Result(0, "Name Mtu Network Address Ipkts Ierrs Ibytes Opkts Oerrs Obytes Coll\n"))
        self.runner.on(["ps"], Result(0, " %CPU %MEM COMM\n 12.0 1.0 /usr/bin/python3\n"))
        for target, value in (("os.getloadavg", lambda: (load, load, load)), ("os.cpu_count", lambda: 16),
                              ("autopilot.resources.tcp_rtt", lambda host, timeout=3.0: 20.0)):
            patcher = mock.patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
