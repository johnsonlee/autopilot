from tests.support import ADD_DIRECTORY, ASK, BUSY, DONE, IDLE, TRUST, TRUSTED, Case, TmuxSim

from autopilot.doctor import Check, Doctor
from autopilot.playbook import DEPENDENCY_DRIFT, Entry
from autopilot.resources import ResourceProbe
from autopilot.runner import Result
from autopilot.observe import ATTENTION_LINES
from autopilot.supervisor import DIALOG_ONLY, Refused, Supervisor
from autopilot.task import AVOIDED, BLOCKED, INEFFICIENT, Task

APPROVAL = Entry(id="needs-approval", title="Plain commands", tags=["always"], agents=["claude"],
                 applies=r"Ran \d+ shell command", detect="Do you want to proceed", body="b")
RAN = "Ran 2 shell commands\n\u276f \n  esc to interrupt"
COMMAND = ["claude", "--model", "fable", "--dangerously-skip-permissions"]


class SupervisorCase(Case):
    def supervisor(self, screens=(IDLE,), lessons=(), agent="claude", **data):
        if not self.machine_set:
            self.machine()
        self.sim = TmuxSim(self.runner, screens)
        try:
            task = Task.load(self.home, "t1")
        except KeyError:
            task = Task.create(self.home, "Demo", self.clock(), "t1")
            task.data.update(agent=agent, model="fable", effort="medium")
        task.data.update(data)
        task.save()
        probe = ResourceProbe(self.runner, system="Darwin", sleep=self.clock.sleep)
        return Supervisor(task, self.runner, probe, self.clock, self.clock.sleep, lessons)

    def kinds(self, supervisor):
        return [entry["kind"] for entry in supervisor.ledger.entries()]

    @staticmethod
    def carry(supervisor, round_no, *lessons):
        """Record that a round's prompt carried these lessons, as `prompt` does."""
        supervisor.task.apply(round_no, {lesson.id: {"revision": "rev-" + lesson.id, "entry": lesson.dump()}
                                         for lesson in lessons})

    def running(self, screens, lessons=(), **data):
        supervisor = self.supervisor(screens, lessons, session="autopilot-t1", **data)
        self.sim.sessions["autopilot-t1"] = []
        return supervisor

    def prompt(self, supervisor, text="Do the thing\n\n## Policy\n- Keep scope\n\n## Tips\n\n## Acceptance criteria\n- done\n"):
        path = supervisor.task.prompt_path(supervisor.task.round + 1)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path


class LaunchTest(SupervisorCase):
    def test_launch_runs_the_given_command_as_an_isolated_inner_session(self):
        supervisor = self.supervisor(["", "drawing", TRUST, TRUST])
        result = supervisor.launch(COMMAND, unset=["CLAUDECODE", "AI_AGENT", "CLAUDECODE"],
                                   goal_command="/goal", goal_limit=4000, attention="proceed",
                                   working="esc to interrupt")
        self.assertEqual((result["session"], result["state"]), ("autopilot-t1", "ready"))
        self.assertEqual(supervisor.task.data["goal_limit"], 4000)
        self.assertEqual(result["cwd"], str(supervisor.task.work_dir))
        self.assertIn("Yes, I trust this folder", result["screen"])
        command = self.runner.argvs("tmux", "new-session")[0]
        self.assertEqual(command[command.index("-c") + 2],
                         "env -u AI_AGENT -u CLAUDECODE claude --model fable "
                         "--dangerously-skip-permissions")
        self.assertEqual(self.sim.sent, [])
        self.assertEqual(self.kinds(supervisor), ["resources", "launch"])
        data = Task.load(self.home, "t1").data
        self.assertEqual((data["session"], data["goal_command"], data["attention"], data["state"]),
                         ("autopilot-t1", "/goal", "proceed", "quiet"))
        self.assertEqual(data["working"], "esc to interrupt")
        with self.assertRaisesRegex(Refused, "already running"):
            supervisor.launch(COMMAND)

    def test_launch_needs_a_command(self):
        with self.assertRaisesRegex(Refused, "no command to launch"):
            self.supervisor().launch([])

    def test_a_cli_that_dies_or_never_settles_is_reported(self):
        supervisor = self.supervisor(["boom"])
        self.sim.dead = 127
        self.assertEqual(supervisor.launch(["nope"])["state"], "exited (exit code 127)")
        self.sim.sessions.clear()
        self.sim.dead = None
        self.sim.screens = ["frame %s" % ("x" * n) for n in range(60)]
        slow = supervisor.launch(COMMAND, ready_timeout=4)
        self.assertEqual(slow["state"], "ready")

    def test_single_worktree_becomes_the_working_directory(self):
        supervisor = self.supervisor(repos=[{"slug": "o/r", "path": "/w/r", "branch": "b"}])
        self.assertEqual(supervisor.launch(COMMAND)["cwd"], "/w/r")
        self.sim.sessions.clear()
        explicit = self.supervisor(repos=[{"path": "/w/a"}, {"path": "/w/b"}], session="")
        self.assertEqual(explicit.launch(COMMAND)["cwd"], str(explicit.task.work_dir))
        self.sim.sessions.clear()
        self.assertEqual(explicit.launch(COMMAND, cwd="/elsewhere")["cwd"], "/elsewhere")

    def test_a_saturated_machine_defers_the_launch_unless_forced(self):
        supervisor = self.supervisor()
        self.machine(load=40.0)
        with self.assertRaisesRegex(Refused, r"machine is red \(load 40.0 on 16 cores\)"):
            supervisor.launch(COMMAND)
        self.assertEqual(supervisor.ledger.entries()[-1]["data"]["decision"], "defer")
        supervisor.launch(COMMAND, force=True)
        self.assertEqual(supervisor.ledger.entries()[-2]["data"]["decision"], "forced")

    def test_a_strained_machine_admits_only_the_first_session(self):
        """Every autopilot session counts, whichever supervisor started it: a nested
        supervisor runs inside one, so it is never the first."""
        supervisor = self.supervisor()
        self.machine(load=15.0)
        self.sim.sessions["autopilot-other"] = []
        with self.assertRaisesRegex(Refused, r"machine is yellow .* with 1 session\(s\) running"):
            supervisor.launch(COMMAND)
        self.machine(load=1.0, free_pages=900_000)
        with self.assertRaisesRegex(Refused, "no free slot"):
            supervisor.launch(COMMAND)


