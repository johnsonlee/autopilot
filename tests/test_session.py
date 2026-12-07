from tests.support import (ADD_DIRECTORY, ASK, BUSY, DEVIN_ASK, DEVIN_BUSY, DEVIN_DONE, DEVIN_EXIT, DEVIN_IDLE,
                           DEVIN_TOOLS, DEVIN_TRUST, DONE, IDLE, SKILL, TRUST, TRUSTED, Case, TmuxSim)

from autopilot.observe import (ATTENTION, ATTENTION_LINES, CURSORS, EXITED, QUIET, TIMEOUT, Menu, MenuDriver,
                               Observation, Observer, Watcher)
from autopilot.skill import Skill
from autopilot.prompt import NO_SUBAGENTS, GoalPrompt
from autopilot.runner import CommandError, Result
from autopilot.tmux import PaneStatus, TmuxSession, sessions


class TmuxSessionTest(Case):
    def test_open_takes_the_first_free_name(self):
        sim = TmuxSim(self.runner)
        sim.sessions["autopilot-t"] = []
        session = TmuxSession.open(self.runner, "t", "/w", ["claude", "--x", "a b"])
        self.assertEqual(session.name, "autopilot-t-2")
        created = self.runner.argvs("tmux", "new-session")[-1]
        self.assertIn("claude --x 'a b'", created)
        self.assertIn("remain-on-exit", created)
        self.assertEqual(sessions(self.runner), ["autopilot-t", "autopilot-t-2"])

    def test_open_survives_a_name_taken_between_check_and_create(self):
        answers = [Result(1, "", "duplicate session: autopilot-t"), Result(0)]
        self.runner.on(["tmux", "has-session"], Result(1))
        self.runner.on(["tmux", "new-session"], lambda argv, _: answers.pop(0))
        self.assertEqual(TmuxSession.open(self.runner, "t", "/w", ["x"]).name, "autopilot-t-2")

    def test_open_reports_real_failures_and_exhaustion(self):
        self.runner.on(["tmux", "has-session"], Result(1))
        self.runner.on(["tmux", "new-session"], Result(1, "", "no server"))
        with self.assertRaises(CommandError):
            TmuxSession.open(self.runner, "t", "/w", ["x"])
        self.runner.on(["tmux", "has-session"], Result(0))
        with self.assertRaisesRegex(RuntimeError, "no free tmux session name"):
            TmuxSession.open(self.runner, "t", "/w", ["x"])

    def test_talks_to_exactly_its_own_session(self):
        sim = TmuxSim(self.runner, ["line one   \n\n"])
        session = TmuxSession.open(self.runner, "t", "/w", ["x"])
        session.type("/goal ")
        session.paste("secret text")
        session.keys("Enter")
        self.assertEqual(sim.sent, [["/goal "], ["<paste>", "secret text"], ["Enter"]])
        self.assertTrue(all("secret text" not in argv for argv, _ in self.runner.calls))
        self.assertEqual(session.capture(), "line one")
        self.assertEqual(self.runner.argvs("tmux", "capture-pane")[-1][-2:], ["-t", "=autopilot-t:"])
        session.capture(history=200)
        self.assertEqual(self.runner.argvs("tmux", "capture-pane")[-1][-2:], ["-S", "-200"])
        self.assertEqual(session.status(), PaneStatus(True))
        sim.dead = 3
        self.assertEqual(session.status(), PaneStatus(False, 3))
        session.kill()
        self.assertFalse(session.exists())
        self.assertEqual(session.status(), PaneStatus(False))
        self.assertEqual(session.capture(), "line one")

    def test_listing_without_a_server_is_empty(self):
        self.runner.on(["tmux", "list-sessions"], Result(1, "", "no server running"))
        self.assertEqual(sessions(self.runner), [])
        self.runner.on(["tmux", "capture-pane"], Result(1))
        self.assertEqual(TmuxSession(self.runner, "x").capture(), "")
        self.runner.on(["tmux", "display-message"], Result(0, "1\n"))
        self.assertEqual(TmuxSession(self.runner, "x").status(), PaneStatus(False, None))

    def test_a_session_that_is_gone_is_not_alive_when_tmux_answers_with_empty_fields(self):
        """Task n11-review-checkpoint, live: after `tmux kill-session`, tmux 3.4 answered
        `display-message -p -t =<session>:` with exit status 0 and empty fields, the session
        read as alive, and a watch went on for a session that no longer existed."""
        self.runner.on(["tmux", "display-message"], Result(0, " \n"))
        self.assertEqual(TmuxSession(self.runner, "gone").status(), PaneStatus(False, None))
        self.assertEqual(Observer(TmuxSession(self.runner, "gone")).look().detail, "session gone")


