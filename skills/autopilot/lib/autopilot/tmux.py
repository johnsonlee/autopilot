"""The inner agent's terminal: one tmux session per task.

Sessions are named ``autopilot-<task-id>``.  When that name is taken the
session becomes ``autopilot-<task-id>-<suffix>`` (``-2``, ``-3``, ...); the
name actually used is returned so the task can record it.  Targets always use
tmux's exact-match form (``=name``) so a command can never land in a session
that merely shares a prefix.
"""
from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from typing import FrozenSet, List, Mapping, Optional, Sequence, Tuple

from .runner import CommandError, Result, Runner

PREFIX = "autopilot-"


@dataclass(frozen=True)
class PaneStatus:
    """``alive``: the pane's command runs.  Not alive and ``known``: the session is gone,
    or its command exited (``exit_code``).  Not ``known``: tmux could not be asked or
    answered with an error (``reason``), so nothing is said about the session."""
    alive: bool
    exit_code: Optional[int] = None
    known: bool = True
    reason: str = ""


class TmuxSession:
    WIDTH, HEIGHT = 200, 50
    MAX_SUFFIX = 99

    def __init__(self, runner: Runner, name: str):
        self.runner = runner
        self.name = name

    @property
    def _session(self) -> str:
        return "=" + self.name

    @property
    def _pane(self) -> str:
        return "=" + self.name + ":"

    @classmethod
    def open(cls, runner: Runner, task_id: str, cwd: str, argv: Sequence[str]) -> "TmuxSession":
        """Create the session under the first free name."""
        base = PREFIX + task_id
        candidates = [base] + ["%s-%d" % (base, n) for n in range(2, cls.MAX_SUFFIX + 1)]
        for name in candidates:
            session = cls(runner, name)
            if session.exists():
                continue
            if session._create(cwd, argv):
                return session
        raise RuntimeError("no free tmux session name for task %s" % task_id)

    def _create(self, cwd: str, argv: Sequence[str]) -> bool:
        """False when another process took the name between the check and the creation."""
        command = ["tmux", "new-session", "-d", "-s", self.name,
                   "-x", str(self.WIDTH), "-y", str(self.HEIGHT), "-c", cwd, shlex.join(argv),
                   ";", "set-option", "-w", "-t", self._pane, "remain-on-exit", "on"]
        result = self.runner.run(command)
        if result.ok:
            return True
        if "duplicate session" in result.err:
            return False
        raise CommandError(command, result)

    def exists(self) -> bool:
        return self.runner.run(["tmux", "has-session", "-t", self._session]).ok

    def lingering(self) -> str:
        """Why the session cannot be taken as gone; empty only when tmux says there is none.
        A probe that fails otherwise (a server that cannot be reached) is no such word."""
        result = self.runner.run(["tmux", "has-session", "-t", self._session])
        if result.ok:
            return "it is still there"
        return "" if _ABSENT.search(result.err) else failure(result)

    def status(self) -> PaneStatus:
        result = self.runner.run(["tmux", "display-message", "-p", "-t", self._pane,
                                  "#{pane_dead} #{pane_dead_status}"])
        fields = result.out.split()
        if not result.ok and not _ABSENT.search(result.err):
            return PaneStatus(False, known=False, reason=failure(result))
        if not result.ok or not fields:
            # tmux 3.4 answers for a session that is gone with exit status 0 and empty
            # fields; a pane that exists always says 0 or 1
            return PaneStatus(False)
        if fields[0] == "1":
            return PaneStatus(False, int(fields[1]) if len(fields) > 1 else None)
        return PaneStatus(True)

    def capture(self, history: int = 0) -> str:
        command = ["tmux", "capture-pane", "-p", "-J", "-t", self._pane]
        if history:
            command += ["-S", "-%d" % history]
        result = self.runner.run(command)
        lines = [line.rstrip() for line in result.out.splitlines()] if result.ok else []
        return "\n".join(lines).strip("\n")

    def type(self, text: str) -> None:
        """Type literal characters, as a person would."""
        self.runner.run(["tmux", "send-keys", "-t", self._pane, "-l", "--", text], check=True)

    def paste(self, text: str) -> None:
        """Bracketed paste through a private buffer fed on stdin.

        The text never appears in ``argv`` and the buffer is deleted on paste,
        which is what makes this safe for secrets as well as long prompts.
        """
        buffer = "ap-" + self.name
        self.runner.run(["tmux", "load-buffer", "-b", buffer, "-"], input=text, check=True)
        self.runner.run(["tmux", "paste-buffer", "-p", "-d", "-b", buffer, "-t", self._pane],
                        check=True)

    def keys(self, *keys: str) -> None:
        self.runner.run(["tmux", "send-keys", "-t", self._pane, "--"] + list(keys), check=True)

    def kill(self) -> None:
        self.runner.run(["tmux", "kill-session", "-t", self._session])