class RoundTest(SupervisorCase):
    def test_dispatch_types_the_goal_command_and_pastes_the_body(self):
        supervisor = self.running([IDLE, "pasted text", "pasted text", BUSY], goal_command="/goal")
        result = supervisor.dispatch(self.prompt(supervisor), "ENG-1")
        self.assertEqual((result["round"], result["submitted"]), (1, True))
        self.assertEqual(self.sim.sent[0], ["/goal "])
        self.assertEqual(self.sim.sent[1][0], "<paste>")
        self.assertTrue(self.sim.sent[1][1].startswith("Do the thing"))
        self.assertEqual(self.sim.sent[2], ["Enter"])
        entry = supervisor.ledger.entries()[-1]
        self.assertEqual((entry["kind"], entry["data"]["label"], entry["data"]["submitted"]),
                         ("dispatch", "ENG-1", True))
        self.assertIn("Do the thing", (supervisor.task.dir / entry["evidence"]["file"]).read_text())
        self.assertEqual(supervisor.task.data["state"], "active")

    def test_an_oversized_goal_keeps_the_template_when_using_a_file(self):
        """Claude Code rejects a /goal over 4000 characters: nothing would start."""
        supervisor = self.running([IDLE, "pasted text", "pasted text", BUSY], goal_command="/goal", goal_limit=500)
        long_prompt = ("Do the thing\n\n## Policy\n- Keep scope\n\n## Tips\n- " + "x" * 800
                       + "\n\n## Acceptance criteria\n- Verify the output")
        result = supervisor.dispatch(self.prompt(supervisor, long_prompt), "")
        goal_file = supervisor.task.work_dir / "goals" / "round-1.md"
        self.assertEqual((result["submitted"], result["goal"]), (True, str(goal_file)))
        self.assertEqual(goal_file.read_text(), long_prompt + "\n")
        pasted = self.sim.sent[1][1]
        self.assertTrue(pasted.startswith("Do the thing\n"))
        self.assertIn(str(goal_file), pasted)
        self.assertLessEqual(len("/goal ") + len(pasted), 500)
        self.assertEqual([line for line in pasted.splitlines() if line.startswith("## ")],
                         ["## Policy", "## Tips", "## Acceptance criteria"])
        self.assertIn("## Policy\n- Keep scope", pasted)
        self.assertIn("## Acceptance criteria\n- Verify the output", pasted)
        self.assertNotIn("xxxx", pasted)
        entry = supervisor.ledger.entries()[-1]
        self.assertTrue(entry["data"]["goal_file"].endswith("/t1/goals/round-1.md"))  # the ledger redacts paths
        self.assertIn("xxxx", (supervisor.task.dir / entry["evidence"]["file"]).read_text())

    def test_file_backed_goal_can_move_the_objective_to_the_file(self):
        supervisor = self.running([IDLE, "pasted", BUSY], goal_command="/goal", goal_limit=500)
        body = "x" * 600 + "\n## Policy\n- Keep scope\n## Tips\n- Verify\n## Acceptance criteria\n- Done"
        result = supervisor.dispatch(self.prompt(supervisor, body), "")
        pasted = self.sim.sent[1][1]
        self.assertTrue(pasted.startswith("Read the full task brief"))
        self.assertIn(result["goal"], pasted)
        self.assertIn("## Tips\n- Verify", pasted)
        self.assertEqual((supervisor.task.work_dir / "goals" / "round-1.md").read_text(), body + "\n")

    def test_goal_is_refused_when_even_the_outline_exceeds_the_limit(self):
        supervisor = self.running([IDLE], goal_command="/goal", goal_limit=60)
        prompt = self.prompt(supervisor)
        with self.assertRaisesRegex(Refused, "inline Policy and Acceptance criteria cannot fit"):
            supervisor.dispatch(prompt, "")
        self.assertEqual(self.sim.sent, [])
        self.assertEqual(supervisor.task.round, 0)
        self.assertFalse((supervisor.task.work_dir / "goals").exists())
        self.assertEqual(supervisor.ledger.entries()[-1]["kind"], "refused")

    def test_goal_refuses_to_replace_acceptance_criteria_with_a_file_reference(self):
        supervisor = self.running([IDLE], goal_command="/goal", goal_limit=500)
        body = "Goal\n## Policy\n- Keep scope\n## Tips\n## Acceptance criteria\n- " + "x" * 800
        with self.assertRaisesRegex(Refused, "inline Policy and Acceptance criteria cannot fit"):
            supervisor.dispatch(self.prompt(supervisor, body), "")
        self.assertEqual(self.sim.sent, [])
        self.assertEqual(supervisor.task.round, 0)

    def test_goal_command_refuses_missing_reordered_or_empty_sections(self):
        for body in (
            "Only a goal",
            "Goal\n## Acceptance criteria\n- done\n## Policy\n- keep scope",
            "Goal\n## Policy\n- keep scope\n## Acceptance criteria\n- done",
            "Goal\n## Policy\n\n## Tips\n## Acceptance criteria\n- done",
            "## Policy\n- keep scope\n## Tips\n## Acceptance criteria\n- done",
            "Goal\n## Policy\n- keep scope\n## Tips\n## Acceptance criteria",
        ):
            with self.subTest(body=body):
                supervisor = self.running([IDLE], goal_command="/goal", rounds=[])
                with self.assertRaisesRegex(Refused, "invalid goal brief"):
                    supervisor.dispatch(self.prompt(supervisor, body), "")
                self.assertEqual(self.sim.sent, [])
                self.assertEqual(supervisor.task.round, 0)

    def test_a_goal_within_the_limit_or_without_a_goal_command_stays_inline(self):
        supervisor = self.running([IDLE, "pasted text", BUSY], goal_command="/goal", goal_limit=4000)
        result = supervisor.dispatch(self.prompt(supervisor), "")
        self.assertEqual((result["goal"], self.sim.sent[1][1][:12]), ("inline", "Do the thing"))
        self.assertEqual(supervisor.ledger.entries()[-1]["data"]["goal_file"], "")
        plain = self.running(["pasted"], goal_limit=5, rounds=[])
        plain.task.data["goal_command"] = ""
        self.assertEqual(plain.dispatch(self.prompt(plain), "")["goal"], "inline")
        self.assertFalse((plain.task.work_dir / "goals").exists())

    def test_dispatch_without_a_goal_command_sends_a_plain_prompt(self):
        supervisor = self.running(["pasted"])
        result = supervisor.dispatch(self.prompt(supervisor), "")
        self.assertEqual((result["submitted"], self.sim.sent[0][0]), (False, "<paste>"))

    def test_dispatch_needs_a_prompt_and_a_living_session(self):
        supervisor = self.running([IDLE])
        with self.assertRaisesRegex(Refused, "no prompt at"):
            supervisor.dispatch(supervisor.task.prompt_path(1), "")
        path = self.prompt(supervisor)
        self.sim.dead = 1
        with self.assertRaisesRegex(Refused, "is not running"):
            supervisor.dispatch(path, "")

    def test_no_session_no_action(self):
        with self.assertRaisesRegex(Refused, "has no session yet"):
            self.supervisor().send("hi")

    def test_interventions_are_logged_and_mark_the_agent_active(self):
        supervisor = self.running([ASK], state="quiet")
        self.assertEqual(supervisor.choose(r"1\. Yes"), {"chosen": r"1\. Yes"})
        self.assertEqual(Task.load(self.home, "t1").data["state"], "active")
        with self.assertRaisesRegex(Refused, "no option matching 'Nope' is in a dialog at the bottom"):
            supervisor.choose("Nope")
        # the question is on screen, and it is not an option
        with self.assertRaisesRegex(Refused, "nothing was confirmed"):
            supervisor.choose("Do you want to proceed")
        # the dialog is still up on this screen: text goes into it only as a stated answer
        supervisor.send("try the other way", answer=True)
        supervisor.send("draft", enter=False, answer=True)
        supervisor.keys(["Escape"])
        token = "ghp_" + "k" * 36
        supervisor.secret("env:TOKEN", token, enter=True)
        supervisor.secret("env:TOKEN", token, enter=False)
        self.assertEqual(self.kinds(supervisor),
                         ["choose", "choose", "choose", "send", "send", "keys", "secret", "secret"])
        self.assertNotIn(token, supervisor.ledger.path.read_text())
        self.assertEqual(supervisor.ledger.entries()[-1]["data"], {"source": "env:TOKEN", "enter": False})
        self.assertEqual(self.sim.sent[-1], ["<paste>", token])

    def test_peek_tells_working_from_waiting(self):
        supervisor = self.running([BUSY, BUSY + "\nmore"])
        self.assertEqual(supervisor.journal_tail(), "")
        supervisor.task.journal.write_text("a\nb\nmail me at jane@example.com\n")
        peek = supervisor.peek(lines=5, history=0, record=False)
        self.assertEqual((peek["state"], peek["detected"]), ("active", []))
        self.assertEqual(supervisor.task.data["last_observation"], {"at": self.clock(), "event": "peek"})
        self.assertIn("[REDACTED:email]", peek["journal"])
        self.assertEqual(self.kinds(supervisor), [])
        self.assertEqual(supervisor.peek(lines=5, history=100, record=True)["state"], "quiet")
        self.assertEqual(self.kinds(supervisor), ["observation"])
        self.sim.dead = 0
        self.assertEqual(supervisor.peek(5, 0, False)["state"], "exited")

    ATTENTION = r"Do you want to proceed\?|Yes, I trust this folder|Yes, add it"

    def test_peek_names_a_standing_prompt(self):
        """Task n13-devin-cli, at launch: Claude Code's "Adding a new directory" dialog was up,
        the launch named `Yes, add it` in --attention, and `peek` answered `state: quiet` with
        an empty `detected:`.  Both were right and neither is about prompts: the state is
        whether the words moved, `detected` lists lesson obstacles.  Peek never looked for
        the prompt, so now it does, as `watch` does."""
        supervisor = self.running([ADD_DIRECTORY], attention=self.ATTENTION, working="esc to interrupt")
        peek = supervisor.peek(lines=14, history=0, record=True)
        self.assertEqual((peek["state"], peek["detected"]), ("quiet", []))
        self.assertEqual(peek["prompt"], "STANDING from the line \"Yes, add it\" down (your --attention "
                                         "pattern): answer it with `choose` or `keys`")
        self.assertIs(supervisor.ledger.entries()[-1]["data"]["prompt"], True)
        self.sim.screens = [ADD_DIRECTORY, ADD_DIRECTORY.replace(
            " ❯ No, exit\n   Yes, add it", "   No, exit\n ❯ Yes, add it")]
        self.assertEqual(supervisor.choose("Yes, add it"), {"chosen": "Yes, add it"})
        self.assertEqual(self.sim.sent, [["Down"], ["Enter"]])

    def test_peek_says_when_no_prompt_stands_and_when_none_was_looked_for(self):
        none = ("none (neither your --attention pattern nor a selection dialog stands at the bottom "
                "of the screen)")
        # displayed above a CLI that works, and at the bottom of a screen that is still moving
        quoted = self.running(["   Yes, add it\n" + BUSY], attention=self.ATTENTION, working="esc to interrupt")
        self.assertEqual(quoted.peek(5, 0, True)["prompt"], none)
        self.assertIs(quoted.ledger.entries()[-1]["data"]["prompt"], False)
        moving = self.running(["   Yes, add it", "   Yes, add it\nmore"], attention=self.ATTENTION)
        self.assertEqual(moving.peek(5, 0, False)["prompt"], none)
        gone = self.running([ADD_DIRECTORY], attention=self.ATTENTION)
        self.sim.dead = 0
        self.assertEqual(gone.peek(5, 0, False)["prompt"], none)
        # launched without --attention: a selection dialog is still told, by its cursor and options
        unnamed = self.running([ADD_DIRECTORY], attention="")
        self.assertEqual(unnamed.peek(5, 0, False)["prompt"],
                         "STANDING from the line \"❯ No, exit\" down (a selection dialog: a cursor on "
                         "one of several options): answer it with `choose` or `keys`")
        self.sim.screens = ["Overwrite build/? [y/N]"]
        self.assertEqual(unnamed.peek(5, 0, False)["prompt"],
                         "none seen (no selection dialog stands at the bottom of the screen; the task "
                         "was launched without --attention, so no other prompt is looked for)")

    def test_watch_logs_the_wake_up_and_scales_patience_with_load(self):
        supervisor = self.running([BUSY, BUSY + "\nstep", DONE], state="active")
        supervisor.task.start_round("R1", self.clock())
        started = self.clock()
        result = supervisor.watch(timeout=120, interval=None, quiet_after=None)
        self.assertEqual((result["event"], result["machine"]), ("quiet", "green"))
        self.assertIn("Goal achieved", result["screen"])
        mark = supervisor.task.data["marks"][-1]
        self.assertEqual((mark["phase"], mark["at"] - started), ("quiet", 4.0))
        entry = supervisor.ledger.entries()[-1]
        self.assertEqual((entry["kind"], entry["data"]["event"], entry["data"]["waited"]), ("observation", "quiet", 20.0))
        self.machine(load=15.0)
        strained = self.running([BUSY])
        slow = supervisor.watch(timeout=1000, interval=None, quiet_after=None)
        self.assertEqual((slow["machine"], slow["waited"]), ("yellow", "30s"))
        self.assertEqual(strained.watch(timeout=4, interval=2, quiet_after=60)["event"], "timeout")
        self.assertEqual(strained.task.data["state"], "active")

    def test_watch_uses_the_task_attention_pattern_once_per_screen(self):
        supervisor = self.running([BUSY, ASK], attention=r"proceed\?")
        self.assertEqual(supervisor.watch(60, 2, 30)["event"], "attention")
        self.assertEqual(supervisor.task.data["state"], "quiet")
        self.assertEqual(supervisor.watch(60, 2, 10)["event"], "quiet")
        quoting = self.running(["+ quote: Do you want to proceed?\n" + BUSY], attention=r"proceed\?",
                               working="esc to interrupt", reported="")
        self.assertEqual(quoting.watch(60, 2, 10)["event"], "quiet")
        self.assertEqual(quoting.task.data["reported"], "")
        self.sim.dead = 0
        self.assertEqual(supervisor.watch(60, 2, 10)["event"], "exited")
        self.assertEqual(supervisor.task.data["state"], "exited")

    def test_a_round_needs_a_verified_outcome_before_the_next_one_starts(self):
        supervisor = self.running([IDLE, "pasted", BUSY])
        with self.assertRaisesRegex(Refused, "no open round to close"):
            supervisor.finish_round("achieved")
        supervisor.dispatch(self.prompt(supervisor), "R1")
        self.assertTrue(supervisor.task.round_open)
        with self.assertRaisesRegex(Refused, "round 1 has no verified outcome yet"):
            supervisor.dispatch(self.prompt(supervisor), "R2")
        with self.assertRaisesRegex(ValueError, "outcome must be one of"):
            supervisor.finish_round("fine")
        self.assertEqual(supervisor.finish_round("partial", "two of three criteria hold"), [])
        entry = supervisor.ledger.entries()[-1]
        self.assertEqual((entry["kind"], entry["data"]), ("round", {
            "round": 1, "outcome": "partial", "note": "two of three criteria hold", "avoided": []}))
        self.assertFalse(supervisor.task.round_open)
        self.sim.screens = [IDLE, "pasted", BUSY]
        self.assertEqual(supervisor.dispatch(self.prompt(supervisor), "R2")["round"], 2)

    def test_stop_closes_the_task_and_a_round_still_open(self):
        supervisor = self.running([DONE])
        self.assertEqual(supervisor.stop("achieved"), {"stopped": "autopilot-t1", "outcome": "achieved", "avoided": []})
        self.assertEqual((self.sim.sessions, Task.load(self.home, "t1").data["status"]), ({}, "closed"))
        self.assertEqual(self.supervisor(session="", status="open").stop("failed")["stopped"], "(no session)")
        self.sim.sessions["autopilot-t1"] = []
        open_round = self.supervisor(session="autopilot-t1", status="open")
        open_round.task.start_round("R1", self.clock())
        open_round.stop("failed")
        self.assertEqual(open_round.task.data["rounds"][-1]["outcome"], "failed")
        self.assertEqual(self.kinds(open_round)[-2:], ["round", "stop"])
        detached = self.supervisor(session="", status="open")
        detached.task.start_round("R2", self.clock())
        self.assertEqual(detached.stop("partial")["avoided"], [])


