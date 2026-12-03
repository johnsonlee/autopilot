"""The inner agent's terminal: one tmux session per task.

Sessions are named ``autopilot-<task-id>``.  When that name is taken the
session becomes ``autopilot-<task-id>-<suffix>`` (``-2``, ``-3``, ...); the
name actually used is returned so the task can record it.  Targets always use
tmux's exact-match form (``=name``) so a command can never land in a session
that merely shares a prefix.
"""
from __future__ import annotations

import shlex
from dataclasses import dataclass
from typing import List, Optional, Sequence

from .runner import CommandError, Runner

PREFIX = "autopilot-"


@dataclass(frozen=True)
class PaneStatus:
    alive: bool
    exit_code: Optional[int] = None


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

    def status(self) -> PaneStatus:
        result = self.runner.run(["tmux", "display-message", "-p", "-t", self._pane,
                                  "#{pane_dead} #{pane_dead_status}"])
        fields = result.out.split()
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


def sessions(runner: Runner) -> List[str]:
    """Names of the autopilot sessions currently alive on this machine."""
    result = runner.run(["tmux", "list-sessions", "-F", "#{session_name}"])
    if not result.ok:
        return []
    return [name for name in result.out.split() if name.startswith(PREFIX)]
