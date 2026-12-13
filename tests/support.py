"""Shared fakes: a scripted command runner, a tmux simulator and a clock."""
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "autopilot"
sys.path.insert(0, str(SKILL / "lib"))

from autopilot.acceptance import digest, frozen_bar
from autopilot.cli import App, main  # noqa: E402
from autopilot.home import BASES, Home  # noqa: E402
from autopilot.runner import CommandError, Result, Runner  # noqa: E402
from autopilot.task import Task
from autopilot.skill import Origin, Skill  # noqa: E402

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

# Devin for Terminal 3000.16.11, as task n13-devin-cli's live sessions showed it on 2026-12-03:
# the bottom lines of each recorded screen.  Three things are changed and nothing else: the
# rules are cut to 40 characters, the run of spaces before the right-hand hint of the footer is
# cut to two, and lines that only report the user's own hooks are left out.  Devin's mark
# beside an option and at its input line is U+276D, and its rule above the input carries a title.
_DEVIN_RULE = "─" * 40
_DEVIN_FOLDER = "~/.autopilot/tasks/n13-devin-cli/sandbox-home/tasks/n13-devin-probe"
DEVIN_TRUST = (" ✱ Do you trust the authors of this directory?\n"
               "   For security, devin should not be run in directories with untrusted content.\n"
               " " + _DEVIN_FOLDER + "\n"
               " ❭ 1 Yes, trust\n   2 No, exit\n"
               " ↑↓ select · ↵ confirm · esc cancel")
DEVIN_IDLE = ("❭ Reply with the single word READY and nothing else. Do not use any tool.\n READY\n"
              " ⏺ " + _DEVIN_FOLDER + "\n"
              + _DEVIN_RULE + " Session initialization ─\n"
              "❭ Ask Devin to build features, fix bugs, or work on your code\n" + _DEVIN_RULE + "\n"
              "SWE-2 Flash Medium · bypass  ctrl+v to paste image")
DEVIN_BUSY = ("❭ Reply with the single word READY and nothing else. Do not use any tool.\n"
              "⠀⠙ Thinking · 0s (esc twice to interrupt) · (24c)\n"
              + _DEVIN_RULE + " Reply with the single word READY and no… ─\n"
              "❭ Guide Devin while it works\n" + _DEVIN_RULE + "\n"
              "SWE-2 Flash Medium · bypass  ctrl+o details · opt+t thinking")
DEVIN_TOOLS = (" ✓ sleep 45 · Running in background shell 4cc92d\n"
               "❭ Also add a third line to probe.txt holding the single word queued.\n"
               " ⏺ Reading shell 4cc92d\n"
               "⣄⠀ Running tools · 50s (esc twice to interrupt)\n"
               + _DEVIN_RULE + " Session initialization ─\n"
               "❭ Guide Devin while it works\n" + _DEVIN_RULE + "\n"
               "SWE-2 Flash Medium · bypass · 1 shell ↓  ctrl+v to paste image")
DEVIN_DONE = (" ✓ Wrote ./hello.txt +1\n ✓ cat hello.txt && wc -l hello.txt\n ✓ Wrote ./JOURNAL.md +3\n"
              " ✓ Goal complete\n"
              " Done.  hello.txt  exists in the task directory and  cat  prints exactly  hello from devin . "
              "Journal entry logged.\n"
              " ⏺ ~/.autopilot/tasks/n13-devin-cli/sandbox-home/tasks/n13-devin-smoke\n"
              + _DEVIN_RULE + " Create hello.txt with the exact request… ─\n"
              "❭ Ask Devin to build features, fix bugs, or work on your code\n" + _DEVIN_RULE + "\n"
              "SWE-2 Flash Medium · bypass · ✓ Goal complete  ctrl+v to paste image")
DEVIN_ASK = (" ✓ echo approval-probe\n ⏺ Writing ./appr.txt\n └ 1 +  ok\n"
             "❭ Allow       ← ◼◼◼ → Once     Write(~/)\n  Bypass mode\n  Deny\n"
             "↑↓ select · ←→ 1-3 scope · ↵ confirm · esc cancel")
DEVIN_EXIT = ("❭ /exit\n devin -r youthful-frill\n"
              " resumes this session · devin -r lists recent sessions")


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