class SendTest(SupervisorCase):
    """Guidance must not cost the agent its work in progress (task d1-self-update,
    obstacle send-interrupts-work: the screen showed "Interrupted · What should
    Claude do instead?" and the running commands were dropped, twice)."""

    SILENT = "⏺ Running tests\n  ⎿  $ make check (1s)\n❯ \n  esc to interrupt"
    GUIDANCE = "use the cache"

    def looks_before_typing(self):
        """How many times the screen was read before anything was typed into the session."""
        calls = [argv for argv, _ in self.runner.calls]
        typed = [index for index, argv in enumerate(calls)
                 if argv[:2] in (["tmux", "load-buffer"], ["tmux", "send-keys"])]
        first = typed[0] if typed else len(calls)
        return sum(1 for argv in calls[:first] if argv[:2] == ["tmux", "capture-pane"])

    def turn(self):
        """A tool call that prints nothing for 20 seconds, output that resumes, then the prompt."""
        return [self.SILENT] * 10 +[self.SILENT + "\nstep %s" % ("x" * n) for n in range(1, 6)] + [IDLE]

    def test_guidance_waits_for_a_silent_tool_call_to_end(self):
        supervisor = self.running(self.turn(), working="esc to interrupt", state="active")
        result = supervisor.send(self.GUIDANCE)
        self.assertEqual(result, {"sent": len(self.GUIDANCE), "waited": "32s", "looked_for": DIALOG_ONLY})
        # 15 looks at the turn in progress, then the ready screen twice: nothing typed before that
        self.assertEqual(self.looks_before_typing(), 17)
        self.assertEqual(self.sim.sent, [["<paste>", self.GUIDANCE], ["Enter"]])
        entry = supervisor.ledger.entries()[-1]
        self.assertEqual((entry["kind"], entry["data"]), ("send", {
            "text": self.GUIDANCE, "enter": True, "now": False, "answer": False, "waited": 32.0}))

    def test_stillness_alone_is_not_readiness(self):
        """A reviewer's case: `Running tests 1s / esc to interrupt` does not change for
        minutes, so a quiet screen proves nothing while the working text stands."""
        supervisor = self.running([self.SILENT], working="esc to interrupt")
        with self.assertRaisesRegex(Refused, r"not seen to end within 120s: nothing was sent.*--now"):
            supervisor.send(self.GUIDANCE, timeout=120)
        self.assertEqual((self.sim.sent, self.kinds(supervisor)), ([], ["refused"]))

    def test_a_refused_send_is_on_record_and_not_as_sent(self):
        """A day of supervising twelve tasks: every `send` refused because the turn was not
        seen to end left no trace, so the ledger could not show that the session was busy."""
        supervisor = self.running([self.SILENT], working="esc to interrupt", state="quiet")
        with self.assertRaises(Refused) as refused:
            supervisor.send(self.GUIDANCE, timeout=120)
        entry = supervisor.ledger.entries()[-1]
        self.assertEqual((entry["kind"], entry["data"]), ("refused", {
            "action": "send", "text": self.GUIDANCE, "reason": str(refused.exception), "waited": 120.0}))
        self.assertIn("the turn was not seen to end within 120s", entry["data"]["reason"])
        self.assertEqual((self.sim.sent, self.kinds(supervisor)), ([], ["refused"]))
        self.assertEqual(Task.load(self.home, "t1").data["state"], "quiet")  # nothing resumed
        # nothing to say is no observation of the session: it leaves no entry
        with self.assertRaisesRegex(Refused, "nothing to send"):
            supervisor.send("  ")
        self.assertEqual(self.kinds(supervisor), ["refused"])

    def test_an_expired_timeout_never_authorizes_typing(self):
        """A reviewer's case: a ready-looking screen and a timeout shorter than the two
        looks readiness takes.  The deadline comes first, and no sleep runs past it."""
        supervisor = self.running([IDLE], working="busy")
        started = self.clock()
        with self.assertRaisesRegex(Refused, "not seen to end within 1s: nothing was sent"):
            supervisor.send(self.GUIDANCE, timeout=1)
        self.assertEqual((self.sim.sent, self.kinds(supervisor), self.clock() - started), ([], ["refused"], 1))
        with self.assertRaisesRegex(Refused, "not seen to end within 0s"):
            supervisor.send(self.GUIDANCE, timeout=0)
        self.assertEqual(self.sim.sent, [])
        self.assertEqual(supervisor.send(self.GUIDANCE, timeout=2)["waited"], "2s")

    def test_silent_work_under_a_cli_with_no_working_text_named_is_not_typed_into(self):
        """A reviewer's case: the Codex recipe names no working text.  A screen that says
        `Running tests / esc to interrupt` and never changes is quiet, and quiet proves
        nothing, so nothing is typed: the refusal says what to configure."""
        supervisor = self.running([self.SILENT])
        with self.assertRaisesRegex(Refused, r"names no text its CLI shows only while it works.*"
                                             r"nothing was sent\. Pass --working .*or --now"):
            supervisor.send(self.GUIDANCE, timeout=600)
        # one look, for a prompt: that refusal would come first, and it names the prompt
        self.assertEqual((self.sim.sent, self.kinds(supervisor), self.looks_before_typing()), ([], ["refused"], 1))
        self.assertEqual(supervisor.ledger.entries()[-1]["data"]["waited"], 0.0)
        # named for this one call, the same screen is a turn in progress, and its end is seen
        with self.assertRaisesRegex(Refused, "not seen to end within 60s"):
            supervisor.send(self.GUIDANCE, timeout=60, working="esc to interrupt")
        self.assertEqual(self.sim.sent, [])
        self.sim.screens = self.turn()
        self.assertEqual(supervisor.send(self.GUIDANCE, working="esc to interrupt")["waited"], "32s")
        self.assertEqual(self.sim.sent, [["<paste>", self.GUIDANCE], ["Enter"]])

    def test_an_exit_is_not_readiness(self):
        supervisor = self.running([IDLE], working="esc to interrupt")
        self.sim.dead = 1
        with self.assertRaisesRegex(Refused, r"has exited \(exit code 1\): nothing was sent"):
            supervisor.send(self.GUIDANCE)
        self.assertEqual((self.sim.sent, self.kinds(supervisor)), ([], ["refused"]))
        self.assertRegex(supervisor.ledger.entries()[-1]["data"]["reason"], "^the inner session has exited")

    def test_text_is_not_typed_into_a_prompt_that_stands(self):
        supervisor = self.running([ASK], attention=r"proceed\?", working="esc to interrupt")
        with self.assertRaisesRegex(Refused, "a prompt stands on the screen.*nothing was sent"):
            supervisor.send(self.GUIDANCE)
        self.assertEqual((self.sim.sent, self.kinds(supervisor)), ([], ["refused"]))
        self.assertRegex(supervisor.ledger.entries()[-1]["data"]["reason"], "^a prompt stands on the screen")

    def test_now_is_the_explicit_path_that_does_not_wait(self):
        supervisor = self.running([self.SILENT], working="esc to interrupt")
        started = self.clock()
        self.assertEqual(supervisor.send("stop: wrong branch", now=True),
                         {"sent": 18, "waited": "0s", "looked_for": DIALOG_ONLY})
        # one look, for a prompt, and no wait: only the pause between the paste and Enter passed
        self.assertEqual((self.looks_before_typing(), self.clock() - started), (1, 0.5))
        self.assertEqual(self.sim.sent, [["<paste>", "stop: wrong branch"], ["Enter"]])
        self.assertTrue(supervisor.ledger.entries()[-1]["data"]["now"])
        with self.assertRaisesRegex(Refused, "nothing to send"):
            supervisor.send(" \n", now=True)