class ObserveTest(Case):
    def observer(self, screens):
        self.sim = TmuxSim(self.runner, screens)
        return Observer(TmuxSession.open(self.runner, "t", "/w", ["x"]))

    def test_progress_is_judged_on_words_not_on_timers_or_spinners(self):
        ticking = Observation(True, "", "✢ Working (12s · 290 tokens)\n  esc to interrupt")
        later = Observation(True, "", "✳ Working (47s · 1.2k tokens)\n  esc to interrupt")
        moved = Observation(True, "", "✳ Working (47s)\nRan the tests")
        self.assertEqual(ticking.digest, later.digest)
        self.assertNotEqual(ticking.digest, moved.digest)
        self.assertEqual(moved.tail(1), "Ran the tests")

    def test_look_reports_the_screen_and_the_exit(self):
        observer = self.observer([BUSY])
        seen = observer.look()
        self.assertEqual((seen.alive, seen.detail, seen.tail(1)), (True, "", "  esc to interrupt"))
        self.assertTrue(observer.look(history=50).alive)
        self.sim.dead = 2
        self.assertEqual((observer.look().alive, observer.look().detail), (False, "exit code 2"))
        self.sim.sessions.clear()
        self.assertEqual(observer.look().detail, "session gone")

    def watch(self, screens, **options):
        watcher = Watcher(self.observer(screens), self.clock, self.clock.sleep)
        settings = dict(timeout=60, interval=2, quiet_after=10)
        settings.update(options)
        return watcher.watch(**settings)

    def test_watch_wakes_when_the_words_stand_still(self):
        result = self.watch([BUSY, BUSY + "\nreading", BUSY + "\nwriting", ASK])
        self.assertEqual((result.event, result.observation.screen), (QUIET, ASK))
        self.assertEqual(round(result.waited - (self.clock() - result.still_since)), 6)

    def test_a_ticking_timer_does_not_hide_a_waiting_prompt(self):
        screens = ["%s\nRunning (%ds)" % (ASK, second) for second in range(40)]
        self.assertEqual(self.watch(screens).event, QUIET)

    def test_watch_times_out_while_text_keeps_coming(self):
        result = self.watch([BUSY + "\nstep %s" % ("x" * n) for n in range(60)])
        self.assertEqual((result.event, round(result.waited)), (TIMEOUT, 60))

    def test_watch_reports_an_exit(self):
        watcher = Watcher(self.observer([BUSY]), self.clock, self.clock.sleep)
        self.sim.dead = 1
        self.assertEqual(watcher.watch(timeout=60, interval=2, quiet_after=10).event, EXITED)

    def test_attention_pattern_wakes_on_the_second_look_but_only_for_a_new_prompt(self):
        result = self.watch([BUSY, ASK], attention=r"Do you want to proceed\?")
        self.assertEqual((result.event, result.samples, result.waited), (ATTENTION, 3, 4))
        self.assertEqual(result.prompt, result.observation.prompt(r"Do you want to proceed\?"))
        again = self.watch([ASK], attention=r"Do you want to proceed\?", seen_before=result.prompt)
        self.assertEqual((again.event, again.prompt), (QUIET, result.prompt))
        self.assertEqual(self.watch([BUSY], attention=r"proceed\?").prompt, "")

    TRUSTS = "Yes, I trust this folder"
    DIFF = "\n".join(["Update(tests/support.py)", '+ TRUST = "   %s"' % TRUSTS] +
                     ["+ line %d of the fixture" % number for number in range(1, ATTENTION_LINES + 1)])

    def test_dialog_text_quoted_in_a_diff_above_a_working_footer_is_not_a_prompt(self):
        """The screen of 2026-12-03: the agent edits a file that quotes the trust dialog."""
        quoting = self.DIFF + "\n" + BUSY
        self.assertRegex(quoting, self.TRUSTS)
        self.assertEqual(Observation(True, "", quoting).standing(self.TRUSTS), "")
        still = self.watch([quoting], attention=self.TRUSTS)
        self.assertEqual((still.event, still.prompt), (QUIET, ""))
        working = self.watch([quoting + "\nstep %s" % ("x" * n) for n in range(60)], attention=self.TRUSTS)
        self.assertEqual((working.event, working.prompt), (TIMEOUT, ""))

    def test_the_real_dialog_at_the_bottom_of_the_screen_is_a_prompt(self):
        asking = self.DIFF + "\n" + TRUST
        result = self.watch([asking], attention=self.TRUSTS)
        self.assertEqual((result.event, result.samples), (ATTENTION, 2))
        self.assertEqual(result.observation.standing(self.TRUSTS),
                         "   Yes, I trust this folder\n Enter to confirm · Esc to cancel")
        tall = "Do you want to proceed?\n" + "\n\n".join("  option %d" % n for n in range(1, ATTENTION_LINES))
        self.assertTrue(Observation(True, "", "$ make\n" + tall).standing("proceed"))
        self.assertEqual(Observation(True, "", tall + "\n  Esc to cancel").standing("proceed"), "")

    def test_a_quote_near_the_bottom_above_a_working_cli_is_not_a_prompt(self):
        """The quote is inside the last lines, so the place alone does not clear it:
        what does is that the screen below a real prompt does not change."""
        def quoted(*below):
            return "\n".join(("+ example: " + self.TRUSTS,) + below + ("Working", "❯ ", "  esc to interrupt"))
        self.assertTrue(Observation(True, "", quoted()).prompt(self.TRUSTS))
        progress = [quoted(*("+ line %s" % ("x" * n) for n in range(1, count))) for count in range(1, 40)]
        self.assertEqual(self.watch(progress, attention=self.TRUSTS).event, TIMEOUT)
        ticking = ["+ example: %s\n✢ Working (%ds)\n❯ \n  esc to interrupt" % (self.TRUSTS, second)
                   for second in range(40)]
        self.assertEqual(self.watch(ticking, attention=self.TRUSTS).event, QUIET)

    SILENT = "+ example: Yes, I trust this folder\nWorking\n❯ \n  esc to interrupt"

    def test_a_cli_that_works_silently_below_a_quote_needs_its_working_text_named(self):
        """The same four lines on several looks, then output resumes: nothing on the
        screen tells this from a prompt, so the supervisor names the working text."""
        def screens():
            return [self.SILENT] * 3 + [self.SILENT.replace("Working", "+ line %s\nWorking" % ("x" * n))
                                        for n in range(1, 40)]
        options = dict(attention=self.TRUSTS, interval=1, quiet_after=10, timeout=20)
        named = self.watch(screens(), working="esc to interrupt", **options)
        self.assertEqual((named.event, named.samples, named.prompt), (TIMEOUT, 21, ""))
        still = self.watch([self.SILENT], working="esc to interrupt", **options)
        self.assertEqual((still.event, still.prompt), (QUIET, ""))
        # What remains: with no working text named, the silent screen is reported as a prompt.
        unnamed = self.watch(screens(), **options)
        self.assertEqual((unnamed.event, unnamed.samples, unnamed.waited), (ATTENTION, 2, 1))

    # The screen of a session that supervises (task d1-self-update, 2026-12-03): its own
    # launch command line, which spells out the attention phrases, and a dialog it read
    # from its inner session, both above its own working footer.
    RECIPE = r"Do you want to proceed\?|Yes, I trust this folder|Yes, add it"
    LAUNCH_LINE = ("⏺ Launching the inner Claude session for task A in tmux\n"
                   "  ⎿  $ ~/.claude/skills/autopilot/bin/autopilot launch n1-run-cli-directly --goal-command\n"
                   "     /goal --goal-limit 4000 --attention 'Do you want to proceed\\?|Yes, I trust this folder|Yes, add it'\n"
                   "     --unset CLAUDECODE --unset CLAUDE_CODE_CHILD_SESSION …")
    READ_DIALOG = ("⏺ Reading the inner session's first screen\n"
                   "  ⎿  --- screen ---\n"
                   "        Yes, I trust this folder\n"
                   "      Enter to confirm · Esc to cancel")
    FOOTER = ("✳ Churning… (24s · ↓ 1.4k tokens · thinking with medium effort)\n"
              "─────────────────────────\n❯\n─────────────────────────\n"
              "  ⏵⏵ bypass permissions on (shift+tab to cycle) · esc to interrupt")
    APPROVAL = (" │ Reads outside the working directories are blocked.\n"
                " Do you want to proceed?\n ❯ 1. Yes\n   2. No\n Esc to cancel · Tab to amend")

    def test_a_supervising_session_displays_dialogs_without_being_at_one(self):
        launching = self.LAUNCH_LINE + "\n" + self.FOOTER
        reading = self.READ_DIALOG + "\n" + self.FOOTER
        for screen in (launching, reading):
            self.assertRegex(Observation(True, "", screen).tail(ATTENTION_LINES), self.RECIPE)
            named = self.watch([screen], attention=self.RECIPE, working="esc to interrupt")
            self.assertEqual((named.event, named.prompt), (QUIET, ""))
            # as that session was launched then, with no working text named: woken at once
            unnamed = self.watch([screen], attention=self.RECIPE)
            self.assertEqual((unnamed.event, unnamed.samples), (ATTENTION, 2))
        asking = self.LAUNCH_LINE + "\n" + self.READ_DIALOG + "\n" + self.APPROVAL
        real = self.watch([asking], attention=self.RECIPE, working="esc to interrupt")
        self.assertEqual((real.event, real.samples), (ATTENTION, 2))
        self.assertTrue(real.observation.standing(self.RECIPE).startswith(" Do you want to proceed?"))

    def test_guidance_that_quotes_a_dialog_and_sits_queued_is_not_a_prompt(self):
        """Task n2-attention: text sent with `send` waited in the CLI's queue, on screen."""
        queued = ("❯ Supervisor: the fixture must quote Yes, I trust this folder as the dialog shows it.\n"
                  "  ⎿  Queued · ctrl+x ctrl+s to send now\n"
                  "✶ Julienning… (running PreToolUse hook · 3m 17s · ↓ 17.7k tokens)\n"
                  "─────────────────────────\n❯ Press up to edit queued messages\n─────────────────────────\n"
                  "  ⏵⏵ bypass permissions on (shift+tab to cycle) · esc to interrupt")
        self.assertTrue(Observation(True, "", queued).working("esc to interrupt"))
        result = self.watch([queued], attention=self.RECIPE, working="esc to interrupt")
        self.assertEqual((result.event, result.prompt), (QUIET, ""))

    def test_a_pattern_anchored_to_the_dialog_line_tells_a_quote_from_the_dialog(self):
        """What a working footer cannot clear: the supervising session has ended its turn
        and its last lines quote the question.  The dialog's own line starts the line."""
        idle = ("⏺ The inner session asked:\n     Do you want to proceed?\n  I chose 1. Yes.\n"
                "✻ Cooked for 7m 29s\n─────────────────────────\n❯\n─────────────────────────\n"
                "  ⏵⏵ bypass permissions on (shift+tab to cycle)")
        anchored = r"(?m)^ ?Do you want to proceed\?$"
        self.assertFalse(Observation(True, "", idle).working("esc to interrupt"))
        self.assertFalse(Observation(True, "", idle).working(""))
        self.assertEqual(self.watch([idle], attention=self.RECIPE, working="esc to interrupt").event, ATTENTION)
        self.assertEqual(self.watch([idle], attention=anchored, working="esc to interrupt").event, QUIET)
        asking = self.watch([idle + "\n" + self.APPROVAL], attention=anchored, working="esc to interrupt")
        self.assertEqual((asking.event, asking.samples), (ATTENTION, 2))

    def test_working_text_counts_only_from_the_matched_line_down(self):
        asking = "+ footer: esc to interrupt\n" + TRUST
        result = self.watch([asking], attention=self.TRUSTS, working="esc to interrupt")
        self.assertEqual((result.event, result.samples), (ATTENTION, 2))
        self.assertTrue(Observation(True, "", asking).prompt(self.TRUSTS, "", "esc to interrupt"))

    def test_a_timer_above_the_prompt_does_not_hide_it_and_a_quote_above_it_is_ignored(self):
        screens = ["+ example: %s\n✳ Running (%ds)\n%s" % (self.TRUSTS, second, TRUST) for second in range(40)]
        result = self.watch(screens, attention=self.TRUSTS)
        self.assertEqual((result.event, result.samples), (ATTENTION, 2))

    def test_two_prompts_with_the_same_last_lines_are_two_prompts(self):
        """Only the command differs, and it is above the lines attention is matched in."""
        def dialog(replicas):
            return "\n".join(["deploy --replicas=%d" % replicas] + ["  step %s" % name for name in "abcdefghijkl"] +
                             ["Proceed?", "❯ Yes"])
        first = self.watch([dialog(1)], attention=r"Proceed\?")
        self.assertEqual(first.event, ATTENTION)
        self.assertEqual(self.watch([dialog(1)], attention=r"Proceed\?", seen_before=first.prompt).event, QUIET)
        second = self.watch([dialog(9)], attention=r"Proceed\?", seen_before=first.prompt)
        self.assertEqual((second.event, second.samples), (ATTENTION, 2))
        self.assertEqual(first.observation.tail(10), second.observation.tail(10))
        self.assertEqual(first.observation.standing(r"Proceed\?"), second.observation.standing(r"Proceed\?"))
        self.assertNotEqual(first.prompt, second.prompt)

    def test_clockwork_anywhere_on_the_prompt_screen_does_not_make_it_new(self):
        def ticking():
            return ["✳ Running… (%ds · ↓ %d tokens · 10:%02d PM)\n%s" % (
                second, 200 + second, second, ASK) for second in range(40)]
        first = self.watch(ticking(), attention=r"proceed\?")
        self.assertEqual(first.event, ATTENTION)
        self.assertEqual(self.watch(ticking(), attention=r"proceed\?", seen_before=first.prompt).event, QUIET)

    def test_a_parameter_far_from_the_question_makes_the_prompt_new(self):
        """The command sits five lines above `Proceed?`; only one figure in it changes."""
        def dialog(replicas):
            return "deploy --replicas=%d\n\n\n\n\nProceed?\n❯ Yes" % replicas
        first = self.watch([dialog(1)], attention=r"Proceed\?")
        second = self.watch([dialog(9)], attention=r"Proceed\?", seen_before=first.prompt,
                            timeout=5, quiet_after=15)
        self.assertEqual((second.event, second.samples), (ATTENTION, 2))
        self.assertEqual(first.observation.digest, second.observation.digest)

    def test_a_figure_written_as_a_value_is_part_of_the_prompt(self):
        def dialog(value):
            return "run with timeout: %s and --wait=%s\nProceed?" % (value, value)
        short, long = Observation(True, "", dialog("30s")), Observation(True, "", dialog("90s"))
        self.assertNotEqual(short.prompt("Proceed"), long.prompt("Proceed"))
        elapsed = Observation(True, "", dialog("30s") + "\nelapsed 4s")
        later = Observation(True, "", dialog("30s") + "\nelapsed 9s")
        self.assertEqual(elapsed.prompt("Proceed"), later.prompt("Proceed"))

    def test_an_explicit_identity_names_what_tells_prompts_apart(self):
        first = Observation(True, "", "job 17 of 40\nApply plan #204?\n❯ Yes")
        same = Observation(True, "", "job 18 of 40\nApply plan #204?\n❯ Yes")
        other = Observation(True, "", "job 18 of 40\nApply plan #205?\n❯ Yes")
        self.assertNotEqual(first.prompt("Apply plan"), same.prompt("Apply plan"))
        identity = r"plan #\d+"
        self.assertEqual(first.prompt("Apply plan", identity), same.prompt("Apply plan", identity))
        self.assertNotEqual(first.prompt("Apply plan", identity), other.prompt("Apply plan", identity))
        self.assertEqual(first.prompt("Apply plan", "no such text"), first.prompt("Apply plan"))
        result = self.watch([other.screen], attention="Apply plan", identity=identity,
                            seen_before=first.prompt("Apply plan", identity))
        self.assertEqual(result.event, ATTENTION)

    def test_a_prompt_that_differs_only_in_numbers_is_a_new_prompt(self):
        first = self.watch(["Approve transfer $100?\n❯ Yes"], attention=r"Approve transfer")
        self.assertEqual(first.event, ATTENTION)
        second = self.watch(["Approve transfer $900?\n❯ Yes"], attention=r"Approve transfer",
                            seen_before=first.prompt, timeout=5, quiet_after=15)
        self.assertEqual((second.event, second.samples), (ATTENTION, 2))
        self.assertEqual(first.observation.digest, second.observation.digest)

    def test_a_prompt_identity_covers_the_whole_screen(self):
        amount_below = Observation(True, "", "Approve transfer?\n  amount: $100\n❯ Yes")
        other_amount = Observation(True, "", "Approve transfer?\n  amount: $900\n❯ Yes")
        self.assertNotEqual(amount_below.prompt("Approve transfer"), other_amount.prompt("Approve transfer"))
        spanning = Observation(True, "", "Do you want\nto proceed?")
        self.assertTrue(spanning.prompt(r"want\s+to proceed"))
        self.assertEqual((spanning.prompt("absent"), spanning.prompt("")), ("", ""))
        other_command = Observation(True, "", "rm build\n\n\n\n\nDo you want to proceed?")
        same_question = Observation(True, "", "rm dist\n\n\n\n\nDo you want to proceed?")
        self.assertNotEqual(other_command.prompt("proceed"), same_question.prompt("proceed"))

    def test_menu_moves_by_looking(self):
        self.assertEqual(Menu(TRUST).next_key("Yes, I trust"), "Down")
        self.assertEqual(Menu(TRUSTED).next_key("Yes, I trust"), "Enter")
        self.assertEqual(Menu(TRUSTED).next_key("No, exit"), "Up")
        self.assertIsNone(Menu(TRUST).next_key("Maybe"))
        self.assertIsNone(Menu("Yes, I trust this folder\n❯").next_key("Yes"))
        self.assertEqual(Menu("› 1. Update\n  2. Skip").next_key(r"Skip\s*$"), "Down")

    def test_menu_matches_options_only_in_the_dialog_at_the_bottom(self):
        """A screen quotes what it displays: a journal line, a diff, an earlier answer.
        Matched anywhere, a quote that begins like a cursor line was "the option under the
        cursor", and Enter confirmed whatever the real dialog had selected: here `No, exit`."""
        quote = "> Yes, add it\n  answered with `autopilot choose t1 \"Yes, add it\"`\n\n"
        self.assertEqual(Menu(quote + ADD_DIRECTORY).next_key("Yes, add it"), "Down")
        self.assertEqual(Menu(quote + ADD_DIRECTORY).next_key("No, exit"), "Enter")
        # the dialog's own question and hint are not options either
        self.assertIsNone(Menu(ADD_DIRECTORY).next_key("Adding a new directory"))
        self.assertIsNone(Menu(ADD_DIRECTORY).next_key("Enter to confirm"))
        # no dialog: the CLI's empty input line is the last cursor on screen
        self.assertIsNone(Menu(quote + IDLE).next_key("Yes, add it"))
        # no dialog: the quote is followed by more output than a dialog has below its options
        output = "".join("step %d\n" % number for number in range(ATTENTION_LINES))
        self.assertIsNone(Menu(quote + output).next_key("Yes, add it"))
        self.assertEqual(Menu(quote + output[:-7]).next_key("Yes, add it"), "Enter")
        self.assertIsNone(Menu("").next_key("Yes"))

    def test_a_selection_dialog_is_told_without_a_pattern_by_its_cursor_and_options(self):
        """For whoever must not type into one (`send`, `dispatch`): from its first option down."""
        self.assertEqual(Menu(ASK).standing(), " ❯ 1. Yes\n   2. No\n Esc to cancel")
        self.assertEqual(Observation(True, "", ASK).dialog(), " ❯ 1. Yes\n   2. No\n Esc to cancel")
        self.assertEqual(Menu(TRUSTED).standing(), TRUSTED)
        self.assertEqual(Menu(ADD_DIRECTORY).standing().splitlines()[0], " ❯ No, exit")
        self.assertEqual(Menu(self.APPROVAL).standing().splitlines()[0], " ❯ 1. Yes")
        self.assertEqual(Menu("› 1. Update\n  2. Skip").standing(), "› 1. Update\n  2. Skip")
        # one line is no choice: an empty input line, a placeholder, a draft, a question's one answer
        for screen in ("", IDLE, BUSY, DONE, self.FOOTER, "Proceed?\n❯ Yes", self.QUEUED,
                       "─────\n❯ Press up to edit queued messages\n─────\n  ⏵⏵ bypass permissions on"):
            self.assertEqual((Menu(screen).standing(), Observation(True, "", screen).dialog()), ("", ""), screen)

    QUEUED = ("❯ Supervisor: the fixture must quote Yes, I trust this folder as the dialog shows it.\n"
              "  ⎿  Queued · ctrl+x ctrl+s to send now\n"
              "✶ Julienning… (running PreToolUse hook · 3m 17s · ↓ 17.7k tokens)\n"
              "─────────────────────────\n❯ Press up to edit queued messages\n─────────────────────────\n"
              "  ⏵⏵ bypass permissions on (shift+tab to cycle) · esc to interrupt")

    def test_indentation_alone_does_not_make_lines_options(self):
        """A reviewer's case: `❯ Explain this function / and add tests / please` was "a dialog
        with three options".  What the recorded screens show is the frame: Claude Code draws
        its input box between two rules (FOOTER, QUEUED), a dialog's options end at its key
        hint (TRUST, ADD_DIRECTORY, APPROVAL).  Lines directly between two rules are a draft."""
        draft = "❯ Explain this function\n  and add tests\n  please"
        rule = "─────────────────────────"
        footer = "  ⏵⏵ bypass permissions on (shift+tab to cycle)"
        boxed = "\n".join(("✻ Cooked for 7m 29s", rule, draft, rule, footer))
        self.assertEqual((Menu(boxed).standing(), Observation(True, "", boxed).dialog()), ("", ""))
        working = boxed.replace("Cooked for 7m 29s", "Churning… (24s)") + " · esc to interrupt"
        self.assertEqual(Menu(working).standing(), "")
        # a dialog is not framed that way: a rule above its question, or one below its hint, is no frame
        for dialog in (ADD_DIRECTORY, rule + "\n" + TRUST + "\n" + rule, rule + "\n" + self.APPROVAL,
                       rule + "\n ❯ 1. Yes\n   2. No\n Esc to cancel\n" + rule):
            self.assertTrue(Menu(dialog).standing(), dialog)
        # Without the frame the screen is ambiguous: these lines are laid out exactly as the
        # unnumbered trust dialog is.  They are held to be a dialog, the safe side, whether
        # a draft, or a placeholder above an indented footer.
        self.assertEqual(Menu(draft).standing(), draft)
        self.assertEqual(Menu(TRUST.split("\n Enter")[0]).standing(), " ❯ No, exit\n   Yes, I trust this folder")
        unframed = "❯ Press up to edit queued messages\n" + footer
        self.assertEqual(Menu(unframed).standing(), unframed)
        for half in (rule + "\n" + draft, draft + "\n" + rule, "──\n" + draft + "\n──", "- -\n" + draft + "\n- -"):
            self.assertTrue(Menu(half).standing(), half)
        # a quote: above the CLI's own input line, or above more output than a dialog has below it
        quote = " ❯ 1. Yes\n   2. No\n"
        output = "".join("step %d\n" % number for number in range(ATTENTION_LINES))
        self.assertEqual((Menu(quote + IDLE).standing(), Menu(quote + output).standing()), ("", ""))
        self.assertEqual(Menu(quote + output[:-7]).standing().splitlines()[0], " ❯ 1. Yes")
        # options displayed above a CLI that works are not asked: its working text stands below them
        shown = Observation(True, "", quote + "  esc to interrupt")
        self.assertEqual((shown.dialog("esc to interrupt"), shown.dialog()[:9]), ("", " ❯ 1. Yes"))
        self.assertEqual(Observation(True, "", "+ esc to interrupt\n" + ASK).dialog("esc to interrupt")[:9], " ❯ 1. Yes")

    def test_menu_driver_confirms_only_the_wanted_option(self):
        sim = TmuxSim(self.runner, [TRUST, TRUSTED])
        session = TmuxSession.open(self.runner, "t", "/w", ["x"])
        driver = MenuDriver(session, self.clock.sleep)
        self.assertTrue(driver.choose("Yes, I trust"))
        self.assertEqual(sim.sent, [["Down"], ["Enter"]])
        self.assertFalse(driver.choose("Not there"))
        sim.screens = [TRUST]
        self.assertFalse(driver.choose("Yes, I trust"))
        self.assertEqual(len(sim.sent), 2 + MenuDriver.MAX_MOVES)


