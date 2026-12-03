"""Review checkpoints (task n11-review-checkpoint).

What they replace was observed in task n9-readme-onboarding: an inner agent told to wait for a
review under an open goal answered its stop hook again and again with the same waiting message,
`send` refused after 60 and 90 seconds because no turn was seen to end, and a supervisor that
waited on a journal line alone left a real approval prompt standing.
"""
import json
import threading
import time

from tests.support import ASK, BUSY, IDLE, Case
from tests.test_cli import CliCase
from tests.test_supervisor import SupervisorCase

from autopilot.checkpoint import (ACKNOWLEDGED, CONSUMED, DELIVERED, ENTERED, RELEASE, REVISE,
                                  CheckpointError, Checkpoints)
from autopilot.cli import _arguments_first, build_parser
from autopilot.prompt import CHECKPOINT_POLICY, GoalPrompt
from autopilot.supervisor import Refused
from autopilot.task import Task

WAIT_SCREEN = "⏺ Bash(autopilot checkpoint wait --dir /t)\n  ⎿  Running… (1m 12s)\n❯ \n  esc to interrupt"


class Scheduled:
    """Things that happen while the code under test sleeps, as another process would do them."""

    def setUp(self):
        super().setUp()
        self.due = []
        plain = self.clock.sleep

        def sleep(seconds):
            plain(seconds)
            for item in [item for item in self.due if item[0] <= self.clock()]:
                self.due.remove(item)
                item[1]()
        self.clock.sleep = sleep

    def schedule(self, delay, action):
        self.due.append((self.clock() + delay, action))

    def book(self, directory=None):
        return Checkpoints(directory or self.root / "task", self.clock, self.clock.sleep)

    def acknowledge(self, book, number=None, token=None, words="fix the table"):
        current = book.current()
        line = "- CHECKPOINT %d READ %s: %s\n" % (number or current.number, token or current.token, words)
        book.directory.mkdir(parents=True, exist_ok=True)
        with (book.directory / "JOURNAL.md").open("a", encoding="utf-8") as journal:
            journal.write(line)