class SendGuardTest(SupervisorCase):
    """Text meant for the agent is never typed into a prompt that waits for a choice.

    Task n15-release-wait, 2026-12-03, obstacle send-into-dialog: an approval dialog was up
    with the cursor on `1. Yes`, the supervisor ran `send --file <guidance> --now` without
    looking, and the Enter after the paste confirmed the option.  A command nobody had judged
    was approved, the guidance never reached the agent, `send` printed `sent: 450, waited: 0s`
    and the ledger holds a `send` entry for it."""

    GUIDANCE = "wait for the release pull request, do not open another"
    ATTENTION = r"Do you want to proceed\?"
    # the dialog as Claude Code drew it: the tool call above, the question, three options, a hint
    DIALOG = ("⏺ Bash(gh pr list --state open)\n"
              "─────────────────────────\n"
              " Bash command\n"
              "   gh pr list --state open\n"
              " Do you want to proceed?\n"
              " ❯ 1. Yes\n"
              "   2. Yes, and don't ask again for gh pr list commands\n"
              "   3. No, and tell Claude what to do differently (esc)")
    NAMED = (r"^a prompt stands on the screen \(from the line \"Do you want to proceed\?\" down: "
             r"your --attention pattern\), so the text would be typed into it: nothing was sent\. "
             r"Answer it first \(`choose`, `keys`\); .* pass --answer$")
    DRAWN = (r"^a prompt stands on the screen \(from the line \"❯ 1\. Yes\" down: a selection dialog: "
             r"a cursor on one of several options\), so the text would be typed into it: nothing "
             r"was sent\. Answer it first \(`choose`, `keys`\); .* pass --answer$")

    def typed(self):
        """Every key and every paste the session received, and every buffer loaded for one."""
        loaded = [argv for argv, _ in self.runner.calls if argv[:2] == ["tmux", "load-buffer"]]
        return self.sim.sent + loaded

    def refused(self, supervisor, reason, **how):
        """`send` is refused for ``reason``, nothing reached the session, the ledger says so."""
        before, typed = len(supervisor.ledger.entries()), self.typed()
        with self.assertRaisesRegex(Refused, reason) as refusal:
            supervisor.send(self.GUIDANCE, **how)
        self.assertEqual(self.typed()[len(typed):], [], how)
        entries = supervisor.ledger.entries()[before:]
        self.assertEqual([entry["kind"] for entry in entries], ["refused"], how)
        data = entries[0]["data"]
        self.assertEqual((data["action"], data["text"], data["reason"]),
                         ("send", self.GUIDANCE, str(refusal.exception)), how)
        return data

    def test_send_types_nothing_into_a_standing_prompt_with_or_without_now(self):
        supervisor = self.running([self.DIALOG], attention=self.ATTENTION, working="esc to interrupt",
                                  state="quiet")
        self.assertEqual(self.refused(supervisor, self.NAMED, now=True)["waited"], 1.5)  # the second look
        self.assertEqual(self.refused(supervisor, self.NAMED)["waited"], 2.0)  # two looks of the turn's end
        # every key counts, not only Enter: a dialog can act on a character
        self.refused(supervisor, self.NAMED, now=True, enter=False)
        self.refused(supervisor, self.NAMED, enter=False)
        self.assertNotIn("send", self.kinds(supervisor))
        self.assertEqual(Task.load(self.home, "t1").data["state"], "quiet")  # nothing resumed

    def test_a_task_launched_without_an_attention_pattern_is_guarded_against_a_selection_dialog(self):
        """No pattern is needed to tell a cursor on one of several options, which is the
        prompt whose selected option Enter confirms."""
        for screen in (self.DIALOG, ASK, TRUST, ADD_DIRECTORY, "› 1. Update\n  2. Skip"):
            supervisor = self.running([screen], working="esc to interrupt")
            self.refused(supervisor, "a selection dialog: a cursor on one of several options", now=True)
            self.refused(supervisor, "a selection dialog: a cursor on one of several options")
        self.refused(self.running([self.DIALOG], working="esc to interrupt"), self.DRAWN, now=True)
        # no working text named either: the refusal is about the prompt, not about the option
        unnamed = self.running([self.DIALOG])
        self.refused(unnamed, self.DRAWN)
        self.refused(unnamed, self.DRAWN, working="")

    def test_what_is_not_seen_is_said_and_typed_into(self):
        """Detection is not universal: a question that neither the pattern names nor a cursor
        marks is text like any other.  `send` says what it looked for instead of claiming more."""
        asking = "Overwrite build/? [y/N]"
        blind = self.running([asking], working="esc to interrupt")
        self.assertEqual(blind.send(self.GUIDANCE, now=True)["looked_for"], DIALOG_ONLY)
        self.assertEqual(blind.send(self.GUIDANCE)["looked_for"], DIALOG_ONLY)
        named = self.running([asking], working="esc to interrupt", attention=r"\[y/N\]")
        self.refused(named, r"from the line \"Overwrite build/\? \[y/N\]\" down: your --attention pattern",
                     now=True)
        self.sim.screens = [IDLE]
        self.assertEqual(named.send(self.GUIDANCE, now=True), {"sent": len(self.GUIDANCE), "waited": "0s"})

    def test_text_that_only_quotes_a_prompt_does_not_stop_guidance(self):
        """A journal line, a diff and an earlier answer are displayed, not asked."""
        quote = ("⏺ Update(JOURNAL.md)\n"
                 "  ⎿  + OBSTACLE: the session asked `Do you want to proceed?` and I chose\n"
                 "     + ❯ 1. Yes\n"
                 "     +   2. No\n")
        filler = "".join("⏺ step %d\n" % number for number in range(ATTENTION_LINES))
        earlier = " Do you want to proceed?\n ❯ 1. Yes\n   2. No\n⏺ Approved: 1. Yes\n"
        working = "✻ Churning… (12s)\n─────\n❯ \n─────\n  ⏵⏵ bypass permissions on · esc to interrupt"
        idle = "─────\n❯ \n─────\n  ⏵⏵ bypass permissions on (shift+tab to cycle)"
        for shown in (quote + filler + working,   # above the bottom, the agent working
                      quote + working,            # at the bottom, above the working footer
                      earlier + filler + idle,    # an earlier answer, the turn ended
                      quote + filler + idle):
            supervisor = self.running([shown], attention=self.ATTENTION, working="esc to interrupt")
            supervisor.send(self.GUIDANCE, now=True)
            self.assertEqual(self.sim.sent, [["<paste>", self.GUIDANCE], ["Enter"]], shown)
            self.assertEqual(self.kinds(supervisor)[-1], "send")
        for shown in (earlier + filler + idle, quote + filler + idle):
            supervisor = self.running([shown], attention=self.ATTENTION, working="esc to interrupt")
            self.assertEqual(supervisor.send(self.GUIDANCE)["waited"], "2s")
            self.assertEqual(self.sim.sent, [["<paste>", self.GUIDANCE], ["Enter"]], shown)

    def test_a_quote_that_passes_by_does_not_stop_guidance_that_cannot_wait(self):
        """No working text is named, so the first look reads a quoted dialog at the bottom as
        a prompt.  On the second look output has pushed it up and no prompt is found."""
        quoted = "+ ❯ 1. Yes\n+   2. No\nRunning tests"
        output = "".join("\nstep %d" % number for number in range(ATTENTION_LINES))
        supervisor = self.running([quoted, quoted + output], attention=r"1\. Yes")
        self.assertEqual(supervisor.send(self.GUIDANCE, now=True)["waited"], "0s")
        self.assertEqual(self.sim.sent, [["<paste>", self.GUIDANCE], ["Enter"]])
        # still at the bottom on the second look, moved or not: held to be a prompt
        for screens in ([quoted], [quoted, quoted + "\nstep 2"]):
            still = self.running(screens, attention=r"1\. Yes")
            self.refused(still, r"from the line \"\+ ❯ 1\. Yes\" down: your --attention pattern", now=True)

    def test_a_prompt_that_changed_between_the_two_looks_is_still_a_prompt(self):
        """A second reviewer's case: the first look saw one recognised prompt and the second
        another, and comparing the two for equality let the text through.  Another question,
        or the same one with the cursor on another option, is no safer a place for text."""
        other = self.DIALOG.replace("gh pr list --state open", "rm -rf build")
        moved = self.DIALOG.replace(" ❯ 1. Yes\n   2. Yes", "   1. Yes\n ❯ 2. Yes")
        for second, line in ((other, "Do you want to proceed\\?"), (moved, "Do you want to proceed\\?")):
            self.assertNotEqual(second, self.DIALOG)
            named = self.running([self.DIALOG, second], attention=self.ATTENTION, working="esc to interrupt")
            self.refused(named, r"from the line \"%s\" down: your --attention pattern" % line, now=True)
            self.sim.screens = [self.DIALOG, second]
            self.refused(named, self.NAMED, now=True, enter=False)
        for second, line in ((other, r"❯ 1\. Yes"), (moved, r"1\. Yes"), (ASK, r"❯ 1\. Yes")):
            drawn = self.running([self.DIALOG, second], attention="", working="esc to interrupt")
            self.refused(drawn, r"from the line \"%s\" down: a selection dialog" % line, now=True)
            # no working text: the same guard, without --now
            unnamed = self.running([self.DIALOG, second], attention="", working="")
            self.refused(unnamed, r"from the line \"%s\" down: a selection dialog" % line)
        # told by the pattern on one look and as a dialog on the other: a prompt on both
        mixed = self.running([self.DIALOG, TRUST], attention=self.ATTENTION)
        self.refused(mixed, r"from the line \"❯ No, exit\" down: a selection dialog", now=True)

    def test_an_input_line_with_a_draft_or_a_placeholder_is_not_a_dialog(self):
        """A cursor with text beside it is also what a CLI's own input line looks like: Claude
        Code's `Press up to edit queued messages` (task n2-attention), a draft typed without
        Enter, of one line or several.  The box they stand in is drawn between two rules."""
        queued = ("❯ Supervisor: use the cache.\n  ⎿  Queued · ctrl+x ctrl+s to send now\n"
                  "✶ Julienning… (3m 17s)\n─────\n❯ Press up to edit queued messages\n─────\n"
                  "  ⏵⏵ bypass permissions on (shift+tab to cycle) · esc to interrupt")
        draft = "─────\n❯ use the\n─────\n  ⏵⏵ bypass permissions on (shift+tab to cycle)"
        long_draft = draft.replace("use the", "Explain this function\n  and add tests\n  please")
        for screen in (queued, draft, long_draft):
            supervisor = self.running([screen], working="esc to interrupt")
            supervisor.send(self.GUIDANCE, now=True)
            self.assertEqual(self.sim.sent, [["<paste>", self.GUIDANCE], ["Enter"]], screen)
            self.sim.sent.clear()
            self.assertEqual(supervisor.send(self.GUIDANCE, working="no such text")["waited"], "2s")
            self.assertEqual(self.sim.sent, [["<paste>", self.GUIDANCE], ["Enter"]], screen)
        # the same lines with no frame are laid out as an unnumbered dialog is: the safe side
        for ambiguous in ("❯ Explain this function\n  and add tests\n  please",
                          "❯ Press up to edit queued messages\n  ⏵⏵ bypass permissions on"):
            self.refused(self.running([ambiguous], working="esc to interrupt"), self.UNFRAMED, now=True)

    UNFRAMED = r"a selection dialog: a cursor on one of several options\), .* pass --answer$"

    def test_a_deliberate_answer_is_typed_into_the_prompt_and_recorded_as_one(self):
        """After `3. No, and tell Claude what to do differently` the dialog takes free text."""
        supervisor = self.running([self.DIALOG], attention=self.ATTENTION, working="esc to interrupt")
        result = supervisor.send("list only the open ones", answer=True)
        self.assertEqual(result, {"sent": 23, "waited": "0s"})
        self.assertEqual(self.sim.sent, [["<paste>", "list only the open ones"], ["Enter"]])
        self.assertEqual(self.runner.argvs("tmux", "capture-pane"), [])  # stated, not looked for
        self.assertEqual(supervisor.ledger.entries()[-1]["data"], {
            "text": "list only the open ones", "enter": True, "now": False, "answer": True, "waited": 0.0})
        supervisor.send("y", answer=True, now=True, enter=False)
        self.assertEqual(self.sim.sent[2:], [["<paste>", "y"]])

    def test_now_into_a_session_that_has_exited_is_refused(self):
        supervisor = self.running([IDLE], working="esc to interrupt")
        self.sim.dead = 1
        self.refused(supervisor, r"^the inner session has exited \(exit code 1\): nothing was sent$", now=True)

    def test_a_secret_on_screen_is_not_repeated_in_the_refusal(self):
        token = "ghp_" + "k" * 36
        supervisor = self.running(["Use %s?\n❯ 1. Yes\n  2. No" % token], attention=r"Use \S+\?")
        data = self.refused(supervisor, r"from the line \"Use \[REDACTED:[^\]]+\]\?\" down", now=True)
        self.assertNotIn(token, data["reason"])


