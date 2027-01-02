"""The materiality rule, alone and on the path from a worker's report to the supervisor's model.

``python3 -m tests.test_materiality`` replays the scenario and prints what it measured.
"""
import contextlib
import importlib.util
import io
import json
import sys
import unittest

from .support import Case, SKILL, TmuxSim
from autopilot.cli import OBSERVE_LIMIT, build_parser
from autopilot.message_mcp import serve_messaging
from autopilot.messaging import DIRECT, INNER, MAX_CONTENT, SUPERVISOR, USER, Principal
from autopilot.prompt import GoalPrompt
from autopilot.runner import Result
from autopilot.task import Task

REPORT = {}


def standalone():
    """The decision core loaded from its file, with nothing of the package around it."""
    spec = importlib.util.spec_from_file_location("materiality_alone", SKILL / "lib/autopilot/materiality.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def seen(topic, metric, impact, decision, value=None, task="declared"):
    return {"task": task, "topic": topic, "metric": metric, "impact": impact, "decision": decision, "value": value}


LATENCY = ("checkout", "p95 latency")
COST = ("成本", "每日费用")
COVERAGE = ("quality", "branch coverage")
# (what the worker wrote, the event it declared, whether the supervisor must see it)
SCENARIO = [
    # performance: jitter far below what a user notices, measured again and again
    ("p95 212 ms, budget 250 ms", seen(*LATENCY, "none", "unchanged", "212 ms"), False),
    ("p95 213 ms", seen(*LATENCY, "none", "unchanged", "213 ms"), False),
    ("p95 211 ms", seen(*LATENCY, "none", "unchanged", "211 ms"), False),
    ("p95 212.4 ms", seen(*LATENCY, "none", "unchanged", "212.4 ms"), False),
    # small, and over the line
    ("p95 250.4 ms is over the 250 ms budget", seen(*LATENCY, "limit", "hold the release", "250.4 ms"), True),
    ("p95 250.6 ms, still over", seen(*LATENCY, "limit", "hold the release", "250.6 ms"), True),
    ("p95 231 ms after the index fix", seen(*LATENCY, "recovery", "release unblocked", "231 ms"), True),
    ("p95 230 ms", seen(*LATENCY, "none", "unchanged", "230 ms"), False),
    # storage: large, and beside the point
    ("cache grew from 48 GB to 96 GB of a 4 TB volume",
     seen("storage", "cache bytes", "none", "unchanged", 96_000_000_000), False),
    # cost, in another language and unit: a conclusion, its repeats, its change
    ("每日费用 ¥1,280，超出预算", seen(*COST, "material", "改用批处理", "¥1,280"), True),
    ("每日费用 ¥1,284", seen(*COST, "material", "改用批处理", "¥1,284"), False),
    ("每日费用 ¥1,279", seen(*COST, "material", "改用批处理", "¥1,279"), False),
    ("每日费用 ¥1,281，批处理不可用", seen(*COST, "material", "保持现状", "¥1,281"), True),
    ("每日费用 ¥1,280", seen(*COST, "none", "unchanged", "¥1,280"), False),
    ("每日费用 ¥1,283", seen(*COST, "material", "保持现状", "¥1,283"), False),
    # quality: failure, missing evidence and a detail the user asked for
    ("branch coverage 99.98%, the gate is 100%", seen(*COVERAGE, "failure", "fix the gap", "99.98%"), True),
    ("branch coverage 99.98% again", seen(*COVERAGE, "failure", "fix the gap", "99.98%"), True),
    ("the coverage report is missing for python 3.9", seen(*COVERAGE, "unknown", "rerun", None), True),
    ("coverage per module, as the user asked", seen(*COVERAGE, "user", "unchanged", {"cli": 100}), True),
    ("coverage no longer needs watching", seen(*COVERAGE, "none", "stop measuring", "100%"), True),
    # undeclared is not the same as none, and malformed input is never trusted
    ("p95 209 ms, impact not judged", {"topic": "checkout", "metric": "p95 latency", "decision": "unchanged"}, True),
    ("an empty event", {}, True),
    ("impact in another spelling", seen(*LATENCY, "None", "unchanged"), True),
    ("impact as a number", seen(*LATENCY, 0, "unchanged"), True),
    ("no decision", {"topic": "checkout", "metric": "p95 latency", "impact": "none"}, True),
    ("no metric", {"topic": "checkout", "impact": "none", "decision": "unchanged"}, True),
    ("an event that is not an object", "none", True),
    ("an event naming another task", seen(*LATENCY, "none", "unchanged", task="control"), True),
]


class DecisionTest(unittest.TestCase):
    def setUp(self):
        self.core = standalone()

    def test_the_core_loads_alone_and_answers_with_a_bool(self):
        self.assertNotIn("autopilot", self.core.__name__)
        for event in (seen(*LATENCY, "none", "unchanged"), seen(*LATENCY, "limit", "hold"), None, 3, []):
            self.assertIs(type(self.core.should_surface(event)), bool)
        self.assertEqual(self.core.identity(seen(*COST, "none", "unchanged")), ("declared", *COST))

    def test_an_ordinary_measurement_stays_quiet_whatever_its_size(self):
        for value in (0.0001, "212 ms", 96_000_000_000, "¥1,280", None, {"a": [1]}):
            self.assertFalse(self.core.should_surface(seen(*LATENCY, "none", "unchanged", value)))
        self.assertTrue(self.core.should_surface(seen(*LATENCY, "none", "stop measuring")))

    def test_every_other_impact_is_seen_first_and_only_material_repeats_are_dropped(self):
        for impact in ("failure", "limit", "unknown", "user", "recovery", "material", "something else"):
            event = seen(*LATENCY, impact, "hold")
            self.assertTrue(self.core.should_surface(event))
            self.assertEqual(self.core.should_surface(event, dict(event, value=2)), impact != "material")
        held = seen(*COST, "material", "改用批处理")
        self.assertTrue(self.core.should_surface(dict(held, decision="保持现状"), held))
        self.assertTrue(self.core.should_surface(held, dict(held, impact="recovery")))
        for other in ("task", "topic", "metric"):
            self.assertTrue(self.core.should_surface(held, dict(held, **{other: "another"})))
        for previous in (None, {}, "material", dict(held, task=None)):
            self.assertTrue(self.core.should_surface(held, previous))

    def test_missing_or_malformed_information_surfaces(self):
        whole = seen(*LATENCY, "none", "unchanged")
        for field in ("task", "topic", "metric", "impact", "decision"):
            for wrong in (None, "", "  ", 0, ["none"]):
                self.assertTrue(self.core.should_surface(dict(whole, **{field: wrong})), (field, wrong))
            self.assertTrue(self.core.should_surface({k: v for k, v in whole.items() if k != field}))
        for event in (None, "none", [], 0, {}):
            self.assertTrue(self.core.should_surface(event))

    def test_a_pressing_priority_overrides_silence(self):
        quiet, held = seen(*LATENCY, "none", "unchanged"), seen(*COST, "material", "改用批处理")
        for priority in ("high", "urgent"):
            self.assertTrue(self.core.should_surface(dict(quiet, priority=priority)))
            self.assertTrue(self.core.should_surface(dict(held, priority=priority), held))
            repeats = [dict(held, priority=priority)] * 3
            self.assertEqual([shown for _event, shown in self.core.fold(repeats)], [True] * 3)
        for priority in ("low", "normal", None, 3, ["urgent"], "URGENT"):
            self.assertFalse(self.core.should_surface(dict(quiet, priority=priority)))
            self.assertFalse(self.core.should_surface(dict(held, priority=priority), held))

    def test_a_sequence_is_judged_against_what_was_last_shown(self):
        held, quiet = seen(*COST, "material", "改用批处理"), seen(*COST, "none", "unchanged")
        shown = {}
        first = [held, quiet, held, "noise", dict(held, decision="保持现状")]
        self.assertEqual([surfaced for _event, surfaced in self.core.fold(first, shown)],
                         [True, False, False, True, True])
        self.assertEqual(list(shown), [("declared", *COST)])
        later = [dict(held, decision="保持现状"), held]
        self.assertEqual([surfaced for _event, surfaced in self.core.fold(later, shown)], [False, True])
        self.assertEqual([surfaced for _event, surfaced in self.core.fold(later)], [True, True])


class ReplayTest(Case):
    def setUp(self):
        super().setUp()
        self.machine()
        TmuxSim(self.runner)
        self.shared = self.app().shared_supervisor
        self.shared.root.mkdir(parents=True)
        self.store = self.shared.messages
        for name in ("declared", "control", "other"):
            task = Task.create(self.home, name, self.clock(), name)
            task.data.update(session="autopilot-" + name, shared_supervisor=True, shared_dispatched=True,
                             messaging=True)
            task.start_round(name, self.clock())
            task.save()
        self.supervisor = self.store.issue(SUPERVISOR)

    def call(self, token, name, **arguments):
        """One tool call over the stdio server, as an agent CLI makes it: the text it gets back."""
        request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
        output = io.StringIO()
        serve_messaging(self.store, token, io.StringIO(json.dumps(request)), output)
        result = json.loads(output.getvalue())["result"]
        self.assertNotIn("isError", result, result)
        return result["content"][0]["text"]

    def deliver(self, task, content, **extra):
        """Send one worker report; return (woke the supervisor, bytes its model then read, messages)."""
        sent = json.loads(self.call(self.store.issue(INNER, task), "send", task=task, receiver=SUPERVISOR,
                                    content=content, **extra))
        woke = any(event["event"] == "messages" and event["task"] == task
                   for event in self.shared.inbox(0)["events"])
        text = self.call(self.supervisor, "inbox", task=task)
        return sent, woke, len(text.encode()), json.loads(text)

    def test_a_report_that_changes_no_decision_never_reaches_the_supervisor(self):
        stats = {side: {"reports": 0, "notifications": 0, "inbox_bytes": 0}
                 for side in ("control", "declared")}
        missed, leaked = [], []
        for content, event, visible in SCENARIO:
            # Before: the same words with no event, which is also how a report is sent today.
            _sent, woke, size, inbox = self.deliver("control", content)
            self.assertTrue(woke and len(inbox) == 1, content)
            stats["control"]["reports"] += 1
            stats["control"]["notifications"] += woke
            stats["control"]["inbox_bytes"] += size
            sent, woke, size, inbox = self.deliver("declared", content, event=event)
            self.assertEqual((sent["surfaced"], woke, len(inbox)), (visible, visible, int(visible)), content)
            self.assertEqual(sent["status"], "unread" if visible else "read")
            self.assertEqual(sent["event"], dict({"task": "declared"}, **event) if isinstance(event, dict) else event)
            if visible:
                # What is delivered is the report as it was before: the event stays in history.
                self.assertEqual((inbox[0]["content"], "event" in inbox[0]), (content, False))
            (missed if visible and not inbox else leaked if inbox and not visible else []).append(content)
            stats["declared"]["reports"] += 1
            stats["declared"]["notifications"] += woke
            stats["declared"]["inbox_bytes"] += size if inbox else 0
        # Nothing was dropped from the evidence: every report and its event is in history.
        detail = self.call(self.supervisor, "history", task="declared", limit=100, filed=True)
        history = json.loads(detail)
        self.assertEqual([row["content"] for row in reversed(history)], [row[0] for row in SCENARIO])
        self.assertEqual([row["surfaced"] for row in reversed(history)], [row[2] for row in SCENARIO])
        self.assertEqual(history[-1]["event"]["value"], "212 ms")
        self.assertIsNone(history[-1]["read_at"])
        # A supervisor that resumes reads history: by default only what it was shown, as it was shown.
        resumed = self.call(self.supervisor, "history", task="declared", limit=100)
        before = self.call(self.supervisor, "history", task="control", limit=100)
        self.assertEqual([row["content"] for row in reversed(json.loads(resumed))],
                         [row[0] for row in SCENARIO if row[2]])
        self.assertEqual({key for row in json.loads(resumed) for key in row},
                         {key for row in json.loads(before) for key in row})
        # Pages hold only delivered reports, and the cursor walks through them without a gap.
        pages, cursor = [], 0
        while True:
            page = json.loads(self.call(self.supervisor, "history", task="declared", limit=5, before=cursor))
            if not page:
                break
            pages += page
            cursor = page[-1]["id"]
        self.assertEqual(pages, json.loads(resumed))
        stats["control"]["history_bytes"] = len(before.encode())
        stats["declared"]["history_bytes"] = len(resumed.encode())
        stats["declared"]["history_bytes_with_filed_detail"] = len(detail.encode())
        expected = sum(row[2] for row in SCENARIO)
        self.assertEqual((missed, leaked), ([], []))
        self.assertEqual(stats["control"]["notifications"], len(SCENARIO))
        self.assertEqual(stats["declared"]["notifications"], expected)
        self.assertLess(stats["declared"]["inbox_bytes"], stats["control"]["inbox_bytes"])
        self.assertLess(stats["declared"]["history_bytes"], stats["control"]["history_bytes"])
        REPORT["messages"] = dict(stats, expected_visible=expected, missed=len(missed), leaked=len(leaked))

    def test_the_same_key_in_another_task_and_an_urgent_report_are_delivered(self):
        held = seen(*COST, "material", "改用批处理")
        self.assertTrue(self.deliver("declared", "over budget", event=held)[1])
        self.assertFalse(self.deliver("declared", "over budget still", event=held)[1])
        self.assertTrue(self.deliver("other", "over budget here too", event=dict(held, task="other"))[1])
        quiet = seen(*LATENCY, "none", "unchanged")
        self.assertFalse(self.deliver("declared", "steady", event=quiet)[1])
        for priority in ("high", "urgent"):
            self.assertTrue(self.deliver("declared", "steady, look now", event=quiet, priority=priority)[1])
        self.assertFalse(self.deliver("declared", "steady", event=quiet, priority="low")[1])
        # The priority may also be stated in the event itself, and it covers a repeated material one.
        for priority in ("high", "urgent"):
            self.assertTrue(self.deliver("declared", "steady", event=dict(quiet, priority=priority))[1])
            self.assertTrue(self.deliver("declared", "over budget", event=dict(held, priority=priority))[1])
            self.assertTrue(self.deliver("declared", "over budget", event=held, priority=priority)[1])
        self.assertFalse(self.deliver("declared", "over budget", event=dict(held, priority="normal"))[1])

    def test_only_a_worker_report_takes_an_event_and_other_messages_are_untouched(self):
        worker, supervisor, user = Principal(INNER, "declared"), Principal(SUPERVISOR), Principal(USER)
        quiet = seen(*LATENCY, "none", "unchanged")
        for actor, task, receiver in ((supervisor, "declared", INNER), (supervisor, "declared", USER),
                                      (user, "declared", SUPERVISOR), (user, DIRECT, SUPERVISOR)):
            with self.assertRaisesRegex(ValueError, "only a worker's report"):
                self.store.send(actor, task, receiver, "no event here", event=quiet)
        with self.assertRaisesRegex(ValueError, "an event holds at most"):
            self.store.send(worker, "declared", SUPERVISOR, "too much", event=dict(quiet, value="x" * MAX_CONTENT))
        self.assertEqual(self.store.unread(SUPERVISOR), {})
        # Before any event exists, and for messages without one, nothing is added.
        plain = self.store.send(worker, "declared", SUPERVISOR, "plain")
        self.assertNotIn("event", plain)
        self.assertNotIn("event", self.store.history(supervisor, "declared", filed=True)[0])
        self.assertEqual(len(self.store.history(worker, "declared", filed=True)), 1)
        # A direct message and a task message can share an id: only the task's has the event.
        self.store.send(user, DIRECT, SUPERVISOR, "direct one")
        self.store.send(user, DIRECT, SUPERVISOR, "direct two")
        loud = self.store.send(worker, "declared", SUPERVISOR, "over", event=seen(*LATENCY, "limit", "hold"))
        self.assertEqual(loud["id"], 2)
        self.assertEqual({row["content"] for row in self.store.receive(supervisor)},
                         {"plain", "direct one", "direct two", "over"})
        self.store.send(worker, "declared", SUPERVISOR, "steady", event=quiet)
        for reader in (supervisor, worker):
            self.assertEqual([row["content"] for row in self.store.history(reader, "declared")], ["over", "plain"])
            self.assertFalse(any("event" in row for row in self.store.history(reader, "declared")))
            self.assertEqual([row.get("surfaced") for row in self.store.history(reader, "declared", filed=True)],
                             [False, True, None])
        for filed in (False, True):
            self.assertEqual(["event" in row for row in self.store.history(supervisor, DIRECT, filed=filed)],
                             [False, False])
        # The console still shows the user everything the agents exchanged.
        self.assertEqual(len(self.store.channel(user, "declared")), 3)
        with self.store.deleting(Task.load(self.home, "declared").data):
            pass
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM message_events").fetchone()[0], 0)

    def test_the_worker_is_told_the_principle_and_the_supervisor_where_the_rest_is(self):
        def listed(token):
            output = io.StringIO()
            serve_messaging(self.store, token, io.StringIO(json.dumps(
                {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})), output)
            return {spec["name"]: spec for spec in json.loads(output.getvalue())["result"]["tools"]}
        worker, supervisor = listed(self.store.issue(INNER, "declared")), listed(self.supervisor)
        event = worker["send"]["inputSchema"]["properties"]["event"]
        self.assertEqual(event["type"], "object")
        for word in ("none", "material", "limit", "failure", "unknown", "recovery", "user", "never by the size"):
            self.assertIn(word, event["description"])
        self.assertNotIn("event", supervisor["send"]["inputSchema"]["properties"])
        self.assertEqual(supervisor["history"]["inputSchema"]["properties"]["filed"]["type"], "boolean")
        self.assertIn("filed without delivery", supervisor["inbox"]["description"])
        self.assertNotIn("filed without delivery", worker["inbox"]["description"])
        brief = GoalPrompt.compose("Measure", journal="/j/JOURNAL.md", scripts="/j/scripts", autopilot="ap",
                                   acceptance=["Measured"]).render()
        self.assertIn("never by the size of a number. Run a repeated one through `ap observe` (`--help`", brief)
        # The usage is in the command's own help, not in every brief.
        self.assertNotIn("observe <log>", brief)
        with self.assertRaises(SystemExit), contextlib.redirect_stdout(io.StringIO()) as shown:
            build_parser().parse_args(["observe", "--help"])
        for word in ("observe <log> --task <task> -- <command>", "priority high or urgent", "unchanged"):
            self.assertIn(word, " ".join(shown.getvalue().split()))

    def test_a_producer_keeps_every_line_and_prints_only_what_needs_attention(self):
        log = self.root / "evidence" / "latency.jsonl"
        log.parent.mkdir()

        def line(event):
            return json.dumps({key: value for key, value in event.items() if key != "task"}, ensure_ascii=False)

        def observe(lines, *extra, code=0, err=""):
            """One run of a measuring command, or of stdin: (exit status, what the model reads)."""
            text = "".join(item + "\n" for item in lines)
            self.runner.on(["bench"], Result(code, text, err))
            return self.run_cli("observe", str(log), "--task", "declared", *extra, stdin=io.StringIO(text))

        events = [row[1] for row in SCENARIO if isinstance(row[1], dict) and row[1].get("task") != "control"]
        raw = [line(event) for event in events] + ["not JSON at all", '"a bare string"', ""]
        expected = [row[2] for row in SCENARIO if isinstance(row[1], dict) and row[1].get("task") != "control"]
        stats = {"lines": len(raw) - 1, "raw_bytes": len("".join(item + "\n" for item in raw[:-1]).encode())}
        # In three runs, as a check that is repeated would come: what was printed is remembered.
        printed, text = [], ""
        for start in range(0, len(raw), 11):
            code, out = observe(raw[start:start + 11], "--", "bench", "--runs", "3")
            self.assertEqual(code, 0)
            body, _mark, summary = out.partition("observed: ")
            printed += body.splitlines()
            text += out
            self.assertIn("log: %s" % log, summary)
        self.assertEqual(self.runner.argvs("bench")[0], ["bench", "--runs", "3"])
        self.assertEqual(printed, [item for item, visible in zip(raw, expected + [True, True]) if visible])
        self.assertEqual(log.read_text(encoding="utf-8").splitlines(), raw[:-1])
        stats.update(printed_lines=len(printed), model_bytes=len(text.encode()),
                     missed=sum(visible and item not in printed for item, visible in zip(raw, expected)))
        self.assertLess(stats["model_bytes"], stats["raw_bytes"])
        REPORT["producer"] = stats
        # From stdin, a repeat of what the log already showed stays quiet and a change does not.
        held = line(seen(*COST, "material", "保持现状", "¥1,290"))
        self.assertIn("surfaced: 0", observe([held])[1])
        changed = line(seen(*COST, "material", "停用", "¥2,900"))
        self.assertEqual(json.loads(self.run_cli("--json", "observe", str(log), "--task", "declared",
                                                 stdin=io.StringIO(changed + "\n"))[1])["notes"], changed + "\n")
        # A pressing priority is printed every time: an ordinary measurement and a repeated material one.
        for priority in ("high", "urgent"):
            for event in (seen(*LATENCY, "none", "unchanged", "230 ms"), seen(*COST, "material", "停用")):
                pressing = line(dict(event, priority=priority))
                for _again in range(2):
                    out = observe([pressing])[1]
                    self.assertIn(pressing, out)
                    self.assertIn("surfaced: 1", out)
        self.assertIn("surfaced: 0", observe([line(dict(seen(*COST, "material", "停用"), priority="low"))])[1])
        # Without a task nothing can be matched, so everything is printed.
        self.assertIn("surfaced: 1", self.run_cli("observe", str(log), stdin=io.StringIO(held + "\n"))[1])
        # A command that fails says so, and what it printed before failing is kept.
        code, out = observe([held], "--", "bench", code=3, err="boom")
        self.assertEqual(code, 3)
        self.assertIn("failed: exit 3: boom", out)
        self.assertEqual(log.read_text(encoding="utf-8").splitlines()[-1], held)
        # Boundaries: the log is private and complete; what is printed is redacted and bounded.
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        secret = line(seen("login", "errors", "failure", "rotate", "mail jane@example.com"))
        out = observe([secret])[1]
        self.assertNotIn("jane@example.com", out)
        self.assertIn("surfaced: 1", out)
        self.assertIn("jane@example.com", log.read_text(encoding="utf-8"))
        flood = ["garbled line %d %s" % (number, "x" * 90) for number in range(400)]
        out = observe(flood)[1]
        self.assertLess(len(out), OBSERVE_LIMIT + 400)
        shown = out.count("garbled line")
        self.assertIn("unprinted: %d more lines need attention (unreadable %d): read them in the log"
                      % (400 - shown, 400 - shown), out)
        self.assertIn("surfaced: 400", out)
        self.assertEqual(log.read_text(encoding="utf-8").splitlines()[-400:], flood)
        # Nothing long takes the place of what failed or presses: one huge line, then a failure.
        failed = line(dict(seen("login", "errors", "failure", "rotate"), priority="urgent"))
        out = observe(["X" * 17000, failed])[1]
        self.assertIn(failed, out)
        self.assertIn("X" * 2000 + " ... (15000 more characters in the log)", out)
        self.assertNotIn("unprinted", out)
        self.assertLess(out.index("XXXX"), out.index(failed))
        # A flood before them: they are printed, and what is left is counted by kind.
        limit, undeclared = line(seen(*LATENCY, "limit", "hold")), line({"topic": "checkout", "impact": ""})
        out = observe(flood + [undeclared] * 2 + [limit, failed, line(dict(seen(*LATENCY, "none", "unchanged"),
                                                                       priority="high"))])[1]
        for must in (failed, limit, '"priority": "high"'):
            self.assertIn(must, out)
        self.assertRegex(out, r"unprinted: \d+ more lines need attention \(unreadable \d+, undeclared 2\)")
        self.assertEqual(log.read_text(encoding="utf-8").splitlines()[-5:-3], [undeclared] * 2)
        # Only known words label what is left: an impact nobody defined, long or private, counts as unknown.
        odd = [line(seen(*LATENCY, "jane@example.com " + "y" * 1500 + str(number), "hold")) for number in range(80)]
        odd += [line(seen(*LATENCY, ["failure"], "hold")), line(seen(*LATENCY, "recovery", "go"))] * 2
        out = observe(odd)[1]
        self.assertLess(len(out), OBSERVE_LIMIT + 400)
        self.assertNotIn("jane@example.com", out)
        self.assertRegex(out, r"unprinted: \d+ more lines need attention \(unknown \d+(, recovery \d)?\)")
        # A log that was left readable by others is closed again.
        log.chmod(0o644)
        observe([held])
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        # A log of any length is read one line at a time and still remembers what was shown.
        self.assertIn("surfaced: 0", observe([held])[1])


if __name__ == "__main__":
    name = "tests.test_materiality"
    outcome = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromName(name))
    print(json.dumps(sys.modules[name].REPORT, indent=2))
    sys.exit(not outcome.wasSuccessful())
