import json
from unittest import mock

from .support import Case, SKILL
from autopilot.console import Console
from autopilot.console_compounding import compounding
from autopilot.console_context import snapshot as read_snapshot
from autopilot.playbook import Entry
from autopilot.task import Task


def snapshot(key, kind="tip", revision="private-r1", source="candidate private-r1 in place of built-in old"):
    entry = Entry(key, "Private title", kind=kind, body="Private text\nkind: script").dump()
    return dict(entry=entry, revision=revision, source=source)


class CompoundingTest(Case):
    def setUp(self):
        super().setUp()
        self.task = Task.create(self.home, "Job", 0, "work")
        self.console = Console(self.home, self.runner, SKILL / "assets" / "console")

    def read(self):
        self.task.save()
        path = self.task.dir / "task.json"
        before = path.read_bytes()
        result = self.console.dispatch(self.task.id, "")
        self.assertEqual(before, path.read_bytes())
        self.assertNotIn("private", json.dumps(result, allow_nan=False).lower())
        return result

    def test_dispatch_counts_only_started_prompts_and_shows_gaps(self):
        task = self.task
        task.apply(1, {"private-tip": snapshot("private-tip"),
                       "private-tool": snapshot("private-tool", "script", source="built-in 1.0")})
        self.assertEqual(self.read()["compounding"],
                         dict(started=0, applied=0, entries=0, scripts=0, candidates=0,
                              builtin=0, hits=0, pending=0, avoided=0, last=None, recent=[]))
        task.start_round("First", 0)
        self.assertEqual(self.read()["compounding"]["last"], 0)
        task.apply(2, {"private-tip": snapshot("private-tip", "policy")})
        task.start_round("Second", 10)
        task.start_round("No lessons", 20)
        task.data["rounds"].append(dict(n=4, started=None))
        task.apply(4, {"private-tool": snapshot("private-tool", "script")})
        task.apply(5, {"other": snapshot("other")})
        self.assertEqual(self.read()["compounding"],
                         dict(started=3, applied=2, entries=3, scripts=1, candidates=2,
                              builtin=1, avoided=0, hits=0, pending=0, last=10, recent=[
                                  dict(round=1, entries=2, scripts=1, hits=0, avoided=0),
                                  dict(round=2, entries=1, scripts=0, hits=0, avoided=0),
                                  dict(round=3, entries=0, scripts=0, hits=0, avoided=0)]))

    def test_avoidance_requires_same_round_lesson_revision_and_evidence(self):
        task = self.task
        task.apply(1, {"tip": snapshot("tip"), "tool": snapshot("tool", "script"),
                       "old": snapshot("old", revision=""), "unseen": snapshot("unseen")})
        task.start_round("Done", 1)
        task.saw_applicable(1, "tip")
        task.saw_applicable(1, "tool")
        task.finish_round("achieved", 2)
        task.apply(2, {"tool": snapshot("tool", "script")})
        task.start_round("Partial", 3)
        task.finish_round("partial", 4)

        def avoid(key, at, number=1, by="supervisor", note="private evidence", revision="private-r1"):
            task.obstacles.sight(key, "avoided", number, at, title=key, by=by, note=note, revision=revision)

        avoid("tip", 2, by="detector", note="")
        avoid("tool", 3)
        avoid("tip", 5, revision="other")
        avoid("tool", 6, by="detector")
        avoid("tool", 7, note=" ")
        avoid("tool", 8, number=2)
        avoid("tip", 9, number=2)
        avoid("old", 10, revision="")
        avoid("unseen", 11, by="detector")
        avoid("not-in-prompt", 12)
        result = self.read()["compounding"]
        self.assertEqual((result["avoided"], result["last"]), (2, 3))
        self.assertEqual([row["avoided"] for row in result["recent"]], [2, 0])
        # A later record can show a hit in the very same round.
        task.obstacles.sight("tool", "inefficient", 1, 13)
        self.assertEqual(compounding(task)["avoided"], 1)

    def test_history_is_bounded_but_counts_include_older_and_pre_dispatch_hits(self):
        task = self.task
        task.obstacles.sight("setup", "blocked", 1, 1, title="Setup")
        self.assertEqual(compounding(task)["hits"], 1)
        task.apply(1, {"tip": snapshot("tip")})
        for number in range(1, 15):
            task.start_round("Work", number + 1)
        task.obstacles.sight("build", "inefficient", 14, 18, title="Build")
        task.obstacles.sight("build", "blocked", 14, 19)
        task.obstacles.resolve("setup", 21)
        result = compounding(task)
        self.assertEqual((result["hits"], result["pending"], result["last"]), (3, 1, 21))
        self.assertEqual((result["started"], result["applied"]), (14, 1))
        self.assertEqual([row["round"] for row in result["recent"]], list(range(3, 15)))
        self.assertEqual(result["recent"][-1]["hits"], 2)
        task.obstacles.sight("setup", "blocked", 14, 25)
        self.assertEqual(compounding(task)["pending"], 2)

    def test_bad_data_does_not_break_dispatch_or_hide_other_blocks(self):
        task = self.task
        task.start_round("Work", 1)
        task.obstacles.sight("valid", "blocked", 1, 2, title="Waiting")
        task.data["obstacles"].insert(0, {})
        result = self.read()
        self.assertIsNone(result["compounding"])
        self.assertEqual(result["blocks"][0]["title"], "Waiting")
        task.data["obstacles"].pop(0)
        task.data["obstacles"][0]["sightings"][0]["round"] = True
        self.assertIsNone(compounding(task))
        task.data["obstacles"] = None
        self.assertIsNone(compounding(task))
        task.data["obstacles"] = []
        for lesson in (snapshot("wrong-key"), snapshot("key", "unknown"), {"entry": "broken"}):
            task.apply(1, {"key": lesson})
            self.assertIsNone(compounding(task))
        task.apply(1, {})
        for bad in (True, float("nan"), float("inf"), "private time"):
            task.data["rounds"][0]["started"] = bad
            self.assertIsNone(compounding(task))
        task.data["rounds"][0].update(n=2, started=0)
        self.assertIsNone(compounding(task))