class DispatchGuardTest(SupervisorCase):
    """`dispatch` types the goal command, pastes the goal and presses Enter: the same keys."""

    def test_dispatch_types_nothing_into_a_standing_prompt_and_starts_no_round(self):
        for screen, told in ((TRUST, "a selection dialog: a cursor on one of several options"),
                             (ASK, "your --attention pattern")):
            supervisor = self.running([screen], goal_command="/goal", attention=r"proceed\?", rounds=[])
            path = self.prompt(supervisor)
            with self.assertRaisesRegex(Refused, r"%s\), so the goal would be typed into it: nothing was "
                                                 r"typed and no round was started\. Answer it first "
                                                 r"\(`choose`, `keys`\); .* pass --no-guard$" % told) as refusal:
                supervisor.dispatch(path, "R1")
            self.assertEqual((self.sim.sent, self.runner.argvs("tmux", "load-buffer")), ([], []))
            self.assertFalse(supervisor.task.round_open)
            entry = supervisor.ledger.entries()[-1]
            self.assertEqual((entry["kind"], entry["data"]), ("refused", {
                "action": "dispatch", "prompt": entry["data"]["prompt"], "reason": str(refusal.exception),
                "waited": 1.5}))
            self.assertNotIn("dispatch", self.kinds(supervisor))

    def test_dispatch_after_the_dialog_is_answered_and_past_text_that_is_only_displayed(self):
        supervisor = self.running([TRUST], goal_command="/goal")
        path = self.prompt(supervisor)
        with self.assertRaises(Refused):
            supervisor.dispatch(path, "R1")
        self.sim.screens = [IDLE, "pasted text", "pasted text", BUSY]
        self.assertTrue(supervisor.dispatch(path, "R1")["submitted"])
        self.assertEqual(self.sim.sent[0], ["/goal "])
        # the last round's closing lines quote the question, and stay: the supervisor looked
        quoting = "⏺ The inner session asked:\n     Do you want to proceed?\n" + IDLE
        displayed = self.running([quoting], attention=r"proceed\?", rounds=[])
        with self.assertRaisesRegex(Refused, "your --attention pattern"):
            displayed.dispatch(path, "R2")
        self.assertEqual(self.sim.sent, [])
        self.assertEqual(displayed.dispatch(path, "R2", guard=False)["round"], 1)
        self.assertEqual([sent[0] for sent in self.sim.sent], ["/goal ", "<paste>", "Enter"])

    def test_dispatch_is_kept_out_by_a_prompt_that_changed_between_the_two_looks(self):
        supervisor = self.running([TRUST, TRUSTED], goal_command="/goal")
        with self.assertRaisesRegex(Refused, r"from the line \"No, exit\" down: a selection dialog"):
            supervisor.dispatch(self.prompt(supervisor), "R1")
        self.assertEqual((self.sim.sent, self.kinds(supervisor)), ([], ["refused"]))
        # gone on the second look: it was passing by
        self.sim.screens = [TRUST, IDLE, "pasted text", "pasted text", BUSY]
        self.assertTrue(supervisor.dispatch(self.prompt(supervisor), "R1")["submitted"])


