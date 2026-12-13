"""Preflight: is this machine ready to run a supervised task?

Tools are installed with Homebrew first.  ``Doctor.fix`` installs a missing
tmux through Homebrew when it can; when it cannot, the check keeps failing
with the exact command to ask the user about.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Tuple

from .home import Home
from .runner import Runner

MIN_PYTHON = (3, 9)
PROBE_TIMEOUT = 10.0  # seconds a tool gets to say its version


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str
    required: bool = True
    remedy: str = ""
    flag: str = ""  # what to call a check that is not ok when it is neither missing nor absent

    def line(self) -> str:
        mark = "ok" if self.ok else (self.flag or ("MISSING" if self.required else "absent"))
        text = "%-8s %s: %s" % (mark, self.name, self.detail)
        return text + (" -> " + self.remedy if self.remedy and not self.ok else "")


class Doctor:
    def __init__(self, runner: Runner, home: Home, python: Tuple[int, int]):
        self.runner = runner
        self.home = home
        self.python = python

    def _tool(self, name: str, version_args: List[str], required: bool, remedy: str) -> Check:
        path = self.runner.which(name)
        if not path:
            return Check(name, False, "not installed", required, remedy)
        probe = self.runner.run([name] + version_args, timeout=PROBE_TIMEOUT)
        if not probe.ok:
            # found, but it does not run: as unusable as a tool that is not installed
            said = (probe.err or probe.out).strip().splitlines()
            return Check(name, False, "%s does not run (exit %d: %s)" % (
                path, probe.code, said[0][:200] if said else "no output"), required, remedy,
                flag="BROKEN" if required else "broken")
        version = probe.out.strip().splitlines()
        return Check(name, True, version[0] if version else path, required)

    def checks(self, agent: str) -> List[Check]:
        """``agent`` is the inner CLI's executable name."""
        brew = self.runner.which("brew")
        via_brew = "brew install %s" if brew else "install Homebrew (https://brew.sh), then brew install %s"
        found = [
            Check("python", self.python >= MIN_PYTHON, "%d.%d" % self.python,
                  remedy="brew install python" if brew else "install Python 3.9+"),
            self._tool("tmux", ["-V"], True, via_brew % "tmux"),
            self._tool("git", ["--version"], True, via_brew % "git"),
            self._tool("gh", ["--version"], False, via_brew % "gh"),
            self._tool(agent, ["--version"], True,
                       "install the %s CLI (try `brew search %s`)" % (agent, agent)),
        ]
        if found[3].ok:
            signed_in = self.runner.run(["gh", "auth", "status"]).ok
            found.append(Check("gh auth", signed_in, "signed in" if signed_in else "not signed in",
                               False, "gh auth login (run it yourself; never paste a token here)"))
        if found[4].ok:
            found.append(self._mcp(agent))
        self.home.ensure()
        found += [Check(name, True, str(path)) for name, path in self.home.roots()]
        return found

    def _mcp(self, agent: str) -> Check:
        """MCP servers come first; scripts and API calls are the fallback."""
        listing = self.runner.run([agent, "mcp", "list"], timeout=30)
        names = re.findall(r"^([A-Za-z0-9][\w .-]*?):\s", listing.out, re.M) if listing.ok else []
        if names:
            return Check("mcp", True, ", ".join(sorted(set(names))), False)
        return Check("mcp", False, "no MCP servers; fall back to scripts and API calls", False)

    def fix(self) -> List[str]:
        """Install what Homebrew can; returns one line per action taken."""
        if self.runner.which("tmux"):
            return []
        if not self.runner.which("brew"):
            return ["tmux is missing and Homebrew is not installed: ask the user to install it"]
        result = self.runner.run(["brew", "install", "tmux"], timeout=600)
        if result.ok:
            return ["installed tmux with Homebrew"]
        return ["brew install tmux failed: ask the user (%s)" % (result.err.strip()[:200] or "no output")]
