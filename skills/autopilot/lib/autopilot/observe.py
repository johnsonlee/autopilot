"""Watching the inner agent, whatever CLI it is.

Nothing here knows any particular CLI.  An agent that is making progress
keeps producing new text; one that needs attention (a prompt, a finished
turn, a hang) does not, even though its spinner and timers keep animating.
So progress is judged on the screen's words alone:

``Observer`` reads the session into an ``Observation``.
``Watcher``  blocks until the words have stood still long enough to matter,
             an attention pattern supplied by the supervisor stands at the
             bottom of the screen, the session exits, or the timeout passes.
             The supervisor, who can read, then decides what the screen means.
``Menu``     drives a selection dialog by looking, never by counting, and
             tells whoever is about to type that one is up.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence, Tuple

from .tmux import TmuxSession

ACTIVE, QUIET, EXITED = "active", "quiet", "exited"
ATTENTION, TIMEOUT, UNKNOWN = "attention", "timeout", "unknown"
# Counters such as 12s, 1m, 1.2k and symbols, taken as one run however many of them stand
# together: `· 58s (` and `· 1m 0s (` then leave the same single gap between the words.
_NOT_WORDS = re.compile(r"(?:\d[\w.]*|[\W_])+")
CURSORS = ("\u276f", "\u276d", "\u203a", ">")  # the marks CLIs put beside the selected option or the input
RULE = "\u2500"  # the line a CLI draws above and below its input box
# A blocking prompt is the last thing on the screen, so an attention pattern is
# matched in this many of its last non-blank lines and nowhere else: text that
# is only displayed higher up (a diff, a file that quotes a dialog) is not a
# prompt.  The dialogs the tests and the launch recipes know put their phrase
# at most five lines from the bottom (a question, three options, a key hint);
# eight still holds such a dialog when each of its options wraps onto a second line.
ATTENTION_LINES = 8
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
    """One look at the session.  ``unknown`` means tmux could not be asked: the look
    says neither that the session is alive nor that it has ended (``detail`` says why),
    and ``alive`` is then false only so that nothing is typed into it."""
    alive: bool
    detail: str
    screen: str
    unknown: bool = False

    @property
    def digest(self) -> str:
        """Fingerprint of the words on screen: counters, punctuation and
        symbols are ignored, so a ticking timer or a spinner is not progress."""
        words = _NOT_WORDS.sub(" ", self.screen)
        return hashlib.sha256(words.encode("utf-8")).hexdigest()

    def standing(self, attention: str, working: str = "") -> str:
        """The screen from the line where ``attention`` (a regex) last matches
        down to the bottom, empty when it does not match within the last
        ``ATTENTION_LINES`` non-blank lines.

        This is what a prompt would be if the match is one, and nothing in it
        is dropped: a prompt that blocks stands exactly as it is from one look
        to the next, while a working CLI below a quoted dialog animates its
        status or pushes the quote up with new text.  A CLI can also work
        without showing anything change; no screen tells that from a prompt,
        so the supervisor may name what the CLI shows while it works
        (``working``, a regex): where that stands from the matched line down,
        the CLI is not blocked and there is no prompt.
        """
        bottom = self.tail(ATTENTION_LINES)
        found = list(re.finditer(attention, bottom)) if attention else []
        if not found:
            return ""
        below = bottom[bottom.rfind("\n", 0, found[-1].start()) + 1:]
        return "" if working and re.search(working, below) else below

    def dialog(self, working: str = "") -> str:
        """The screen from the first option of the selection dialog at its
        bottom down to the bottom, empty when no such dialog is up
        (``Menu.standing``).  Like ``standing`` it is what a prompt would be,
        told without any pattern: a cursor on one of several options.  Where
        the CLI's ``working`` text stands in it, the CLI is not blocked and
        the options are displayed text."""
        below = Menu(self.screen).standing()
        return "" if working and re.search(working, below) else below

    def working(self, pattern: str) -> bool:
        """Whether the text a CLI shows only while it works (``pattern``, a
        regex) is at the bottom of this screen, in the lines a prompt would
        stand in.  Without a pattern nothing can be told, so the answer is no."""
        return bool(pattern) and re.search(pattern, self.tail(ATTENTION_LINES)) is not None

    def prompt(self, attention: str, identity: str = "", working: str = "") -> str:
        """Identity of the prompt ``attention`` (a regex) finds at the bottom
        of this screen (see ``standing``), empty when it finds none.

        A prompt is the whole screen it stands on: the command it asks about
        may be many lines away, and every figure in it matters, so nothing is
        dropped except what is recognisably clockwork (elapsed timers, clock
        times, token counters, spinner glyphs).  A figure written as a value
        (``timeout: 30s``, ``--wait=5m``) is kept.  When that still misjudges
        a CLI, ``identity`` (a regex) names exactly the text that identifies
        its prompts, and only what it matches is compared.
        """
        if not self.standing(attention, working):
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
        if not status.known:
            return Observation(False, "session state unknown: " + status.reason, screen, unknown=True)
        detail = "session gone" if status.exit_code is None else "exit code %d" % status.exit_code
        return Observation(False, detail, screen)


@dataclass(frozen=True)
class WatchResult:
    event: str  # quiet | attention | exited | timeout | unknown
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
              attention: str = "", seen_before: str = "", identity: str = "", working: str = "",
              on_sample: Optional[Callable[[Observation], None]] = None,
              until: Optional[Callable[[], str]] = None) -> WatchResult:
        """Return when the words have not changed for ``quiet_after`` seconds,
        or as soon as ``attention`` (a regex) shows a prompt other than the
        one already reported (``seen_before``, a prompt identity; see
        ``Observation.prompt`` for ``identity``).  A prompt is a match at the
        bottom of the screen that stands unchanged, from its line down, on two
        looks in a row (``Observation.standing``): text that is only displayed
        sits higher up, or above a CLI that is still working.  Two looks cannot
        clear a CLI that works without showing anything change: ``working``
        (a regex for what it shows meanwhile) does.  ``on_sample`` sees every
        screen looked at, so nothing between two wake-ups is missed.

        ``until`` is for a wait on something the screen does not show (a file
        the agent writes): asked at every look, it names the event to return
        with as soon as it has one.  An exit and a standing prompt are still
        looked for first at every look, so waiting for a marker never hides
        them.

        A look tmux could not answer says nothing about the session: it is
        neither an exit nor a screen, so it is skipped and the next look is
        awaited.  When the timeout passes on such a look the event is
        ``unknown``, never ``exited``."""
        start = self.clock()
        digest, still_since, samples, stood = "", start, 0, ""
        while True:
            seen = self.observer.look()
            samples += 1
            now = self.clock()
            if seen.unknown:
                if now - start >= timeout:
                    return WatchResult(UNKNOWN, seen, now - start, samples, now)
                self.sleep(min(interval, timeout - (now - start)))
                continue
            if on_sample:
                on_sample(seen)
            prompt = seen.prompt(attention, identity, working)
            standing, stood = stood, seen.standing(attention, working)
            if not seen.alive:
                return WatchResult(EXITED, seen, now - start, samples, now, prompt)
            if prompt and prompt != seen_before and stood == standing:
                return WatchResult(ATTENTION, seen, now - start, samples, now, prompt)
            reached = until() if until else ""
            if reached:
                return WatchResult(reached, seen, now - start, samples, now, prompt)
            if seen.digest != digest:
                digest, still_since = seen.digest, now
            elif now - still_since >= quiet_after:
                return WatchResult(QUIET, seen, now - start, samples, still_since, prompt)
            if now - start >= timeout:
                return WatchResult(TIMEOUT, seen, now - start, samples, still_since, prompt)
            self.sleep(interval)


class Menu:
    """The selection dialog at the bottom of the screen.

    A screen also displays text that names an option without offering it: a
    journal line, a diff, an earlier answer.  So an option is looked for in
    the dialog and nowhere else, and the dialog is told by position, like a
    prompt (``ATTENTION_LINES``):

    - its cursor is the last line on screen that begins with a cursor.  When
      that line holds nothing else it is the CLI's empty input line, and no
      dialog is up;
    - its options are the lines directly above and below the cursor line that
      are indented at least as far as the option beside the cursor, which
      leaves out the question above them and the key hint below;
    - fewer than ``ATTENTION_LINES`` non-blank lines follow the options: more
      than that is output, and the cursor line above it a quote.
    """

    def __init__(self, screen: str, cursors: Sequence[str] = CURSORS):
        self.lines = screen.splitlines()
        self.cursors = tuple(cursors)

    def _dialog(self) -> Tuple[int, List[int]]:
        """``(cursor line, option lines)``; no option lines when no dialog is up."""
        marked = [index for index, line in enumerate(self.lines)
                  if line.strip().startswith(self.cursors)]
        if not marked:
            return -1, []
        cursor = marked[-1]
        line = self.lines[cursor]
        mark = next(glyph for glyph in self.cursors if line.strip().startswith(glyph))
        option = line.strip()[len(mark):].strip()
        if not option:
            return cursor, []
        column = line.index(option, line.index(mark) + len(mark))
        first = last = cursor
        while first > 0 and self._indented(first - 1, column):
            first -= 1
        while last + 1 < len(self.lines) and self._indented(last + 1, column):
            last += 1
        below = sum(1 for other in self.lines[last + 1:] if other.strip())
        return cursor, list(range(first, last + 1)) if below < ATTENTION_LINES else []

    def _indented(self, index: int, column: int) -> bool:
        line = self.lines[index]
        return bool(line.strip()) and len(line) - len(line.lstrip()) >= column

    def standing(self) -> str:
        """The screen from the dialog's first option down to the bottom, empty
        when no dialog is up.  This is for whoever must not type into a
        dialog, and a CLI's own input line is a cursor with text beside it
        too, when it holds a draft or a placeholder (``Press up to edit
        queued messages``).  Two things tell them apart, and no more is
        claimed than the recorded screens show:

        - a choice has at least two lines, so a single one is the input line;
        - an input box is drawn between two rules (Claude Code's is), while a
          dialog's options are followed by its key hint: lines that stand
          directly between two rules are a draft, however many they are.

        Indentation alone does not make lines options, and nothing else on a
        screen does for certain: two or more lines beside and below a cursor,
        with no such frame, are an unnumbered dialog (``No, exit`` / ``Yes, I
        trust this folder``) or a draft above an indented footer, and they
        are taken for the dialog, because typing into one is the mistake that
        cannot be undone."""
        _cursor, options = self._dialog()
        if len(options) < 2 or (self._rule(options[0] - 1) and self._rule(options[-1] + 1)):
            return ""
        return "\n".join(self.lines[options[0]:])

    def _rule(self, index: int) -> bool:
        """Whether line ``index`` is a horizontal rule, as a CLI draws around its input box."""
        line = self.lines[index].strip() if 0 <= index < len(self.lines) else ""
        return len(line) > 2 and not line.strip(RULE)

    def next_key(self, pattern: str) -> Optional[str]:
        """``Enter`` when the cursor is on the wanted option, else the arrow
        that moves toward it; ``None`` when the dialog at the bottom of the
        screen has no such option, or there is no dialog."""
        cursor, options = self._dialog()
        target = next((index for index in options if re.search(pattern, self.lines[index])), None)
        if target is None:
            return None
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