class NestedSupervisorWatchTest(SupervisorCase):
    """A session that supervises displays dialogs it only reads (task d1-self-update:
    four `attention` wake-ups in a row with `waited: 0s`; task n2-attention: six)."""

    RECIPE = r"Do you want to proceed\?|Yes, I trust this folder|Yes, add it"
    REPORT = ("⏺ The inner session is waiting at its approval prompt:\n"
              "     Do you want to proceed?\n"
              "  I approved it with `autopilot choose`.\n" + IDLE)

    def test_one_call_can_replace_or_mute_the_attention_pattern(self):
        supervisor = self.running([self.REPORT], attention=self.RECIPE, working="esc to interrupt")
        muted = supervisor.watch(60, 2, 10, attention="")
        self.assertEqual((muted["event"], supervisor.task.data.get("reported", "")), ("quiet", ""))
        anchored = supervisor.watch(60, 2, 10, attention=r"(?m)^ ?Do you want to proceed\?$")
        self.assertEqual(anchored["event"], "quiet")
        # the launch pattern still reads the quoted question as a prompt, once
        self.assertEqual(supervisor.watch(60, 2, 10)["event"], "attention")
        reported = supervisor.task.data["reported"]
        self.assertTrue(reported)
        self.assertEqual(supervisor.watch(60, 2, 10, attention="")["event"], "quiet")
        self.assertEqual(supervisor.task.data["reported"], reported)
        self.sim.screens = [ASK]
        self.assertEqual(supervisor.watch(60, 2, 10, attention=r"(?m)^ ?Do you want to proceed\?$")["event"],
                         "attention")


