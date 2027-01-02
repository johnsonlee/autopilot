"""The outer agent's hands on one task's inner session.

``Supervisor`` launches the inner agent, dispatches goals, intervenes and
observes, for any agent CLI: it is handed the command to run and knows
nothing about a particular one.  Invariant owned here: every action on the
session and every observation that wakes the supervisor is written to the
task's ledger, so the run can be audited end to end.
"""
from __future__ import annotations

import shlex
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from .checkpoint import ACKNOWLEDGED, DELIVERED, ENTERED, Checkpoints
from .helper_goal import goal_digest
from .ledger import Ledger, iso
from .observe import (ACTIVE, ATTENTION, EXITED, QUIET, UNKNOWN, MenuDriver, Observation, Observer,
                      Watcher)
from .playbook import Entry
from .prompt import file_backed_goal, validate_goal_brief
from .redact import Redactor
from .resources import Capacity, ResourceProbe, Snapshot
from .runner import Runner
from .task import ACHIEVED, AVOIDED, BLOCKED, CLEAR, HITS, INEFFICIENT, Task
from .tmux import TmuxSession, census, sessions

QUIET_AFTER = 15.0
SAMPLE_EVERY = 2.0
SEND_WAIT = 540.0  # how long `send` waits for the turn to end, like one `watch`
LOOK_AGAIN = 1.5  # seconds between two looks at a screen that may hold a prompt
BY_PATTERN = "your --attention pattern"
BY_DIALOG = "a selection dialog: a cursor on one of several options"
AT_PROMPT = ("a prompt stands on the screen (from the line \"%s\" down: %s), so the %s would be "
             "typed into it: %s. Answer it first (`choose`, `keys`); %s")
# what follows a refusal to `send` and to `dispatch`: the one way past the guard, and when it is right
SEND_ANSWER = ("if the text is the answer that prompt asks for, or you looked (`peek`) and the "
               "line is displayed text and no prompt, pass --answer")
DISPATCH_UNGUARDED = ("if you looked (`peek`) and the line is displayed text and no prompt, "
                      "pass --no-guard")
DIALOG_ONLY = ("a selection dialog only: the task was launched without --attention, so a prompt "
               "that is not a cursor on one of several options is not seen")


class Refused(RuntimeError):
    """The supervisor declined an action; the message says what to do instead."""


