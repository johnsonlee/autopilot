"""Watching the inner agent, whatever CLI it is.

Nothing here knows any particular CLI.  An agent that is making progress
keeps producing new text; one that needs attention (a prompt, a finished
turn, a hang) does not, even though its spinner and timers keep animating.
So progress is judged on the screen's words alone:

``Observer`` reads the session into an ``Observation``.
``Watcher``  blocks until the words have stood still long enough to matter,
             an attention pattern supplied by the supervisor appears, the
             session exits, or the timeout passes.  The supervisor, who can
             read, then decides what the screen means.
``Menu``     drives a selection dialog by looking, never by counting.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence

from .tmux import TmuxSession

ACTIVE, QUIET, EXITED = "active", "quiet", "exited"
ATTENTION, TIMEOUT = "attention", "timeout"
_NOT_WORDS = re.compile(r"\d[\w.]*|[\W_]+")  # counters such as 12s, 1m, 1.2k, then symbols
CURSORS = ("\u276f", "\u203a", ">")
# Clockwork: an elapsed time (12s, 1m 07s), a clock time (10:26 PM) or a token
# counter (1.2k tokens), standing on its own.  The optional first group catches
# the same shapes written as a value (`: 30s`, `=5m`), which are kept.
_CLOCKWORK = re.compile(
    r"([:=]\s*)?(?<![\w/.-])(?:"
    r"\d+(?:\.\d+)?(?:ms|s|m|h)(?:\s+\d+(?:ms|s|m|h))*"
    r"|\d{1,2}:\d{2}(?::\d{2})?(?:\s?[AaPp][Mm])?"
    r"|\d[\d.,]*[kKmM]?\s+tokens?"
    r")(?![\w=])")


def _steady(screen: str) -> str:
    """The screen without its clockwork and without spinner or progress glyphs."""
    text = _CLOCKWORK.sub(lambda found: found.group(0) if found.group(1) else "~", screen)
    return "".join(char for char in text
                   if ord(char) < 128 or not unicodedata.category(char).startswith("S"))


@dataclass(frozen=True)
class Observation:
    alive: bool
    detail: str
    screen: str

    @property
    def digest(self) -> str:
        """Fingerprint of the words on screen: counters, punctuation and
        symbols are ignored, so a ticking timer or a spinner is not progress."""
        words = _NOT_WORDS.sub(" ", self.screen)
        return hashlib.sha256(words.encode("utf-8")).hexdigest()

    def prompt(self, attention: str, identity: str = "") -> str:
        """Identity of the prompt ``attention`` (a regex) finds on this screen,
        empty when it finds none.

        A prompt is the whole screen it stands on: the command it asks about
        may be many lines away, and every figure in it matters, so nothing is
        dropped except what is recognisably clockwork (elapsed timers, clock
        times, token counters, spinner glyphs).  A figure written as a value
        (``timeout: 30s``, ``--wait=5m``) is kept.  When that still misjudges
        a CLI, ``identity`` (a regex) names exactly the text that identifies
        its prompts, and only what it matches is compared.
        """
        if not attention or not re.search(attention, self.screen):
            return ""
        if identity:
            named = [found.group(0) for found in re.finditer(identity, self.screen)]
            if named:
                return hashlib.sha256("\n".join(named).encode("utf-8")).hexdigest()
        return hashlib.sha256(_steady(self.screen).encode("utf-8")).hexdigest()

    def tail(self, lines: int) -> str:
        kept = [line for line in self.screen.splitlines() if line.strip()]
        return "\n".join(kept[-lines:])


class Observer:
    def __init__(self, session: TmuxSession):
        self.session = session

    def look(self, history: int = 0) -> Observation:
        status = self.session.status()
        screen = self.session.capture(history)
        if status.alive:
            return Observation(True, "", screen)
        detail = "session gone" if status.exit_code is None else "exit code %d" % status.exit_code
        return Observation(False, detail, screen)


@dataclass(frozen=True)
class WatchResult:
    event: str  # quiet | attention | exited | timeout
    observation: Observation
    waited: float
    samples: int
    still_since: float
    prompt: str = ""  # identity of the attention prompt on the returned screen, if any


class Watcher:
    def __init__(self, observer: Observer, clock: Callable[[], float],
                 sleep: Callable[[float], None]):
        self.observer = observer
        self.clock = clock
        self.sleep = sleep

    def watch(self, *, timeout: float, interval: float, quiet_after: float,
              attention: str = "", seen_before: str = "", identity: str = "",
              on_sample: Optional[Callable[[Observation], None]] = None) -> WatchResult:
        """Return when the words have not changed for ``quiet_after`` seconds,
        or as soon as ``attention`` (a regex) shows a prompt other than the
        one already reported (``seen_before``, a prompt identity; see
        ``Observation.prompt`` for ``identity``).  ``on_sample`` sees every
        screen looked at, so nothing between two wake-ups is missed."""
        start = self.clock()
        digest, still_since, samples = "", start, 0
        while True:
            seen = self.observer.look()
            samples += 1
            now = self.clock()
            if on_sample:
                on_sample(seen)
            prompt = seen.prompt(attention, identity)
            if not seen.alive:
                return WatchResult(EXITED, seen, now - start, samples, now, prompt)
            if prompt and prompt != seen_before:
                return WatchResult(ATTENTION, seen, now - start, samples, now, prompt)
            if seen.digest != digest:
                digest, still_since = seen.digest, now
            elif now - still_since >= quiet_after:
                return WatchResult(QUIET, seen, now - start, samples, still_since, prompt)
            if now - start >= timeout:
                return WatchResult(TIMEOUT, seen, now - start, samples, still_since, prompt)
            self.sleep(interval)


class Menu:
    """A selection dialog as it appears on screen."""

    def __init__(self, screen: str, cursors: Sequence[str] = CURSORS):
        self.lines = screen.splitlines()
        self.cursors = tuple(cursors)

    def _cursor_lines(self) -> List[int]:
        return [index for index, line in enumerate(self.lines)
                if line.strip().startswith(self.cursors) and len(line.strip()) > 1]

    def _option_line(self, pattern: str) -> Optional[int]:
        for index, line in enumerate(self.lines):
            if re.search(pattern, line):
                return index
        return None

    def next_key(self, pattern: str) -> Optional[str]:
        """``Enter`` when the cursor is on the wanted option, else the arrow
        that moves toward it; ``None`` when the option is not on screen."""
        target = self._option_line(pattern)
        cursors = self._cursor_lines()
        if target is None or not cursors:
            return None
        cursor = min(cursors, key=lambda index: abs(index - target))
        if cursor == target:
            return "Enter"
        return "Down" if target > cursor else "Up"


class MenuDriver:
    MAX_MOVES = 12

    def __init__(self, session: TmuxSession, sleep: Callable[[float], None],
                 cursors: Sequence[str] = CURSORS):
        self.session = session
        self.sleep = sleep
        self.cursors = cursors

    def choose(self, pattern: str) -> bool:
        """Move to the option matching ``pattern`` and confirm it."""
        for _ in range(self.MAX_MOVES):
            key = Menu(self.session.capture(), self.cursors).next_key(pattern)
            if key is None:
                return False
            self.session.keys(key)
            self.sleep(0.4)
            if key == "Enter":
                return True
        return False