class SelfVerifyingLessonTest(SupervisorCase):
    def test_locked_install_success_cannot_become_a_hit_in_a_frozen_round(self):
        legacy = Entry(id="acceptance-dependency-drift", title="Locked inputs", tags=["always"],
                       detect=r"Updating .*|resolving dependencies|lockfile.*changed|Package\.resolved",
                       applies="lockfile", body="Check locked inputs.")
        report = "Passed bun install --frozen-lockfile, bun test. No need to rerun unless changed."
        supervisor = self.running([report])
        supervisor.task.start_round("R1", self.clock())
        self.carry(supervisor, 1, legacy)
        self.assertEqual(supervisor.peek(5, 0, False)["detected"], [])
        self.assertIsNone(supervisor.task.obstacles.get(legacy.id))
        self.sim.screens = ["error: lockfile had changes, but lockfile is frozen"]
        self.assertEqual(supervisor.peek(5, 0, False)["detected"], [legacy.id])
        self.assertEqual(supervisor.task.applied(1)[legacy.id]["entry"], legacy.dump())

    def test_drift_requires_explicit_evidence_on_one_line(self):
        legacy = r"Updating .*|resolving dependencies|lockfile.*changed|Package\.resolved"
        key = "acceptance-dependency-drift"
        for pattern in (legacy, DEPENDENCY_DRIFT):
            rule = Entry(id=key, title="Locked inputs", tags=["always"], detect=pattern, body="Check inputs.")
            self.assertEqual(rule.problems(), [])
            self.assertEqual(Entry.parse(rule.dump()), rule)
            for text in ("Updating index", "resolving dependencies", "frontend/Package.resolved",
                         "no lockfile changed", "lockfile changed?", "lockfile\nchanged",
                         "bun install --frozen-lockfile passed. No need to rerun unless changed."):
                self.assertFalse(rule.detects(text), text)
            for text in ("lockfile changed during validation", "Package.resolved was modified.",
                         "cargo build\nerror: the lock file /repo/Cargo.lock needs to be updated but --locked was passed",
                         "error: cannot update the lock file /repo/Cargo.lock because --locked was passed",
                         "error: lockfile had changes, but lockfile is frozen", " ERR_PNPM_OUTDATED_LOCKFILE "):
                self.assertTrue(rule.detects(text), text)
        self.assertTrue(Entry(key, "Custom", detect="my own rule").detects("my own rule"))
        self.assertTrue(Entry("updates", "Other", detect=legacy).detects("Updating index"))

    def test_a_script_needs_evidence_of_use_even_when_its_situation_was_seen(self):
        tool = Entry(id="check", title="Check", tags=["always"], kind="script",
                     script="scripts/check.py", body="Check it.", detect="error", applies="Ran")
        supervisor = self.running([RAN], [tool])
        supervisor.task.start_round("R1", self.clock())
        self.carry(supervisor, 1, tool)
        self.assertEqual(supervisor.finish_round("achieved"), [])
        self.assertEqual(supervisor.task.applicable(1), ["check"])
        self.assertIsNone(supervisor.task.obstacles.get("check"))

    def test_a_visible_obstacle_is_recorded_once_per_round(self):
        supervisor = self.running([ASK], [APPROVAL], state="active")
        self.assertEqual(supervisor.peek(5, 0, False)["detected"], [])
        supervisor.task.start_round("R1", self.clock())
        self.assertEqual(supervisor.watch(60, 2, 10)["detected"], ["needs-approval"])
        self.assertEqual(supervisor.peek(5, 0, False)["detected"], [])
        sightings = supervisor.task.obstacles.get("needs-approval")["sightings"]
        self.assertEqual([(s["status"], s["by"]) for s in sightings], [(BLOCKED, "detector")])
        self.sim.screens = ["Do you want to proceed", "Do you want to proceed\nnew text"]
        supervisor.task.start_round("R2", self.clock())
        self.assertEqual(supervisor.peek(5, 0, False)["detected"], ["needs-approval"])
        self.assertEqual(supervisor.task.obstacles.get("needs-approval")["sightings"][-1]["status"], INEFFICIENT)

    def test_an_avoidance_needs_the_situation_observed_and_the_obstacle_absent(self):
        other_cli = Entry(id="codex-only", title="x", tags=["always"], agents=["codex"], detect="x", body="b")
        undetectable = Entry(id="manual", title="x", tags=["always"], body="b")
        unapplied = Entry(id="unapplied", title="x", tags=["always"], applies="Ran", detect="never", body="b")
        supervisor = self.running([IDLE, "pasted", BUSY], [APPROVAL, other_cli, undetectable, unapplied])
        self.assertEqual([lesson.id for lesson in supervisor.lessons], ["needs-approval", "manual", "unapplied"])
        self.carry(supervisor, 1, APPROVAL, undetectable)
        supervisor.dispatch(self.prompt(supervisor), "R1")
        self.sim.screens = [RAN, RAN + "\nmore", DONE]
        supervisor.watch(60, 2, 4)
        self.assertEqual(supervisor.task.applicable(1), ["needs-approval", "unapplied"])
        self.assertEqual(supervisor.finish_round("achieved"), ["needs-approval"])
        item = supervisor.task.obstacles.get("needs-approval")
        self.assertEqual([(s["round"], s["status"], s["by"], s["revision"]) for s in item["sightings"]],
                         [(1, AVOIDED, "detector", "rev-needs-approval")])
        self.assertIsNone(supervisor.task.obstacles.get("unapplied"))
        self.assertIsNone(supervisor.task.obstacles.get("manual"))
        self.assertEqual(supervisor.ledger.entries()[-2]["data"]["revision"], "rev-needs-approval")

    def test_a_round_in_which_the_situation_never_showed_proves_nothing(self):
        supervisor = self.running([IDLE, "pasted", BUSY], [APPROVAL])
        self.carry(supervisor, 1, APPROVAL)
        supervisor.dispatch(self.prompt(supervisor), "R1")
        self.sim.screens = [BUSY, DONE]
        supervisor.watch(60, 2, 4)
        self.assertEqual(supervisor.stop("achieved")["avoided"], [])
        self.assertIsNone(supervisor.task.obstacles.get("needs-approval"))

    def test_only_a_round_verified_as_achieved_can_be_an_avoidance(self):
        for outcome in ("failed", "partial"):
            supervisor = self.running([RAN], [APPROVAL], rounds=[], marks=[], obstacles=[])
            supervisor.task.start_round("R1", self.clock())
            self.carry(supervisor, 1, APPROVAL)
            supervisor.peek(5, 0, False)
            self.assertEqual(supervisor.task.applicable(1), ["needs-approval"])
            self.assertEqual(supervisor.finish_round(outcome), [], outcome)
            self.assertEqual(supervisor.task.data["obstacles"], [], outcome)

    def test_starting_a_retry_does_not_turn_the_failed_round_into_an_avoidance(self):
        supervisor = self.running([RAN], [APPROVAL])
        supervisor.task.start_round("R1", self.clock())
        self.carry(supervisor, 1, APPROVAL)
        supervisor.peek(5, 0, False)
        self.sim.screens = [ASK]
        with self.assertRaisesRegex(Refused, "no verified outcome yet"):
            supervisor.dispatch(self.prompt(supervisor), "retry")
        self.assertIsNone(supervisor.task.obstacles.get("needs-approval"))
        self.assertEqual(supervisor.finish_round("failed"), [])
        sightings = supervisor.task.obstacles.get("needs-approval")["sightings"]
        self.assertEqual([(s["status"], s["round"]) for s in sightings], [(BLOCKED, 1)])

    def test_the_final_screen_is_scanned_before_the_round_closes(self):
        supervisor = self.running([RAN], [APPROVAL])
        supervisor.task.start_round("R1", self.clock())
        self.carry(supervisor, 1, APPROVAL)
        supervisor.peek(5, 0, False)
        self.sim.screens = [ASK]
        self.assertEqual(supervisor.finish_round("achieved"), [])
        sightings = supervisor.task.obstacles.get("needs-approval")["sightings"]
        self.assertEqual([s["status"] for s in sightings], [BLOCKED])

    def test_an_obstacle_that_flashed_between_wake_ups_is_still_a_hit(self):
        supervisor = self.running([RAN, ASK, RAN + "\nafter", DONE], [APPROVAL])
        supervisor.task.start_round("R1", self.clock())
        self.carry(supervisor, 1, APPROVAL)
        result = supervisor.watch(60, 2, 4)
        self.assertEqual((result["event"], result["detected"]), ("quiet", ["needs-approval"]))
        sightings = supervisor.task.obstacles.get("needs-approval")["sightings"]
        self.assertEqual([(s["status"], s["revision"]) for s in sightings], [(INEFFICIENT, "rev-needs-approval")])
        self.assertEqual(supervisor.stop("achieved")["avoided"], [])
        self.assertEqual(supervisor.stop("achieved")["avoided"], [])

    def test_a_lesson_edited_mid_round_does_not_inherit_the_round(self):
        """Revision A is in the prompt; the candidate becomes B before the round is observed."""
        first = self.running([RAN], [APPROVAL])
        first.task.start_round("R1", self.clock())
        self.carry(first, 1, APPROVAL)
        first.task.save()
        revised = Entry(id="needs-approval", title="Plain commands, reworded", tags=["always"], agents=["claude"],
                        applies="never shown", detect="never shown either", body="A different instruction.")
        later = self.running([RAN], [revised])  # a fresh Supervisor, as a new CLI invocation makes
        later.peek(5, 0, False)
        self.assertEqual(later.task.applicable(1), ["needs-approval"])
        self.sim.screens = [ASK]
        self.assertEqual(later.finish_round("achieved"), [])
        sightings = later.task.obstacles.get("needs-approval")["sightings"]
        self.assertEqual([(s["status"], s["revision"]) for s in sightings], [(BLOCKED, "rev-needs-approval")])

    def test_what_an_unapplied_lesson_sees_is_context_not_evidence(self):
        supervisor = self.running([ASK], [APPROVAL])
        supervisor.task.start_round("R1", self.clock())
        self.assertEqual(supervisor.peek(5, 0, False)["detected"], ["needs-approval"])
        self.assertEqual(supervisor.task.obstacles.get("needs-approval")["sightings"][0]["revision"], "")
        self.sim.screens = [RAN]
        self.assertEqual(supervisor.finish_round("achieved"), [])

    def test_a_wrapped_phrase_inside_a_box_is_still_detected(self):
        wrapped = Entry(id="boxed", title="Boxed", tags=["always"], detect="cannot analyze asks the person", body="b")
        screen = " │ a command the shell parser cannot analyze asks the\n │ person\n Do you want to proceed?"
        supervisor = self.running([screen], [wrapped])
        supervisor.task.start_round("R1", self.clock())
        self.assertEqual(supervisor.peek(5, 0, False)["detected"], ["boxed"])

    def test_stop_settles_the_last_round(self):
        supervisor = self.running([RAN], [APPROVAL])
        supervisor.task.start_round("R1", self.clock())
        self.carry(supervisor, 1, APPROVAL)
        supervisor.peek(5, 0, False)
        self.assertEqual(supervisor.stop("achieved")["avoided"], ["needs-approval"])
        self.assertEqual([entry["kind"] for entry in supervisor.ledger.entries()[-3:]], ["obstacle", "round", "stop"])
        self.assertEqual(supervisor.ledger.entries()[-3]["data"]["status"], AVOIDED)