class DevinScreensTest(Case):
    """Devin for Terminal's own screens, recorded live in task n13-devin-cli, against the
    generic mechanisms and the two patterns its launch recipe passes."""
    ATTENTION = "confirm · esc cancel"
    WORKING = "esc twice to interrupt"
    NO_PROMPT = (DEVIN_IDLE, DEVIN_BUSY, DEVIN_TOOLS, DEVIN_DONE, DEVIN_EXIT)

    def test_the_recipe_passes_exactly_these_patterns(self):
        recipe = Skill(SKILL).playbook.get("launch-devin").summary
        self.assertIn('--attention "%s" --working "%s"' % (self.ATTENTION, self.WORKING), recipe)

    def test_devins_mark_beside_an_option_is_a_cursor(self):
        """Live: `choose "Yes, trust"` answered "no option matching" and `peek` saw no prompt,
        because the mark beside Devin's selected option, U+276D, was not among the cursors."""
        self.assertIn("❭", CURSORS)
        before = [glyph for glyph in CURSORS if glyph != "❭"]
        self.assertEqual((Menu(DEVIN_TRUST, before).standing(), Menu(DEVIN_TRUST, before).next_key("Yes, trust")),
                         ("", None))
        self.assertEqual(Menu(DEVIN_TRUST).standing(),
                         " ❭ 1 Yes, trust\n   2 No, exit\n ↑↓ select · ↵ confirm · esc cancel")
        self.assertEqual((Menu(DEVIN_TRUST).next_key("Yes, trust"), Menu(DEVIN_TRUST).next_key("No, exit")),
                         ("Enter", "Down"))
        # the question, the folder and the key hint are not options
        for shown in ("Do you trust", "sandbox-home", "confirm"):
            self.assertIsNone(Menu(DEVIN_TRUST).next_key(shown))
        self.assertEqual(Menu(DEVIN_ASK).standing().splitlines()[0],
                         "❭ Allow       ← ◼◼◼ → Once     Write(~/)")
        self.assertEqual([Menu(DEVIN_ASK).next_key(option) for option in ("Allow ", "Bypass mode", "Deny", "Writing")],
                         ["Enter", "Down", "Down", None])

    def test_the_trust_dialog_is_answered_by_looking(self):
        chosen = DEVIN_TRUST.replace(" ❭ 1 Yes, trust\n   2 No, exit", "   1 Yes, trust\n ❭ 2 No, exit")
        sim = TmuxSim(self.runner, [chosen, DEVIN_TRUST])
        driver = MenuDriver(TmuxSession.open(self.runner, "t", "/w", ["devin"]), self.clock.sleep)
        self.assertTrue(driver.choose("Yes, trust"))
        self.assertEqual(sim.sent, [["Up"], ["Enter"]])

    def test_the_input_line_a_message_and_the_exit_are_no_dialog(self):
        """Devin writes its mark in front of its input line and of every message in the
        transcript too; none of them is a choice."""
        for screen in self.NO_PROMPT:
            seen = Observation(True, "", screen)
            self.assertEqual((seen.dialog(), seen.standing(self.ATTENTION, self.WORKING)), ("", ""), screen)
        pasted = ("❭ This message has three lines and is pasted in one piece.\n"
                  "  Line two: answer with the number of lines this message has, as one digit.\n"
                  "  Line three: use no tool.\n 3\n" + DEVIN_IDLE.split("\n", 2)[2])
        self.assertEqual(Observation(True, "", pasted).dialog(), "")

    def test_the_attention_pattern_stands_on_both_dialogs_and_nowhere_else(self):
        hint = {DEVIN_TRUST: " ↑↓ select · ↵ confirm · esc cancel",
                DEVIN_ASK: "↑↓ select · ←→ 1-3 scope · ↵ confirm · esc cancel"}
        for screen, line in hint.items():
            seen = Observation(True, "", screen)
            self.assertEqual(seen.standing(self.ATTENTION, self.WORKING), line)
            self.assertTrue(seen.prompt(self.ATTENTION, "", self.WORKING))
            self.assertFalse(seen.working(self.WORKING))
        self.assertNotEqual(Observation(True, "", DEVIN_TRUST).prompt(self.ATTENTION),
                            Observation(True, "", DEVIN_ASK).prompt(self.ATTENTION))

    def test_the_working_pattern_tells_a_turn_in_progress_from_one_that_ended(self):
        """Live: `watch` called the screen quiet twice while the footer said "Running tools"."""
        self.assertEqual([Observation(True, "", screen).working(self.WORKING)
                          for screen in (DEVIN_BUSY, DEVIN_TOOLS, DEVIN_IDLE, DEVIN_DONE, DEVIN_EXIT)],
                         [True, True, False, False, False])
        self.assertNotEqual(Observation(True, "", DEVIN_BUSY).digest, Observation(True, "", DEVIN_IDLE).digest)

    def test_a_timer_that_crosses_a_minute_is_still_not_progress(self):
        """Live, Devin's working line went from `Running tools · 50s` to `· 10m 27s`.  A
        counter of two parts left more blanks between the words than one of one part, so the
        fingerprint changed at every minute and `quiet` started counting again."""
        def digests(screen, old, others):
            self.assertIn(old, screen)
            return {Observation(True, "", screen.replace(old, new)).digest for new in (old,) + others}
        self.assertEqual(len(digests(DEVIN_TOOLS, "⣄⠀ Running tools · 50s",
                                     ("⠀⢰ Running tools · 58s", "⠀⢰ Running tools · 1m 0s",
                                      "⣄⠀ Running tools · 10m 27s", "Running tools · 1h 2m 3s"))), 1)
        self.assertEqual(len(digests(DEVIN_BUSY, "Thinking · 0s", ("Thinking · 59s", "Thinking · 13m 43s"))), 1)
        # the other CLIs' recorded working lines, the same way
        footer = "✳ Churning… (24s · ↓ 1.4k tokens · thinking with medium effort)\n  esc to interrupt"
        self.assertEqual(len(digests(footer, "(24s · ↓ 1.4k tokens", ("(1m 07s · ↓ 17.7k tokens",
                                                                             "(3m 17s · ↑ 290 tokens"))), 1)
        self.assertEqual(len(digests(DONE, "(7s)", ("(1m 7s)", "(12m 0s)"))), 1)
        # words still count: a new word, a word gone, and words in another order are progress
        base = Observation(True, "", DEVIN_TOOLS).digest
        for changed in (DEVIN_TOOLS.replace("Running tools", "Running more tools"),
                        DEVIN_TOOLS.replace("Running tools", "Running"),
                        DEVIN_TOOLS.replace("Running tools", "tools Running"),
                        DEVIN_TOOLS + "\nstep"):
            self.assertNotEqual(Observation(True, "", changed).digest, base, changed)

    def test_watch_wakes_at_once_for_a_dialog_and_calls_a_finished_goal_quiet(self):
        def watch(screens):
            TmuxSim(self.runner, screens)
            watcher = Watcher(Observer(TmuxSession.open(self.runner, "t", "/w", ["devin"])),
                              self.clock, self.clock.sleep)
            return watcher.watch(timeout=60, interval=2, quiet_after=10, attention=self.ATTENTION,
                                 working=self.WORKING)
        asked = watch([DEVIN_BUSY, DEVIN_ASK])
        self.assertEqual((asked.event, asked.samples), (ATTENTION, 3))
        self.assertEqual(watch([DEVIN_TRUST]).event, ATTENTION)
        self.assertEqual(watch([DEVIN_BUSY, DEVIN_TOOLS, DEVIN_DONE]).event, QUIET)
        self.assertEqual(watch([DEVIN_IDLE]).event, QUIET)