def remote_tags(runner, git, tags=()):
    """Let ``runner`` answer what a release asks Git about tags: a remote that holds
    ``tags`` (``{"v1.0.0": commit}``) and takes the ones pushed to it, a history in which
    the manifest's only commit is ``released``, and commit names that resolve to themselves.
    Returns the remote's tags, by ref."""
    remote = {"refs/tags/" + tag: commit for tag, commit in dict(tags).items()}
    local = {}

    def listed(argv, _):
        found = [ref for ref in argv if ref in remote]
        return Result(0 if found else 2, "".join("%s\t%s\n" % (remote[ref], ref) for ref in found))

    def pushed(argv, _):
        if argv[-1] in local:
            remote["refs/tags/" + argv[-1]] = local[argv[-1]]
        return Result(0)
    runner.on(git + ["ls-remote"], listed)
    runner.on(git + ["tag"], lambda argv, _: local.update({argv[-2]: argv[-1]}) or Result(0))
    runner.on(git + ["push"], pushed)
    runner.on(git + ["rev-parse"], lambda argv, _: Result(0, argv[-1].replace("^{commit}", "") + "\n"))
    runner.on(git + ["rev-list"], Result(0, "released\n"))
    runner.on(git + ["show"], lambda argv, _: Result(0, Path(git[2], argv[-1].partition(":")[2]).read_text()))
    return remote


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
        runner.on(["tmux", "list-panes"], self._panes)

    def _panes(self, argv, _):
        """Every pane of the server, as the census asks for them; with no session left
        the server is gone, and tmux says so with exit status 1."""
        if not self.sessions:
            return Result(1, "", "no server running on /sim/default\n")
        return Result(0, "".join("%d %s $%d\t/sim/default\n" % (self.dead is not None, name, index)
                                 for index, name in enumerate(self.sessions)))

    @staticmethod
    def _name(argv):
        return argv[argv.index("-t") + 1].lstrip("=").rstrip(":")

    def _has(self, argv, _):
        name = self._name(argv)
        return Result(0) if name in self.sessions else Result(1, "", "can't find session: " + name)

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


def home_env(user):
    """The environment of a user home made for a test: HOME and the four XDG variables,
    each at its default below it, so the layout is the one autopilot always has."""
    env = {"HOME": str(user)}
    env.update((variable, str(Path(user) / default)) for variable, default in BASES.values())
    return env


class Case(unittest.TestCase):
    """A user home of its own, in a temporary directory, plus an App wired to fakes."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.user = self.root / "user"
        self.env = home_env(self.user)
        self.home = Home.from_env(self.env)
        self.clone = self.clone_of(Skill(SKILL).repository)
        self.clock = Clock()
        self.runner = FakeRunner()
        self.out = io.StringIO()
        self.test_floor = {"minimum": "Fixture is usable", "comparison": "Inspect the transitions",
                           "deliverable": "test fixture", "sources": [{"kind": "user", "reference": "brief",
                                                                       "observation": "Keep state"}]}
        self.test_observation = "Reviewed the test fixture and its state transitions."
        self.test_revision = digest(b"initial fixture")
        self.verified_revision = self.test_revision
        provider = mock.patch("autopilot.cli.authority", self.authority_response)
        provider.start()
        self.addCleanup(provider.stop)
        self.machine_set = False

    def clone_of(self, repository):
        """Where the shared clone of ``repository`` is in this test's home: the skill's own
        repository has no other place (``self.clone`` is that of the skill under test)."""
        return Origin.path(self.home, repository)

    def app(self, **overrides):
        options = dict(env=self.env, runner=self.runner, clock=self.clock, sleep=self.clock.sleep,
                       out=self.out, stdin=io.StringIO(""), system="Darwin")
        options.update(overrides)
        return App(**options)

    def authority_response(self, operation, task, number):
        response = {"contract": self.test_floor, "current_revision": self.test_revision}
        if operation == "verify":
            response["receipt"] = {"contract_sha256": frozen_bar(response)[1],
                                   "deliverable_sha256": self.verified_revision,
                                   "evidence_sha256": digest(self.test_observation.encode()),
                                   "verdict": "exceeds", "pr": "https://github.com/acme/demo/pull/7",
                                   "merge_commit": "a" * 40, "observed": "Both transitions work",
                                   "exceeds_because": "State survives reopening"}
        return response

    def quality_review(self, task_id):
        task = Task.load(self.home, task_id)
        # Some lifecycle fixtures create already-dispatched rounds directly.
        task.data.setdefault("quality_bars", {}).setdefault(str(task.round),
                                                            frozen_bar({"contract": self.test_floor})[1])
        task.save()
        (self.root / "observations.txt").write_text(self.test_observation)
        path = self.root / "review.json"
        path.write_text(json.dumps(dict(task=task_id, round=task.round, verdict="exceeds",
                                        minimum="Fixture is usable", observed="Both transitions work",
                                        exceeds_because="State survives reopening", evidence="observations.txt")))
        return str(path)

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