class DoctorTest(Case):
    def doctor(self, python=(3, 12)):
        return Doctor(self.runner, self.home, python)

    def test_healthy_machine(self):
        self.runner.on(["tmux", "-V"], Result(0, "tmux 3.4\n"))
        self.runner.on(["claude", "mcp", "list"], Result(0, "Checking...\ngithub: https://x - ok\nclaude.ai Docs: y\n"))
        checks = {check.name: check for check in self.doctor().checks("claude")}
        self.assertTrue(all(check.ok for check in checks.values()))
        self.assertEqual(checks["tmux"].detail, "tmux 3.4")
        self.assertEqual(checks["git"].detail, "/usr/bin/git")
        self.assertEqual(checks["mcp"].detail, "claude.ai Docs, github")
        self.assertEqual(checks["tmux"].line(), "ok       tmux: tmux 3.4")
        self.assertTrue(self.home.cache.is_dir())

    def test_missing_tools_come_with_a_homebrew_remedy(self):
        self.runner.missing = {"tmux", "gh", "devin"}
        checks = {check.name: check for check in self.doctor((3, 8)).checks("devin")}
        self.assertEqual(checks["tmux"].line(), "MISSING  tmux: not installed -> brew install tmux")
        self.assertEqual(checks["gh"].line(), "absent   gh: not installed -> brew install gh")
        self.assertEqual(checks["devin"].remedy, "install the devin CLI (try `brew search devin`)")
        self.assertFalse(checks["python"].ok)
        self.assertNotIn("gh auth", checks)
        self.assertNotIn("mcp", checks)
        self.runner.missing = {"brew", "tmux"}
        self.runner.on(["gh", "auth"], Result(1))
        checks = {check.name: check for check in self.doctor((3, 8)).checks("claude")}
        self.assertIn("install Homebrew", checks["tmux"].remedy)
        self.assertEqual(checks["python"].remedy, "install Python 3.9+")
        self.assertFalse(checks["gh auth"].ok)

    def test_no_mcp_servers_means_fall_back(self):
        self.runner.on(["claude", "mcp", "list"], Result(1))
        checks = {check.name: check for check in self.doctor().checks("claude")}
        self.assertIn("fall back to scripts", checks["mcp"].detail)
        self.assertEqual(Check("x", False, "d", remedy="").line(), "MISSING  x: d")

    def test_fix_installs_tmux_with_homebrew_or_asks(self):
        self.assertEqual(self.doctor().fix(), [])
        self.runner.missing = {"tmux"}
        self.assertEqual(self.doctor().fix(), ["installed tmux with Homebrew"])
        self.assertEqual(self.runner.calls[-1][0], ["brew", "install", "tmux"])
        self.runner.on(["brew"], Result(1, "", "permission denied"))
        self.assertEqual(self.doctor().fix(), ["brew install tmux failed: ask the user (permission denied)"])
        self.runner.on(["brew"], Result(1))
        self.assertIn("no output", self.doctor().fix()[0])
        self.runner.missing = {"tmux", "brew"}
        self.assertIn("ask the user to install it", self.doctor().fix()[0])