class GoalPromptTest(Case):
    def compose(self, **options):
        settings = dict(journal="/j/JOURNAL.md", scripts="/j/scripts", autopilot="ap",
                        acceptance=["tests pass"])
        settings.update(options)
        return GoalPrompt.compose("Ship it", **settings)

    def test_renders_goal_policy_tips_and_acceptance(self):
        text = self.compose(policies=["Stay in scope"], tips=["Use make"]).render()
        self.assertTrue(text.startswith("Ship it\n\n## Policy\n- Stay in scope\n"))
        self.assertIn("- " + NO_SUBAGENTS, text)
        self.assertNotIn("nested", text)
        self.assertIn("/j/JOURNAL.md", text)
        # task n1-run-cli-directly: scripts/prompt_names_cli.py, run by its path, gave "Permission denied"
        self.assertIn("scripts in /j/scripts/ and reuse what Tips lists before writing new ones. A file "
                      "written with the file tools is not executable: run a script through its "
                      "interpreter (`python3 /j/scripts/<name>.py`), not as a command by its path.", text)
        self.assertIn("member, account, user", text)
        self.assertIn("## Tips\n- Use make\n", text)
        self.assertIn("## Acceptance criteria\n- tests pass\n- Keep watching the deliverable", text)
        self.assertNotIn("/goal", text)

    def test_pull_request_load_and_subagent_options(self):
        self.assertNotIn("what produced it", self.compose(pull_request=True).render())
        self.assertNotIn("what produced it", self.compose(author="claude (model x, effort medium)").render())
        prompt = self.compose(pull_request=True, allow_subagents=True, load_reasons=["load 30.0 on 16 cores"],
                              tips=["Use make", "Use  make"], author="claude (model fable, effort medium)")
        text = prompt.render()
        self.assertIn("says what produced it: `claude (model fable, effort medium)`, supervised by autopilot", text)
        self.assertNotIn(NO_SUBAGENTS, text)
        self.assertIn("until it is merged", text)
        # task n10-prompt-signature-policy: the inner agent ran `gh pr merge --auto --squash` itself
        self.assertIn("Do not merge it yourself unless the goal says so, and do not enable auto-merge "
                      "either (`gh pr merge --auto` is merging): the merge is not your step.", text)
        self.assertIn("`ap pr status <pr>`", text)
        self.assertIn("under load (load 30.0 on 16 cores)", text)
        self.assertEqual(prompt.tips.count("Use make"), 1)

    def test_every_prompt_forbids_co_author_trailers_and_session_links(self):
        # task n10-prompt-signature-policy: commits of earlier tasks carried a co-author trailer
        rule = ("- Do not add a `Co-Authored-By` trailer or a session link to a commit message or a "
                "pull request body: neither of the two, in either place.")
        for options in ({}, {"pull_request": True}, {"allow_subagents": True},
                        {"pull_request": True, "author": "codex (model x, effort medium)"}):
            text = self.compose(**options).render()
            policy = text.split("## Policy\n")[1].split("\n\n## ")[0]
            self.assertEqual(policy.count(rule), 1, options)
            self.assertNotIn("Co-Authored-By", text.replace(policy, ""), options)

    def test_tips_heading_is_rendered_even_without_tips(self):
        self.assertIn("\n\n## Tips\n\n## Acceptance criteria\n", self.compose().render())

    def test_requires_a_goal_and_a_criterion(self):
        with self.assertRaisesRegex(ValueError, "goal is empty"):
            GoalPrompt.compose("  ", journal="j", scripts="s", autopilot="ap", acceptance=["x"])
        with self.assertRaisesRegex(ValueError, "acceptance criterion"):
            GoalPrompt.compose("x", journal="j", scripts="s", autopilot="ap")