class RetrospectiveTest(Case):
    def setUp(self):
        super().setUp()
        self.console = Console(self.home, self.runner, SKILL / "assets" / "console")
        self.state = self.home.retro / "state.json"
        self.facts = self.home.retro / "all" / "facts.json"
        self.facts.parent.mkdir(parents=True)
        self.synthesis = dict(id="abcd1234abcd", needed=False)
        self.publish_state()
        self.publish_facts()

    def publish_state(self, **changes):
        data = dict(synthesis=self.synthesis, pending=None)
        self.state.write_text(json.dumps(dict(data, **changes)))

    def publish_facts(self, **changes):
        data = dict(scope=dict(name="all", repo=""), sample=10, closed=50, synthesis=self.synthesis,
                    totals=dict(hits=4, avoided=1), repeated=[dict(title="Private issue")],
                    analysis_current=True, failed=[], warnings=[], unknown=[])
        self.facts.write_text(json.dumps(dict(data, **changes)))

    def test_overview_caches_only_the_aggregate_and_updates_when_either_file_changes(self):
        def read():
            frame = json.loads(self.console.route("/api/tasks")[1])
            self.assertNotIn("Private", str(frame))
            return frame["retro"]

        before = [(p.read_bytes(), p.stat().st_mtime_ns) for p in (self.state, self.facts)]
        expected = dict(at=self.facts.stat().st_mtime, sample=10, closed=50, hits=4, avoided=1,
                        repeated=1, needed=False, current=True, pending=False, incomplete=False)
        with mock.patch("autopilot.console.snapshot", wraps=read_snapshot) as reader:
            self.assertEqual(read(), expected)
            self.assertEqual(read(), expected)
            self.assertEqual(reader.call_count, 2)
        self.assertEqual(before, [(p.read_bytes(), p.stat().st_mtime_ns) for p in (self.state, self.facts)])
        self.publish_state(pending={"reason": "Private reason", "task": "Private task"})
        self.assertEqual(read(), dict(expected, pending=True))
        for key in ("failed", "warnings", "unknown"):
            self.publish_facts(**{key: ["Private details"]})
            self.assertTrue(read()["incomplete"])
        self.publish_facts(analysis_current=False)
        self.assertFalse(read()["current"])

    def test_no_credit_for_empty_or_mismatched_evidence(self):
        read = self.console.retrospective
        self.synthesis.update(id="")
        self.publish_state()
        self.publish_facts()
        self.assertFalse(read()["current"])
        self.publish_facts(synthesis=dict(id="0123456789ab", needed=False))
        self.assertTrue(read()["incomplete"])
        self.assertFalse(read()["current"])
        self.synthesis.update(id="0123456789ab", needed=True)
        self.publish_state()
        self.assertTrue(read()["needed"])
        self.assertFalse(read()["current"])
        self.publish_facts(analysis_current=False)
        self.assertFalse(read()["incomplete"])

    def test_ignore_invalid_files_and_unsupported_data(self):
        for bad in (dict(scope=dict(name="other", repo="")), dict(sample=True), dict(sample=51),
                    dict(closed=-1), dict(totals=dict(hits=0, avoided="private")), dict(warnings={}),
                    dict(analysis_current="yes"), dict(synthesis=dict(id="", needed=1))):
            self.publish_facts(**bad)
            self.assertIsNone(self.console.retrospective())
        self.publish_facts()
        self.publish_state(pending="private")
        self.assertIsNone(self.console.retrospective())
        self.state.write_text("{invalid")
        self.assertIsNone(self.console.retrospective())
        self.publish_state()
        self.facts.write_text(" " * (2 * 1024 * 1024 + 1))
        self.assertIsNone(self.console.retrospective())
        self.publish_facts()
        other = self.facts.rename(self.home.retro / "other")
        self.assertIsNone(self.console.retrospective())
        self.facts.symlink_to(other)
        self.assertIsNone(self.console.retrospective())

    def test_a_replacement_during_a_read_waits_for_the_next_poll(self):
        def replace(path):
            value = read_snapshot(path)
            if path == self.facts:
                self.publish_state(pending={"reason": "new"})
            return value

        with mock.patch("autopilot.console.snapshot", side_effect=replace):
            self.assertIsNone(self.console.retrospective())
        self.assertTrue(self.console.retrospective()["pending"])