class CheckpointsTest(Scheduled, Case):
    def test_entering_twice_before_the_review_stays_at_the_same_checkpoint(self):
        book = self.book()
        self.assertEqual((book.numbers(), book.current(), book.all(), book.journal()), ([], None, [], ""))
        first = book.enter("draft pull request 7: read the README diff")
        self.assertEqual((first.number, first.note, first.state("")), (1, "draft pull request 7: read the README diff", ENTERED))
        self.clock.sleep(30)
        again = book.enter("another note")
        self.assertEqual(again, first)
        (book.root / "notes.txt").write_text("not a checkpoint")
        self.assertEqual(book.numbers(), [1])
        self.assertEqual(sorted(path.name for path in book.root.iterdir()), ["1.entered.json", "notes.txt"])
        self.assertEqual(first.line(""), "1 entered  entered 2027-01-15T08:00:00Z")
        self.assertEqual((first.acknowledgement("CHECKPOINT 1 READ : x"), first.token), ("", ""))

    def test_a_step_is_published_whole_and_never_over_a_file_that_is_there(self):
        book = self.book()
        target = book.root / "1.review.json"
        self.assertTrue(book._publish(target, {"a": 1}))
        self.assertFalse(book._publish(target, {"a": 2}))
        self.assertEqual((json.loads(target.read_text()), [path.name for path in book.root.iterdir()]),
                         ({"a": 1}, ["1.review.json"]))

    def test_there_is_nothing_to_wait_for_before_a_checkpoint_is_entered(self):
        with self.assertRaisesRegex(CheckpointError, "no checkpoint was entered.*`checkpoint enter` first"):
            self.book().wait()
        self.assertEqual(self.clock.slept, [])

    def test_a_wait_is_one_command_that_only_looks_at_the_task_directory(self):
        book = self.book()
        book.enter("draft")
        started = self.clock()
        self.assertIsNone(book.wait())
        # 540 seconds in one call: 108 looks five seconds apart, and nothing written
        self.assertEqual((self.clock() - started, self.clock.slept), (540, [5.0] * 108))
        self.assertEqual([path.name for path in book.root.iterdir()], ["1.entered.json"])
        self.clock.slept.clear()
        self.assertIsNone(book.wait(timeout=12, interval=5))
        self.assertEqual(self.clock.slept, [5, 5, 2])  # no sleep runs past the deadline
        self.clock.slept.clear()
        self.assertIsNone(book.wait(timeout=2, interval=0))
        self.assertEqual(self.clock.slept, [1.0, 1.0])  # never a busy loop
        self.assertEqual(book.current().state(""), ENTERED)  # a timeout releases nothing

    def test_the_review_resumes_the_wait_within_one_look_and_is_consumed_once(self):
        book = self.book()
        book.enter("draft")
        started = self.clock()
        self.schedule(93, lambda: book.deliver(REVISE, "Fix the table.\nThen wait again.\n"))
        reviewed = book.wait()
        self.assertEqual((reviewed.number, reviewed.decision, reviewed.text), (1, REVISE, "Fix the table.\nThen wait again."))
        self.assertEqual((self.clock() - started, reviewed.delivered_at - started, reviewed.consumed_at - started),
                         (95, 95, 95))  # delivered during the 19th look's sleep, read at the next look
        self.assertEqual(reviewed.state(""), CONSUMED)
        receipt = json.loads((book.root / "1.consumed.json").read_text())
        self.assertEqual((receipt["number"], receipt["id"], receipt["token"]), (1, reviewed.id, reviewed.token))
        self.assertEqual(reviewed.acknowledge_with,
                         "CHECKPOINT 1 READ %s: <what the review asks of you, in your own words>" % reviewed.token)
        with self.assertRaisesRegex(CheckpointError, r"checkpoint 1 already has its review \(revise, read 2027.*"
                                                     r"nothing new to wait for, and this is not a new review"):
            book.wait()
        self.assertEqual(json.loads((book.root / "1.consumed.json").read_text()), receipt)

    def test_two_competing_waits_receive_one_review_between_them(self):
        """Reviewer's case (DRAFT-FINDINGS-1, 1): both waits are held just before they publish
        the receipt.  The link lets one through; the other must not return the review as its own."""
        book, rival = self.book(), self.book()
        book.enter("draft")
        book.deliver(REVISE, "Fix the table.")
        publish, won = book._publish, []

        def held(path, record):
            if path.name == "1.consumed.json":
                won.append(rival.wait())  # the rival publishes its receipt first
            return publish(path, record)
        book._publish = held
        with self.assertRaisesRegex(CheckpointError, "already has its review.*this is not a new review"):
            book.wait()
        self.assertEqual([item.text for item in won], ["Fix the table."])
        self.assertEqual([path.name for path in book.root.glob("*.consumed.json")], ["1.consumed.json"])

    def test_real_concurrent_waits_and_deliveries_have_one_winner_each(self):
        book = Checkpoints(self.root / "task", time.time, time.sleep)
        book.enter("draft")
        gate = threading.Barrier(8)

        def race(action):
            results = []

            def run(index):
                gate.wait()
                try:
                    results.append(("won", action(index)))
                except CheckpointError as error:
                    results.append(("lost", str(error)))
            threads = [threading.Thread(target=run, args=(index,)) for index in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            return results
        delivered = race(lambda index: book.deliver(REVISE, "review %d" % index))
        winners = [item.text for outcome, item in delivered if outcome == "won"]
        self.assertEqual((len(winners), book.current().text), (1, winners[0]))
        for outcome, message in delivered:
            if outcome == "lost":
                self.assertRegex(message, "already has its review|by someone else at the same moment")
        consumed = race(lambda index: book.wait(timeout=0))
        self.assertEqual([item.text for outcome, item in consumed if outcome == "won"], winners)
        self.assertEqual(sorted(path.name for path in book.root.iterdir()),
                         ["1.consumed.json", "1.entered.json", "1.review.json"])

    def test_a_delivery_that_loses_the_race_is_not_reported_as_delivered(self):
        """Reviewer's case (DRAFT-FINDINGS-1, 2): two supervisors deliver at the same moment."""
        book, rival = self.book(), self.book()
        book.enter("draft")
        publish = book._publish

        def held(path, record):
            rival.deliver(RELEASE, "The rival's review.")
            return publish(path, record)
        book._publish = held
        with self.assertRaisesRegex(CheckpointError, "given a review by someone else at the same moment: "
                                                     "yours was not delivered"):
            book.deliver(REVISE, "Mine.")
        self.assertEqual((book.current().decision, book.current().text), (RELEASE, "The rival's review."))

    def test_a_receipt_nobody_read_is_recovered_without_a_second_delivery(self):
        """Reviewer's case (DRAFT-FINDINGS-1, 3): the wait dies after the receipt and before the
        agent sees the text.  Consumed is not acknowledged, and the text can be had again."""
        book = self.book()
        with self.assertRaisesRegex(CheckpointError, "no review has been read at a checkpoint yet"):
            book.again()
        book.enter("draft")
        with self.assertRaisesRegex(CheckpointError, "no review has been read"):
            book.again()  # entered, and delivered below, are not consumed
        book.deliver(REVISE, "Fix the table.")
        book.wait()  # the receipt is published; the output never reaches the agent
        receipt = (book.root / "1.consumed.json").read_text()
        self.assertEqual(book.current().state(book.journal()), CONSUMED)
        self.assertRegex(book.current().line(book.journal()), "^1 consumed ")
        with self.assertRaisesRegex(CheckpointError, "`checkpoint review` prints it again"):
            book.wait()
        self.clock.sleep(600)
        seen = book.again()
        self.assertEqual((seen.number, seen.text, seen.token), (1, "Fix the table.", book.current().token))
        self.assertEqual(book.again(), seen)  # as often as needed
        self.assertEqual(((book.root / "1.consumed.json").read_text(), len(list(book.root.iterdir()))), (receipt, 3))
        with self.assertRaisesRegex(CheckpointError, "already has its review"):
            book.deliver(REVISE, "Fix the table.")  # the supervisor cannot send it twice either
        self.acknowledge(book)
        self.assertEqual(book.current().state(book.journal()), ACKNOWLEDGED)
        book.enter("draft 2")
        self.assertEqual(book.again().number, 1)  # until checkpoint 2 has a review that was read

    def test_two_decisions_in_sequence_each_reach_their_own_checkpoint_only(self):
        book = self.book()
        book.enter("draft 1")
        first = book.deliver(REVISE, "Fix the table.")
        self.assertEqual((first.state(""), book.wait().token), (DELIVERED, first.token))
        with self.assertRaisesRegex(CheckpointError, r"checkpoint 1 already has its review \(revise, read\): "
                                                     "nothing was delivered"):
            book.deliver(RELEASE, "Go ahead.")
        # a copy of the first review left where the second one belongs, before checkpoint 2 exists
        stale = (book.root / "1.review.json").read_text()
        (book.root / "2.review.json").write_text(stale)
        self.assertEqual((book.numbers(), book.current().number), ([1], 1))
        self.clock.sleep(60)
        second = book.enter("draft 2")
        self.assertEqual((second.number, second.state(""), second.decision), (2, ENTERED, ""))
        self.assertNotEqual(second.id, first.id)
        self.assertEqual(second.ignored, "it was not written for this checkpoint (it names checkpoint 1, id %s)" % first.id)
        self.assertIn("ignored a review file: it was not written", second.line(""))
        self.assertIsNone(book.wait(timeout=30))  # the stale file releases nothing
        self.assertFalse((book.root / "2.consumed.json").exists())
        released = book.deliver(RELEASE, "Go ahead.")
        self.assertEqual((released.number, released.decision, released.ignored), (2, RELEASE, ""))
        self.assertEqual((book.root / "2.ignored.json").read_text(), stale)
        with self.assertRaisesRegex(CheckpointError, r"already has its review \(release, not read yet\)"):
            book.deliver(RELEASE, "Go ahead, again.")
        self.assertEqual(book.wait().text, "Go ahead.")
        self.assertNotEqual(released.token, first.token)
        self.assertEqual([item.decision for item in book.all()], [REVISE, RELEASE])
        self.assertEqual(sorted(path.name for path in book.root.glob("*.consumed.json")),
                         ["1.consumed.json", "2.consumed.json"])
        third = book.enter("the next deliverable")
        self.assertEqual((third.number, third.state("")), (3, ENTERED))

    def test_an_acknowledgement_names_its_checkpoint_and_quotes_its_review(self):
        book = self.book()
        book.enter("draft 1")
        book.deliver(REVISE, "Fix the table.")
        first = book.wait()
        self.acknowledge(book, token="0" * 12)  # not this review's token
        self.acknowledge(book, number=2)  # not this checkpoint
        self.assertEqual((first.state(book.journal()), first.acknowledgement(book.journal())), (CONSUMED, ""))
        self.acknowledge(book)
        self.assertEqual(first.state(book.journal()), ACKNOWLEDGED)
        self.assertEqual(first.acknowledgement(book.journal()),
                         "- CHECKPOINT 1 READ %s: fix the table" % first.token)
        book.enter("draft 2")
        book.deliver(RELEASE, "Go ahead.")
        second = book.wait()
        self.assertEqual(second.state(book.journal()), CONSUMED)  # the first acknowledgement is not the second
        self.acknowledge(book, words="released")
        self.assertEqual(second.state(book.journal()), ACKNOWLEDGED)
        self.assertRegex(second.line(book.journal()),
                         r"^2 acknowledged  entered \S+  release %s delivered \S+  consumed \S+$" % second.token)

    def test_a_review_is_refused_when_nobody_waits_for_it_or_it_says_nothing(self):
        book = self.book()
        with self.assertRaisesRegex(CheckpointError, "has not entered a checkpoint: nothing was delivered"):
            book.deliver(RELEASE, "Go ahead.")
        book.enter("draft")
        with self.assertRaisesRegex(CheckpointError, "the review is empty"):
            book.deliver(REVISE, " \n")
        with self.assertRaisesRegex(ValueError, "a review decides revise or release"):
            book.deliver("approve", "Go ahead.")
        self.assertEqual([path.name for path in book.root.iterdir()], ["1.entered.json"])

    def test_a_file_that_is_no_review_record_is_never_read_as_one(self):
        book = self.book()
        book.root.mkdir(parents=True)
        (book.root / "1.review.json").write_text("GO-AHEAD")  # prepared by hand, before anyone waited
        entered = book.enter("draft")
        self.assertEqual((entered.state(""), entered.ignored), (ENTERED, "it is not a review record"))
        for content in ('["release"]', '{"decision": "approve", "text": "x", "at": 1}',
                        '{"decision": "release", "text": 5, "at": 1}', '{"decision": "release", "text": "x"}'):
            (book.root / "1.review.json").write_text(content)
            self.assertEqual(book.current().ignored, "it is not a review record", content)
        (book.root / "1.consumed.json").write_text('{"at": 1}')  # a receipt without a review proves nothing
        self.assertIsNone(book.current().consumed_at)
        self.assertIsNone(book.wait(timeout=10))


class SupervisorCheckpointTest(Scheduled, SupervisorCase):
    """The supervisor's side: it types nothing, and it keeps watching the session."""

    def inner(self, supervisor):
        return self.book(supervisor.task.work_dir)

    def test_watch_returns_at_once_when_the_inner_agent_already_waits(self):
        supervisor = self.running([WAIT_SCREEN], working="esc to interrupt")
        self.inner(supervisor).enter("draft pull request 7, mail jane@example.com")
        result = supervisor.checkpoint_watch(540, None, None)
        self.assertEqual((result["event"], result["waited"]), ("entered", "0s"))
        self.assertRegex(result["checkpoint"], "^1 entered  entered ")
        self.assertEqual(result["note"], "draft pull request 7, mail [REDACTED:email]")
        self.assertEqual(result["acknowledgement"], "(none in the journal)")
        entry = supervisor.ledger.entries()[-1]
        self.assertEqual((entry["kind"], entry["data"]["event"]), ("observation", "entered"))
        self.assertEqual(supervisor.checkpoint_status(), {"checkpoints": [result["checkpoint"]]})

    def test_watch_sees_the_checkpoint_entered_while_it_watches_the_screen(self):
        supervisor = self.running([BUSY + "\nstep %s" % ("x" * n) for n in range(60)], working="esc to interrupt")
        self.assertEqual(supervisor.checkpoint_status(), {"checkpoints": ["(none entered)"]})
        self.schedule(31, lambda: self.inner(supervisor).enter("draft"))
        result = supervisor.checkpoint_watch(540, None, None)
        self.assertEqual((result["event"], result["waited"]), ("entered", "32s"))
        timed_out = self.running([BUSY + "\nstep %s" % ("x" * n) for n in range(60)], rounds=[])
        (timed_out.task.work_dir / "checkpoints" / "1.entered.json").unlink()
        self.assertEqual(timed_out.checkpoint_watch(20, None, None)["event"], "timeout")
        self.assertEqual(timed_out.checkpoint_watch(20, None, None)["checkpoint"], "(none entered)")

    def test_a_prompt_or_an_exit_is_seen_while_waiting_for_the_checkpoint(self):
        """Task n9: a 570-second wait on the journal alone left a real approval prompt standing."""
        supervisor = self.running([BUSY, ASK], attention=r"proceed\?", working="esc to interrupt")
        self.schedule(300, lambda: self.inner(supervisor).enter("draft"))
        result = supervisor.checkpoint_watch(540, None, None)
        self.assertEqual((result["event"], result["waited"], result["checkpoint"]), ("attention", "4s", "(none entered)"))
        gone = self.running([BUSY])
        self.sim.dead = 1
        self.inner(gone).enter("draft")  # entered, but the session is gone: that comes first
        result = gone.checkpoint_watch(540, None, None)
        self.assertEqual((result["event"], result["detail"]), ("exited", "exit code 1"))
        self.assertEqual(gone.task.data["state"], "exited")

    def test_a_goal_that_paused_without_entering_is_a_quiet_session_not_an_exited_one(self):
        """Task n9: after nine blocked endings the CLI showed "Goal paused" and tmux stayed alive."""
        paused = "⏺ Still waiting for the review.\n  Goal paused · send a message to continue\n" + IDLE
        supervisor = self.running([paused], working="esc to interrupt")
        result = supervisor.checkpoint_watch(540, None, None)
        self.assertEqual((result["event"], result["waited"], result["detail"]), ("quiet", "16s", ""))
        self.assertEqual(supervisor.send("Enter the checkpoint and wait there.")["waited"], "2s")

    def test_delivery_types_nothing_and_is_proven_by_receipt_and_acknowledgement(self):
        supervisor = self.running([WAIT_SCREEN], working="esc to interrupt")
        book = self.inner(supervisor)
        book.enter("draft")
        with self.assertRaisesRegex(Refused, "not seen to end within 60s: nothing was sent"):
            supervisor.send("here is the review", timeout=60)  # the wait is a tool call in flight
        self.schedule(4, book.wait)  # the inner wait's next look, four seconds after the delivery
        self.schedule(24, lambda: self.acknowledge(book))
        result = supervisor.checkpoint_deliver(REVISE, "Fix the table, `make check`, then wait again.", 180)
        self.assertEqual((result["event"], result["waited"], result["consumed_after"]), ("acknowledged", "24s", "4.0s"))
        self.assertRegex(result["checkpoint"], r"^1 acknowledged  entered \S+  revise [0-9a-f]{12} delivered \S+  consumed \S+$")
        self.assertRegex(result["acknowledgement"], r"^- CHECKPOINT 1 READ [0-9a-f]{12}: fix the table$")
        self.assertEqual(self.sim.sent, [])
        delivered, observed, outcome = supervisor.ledger.entries()[-3:]
        token = book.current().token
        self.assertEqual((delivered["kind"], delivered["data"]),
                         ("checkpoint", {"event": "delivered", "number": 1, "decision": "revise", "review": token}))
        self.assertIn("`make check`", (supervisor.task.dir / delivered["evidence"]["file"]).read_text())
        self.assertEqual((observed["kind"], observed["data"]["event"]), ("observation", "acknowledged"))
        self.assertEqual(outcome["data"], {"event": "acknowledged", "number": 1, "state": "acknowledged", "review": token})
        # acknowledged: the next watch waits for the next checkpoint, and a second review is refused
        with self.assertRaisesRegex(CheckpointError, "already has its review"):
            supervisor.checkpoint_deliver(RELEASE, "Go ahead.", 180)
        self.schedule(10, lambda: book.enter("draft 2"))
        self.assertEqual(supervisor.checkpoint_watch(540, None, 600)["event"], "entered")

    def during_delivery(self, supervisor, action):
        """Run ``action`` after the review is published and before the supervisor starts to watch."""
        append = supervisor.ledger.append

        def appended(kind, data=None, evidence=None):
            entry = append(kind, data, evidence)
            if kind == "checkpoint" and data["event"] == "delivered":
                action()
            return entry
        supervisor.ledger.append = appended

    def test_an_acknowledgement_written_before_the_watch_starts_is_not_missed(self):
        """Reviewer's case (DRAFT-FINDINGS-2, a): the agent acknowledges before the snapshot."""
        supervisor = self.running([WAIT_SCREEN], working="esc to interrupt")
        book = self.inner(supervisor)
        book.enter("draft")
        self.during_delivery(supervisor, lambda: (book.wait(), self.acknowledge(book)))
        result = supervisor.checkpoint_deliver(REVISE, "Fix the table.", 180)
        self.assertEqual((result["event"], result["waited"], result["checkpoint"][:14]),
                         ("acknowledged", "0s", "1 acknowledged"))
        self.assertNotIn("latest", result)

    def test_an_acknowledgement_followed_at_once_by_the_next_entry_is_still_this_one_s(self):
        """Reviewer's case (DRAFT-FINDINGS-2, b): the watch follows the checkpoint that was
        delivered to, not whichever is current."""
        supervisor = self.running([WAIT_SCREEN], working="esc to interrupt")
        book = self.inner(supervisor)
        book.enter("draft")
        self.during_delivery(supervisor, lambda: (book.wait(), self.acknowledge(book), book.enter("draft 2")))
        result = supervisor.checkpoint_deliver(REVISE, "Fix the table.", 180)
        self.assertEqual((result["event"], result["checkpoint"][:14], result["latest"][:9]),
                         ("acknowledged", "1 acknowledged", "2 entered"))
        self.assertEqual(supervisor.ledger.entries()[-1]["data"]["state"], "acknowledged")
        self.assertEqual(supervisor.checkpoint_watch(540, None, None)["event"], "entered")  # now it is 2's turn
        # the same two orderings, with the acknowledgement arriving while the watch runs
        self.schedule(2, book.wait)
        self.schedule(4, lambda: (self.acknowledge(book), book.enter("draft 3")))
        result = supervisor.checkpoint_deliver(RELEASE, "Go ahead.", 180)
        self.assertEqual((result["event"], result["checkpoint"][:14], result["latest"][:9]),
                         ("acknowledged", "2 acknowledged", "3 entered"))

    def test_a_review_nobody_reads_is_not_a_delivery_that_succeeded(self):
        supervisor = self.running([WAIT_SCREEN], working="esc to interrupt", attention=r"proceed\?")
        book = self.inner(supervisor)
        book.enter("draft")
        result = supervisor.checkpoint_deliver(REVISE, "Fix the table.", 60)
        self.assertEqual((result["event"], result["waited"]), ("timeout", "60s"))  # a still screen is not `quiet` here
        self.assertRegex(result["checkpoint"], "^1 delivered ")
        self.assertNotIn("consumed_after", result)
        self.assertEqual(supervisor.ledger.entries()[-1]["data"]["state"], "delivered")
        book.wait()
        result = supervisor.checkpoint_watch(60, None, None)  # read, never acknowledged
        self.assertEqual((result["event"], result["checkpoint"][:10]), ("timeout", "1 consumed"))
        self.sim.screens = [ASK]
        self.assertEqual(supervisor.checkpoint_watch(60, None, None)["event"], "attention")
        self.schedule(6, lambda: book.enter("draft 2"))  # it went on without acknowledging
        self.sim.screens = [WAIT_SCREEN]
        result = supervisor.checkpoint_watch(60, None, None)
        self.assertEqual((result["event"], result["checkpoint"][:10], result["latest"][:9]),
                         ("entered", "1 consumed", "2 entered"))
        self.assertEqual(supervisor.checkpoint_deliver(RELEASE, "Go ahead.", 0)["event"], "timeout")

    def test_a_session_that_exited_is_given_nothing_and_loses_nothing(self):
        supervisor = self.running([WAIT_SCREEN], working="esc to interrupt")
        book = self.inner(supervisor)
        book.enter("draft")
        before = supervisor.task.dir.joinpath("task.json").read_text()
        self.sim.dead = 137
        with self.assertRaisesRegex(Refused, r"has exited \(exit code 137\): nothing was delivered.*still on disk"):
            supervisor.checkpoint_deliver(RELEASE, "Go ahead.", 180)
        self.sim.sessions.clear()
        with self.assertRaisesRegex(Refused, r"has exited \(session gone\): nothing was delivered"):
            supervisor.checkpoint_deliver(RELEASE, "Go ahead.", 180)
        self.assertEqual((book.current().state(""), self.kinds(supervisor)), (ENTERED, []))
        self.assertEqual(supervisor.task.dir.joinpath("task.json").read_text(), before)
        # relaunched, the same checkpoint is still the one to wait at and to deliver to
        self.sim.dead = None
        self.sim.sessions["autopilot-t1"] = []
        self.assertEqual(book.enter("again").number, 1)
        self.schedule(2, book.wait)
        self.schedule(4, lambda: self.acknowledge(book))
        self.assertEqual(supervisor.checkpoint_deliver(RELEASE, "Go ahead.", 180)["event"], "acknowledged")
        with self.assertRaisesRegex(Refused, "has not entered|no session yet"):
            self.supervisor(session="").checkpoint_watch(10, None, None)


class CheckpointCliTest(Scheduled, CliCase):
    def test_the_inner_agent_enters_and_waits_with_two_commands(self):
        directory = self.root / "task dir"
        note = self.root / "note.md"
        note.write_text("Draft pull request 7: `make check` exits 0.\n")
        out = self.ok("checkpoint", "enter", "--dir", str(directory), "--note-file", str(note))
        self.assertIn("checkpoint: 1\nstate: entered\nnext: run `checkpoint wait --dir %s`" % directory, out)
        book = self.book(directory)
        self.assertEqual(book.current().note, "Draft pull request 7: `make check` exits 0.")
        code, out = self.run_cli("checkpoint", "wait", "--dir", str(directory), "--timeout", "20", "--interval", "10")
        self.assertEqual((code, self.clock.slept[-2:]), (4, [10, 10]))
        self.assertEqual(out, "state: waiting\nnext: no review yet, and that is not a go-ahead: run the same "
                              "command again, and nothing else\n")
        self.schedule(7, lambda: book.deliver(REVISE, "Fix the table.\nKeep the draft."))
        out = self.ok("checkpoint", "wait", "--dir", str(directory), sleep=lambda s: self.clock.sleep(s))
        token = book.current().token
        self.assertEqual(out, "checkpoint: 1\ndecision: revise\n--- review ---\nFix the table.\nKeep the draft.\n\n"
                              "acknowledge: append this line to your journal now, completed: CHECKPOINT 1 READ %s: "
                              "<what the review asks of you, in your own words>\n"
                              "next: make the changes, then `checkpoint enter` again and wait again\n" % token)
        code, out = self.run_cli("checkpoint", "wait", "--dir", str(directory))
        self.assertEqual(code, 2)
        self.assertIn("error: checkpoint 1 already has its review", out)
        again = self.ok("checkpoint", "review", "--dir", str(directory))
        self.assertRegex(again, r"checkpoint: 1\ndecision: revise\nrepeat: this is the review checkpoint 1 received on "
                                r"\S+, printed again: it is not a new review\n--- review ---\nFix the table.\n"
                                r"Keep the draft.\n\nacknowledge: append this line to your journal now, completed: "
                                r"CHECKPOINT 1 READ %s: " % token)
        self.acknowledge(book)
        self.assertIn("acknowledge: already in your journal\n", self.ok("checkpoint", "review", "--dir", str(directory)))
        self.assertIn("checkpoint: 2", self.ok("checkpoint", "enter", "--dir", str(directory), "--note", "second draft"))
        book.deliver(RELEASE, "Go ahead.")
        out = self.ok("checkpoint", "wait", "--dir", str(directory))
        self.assertIn("decision: release", out)
        self.assertIn("next: this checkpoint is released: take the step it held back", out)

    def test_the_supervisor_watches_delivers_and_reads_the_status(self):
        self.new_task()
        self.ok("launch", "t1", "--working", "esc to interrupt", "--attention", r"proceed\?", "--", "claude")
        self.sim.screens = [WAIT_SCREEN]
        self.assertEqual(self.ok("checkpoint", "status", "t1"), "checkpoints:\n  (none entered)\n")
        code, out = self.run_cli("checkpoint", "watch", "t1", "--timeout", "6", "--interval", "3", "--quiet", "60")
        self.assertEqual(code, 4)
        self.assertIn("event: timeout", out)
        code, out = self.run_cli("checkpoint", "deliver", "t1", "--release", "Go", "ahead.")
        self.assertEqual(code, 2)
        self.assertIn("has not entered a checkpoint: nothing was delivered", out)
        book = self.book(Task.load(self.home, "t1").work_dir)
        book.enter("draft")
        self.assertIn("event: entered", self.ok("checkpoint", "watch", "t1"))
        review = self.root / "review.md"
        review.write_text("Fix the table, then `make check`.\n")
        code, out = self.run_cli("checkpoint", "deliver", "t1", "--revise", "--file", str(review), "--timeout", "10")
        self.assertEqual(code, 4)
        self.assertIn("event: timeout", out)
        self.assertEqual(book.current().text, "Fix the table, then `make check`.")
        book.wait()
        self.acknowledge(book)
        # acknowledged between two calls: the next watch says so at once, and says it once
        self.assertIn("event: acknowledged\ndetail: \nwaited: 0s\n", self.ok("checkpoint", "watch", "t1"))
        code, out = self.run_cli("checkpoint", "watch", "t1", "--quiet", "4")
        self.assertEqual((code, out.splitlines()[0]), (4, "event: quiet"))
        self.assertRegex(self.ok("checkpoint", "status", "t1"), r"checkpoints:\n  1 acknowledged  entered ")
        book.enter("draft 2")
        self.schedule(2, book.wait)
        self.schedule(4, lambda: self.acknowledge(book))
        out = self.ok("checkpoint", "deliver", "t1", "--release", "Go", "ahead.", sleep=lambda s: self.clock.sleep(s))
        self.assertIn("event: acknowledged", out)
        self.assertIn("consumed_after: 2.0s", out)
        self.assertEqual(self.sim.sent, [])

    def test_the_review_text_may_follow_the_options_on_every_python(self):
        """CI of this change, Python 3.9 and 3.10: `checkpoint deliver t1 --release Go ahead.`
        ended in "unrecognized arguments: Go ahead." (argparse before 3.12)."""
        after = ["checkpoint", "deliver", "t1", "Go", "ahead.", "--release"]
        self.assertEqual(_arguments_first(["checkpoint", "deliver", "t1", "--release", "Go", "ahead."]), after)
        self.assertEqual(_arguments_first(["checkpoint", "deliver", "--release", "t1", "Go", "ahead."]), after)
        self.assertEqual(_arguments_first(after), after)
        self.assertEqual(
            _arguments_first(["--json", "checkpoint", "deliver", "--timeout", "0", "t1", "--revise", "Fix",
                              "--file=r.md", "it."]),
            ["--json", "checkpoint", "deliver", "t1", "Fix", "it.", "--timeout", "0", "--revise", "--file=r.md"])
        self.assertEqual(_arguments_first(["checkpoint", "deliver", "t1", "--file", "r.md", "--revise"]),
                         ["checkpoint", "deliver", "t1", "--file", "r.md", "--revise"])
        for other in (["checkpoint", "watch", "t1", "--timeout", "5"], ["checkpoint", "wait", "--dir", "d"],
                      ["send", "t1", "--now", "checkpoint", "deliver"], ["checkpoint"]):
            self.assertEqual(_arguments_first(other), other)
        # each supported ordering, through the parser, whatever the Python
        parser = build_parser()
        for argv in (["checkpoint", "deliver", "t1", "--release", "Go", "ahead."],
                     ["checkpoint", "deliver", "--release", "t1", "Go", "ahead."],
                     ["checkpoint", "deliver", "t1", "Go", "ahead.", "--release"],
                     ["checkpoint", "deliver", "--timeout", "0", "t1", "--release", "Go", "ahead."],
                     ["--json", "checkpoint", "deliver", "t1", "--release", "--timeout=0", "Go", "ahead."]):
            args = parser.parse_args(_arguments_first(argv))
            self.assertEqual((args.task, args.text, args.release, args.revise), ("t1", ["Go", "ahead."], True, False), argv)
        args = parser.parse_args(_arguments_first(["checkpoint", "deliver", "t1", "--revise", "--file", "r.md"]))
        self.assertEqual((args.task, args.text, args.file, args.revise), ("t1", [], "r.md", True))

    def test_the_prompt_carries_the_protocol_only_when_asked(self):
        self.new_task()
        self.ok("prompt", "t1", "--goal", "Do it", "--accept", "done")
        self.assertNotIn("checkpoint", Task.load(self.home, "t1").prompt_path(1).read_text())
        self.ok("prompt", "t1", "--goal", "Do it", "--accept", "done", "--pr", "--checkpoint")
        text = Task.load(self.home, "t1").prompt_path(1).read_text()
        launcher, directory = self.app().launcher, Task.load(self.home, "t1").work_dir
        policy = text.split("## Policy\n")[1].split("\n\n## ")[0]
        self.assertIn("`%s checkpoint enter --dir %s --note-file <file>`" % (launcher, directory), policy)
        self.assertIn("`%s checkpoint wait --dir %s` with the longest timeout" % (launcher, directory), policy)
        for expected in ("not in turns", "opened as a draft", "run the same command again",
                         "append the acknowledgement line", "only `release` lets you",
                         "never release a checkpoint"):
            self.assertIn(expected, policy)
        spaced = GoalPrompt.compose("x", journal="j", scripts="s", autopilot="ap", acceptance=["y"],
                                    checkpoint="'/my tasks/t1'")
        self.assertIn(CHECKPOINT_POLICY.format(autopilot="ap", directory="'/my tasks/t1'"), spaced.policies)
