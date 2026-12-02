from tests.support import ASK, BUSY, DONE, IDLE, TRUST, TRUSTED, Case, TmuxSim

from autopilot.observe import ATTENTION, EXITED, QUIET, TIMEOUT, Menu, MenuDriver, Observation, Observer, Watcher
from autopilot.prompt import NO_NESTING, NO_SUBAGENTS, GoalPrompt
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

    def test_attention_pattern_wakes_at_once_but_only_for_a_new_prompt(self):
        result = self.watch([BUSY, ASK], attention=r"Do you want to proceed\?")
        self.assertEqual((result.event, result.samples), (ATTENTION, 2))
        self.assertEqual(result.prompt, result.observation.prompt(r"Do you want to proceed\?"))
        again = self.watch([ASK], attention=r"Do you want to proceed\?", seen_before=result.prompt)
        self.assertEqual((again.event, again.prompt), (QUIET, result.prompt))
        self.assertEqual(self.watch([BUSY], attention=r"proceed\?").prompt, "")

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
        self.assertEqual((second.event, second.samples), (ATTENTION, 1))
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
        self.assertEqual((second.event, second.samples), (ATTENTION, 1))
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
        self.assertIn("- " + NO_NESTING, text)
        self.assertIn("/j/JOURNAL.md", text)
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
        self.assertIn(NO_NESTING, text)
        self.assertIn("until it is merged", text)
        self.assertIn("`ap pr status <pr>`", text)
        self.assertIn("under load (load 30.0 on 16 cores)", text)
        self.assertEqual(prompt.tips.count("Use make"), 1)

    def test_tips_section_is_omitted_when_empty(self):
        self.assertNotIn("## Tips", self.compose().render())

    def test_requires_a_goal_and_a_criterion(self):
        with self.assertRaisesRegex(ValueError, "goal is empty"):
            GoalPrompt.compose("  ", journal="j", scripts="s", autopilot="ap", acceptance=["x"])
        with self.assertRaisesRegex(ValueError, "acceptance criterion"):
            GoalPrompt.compose("x", journal="j", scripts="s", autopilot="ap")
