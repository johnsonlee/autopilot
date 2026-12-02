"""Running external commands.

Everything that leaves the process goes through a ``Runner`` so that the
domain objects stay testable and no caller builds ``subprocess`` plumbing.
Secrets never travel in ``argv`` (it is visible in ``ps``): pass them as
``input``.
"""
from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from typing import Optional, Sequence


@dataclass(frozen=True)
class Result:
    code: int
    out: str = ""
    err: str = ""

    @property
    def ok(self) -> bool:
        return self.code == 0


class CommandError(RuntimeError):
    """A command that had to succeed did not."""

    def __init__(self, argv: Sequence[str], result: Result):
        detail = (result.err or result.out).strip()[:400]
        super().__init__("%s exited %d: %s" % (" ".join(argv[:3]), result.code, detail))
        self.argv = list(argv)
        self.result = result


class Runner:
    def run(self, argv: Sequence[str], *, input: Optional[str] = None,
            cwd: Optional[str] = None, check: bool = False,
            timeout: Optional[float] = None) -> Result:
        try:
            done = subprocess.run(list(argv), input=input, cwd=cwd, timeout=timeout,
                                  capture_output=True, text=True)
            result = Result(done.returncode, done.stdout, done.stderr)
        except FileNotFoundError:
            result = Result(127, "", "%s: command not found" % argv[0])
        except subprocess.TimeoutExpired:
            result = Result(124, "", "%s: timed out after %ss" % (argv[0], timeout))
        if check and not result.ok:
            raise CommandError(argv, result)
        return result

    def which(self, name: str) -> Optional[str]:
        return shutil.which(name)