RUNNING, ENDED, UNKNOWN = "running", "ended", "unknown"
GONE, KEPT = "session gone", "command exited, last screen kept"
# One line per pane of the server, whoever started its session: a nested supervisor's
# sessions live on the same server and are told apart by their exact names.
_PANES = "#{pane_dead} #{session_name} #{session_id}\t#{socket_path}"
_PANE = re.compile(r"^([01]) ((?:autopilot|ap-supervisor)-[a-z0-9-]+) (\$[0-9]+)\t(/[^\n]+)$", re.M)
# What tmux 3.4 says, with exit status 1, when no server runs: before the first session
# (no socket yet) and after the last one ended.  Then no session exists, and that is known.
_NO_SERVER = re.compile(r"no server running|error connecting to .*\(No such file or directory\)")
# What tmux says, with exit status 1, about a session, window or pane that does not exist.
_ABSENT = re.compile(_NO_SERVER.pattern + r"|can't find (?:session|window|pane)")


def failure(result: Result) -> str:
    """Why tmux did not answer, in one line."""
    return (result.err.strip().splitlines() or ["tmux exited %d" % result.code])[0][:200]


@dataclass(frozen=True)
class Census:
    """The autopilot sessions the tmux server has at this moment, asked once.

    ``panes`` maps each session with a live pane to ``(socket path, session
    id)``; ``kept`` names the sessions whose command has exited and whose
    last screen tmux keeps (``remain-on-exit``).  When tmux could not be
    asked, or answered with an error other than "no server", nothing is
    known (``reason`` says why) and no session is called alive or ended.
    """
    known: bool
    panes: Mapping[str, Tuple[str, str]]
    kept: FrozenSet[str] = frozenset()
    reason: str = ""

    def state(self, name: str) -> Tuple[str, str]:
        """``(running | ended | unknown, detail)`` of the session of that exact name."""
        if not self.known:
            return UNKNOWN, self.reason
        if name in self.panes:
            return RUNNING, ""
        return ENDED, KEPT if name in self.kept else GONE


def census(runner: Runner, timeout: float = 2.0) -> Census:
    """Ask tmux which sessions exist now: one command, however many tasks are listed."""
    result = runner.run(["tmux", "list-panes", "-a", "-F", _PANES], timeout=timeout)
    if not result.ok:
        if _NO_SERVER.search(result.err):
            return Census(True, {})
        return Census(False, {}, reason=failure(result))
    found = _PANE.findall(result.out)
    panes = {name: (socket, session) for dead, name, session, socket in found if dead == "0"}
    return Census(True, panes, frozenset(name for dead, name, _, _ in found if dead == "1") - set(panes))


def sessions(runner: Runner) -> List[str]:
    """Names of the autopilot sessions currently alive on this machine."""
    result = runner.run(["tmux", "list-sessions", "-F", "#{session_name}"])
    if not result.ok:
        return []
    return [name for name in result.out.split() if name.startswith(PREFIX)]