class Supervisor:
    def __init__(self, task: Task, runner: Runner, probe: ResourceProbe,
                 clock: Callable[[], float], sleep: Callable[[float], None],
                 lessons: Sequence[Entry] = ()):
        self.task = task
        self.runner = runner
        self.probe = probe
        self.clock = clock
        self.sleep = sleep
        self.heartbeat: Callable[[], None] = lambda: None
        self.lessons = [entry for entry in lessons if entry.applies_to(task.data["agent"])]
        self._seen_obstacles: Set[str] = set()
        self.redactor = Redactor()
        self.ledger = Ledger(task.dir, clock, self.redactor)

    @property
    def session(self) -> TmuxSession:
        name = self.task.data["session"]
        if not name:
            raise Refused("task %s has no session yet: run `launch` first" % self.task.id)
        return TmuxSession(self.runner, name)

    def _observer(self) -> Observer:
        return Observer(self.session)

    def capacity(self, sample: float = 0.0, host: str = "") -> Tuple[Snapshot, Capacity]:
        shot = self.probe.snapshot(str(self.task.home.root), sample=sample, host=host)
        return shot, Capacity.of(shot)

    # -- launch ----------------------------------------------------------

    def launch(self, command: Sequence[str], *, unset: Sequence[str] = (), goal_command: str = "",
               goal_limit: int = 0, attention: str = "", identity: str = "", working: str = "",
               force: bool = False,
               cwd: str = "", ready_timeout: float = 30.0) -> Dict[str, Any]:
        """Start ``command`` (the inner CLI with its arguments) in its own session.

        ``unset`` names the outer CLI's own session variables: an inner CLI
        that inherits them can behave as a child of the outer session.  The
        inner agent may itself supervise: admission below counts every
        autopilot session alive on the machine, whichever supervisor started
        it, so nested supervisors share one budget.  ``attention`` is a regex for
        screens that need the supervisor at once (the CLI's blocking
        prompts); ``identity`` optionally names the text that tells one such
        prompt from another, and ``working`` what the CLI shows while it works,
        under which the same text is no prompt.  ``goal_limit`` is the longest goal the CLI's
        goal command accepts, in characters; ``dispatch`` hands over a longer
        one as a file.
        """
        data = self.task.data
        if not command:
            raise Refused("no command to launch: pass the inner CLI and its arguments after `--`")
        if data["status"] == "closed":
            raise Refused("task %s is closed (%s): nothing was launched. A closed task is not "
                          "watched, scheduled or reported as running; continue the work in a new "
                          "task (`task new`)" % (self.task.id, data["outcome"] or "no outcome"))
        if data["session"] and TmuxSession(self.runner, data["session"]).exists():
            raise Refused("session %s is already running" % data["session"])
        shot, capacity = self.capacity(sample=0.5)
        running = len(sessions(self.runner))
        admitted = capacity.admits(running)
        self.ledger.append("resources", {"decision": "admit" if admitted else
                                         ("forced" if force else "defer"),
                                         "running": running, **capacity.to_dict(),
                                         "load1": shot.load1, "cpus": shot.cpus,
                                         "memory_free": round(shot.memory_free_ratio, 3)})
        if not admitted and not force:
            raise Refused("machine is %s (%s) with %d session(s) running: wait, or pass --force"
                          % (capacity.level, "; ".join(capacity.reasons) or "no free slot", running))
        worktrees = [repo["path"] for repo in data["repos"]]
        cwd = cwd or (worktrees[0] if len(worktrees) == 1 else str(self.task.work_dir))
        argv = ["env"]
        for name in sorted(set(unset)):
            argv += ["-u", name]
        argv += list(command)
        session = TmuxSession.open(self.runner, self.task.id, cwd, argv)
        data.pop("dispatched_goal", None)
        data.update(session=session.name, cwd=cwd, goal_command=goal_command, goal_limit=goal_limit,
                    attention=attention, identity=identity, working=working)
        self.task.save()
        self.ledger.append("launch", {"session": session.name, "cwd": cwd,
                                      "command": shlex.join(argv), "goal_command": goal_command})
        seen = self._settle(ready_timeout)
        if not seen.unknown:
            self.task.observe(QUIET if seen.alive else EXITED, self.clock())
            self.task.save()
        return {"session": session.name, "cwd": cwd,
                "state": "ready" if seen.alive else self._ended(seen),
                "attach": "tmux attach -t %s" % session.name,
                "screen": self.redactor.redact(seen.tail(15))}

    @staticmethod
    def _ended(seen: Observation) -> str:
        """A look that found no live session, in words: an exit only when tmux said so."""
        return seen.detail if seen.unknown else "exited (%s)" % seen.detail

    @staticmethod
    def _gone(seen: Observation) -> str:
        """Why nothing can be given to the session: it has exited, or tmux did not say."""
        return "could not be read (%s)" % seen.detail if seen.unknown else "has exited (%s)" % seen.detail

    def _settle(self, timeout: float) -> Observation:
        """Wait until the CLI has drawn its first screen and stopped repainting."""
        observer = self._observer()
        deadline = self.clock() + timeout
        previous = ""
        while True:
            seen = observer.look()
            settled = bool(seen.screen.strip()) and seen.digest == previous
            if settled or not (seen.alive or seen.unknown) or self.clock() >= deadline:
                return seen
            previous = seen.digest
            self.sleep(1.5)

    # -- self-verifying lessons ------------------------------------------

    def _watched(self) -> List[Tuple[Entry, str]]:
        """``(lesson, revision)`` for everything observed in the open round.

        A lesson the round's prompt carried is watched exactly as it was when
        the prompt was prepared: its patterns and its revision come from that
        snapshot, so editing the lesson mid-round cannot move the round's
        evidence onto text the inner agent never saw.  Other lessons are
        watched as they are now, and what they see is attributed to no
        revision: it is context, not evidence.
        """
        if not self.task.round_open:
            return []
        applied = self.task.applied(self.task.round)
        watched = [(Entry.parse(snapshot["entry"]), snapshot["revision"])
                   for snapshot in applied.values()]
        watched += [(lesson, "") for lesson in self.lessons if lesson.id not in applied]
        return [(lesson, revision) for lesson, revision in watched if lesson.detect]

    def _scan(self, seen: Observation) -> None:
        """Look at one screen for every lesson: is its situation there, is its obstacle there?

        Called for every sample, so what happens between two wake-ups counts.
        """
        for lesson, _revision in self._watched():
            if lesson.applicable(seen.screen):
                self.task.saw_applicable(self.task.round, lesson.id)
            if lesson.detects(seen.screen):
                self._seen_obstacles.add(lesson.id)

    def _record_hits(self, final: Observation, waiting: bool) -> List[str]:
        """Turn scanned obstacles into sightings, at most one hit per lesson per round."""
        found = []
        for lesson, revision in self._watched():
            if lesson.id not in self._seen_obstacles:
                continue
            item = self.task.obstacles.get(lesson.id)
            if item is not None and self.task.obstacles.cell(item, self.task.round) in HITS:
                continue
            status = BLOCKED if waiting and lesson.detects(final.screen) else INEFFICIENT
            self._sight(lesson, revision, status)
            found.append(lesson.id)
        self._seen_obstacles.clear()
        return found

    def _sight(self, lesson: Entry, revision: str, status: str) -> None:
        number = self.task.round
        self.task.obstacles.sight(lesson.id, status, number, self.clock(), title=lesson.title,
                                  scope="common", by="detector", revision=revision)
        self.ledger.append("obstacle", {"key": lesson.id, "status": status, "by": "detector",
                                        "round": number, "title": lesson.title,
                                        "revision": revision})

    def finish_round(self, outcome: str, note: str = "") -> List[str]:
        """Close the open round with the outcome the supervisor verified.

        The final screen is scanned first, so an obstacle still showing is a
        hit.  Then avoidances are recorded, and only for a round verified as
        ``achieved``: an obstacle was avoided when the round's prompt carried
        its lesson (the lesson was applied), the lesson's situation was
        observed (``applies``), and the obstacle never was.  The list
        returned names the lessons applied that way.
        Anything less is "not encountered", which proves nothing about the
        lesson; a round nobody verified proves nothing either.
        """
        if not self.task.round_open:
            raise Refused("task %s has no open round to close" % self.task.id)
        number = self.task.round
        if self.task.data["session"]:
            seen = self._observer().look()
            self._scan(seen)
            self._record_hits(seen, waiting=True)
        avoided = []
        if outcome == ACHIEVED:
            for lesson, revision in self._watched():
                item = self.task.obstacles.get(lesson.id)
                clear = item is None or self.task.obstacles.cell(item, number) == CLEAR
                # Finding a tool or seeing its situation says nothing about whether it ran.
                dismissed = any(d["key"] == lesson.id and d["round"] == number
                                for d in self.task.data.get("dismissals", []))
                if (lesson.kind != "script" and revision and clear and not dismissed
                        and lesson.id in self.task.applicable(number)):
                    self._sight(lesson, revision, AVOIDED)
                    avoided.append(lesson.id)
        self.task.finish_round(outcome, self.clock())
        self.task.save()
        self.ledger.append("round", {"round": number, "outcome": outcome, "note": note,
                                     "avoided": avoided})
        return avoided

    # -- acting on the session -------------------------------------------

    def _standing(self, seen: Observation, working: str) -> Tuple[str, str]:
        """``(the screen from its first line down, how it was told)`` for the
        prompt that stands at the bottom of ``seen``; empty text when none does.

        One judgement for everything that looks before it types (``send``,
        ``dispatch``) and for ``peek``, which is how the supervisor looks: the
        task's ``--attention`` pattern where ``watch`` looks for it
        (``Observation.standing``), or else the selection dialog ``choose``
        would drive (``Observation.dialog``).  The second needs no pattern, so
        a task launched without one is still guarded against the dialog whose
        selected option Enter confirms.  Neither sees every prompt: a question
        that is neither named by the pattern nor a cursor on a list of options
        is not told from any other text.
        """
        if not seen.alive:
            return "", ""
        below = seen.standing(self.task.data.get("attention", ""), working)
        if below:
            return below, BY_PATTERN
        return seen.dialog(working), BY_DIALOG

    def _keep_out(self, seen: Observation, working: str, what: str, nothing: str, past: str,
                  again: bool = True) -> None:
        """Refuse to type when a prompt stands at the bottom of ``seen``.

        Every key counts, not only Enter: a dialog can act on a character, so
        this runs before the first one.  With ``again`` a second look is
        taken a moment later, and only a look that finds no prompt at all
        lets the text through: a quoted dialog that output has pushed up from
        the bottom is gone by then, and guidance for a working agent is not
        held up by it.  A prompt found on both looks keeps the text out
        whatever changed between them: another question, or the same one
        with the cursor on another option, is no safer a place for it, so
        unlike ``watch`` and ``peek`` this does not ask that it stand
        unchanged.  The refusal names the prompt last seen by its first line
        and by how it was told, and says what to do instead.
        """
        standing = self._standing(seen, working)
        if standing[0] and again:
            self.sleep(LOOK_AGAIN)
            standing = self._standing(self._observer().look(), working)
        if standing[0]:
            line = self.redactor.redact(standing[0].splitlines()[0].strip())
            raise Refused(AT_PROMPT % (line, standing[1], what, nothing, past))

    def _refused(self, action: str, started: float, refusal: Refused, **data: Any) -> None:
        """A refusal to type is an observation of the session: keep it, never as the action."""
        self.ledger.append("refused", {"action": action, **data, "reason": str(refusal),
                                       "waited": round(self.clock() - started, 1)})

    def dispatch(self, prompt: Path, label: str, guard: bool = True) -> Dict[str, Any]:
        """Start a round: hand the goal prompt to the inner agent.

        The CLI's goal command, when it has one, is typed first and the prompt
        pasted after it: a pasted ``/goal`` arrives as text, not as a command.
        A prompt over ``goal_limit`` is delivered as a structured file-backed
        goal if the outline fits. A screen change
        after Enter is the submission signal.

        A goal is typed and confirmed with Enter like any other text, so a
        prompt that stands (a start-up dialog nobody answered, an approval
        left over from the round before) gets none of it (``_keep_out``):
        nothing is typed, no round is started, and the refusal is written to
        the ledger as ``refused``.  ``guard`` off is for the supervisor who
        looked and found displayed text where the guard reads a prompt.
        """
        if self.task.round_open:
            raise Refused("round %d has no verified outcome yet: check its acceptance criteria "
                          "yourself, then `round %s achieved|partial|failed`"
                          % (self.task.round, self.task.id))
        if not prompt.exists():
            raise Refused("no prompt at %s: run `prompt` first" % prompt)
        body = prompt.read_text(encoding="utf-8").strip()
        observer = self._observer()
        started = self.clock()
        seen = observer.look()
        if seen.unknown:
            raise Refused("the inner session could not be read (%s): nothing was typed and no "
                          "round was started. Try again" % seen.detail)
        if not seen.alive:
            raise Refused("the inner session is not running: `launch` it again")
        if guard:
            try:
                self._keep_out(seen, self.task.data.get("working", ""), "goal",
                               "nothing was typed and no round was started", DISPATCH_UNGUARDED)
            except Refused as refusal:
                self._refused("dispatch", started, refusal, prompt=str(prompt))
                raise
        session = self.session
        goal_command = self.task.data.get("goal_command", "")
        limit = int(self.task.data.get("goal_limit") or 0)
        handed, goal_file = body, ""
        if goal_command:
            try:
                objective, sections = validate_goal_brief(body)
                budget = limit - len(goal_command) - 1
                if limit and len(body) > budget:
                    path = self.task.work_dir / "goals" / ("round-%d.md" % (self.task.round + 1))
                    handed = file_backed_goal(objective, sections, str(path), budget)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(body + "\n", encoding="utf-8")
                    goal_file = str(path)
            except ValueError as error:
                refusal = Refused("invalid goal brief: " + str(error))
                self._refused("dispatch", started, refusal, prompt=str(prompt))
                raise refusal
        if goal_command:
            session.type(goal_command + " ")
            self.sleep(0.5)
        session.paste(handed)
        self.sleep(0.8)
        seen = observer.look()
        pasted = seen.digest
        session.keys("Enter")
        number = self.task.start_round(label, self.clock())
        for _ in range(6):
            if seen.digest != pasted:
                break
            self.sleep(1.0)
            seen = observer.look()
        submitted = seen.digest != pasted
        if goal_command == "/goal":
            # Bind a possible role change to this exact dispatch, including file-backed goals.
            self.task.data["dispatched_goal"] = dict(digest=goal_digest(handed), since=int(started),
                                                      pane=census(self.runner).panes.get(session.name))
        self.task.observe(ACTIVE, self.clock())
        self.task.save()
        self.ledger.append("dispatch", {"round": number, "label": self.task.data["rounds"][-1]["label"],
                                        "prompt": str(prompt), "submitted": submitted,
                                        "goal_file": goal_file},
                           evidence=body)
        return {"round": number, "submitted": submitted, "goal": goal_file or "inline",
                "screen": self.redactor.redact(seen.tail(12))}

    def send(self, text: str, enter: bool = True, now: bool = False,
             timeout: float = SEND_WAIT, working: str = "", answer: bool = False) -> Dict[str, Any]:
        """Say something to the inner agent mid-round (guidance, an answer, a nudge).

        Text typed into a turn in progress can cost the agent the work it is
        doing: some CLIs queue it, some drop the running tool call.  So the
        text is held until the turn has ended (``_await_turn``) and nothing is
        typed when that is not seen within ``timeout``.  ``working`` names the
        CLI's working text for this call when the launch did not.  ``now`` is
        the other path, for guidance that must not wait: it does not wait for
        the turn to end and types into the work in progress.

        Neither path types into a prompt that waits for a choice: there Enter
        confirms the selected option and the text is lost (task n15, obstacle
        send-into-dialog: ``send --now`` approved a command nobody had
        judged).  Both look first and refuse when a prompt stands
        (``_keep_out``), before any key and whether Enter would follow or
        not.  ``answer`` is the one deliberate way in: the supervisor states
        that the text is the answer the prompt asks for, and it is typed at
        once without a look.  Options are answered with ``choose`` and ``keys``.

        A refusal to type is an observation too (the session was busy, gone,
        or at a prompt), so it is written to the ledger as ``refused``, with
        the reason and the seconds waited: never as a ``send``.
        """
        if not text.strip():
            raise Refused("nothing to send: pass the text, or a file that holds it")
        session = self.session
        started = self.clock()
        working = working or self.task.data.get("working", "")
        try:
            waited = 0.0
            if now and not answer:
                seen = self._observer().look()
                if not seen.alive:
                    raise Refused("the inner session %s: nothing was sent" % self._gone(seen))
                self._keep_out(seen, working, "text", "nothing was sent", SEND_ANSWER)
            elif not answer:
                waited = self._await_turn(timeout, working)
        except Refused as refusal:
            self._refused("send", started, refusal, text=text)
            raise
        session.paste(text)
        if enter:
            self.sleep(0.5)
            session.keys("Enter")
        self._resumed()
        self.ledger.append("send", {"text": text, "enter": enter, "now": now, "answer": answer,
                                    "waited": round(waited, 1)})
        result = {"sent": len(text), "waited": "%.0fs" % waited}
        if not answer and not self.task.data.get("attention", ""):
            result["looked_for"] = DIALOG_ONLY
        return result

    def _await_turn(self, timeout: float, working: str) -> float:
        """Block until the inner agent can take input; return the seconds waited.

        Ready means: the session is alive, the words on its screen are the
        same on two looks in a row, and the text the CLI shows only while it
        works (``working``) is not at the bottom of the screen.  Stillness
        alone is no proof, since a tool call can run for minutes without
        printing, so without that text named there is no way to know and the
        answer is a refusal that says what to configure, never a guess.  A
        session that exits, a prompt standing where the text would land and a
        turn not seen to end within ``timeout`` are refusals too: the deadline
        is checked before readiness counts, and no sleep runs past it.  A
        prompt is looked for even when no working text is named, so that the
        refusal names the prompt and not the missing option: its advice
        (``--now``) would otherwise send the caller on to the next refusal.
        """
        if not working:
            self._keep_out(self._observer().look(), working, "text", "nothing was sent", SEND_ANSWER)
            raise Refused("this task names no text its CLI shows only while it works, so a turn "
                          "that has ended cannot be told from a tool call that prints nothing: "
                          "nothing was sent. Pass --working \"<regex>\" (to `send`, or to `launch` "
                          "for good), or --now to type at once, which can interrupt the agent")
        observer = self._observer()
        start = self.clock()
        digest, still_since = "", start
        while True:
            seen = observer.look()
            now = self.clock()
            elapsed = now - start
            if not seen.alive:
                raise Refused("the inner session %s: nothing was sent" % self._gone(seen))
            if seen.digest != digest:
                digest, still_since = seen.digest, now
            ready = not seen.working(working) and now - still_since >= SAMPLE_EVERY
            if ready and elapsed <= timeout:
                # the words stood still for two looks already: no second look is needed
                self._keep_out(seen, working, "text", "nothing was sent", SEND_ANSWER, again=False)
                return elapsed
            if elapsed >= timeout:
                raise Refused("the turn was not seen to end within %.0fs: nothing was sent. Send "
                              "again to keep waiting, or pass --now to type into the turn in "
                              "progress (that can interrupt it)" % timeout)
            self.sleep(min(SAMPLE_EVERY, timeout - elapsed))

    def _resumed(self) -> None:
        """After an intervention the agent is expected to work again."""
        self.task.observe(ACTIVE, self.clock())
        self.task.save()

    def keys(self, keys: Sequence[str]) -> Dict[str, Any]:
        self.session.keys(*keys)
        self._resumed()
        self.ledger.append("keys", {"keys": list(keys)})
        return {"keys": " ".join(keys)}

    def choose(self, pattern: str) -> Dict[str, Any]:
        chosen = MenuDriver(self.session, self.sleep).choose(pattern)
        self.ledger.append("choose", {"option": pattern, "chosen": chosen})
        if not chosen:
            raise Refused("no option matching %r is in a dialog at the bottom of the screen: "
                          "nothing was confirmed" % pattern)
        self._resumed()
        return {"chosen": pattern}

    def secret(self, source: str, value: str, enter: bool) -> Dict[str, Any]:
        """Type a secret into the session.  Only its source is ever recorded."""
        self.session.paste(value)
        if enter:
            self.sleep(0.3)
            self.session.keys("Enter")
        self._resumed()
        self.ledger.append("secret", {"source": source, "enter": enter})
        return {"secret": "sent from %s" % source}

    # -- observing -------------------------------------------------------

    def journal_tail(self, lines: int = 5) -> str:
        path = self.task.journal
        if not path.exists():
            return ""
        return self.redactor.redact("\n".join(path.read_text(encoding="utf-8").splitlines()[-lines:]))

    def peek(self, lines: int, history: int, record: bool) -> Dict[str, Any]:
        """Two looks a moment apart: is it working, is a prompt standing, and
        what is on screen?

        ``state`` is about the words only, so a dialog that waits is ``quiet``
        like a finished turn, and ``detected`` lists lesson obstacles, not
        prompts.  The prompt is therefore named by itself, judged as ``watch``
        judges it and as ``send`` and ``dispatch`` do before they type
        (``_standing``): the launch ``--attention`` pattern at the bottom of
        the screen, or else a selection dialog there, unchanged from its line
        down on both looks.
        """
        observer = self._observer()
        first = observer.look()
        self.sleep(LOOK_AGAIN)
        second = observer.look()
        state = UNKNOWN if second.unknown else EXITED if not second.alive else (
            QUIET if second.digest == first.digest else ACTIVE)
        working = self.task.data.get("working", "")
        standing, told = self._standing(second, working)
        if (standing, told) != self._standing(first, working):
            standing = ""
        if standing:
            prompt = ("STANDING from the line \"%s\" down (%s): answer it "
                      "with `choose` or `keys`" % (standing.splitlines()[0].strip(), told))
        elif self.task.data.get("attention", ""):
            prompt = ("none (neither your --attention pattern nor a selection dialog stands at "
                      "the bottom of the screen)")
        else:
            prompt = ("none seen (no selection dialog stands at the bottom of the screen; the "
                      "task was launched without --attention, so no other prompt is looked for)")
        seen = observer.look(history) if history else second
        observed_at = self.clock()
        if state != UNKNOWN:  # a look tmux did not answer is no observation of the session
            self.task.data["last_observation"] = {"at": observed_at, "event": "peek"}
            self.task.observe(state, observed_at)
        self._scan(seen)
        detected = self._record_hits(seen, waiting=state == QUIET)
        self.task.save()
        screen = self.redactor.redact(seen.tail(lines))
        if record:
            self.ledger.append("observation", {"event": "peek", "state": state, "detail": second.detail,
                                               "prompt": bool(standing)}, evidence=screen)
        return {"state": state, "detail": second.detail, "prompt": self.redactor.redact(prompt),
                "detected": detected, "screen": screen, "journal": self.journal_tail()}

    def _watch_sample(self, observation: Observation) -> None:
        self.heartbeat()
        self._scan(observation)

    def watch(self, timeout: float, interval: Optional[float],
              quiet_after: Optional[float], attention: Optional[str] = None,
              until: Optional[Callable[[], str]] = None) -> Dict[str, Any]:
        """Block until the inner agent needs attention; patience scales with machine load.

        ``attention`` replaces the task's pattern for this call only (empty:
        no pattern, so only quiet, exit and timeout wake the supervisor).  It
        is for a screen the launch pattern misreads, such as a session that
        itself supervises and keeps displaying dialogs it reads.  What such a
        call sees says nothing about the prompt last reported under the
        task's own pattern, so that record is left alone.  ``until`` names an
        event of its own to return with (see ``Watcher.watch``).
        """
        _shot, capacity = self.capacity()
        result = Watcher(self._observer(), self.clock, self.sleep).watch(
            timeout=timeout, interval=interval if interval is not None else SAMPLE_EVERY,
            quiet_after=quiet_after if quiet_after is not None else QUIET_AFTER * capacity.stall_factor,
            attention=self.task.data.get("attention", "") if attention is None else attention,
            seen_before=self.task.data.get("reported", "") if attention is None else "",
            identity=self.task.data.get("identity", ""),
            working=self.task.data.get("working", ""), on_sample=self._watch_sample, until=until)
        seen = result.observation
        state = {ATTENTION: QUIET, QUIET: QUIET, EXITED: EXITED}.get(result.event, ACTIVE)
        if result.event != UNKNOWN:  # tmux did not answer: nothing was seen of the session
            if attention is None:
                self.task.data["reported"] = result.prompt
            self.task.data["last_observation"] = {"at": self.clock(), "event": result.event}
            self.task.observe(state, result.still_since, seen=self.clock())
        detected = self._record_hits(seen, waiting=state == QUIET)
        self.task.save()
        screen = self.redactor.redact(seen.tail(25))
        self.ledger.append("observation", {
            "event": result.event, "detail": seen.detail, "waited": round(result.waited, 1),
            "samples": result.samples, "machine": capacity.level}, evidence=screen)
        return {"event": result.event, "detail": seen.detail, "waited": "%.0fs" % result.waited,
                "machine": capacity.level, "machine_reasons": list(capacity.reasons),
                "detected": detected, "screen": screen, "journal": self.journal_tail()}

    # -- review checkpoints -------------------------------------------------

    @property
    def checkpoints(self) -> Checkpoints:
        return Checkpoints(self.task.work_dir, self.clock, self.sleep)

    def _checkpoint(self, number: int = 0) -> Dict[str, Any]:
        """Where a checkpoint stands, for a result: ``number``, or the task's latest."""
        book = self.checkpoints
        latest, journal = book.current(), book.journal()
        if latest is None:
            return {"checkpoint": "(none entered)"}
        shown = book.get(number) if number else latest
        fields = {"checkpoint": shown.line(journal), "note": self.redactor.redact(shown.note),
                  "acknowledgement": self.redactor.redact(shown.acknowledgement(journal))
                  or "(none in the journal)"}
        if latest.number != shown.number:
            fields["latest"] = latest.line(journal)
        return fields

    def checkpoint_status(self) -> Dict[str, Any]:
        book = self.checkpoints
        journal = book.journal()
        return {"checkpoints": [item.line(journal) for item in book.all()] or ["(none entered)"]}

    def checkpoint_watch(self, timeout: float, interval: Optional[float],
                         quiet_after: Optional[float], number: int = 0) -> Dict[str, Any]:
        """Block until a checkpoint needs the supervisor, or the session does.

        It returns ``acknowledged`` when the review of one particular
        checkpoint has been read and acknowledged in the journal, and
        ``entered`` when the inner agent stands at a checkpoint that has no
        review yet (at once, when it already does).  The checkpoint whose
        acknowledgement is awaited is ``number``: the one a delivery was just
        made to, or else the latest one that has a review whose
        acknowledgement was not reported yet.  It is fixed for the whole
        call, and its acknowledgement is looked for first, so an agent that
        acknowledges early (even before this call), or acknowledges and
        enters its next checkpoint at once, is still reported as having
        acknowledged this one.  Each acknowledgement is reported once.

        The session is watched all the while exactly as ``watch`` watches
        it: a prompt (``attention``), an exit and the timeout return as
        themselves, and none of them is a checkpoint reached.  While a review
        awaits its acknowledgement the screen is expected to stand still, so
        ``quiet`` is reported only when none does.
        """
        book = self.checkpoints
        start = book.current()
        reported = int(self.task.data.get("acknowledged") or 0)
        if not number and start is not None and start.decision and start.number > reported:
            number = start.number

        def reached() -> str:
            journal = book.journal()
            if number and book.get(number).state(journal) == ACKNOWLEDGED:
                return ACKNOWLEDGED
            current = book.current()
            return ENTERED if current and current.state(journal) == ENTERED else ""

        result = self.watch(timeout, interval, float("inf") if number else quiet_after,
                            until=reached)
        if result["event"] == ACKNOWLEDGED:
            self.task.data["acknowledged"] = number
            self.task.save()
        result.update(self._checkpoint(number))
        return result

    def checkpoint_deliver(self, decision: str, text: str, timeout: float) -> Dict[str, Any]:
        """Give the checkpoint the inner agent waits at its review, and see it consumed.

        Nothing is typed into the session: the review is a file the agent's
        own wait picks up, so no work can be interrupted, and it is refused
        unless the agent has entered a checkpoint, which is its own statement
        that it is waiting.  A session that has exited gets nothing.  The
        delivery is then followed (``checkpoint_watch``, bound to the
        checkpoint that was delivered to) until the journal acknowledges it;
        anything else that ends the wait is reported as what it is, never as a
        delivery that succeeded.
        """
        seen = self._observer().look()
        if not seen.alive:
            raise Refused("the inner session %s: nothing was delivered. The "
                          "checkpoint and the task's state are still on disk (`checkpoint "
                          "status`); launch the session again, let it wait at the checkpoint, "
                          "then deliver" % self._gone(seen))
        delivered = self.checkpoints.deliver(decision, text)
        self.ledger.append("checkpoint", {"event": DELIVERED, "number": delivered.number,
                                          "decision": decision, "review": delivered.token},
                           evidence=delivered.text)
        result = self.checkpoint_watch(timeout, None, None, number=delivered.number)
        final = self.checkpoints.get(delivered.number)
        if final.consumed_at is not None:
            result["consumed_after"] = "%.1fs" % (final.consumed_at - delivered.delivered_at)
        self.ledger.append("checkpoint", {"event": result["event"], "number": final.number,
                                          "state": final.state(self.checkpoints.journal()),
                                          "review": final.token})
        return result

    def stop(self, outcome: str, *, promotion=None) -> Dict[str, Any]:
        """End the task.  A round still open is closed with the task's outcome,
        while the session can still be read.

        The task is closed only when its session is known to be gone: tmux is
        asked after the kill, and a session that still runs, or a server that
        does not answer, leaves the task open with the refusal on record, so
        `stop` can be run again.  A session that was gone already is no failure.

        A task that is closed already keeps its outcome and its closure time:
        the same outcome again changes nothing and says so, another one is
        refused.  Correcting a recorded outcome is not what a retry does.
        """
        data = self.task.data
        name = data["session"]
        if data["status"] == "closed":
            if data["outcome"] != outcome:
                raise Refused("task %s is already closed as %s (%s): its outcome was not changed "
                              "to %s. A repeated `stop` never rewrites a closure"
                              % (self.task.id, data["outcome"] or "no outcome",
                                 iso(data["closed"]), outcome))
            return {"stopped": name or "(no session)", "outcome": outcome, "avoided": [],
                    "already_closed": iso(data["closed"])}
        avoided = self.finish_round(outcome) if self.task.round_open else []
        if name:
            session = TmuxSession(self.runner, name)
            session.kill()
            # the session, not only its pane (one kept after its command exited is no
            # absence), and in tmux's own words: a probe that failed says nothing
            why = session.lingering()
            if why:
                refusal = Refused("session %s could not be stopped (%s): the task stays open and "
                                  "is still watched. Run `stop` again" % (name, why))
                self._refused("stop", self.clock(), refusal, session=name, outcome=outcome)
                raise refusal
        self.task.close(outcome, self.clock())
        if promotion:
            data["promotion"] = promotion
        self.task.save()
        self.ledger.append("stop", {"session": name, "outcome": outcome})
        return {"stopped": name or "(no session)", "outcome": outcome, "avoided": avoided}

    def record(self, kind: str, data: Dict[str, Any], evidence: Optional[str] = None) -> Dict[str, Any]:
        """Log a supervisor decision or finding that is not an action on the session."""
        return self.ledger.append(kind, data, evidence)
