"""The cross-task retrospective: window, cursors, synthesis state, report and lifecycle."""
import gzip
import json
import re
import unittest
from pathlib import Path
from unittest import mock

from tests.support import BUSY, IDLE, Case, home_env
from tests.test_cli import CliCase

from autopilot.archive import Archive, ArchiveError
from autopilot.crossreport import CrossAnalysis
from autopilot.home import Home
from autopilot.ledger import Ledger
from autopilot.playbook import Entry, LessonBook
from autopilot.retro import Retro, english
from autopilot.skill import Skill
from autopilot.task import Task

PLAN = {"title": {"en": "Fix the cache", "zh": "修复缓存"}, "leverage": "high", "status": "proposed",
        "obstacles": ["slow-ci"], "owner": "supervisor", "verify": {"en": "next task", "zh": "下个任务"}}


def render(summary, analysis, codes, at):
    return "<html>%d task(s), last %s, at %s, in %s</html>" % (
        summary["sample"], (summary["cutoff"] or {"last": "-"})["last"], at, ",".join(codes))


class RetroCase(Case):
    def retro(self):
        return Retro(self.home, self.clock, Archive(self.home.supervisor, self.clock), LessonBook(self.home))

    def close(self, task_id, closed, outcome="achieved", repo="", sightings=(), plans=None, rounds=1,
              applied=None, applicable=(), origin=""):
        task = Task.create(self.home, "Task " + task_id, closed - 100, task_id)
        ledger = Ledger(task.dir, self.clock)
        ledger.append("task", {"title": task.data["title"]})
        for number in range(rounds):
            task.start_round("", closed - 90 + number)
        for key, status, cost, revision in sightings:
            item = task.obstacles.sight(key, status, 1, closed - 50, title="Obstacle " + key, scope="common",
                                        cost=cost, revision=revision)
            item["origin"] = origin
        if repo:
            task.data["repos"].append({"slug": repo, "path": "", "branch": ""})
        task.data["applied"]["1"] = {key: {"revision": revision, "entry": ""}
                                     for key, revision in (applied or {}).items()}
        task.data["applicable"]["1"] = list(applicable)
        ledger.append("send", {"text": "hint"}, evidence="screen of " + task_id)
        task.close(outcome, closed)
        task.save()
        ledger.append("stop", {"outcome": outcome})
        if plans is not None:
            (task.dir / "analysis.json").write_text(json.dumps({"verdict": outcome, "plans": plans}))
        return task

    def refresh(self, **options):
        retro = self.retro()
        return retro, retro.refresh(render, **options)

    def facts(self, scope="all"):
        return json.loads((self.home.retro / scope / "facts.json").read_text(encoding="utf-8"))

    def history(self, scope="all"):
        return [json.loads(line) for line in (self.home.retro / scope / "history.jsonl").read_text().splitlines()]

    def window(self, scope="all"):
        return [task["id"] for task in self.facts(scope)["tasks"]]

    def tree(self):
        return {str(path): (path.read_bytes(), path.stat().st_mtime_ns)
                for path in sorted(self.home.supervisor.rglob("*")) if path.is_file()}


class WindowTest(RetroCase):
    def test_the_window_moves_as_tasks_close_and_keeps_a_latest_entry_with_dated_snapshots(self):
        for index, task_id in enumerate(("a", "b", "c")):
            self.close(task_id, 1000 + 10 * index)
        retro = self.retro()
        retro.scope("all", window=2)
        result = retro.refresh(render)
        facts = self.facts()
        self.assertEqual((self.window(), facts["baseline"]["tasks"], facts["sample"], facts["closed"]),
                         (["b", "c"], ["a"], 2, 3))
        self.assertEqual(facts["cutoff"], {"from": 1010, "to": 1020, "last": "c"})
        self.assertEqual((result["rendered"], result["archived"]), (["all"], []))
        self.clock.now += 60
        self.close("d", 1040)
        self.refresh()
        self.assertEqual((self.window(), self.facts()["baseline"]["tasks"]), (["c", "d"], ["a", "b"]))
        latest = (self.home.retro / "all" / "index.html").read_bytes()
        history = self.history()
        self.assertEqual([row["window"] for row in history], [["b", "c"], ["c", "d"]])
        snapshots = sorted((self.home.retro / "all").glob("*.html.gz"))
        self.assertEqual([path.name for path in snapshots], [row["snapshot"] for row in history])
        self.assertEqual(gzip.decompress(snapshots[-1].read_bytes()), latest)
        self.assertIn(b"2 task(s), last c", gzip.decompress(snapshots[0].read_bytes()))
        self.assertRegex(snapshots[-1].name, r"^\d{8}T\d{6}Z-[0-9a-f]{8}\.html\.gz$")

    def test_equal_closure_times_are_ordered_by_task_id(self):
        for task_id in ("zz", "aa", "mm"):
            self.close(task_id, 5000)
        retro = self.retro()
        retro.scope("all", window=2)
        retro.refresh(render)
        self.assertEqual((self.window(), self.facts()["baseline"]["tasks"]), (["mm", "zz"], ["aa"]))

    def test_a_sparse_history_is_stated_as_it_is(self):
        self.refresh()  # no task at all
        facts = self.facts()
        self.assertEqual((facts["sample"], facts["cutoff"], facts["tasks"], facts["baseline"]["totals"]),
                         (0, None, [], None))
        self.assertEqual((facts["totals"]["entries"], facts["totals"]["interventions"]), (None, None))
        self.close("only", 1000)
        self.refresh()
        facts = self.facts()
        self.assertEqual((facts["sample"], facts["scope"]["window"], facts["baseline"]["tasks"]), (1, 10, []))

    def test_achieved_partial_and_failed_outcomes_are_all_in_the_window(self):
        for index, outcome in enumerate(("achieved", "partial", "failed")):
            self.close("t%d" % index, 1000 + index, outcome=outcome)
        open_task = Task.create(self.home, "Still running", 2000, "running")
        open_task.save()
        self.refresh()
        facts = self.facts()
        self.assertEqual(facts["totals"]["outcomes"], {"achieved": 1, "partial": 1, "failed": 1})
        self.assertEqual([task["outcome"] for task in facts["tasks"]], ["achieved", "partial", "failed"])
        self.assertEqual((facts["running"], facts["totals"]["tasks"]), ([["running", "Still running"]], 3))

    def test_named_fixtures_are_excluded_and_their_number_is_disclosed(self):
        for index, task_id in enumerate(("fizzbuzz", "real-1", "real-2")):
            self.close(task_id, 1000 + index)
        retro = self.retro()
        self.assertEqual(retro.fixture(["fizzbuzz"]), ["fizzbuzz"])
        retro.refresh(render)
        self.assertEqual((self.window(), self.facts()["fixtures"], self.facts()["closed"]),
                         (["real-1", "real-2"], 1, 2))
        with self.assertRaisesRegex(KeyError, "unknown task 'nope'"):
            retro.fixture(["nope"])
        self.assertEqual(self.retro().fixture(["fizzbuzz"], remove=True), [])

    def test_missing_and_corrupt_sources_are_unknown_and_never_zero(self):
        missing = self.close("missing", 1000, sightings=[("k", "blocked", 0.0, "")])
        (missing.dir / "ledger.jsonl").unlink()
        (missing.dir / "ledger.head").unlink()
        garbled = self.close("garbled", 1001, plans=[PLAN])
        (garbled.dir / "ledger.jsonl").write_text("{ not json\n")
        (garbled.dir / "analysis.json").write_text("{ not json")
        listed = self.close("listed", 1002)
        (listed.dir / "analysis.json").write_text("[1, 2]")
        for task_id, text in (("corrupt", "{ not json"), ("empty", "{}")):
            (self.home.supervision(task_id)).mkdir(parents=True)
            (self.home.supervision(task_id) / "task.json").write_text(text)
        LessonBook(self.home).candidates.put(Entry(id="k", title="K", tags=["always"], body="b"))
        retro, _result = self.refresh()
        self.assertEqual(retro.signals(), [])  # a task.json that cannot be read breaks nothing
        facts = self.facts()
        self.assertEqual((self.window(), facts["unknown"]), (["missing", "garbled", "listed"], ["corrupt", "empty"]))
        by_id = {task["id"]: task for task in facts["tasks"]}
        self.assertEqual((by_id["missing"]["ledger"], by_id["garbled"]["ledger"], by_id["garbled"]["analysis"],
                          by_id["listed"]["analysis"]), (None, None, False, False))
        totals = facts["totals"]
        self.assertEqual((totals["ledgers"], totals["entries"], totals["interventions"]), (1, 3, 1))
        self.assertEqual((totals["hits"], totals["costed_hits"], totals["cost"]), (1, 0, 0.0))
        warnings = "\n".join(facts["warnings"])
        for expected in ("missing: ledger.jsonl is missing or empty", "garbled: the ledger cannot be read",
                         "garbled: analysis.json cannot be read", "corrupt: task.json cannot be read",
                         "corrupt: task.json does not describe a task", "empty: task.json does not describe a task"):
            self.assertIn(expected, warnings)
        (missing.dir / "task.json").unlink()
        (garbled.dir / "task.json").unlink()
        (listed.dir / "task.json").unlink()
        _retro, result = self.refresh()
        self.assertEqual(result["moved"], ["garbled: gone", "listed: gone", "missing: gone"])
        self.assertEqual(self.facts()["totals"]["entries"], None)

    def test_a_task_with_several_rounds_is_counted_once(self):
        self.close("many", 1000, rounds=3, sightings=[("k", "blocked", 30.0, ""), ("k", "inefficient", 10.0, "")])
        self.refresh()
        facts = self.facts()
        self.assertEqual((len(facts["tasks"]), facts["totals"]["tasks"], facts["totals"]["rounds"]), (1, 1, 3))
        self.assertEqual((facts["totals"]["obstacles_hit"], facts["totals"]["hits"], facts["totals"]["cost"]),
                         (1, 2, 40.0))
        self.assertEqual(facts["matrix"], [{"key": "k", "title": "Obstacle k", "cells": ["blocked"]}])

    def test_a_source_corrected_or_extended_after_a_report_is_picked_up_from_its_cursor(self):
        task = self.close("a", 1000)
        self.refresh()
        self.assertEqual((self.facts()["tasks"][0]["ledger"]["entries"], self.facts()["totals"]["analyses"]), (3, 0))
        Ledger(task.dir, self.clock).append("note", {"text": "found later"})
        _retro, result = self.refresh()
        self.assertEqual(result["moved"], ["a: ledger.jsonl, ledger.head"])
        self.assertEqual(self.facts()["tasks"][0]["ledger"]["entries"], 4)
        (task.dir / "analysis.json").write_text(json.dumps({"verdict": "achieved", "plans": [PLAN, "junk"]}))
        _retro, result = self.refresh()
        self.assertEqual(result["moved"], ["a: analysis.json"])
        self.assertEqual((self.facts()["totals"]["analyses"], english(self.facts()["actions"][0]["title"])),
                         (1, "Fix the cache"))
        self.assertEqual(len(self.history()), 3)

    def test_a_repeated_run_on_unchanged_input_changes_nothing(self):
        for index in range(3):
            self.close("t%d" % index, 1000 + index, sightings=[("k", "blocked", 5.0, "")], plans=[PLAN])
        retro = self.retro()
        retro.keep(1)
        retro.scope("all", window=1)
        retro.refresh(render, rollover=True)
        before = self.tree()
        self.clock.now += 3600
        _retro, again = self.refresh(rollover=True)
        self.assertEqual((again["rendered"], again["moved"], again["archived"], again["repaired"]), ([], [], [], []))
        self.assertEqual(again["before"], again["after"])
        self.assertEqual(self.tree(), before)

    def test_an_interrupted_update_stays_queued_and_the_next_run_completes_it(self):
        self.close("a", 1000)
        retro = self.retro()
        retro.queue("closure", "a", True)

        def cut(summary, analysis, codes, at):
            raise RuntimeError("power cut")

        with self.assertRaisesRegex(RuntimeError, "power cut"):
            retro.refresh(cut, rollover=True)
        resumed = self.retro()
        self.assertEqual((resumed.state["pending"]["reason"], resumed.state["pending"]["task"],
                          resumed.state["pending"]["rollover"], resumed.index["facts"]), ("closure", "a", True, {}))
        resumed.refresh(render, rollover=True)
        self.assertEqual((self.retro().state["pending"], self.window(), len(self.history())), (None, ["a"], 1))

    def test_scopes_are_named_windows_with_their_own_size_repository_and_languages(self):
        for index, repo in enumerate(("o/web", "o/api", "o/web", "", "o/api")):
            self.close("t%d" % index, 1000 + index, repo=repo)
        retro = self.retro()
        retro.scope("web", window=5, repo="o/web", languages=["zh"])
        retro.scope("web", languages=["ja", "en"])
        retro.refresh(render, languages=["zh"])
        self.assertEqual((self.window("web"), self.facts("web")["scope"]),
                         (["t0", "t2"], {"name": "web", "window": 5, "repo": "o/web"}))
        self.assertIn(b"in en,ja,zh", (self.home.retro / "web" / "index.html").read_bytes())
        self.assertIn(b"in en,zh", (self.home.retro / "all" / "index.html").read_bytes())
        self.assertEqual(len(self.window()), 5)
        retro.scope("web", repo="")
        self.assertEqual(retro.state["scopes"]["web"]["repo"], "")
        for bad in (lambda: retro.scope("web", window=0), lambda: retro.scope("Bad Name"),
                    lambda: retro.scope("all", drop=True), lambda: retro.scope("nope", drop=True),
                    lambda: retro.keep(0)):
            with self.assertRaises(ValueError):
                bad()
        self.assertEqual(retro.scope("web", drop=True)["window"], 5)
        self.assertEqual(sorted(retro.state["scopes"]), ["all"])


class EvidenceTest(RetroCase):
    def test_a_rollover_cannot_erase_an_unresolved_action_or_a_relapse(self):
        self.close("a", 1000, sightings=[("slow-ci", "avoided", 0.0, "r1")], plans=[PLAN])
        self.close("b", 1010, sightings=[("slow-ci", "blocked", 45.0, "r1")])
        for index in range(3):
            self.close("c%d" % index, 1020 + index)
        retro = self.retro()
        retro.keep(1)
        retro.scope("all", window=2)
        self.assertEqual(retro.refresh(render)["archived"], [])
        earlier = self.facts()
        _retro, result = self.refresh(rollover=True)
        self.assertEqual(result["archived"], ["a: archived", "b: archived", "c0: archived"])
        for task_id in ("a", "b", "c0"):
            self.assertEqual(sorted(path.name for path in self.home.supervision(task_id).iterdir()),
                             [".lock", "records.html", "task.json"])
        facts = self.facts()
        self.assertEqual((self.window(), facts["baseline"]["tasks"]), (["c1", "c2"], ["b", "c0"]))
        self.assertEqual(facts["relapses"], [{"key": "slow-ci", "task": "b", "at": 960, "revision": "r1",
                                              "in_window": False}])
        self.assertEqual([(english(action["title"]), action["status"], action["task"], action["in_window"],
                           action["owner"]) for action in facts["actions"]],
                         [("Fix the cache", "proposed", "a", False, "supervisor")])
        self.assertEqual((facts["baseline"], facts["relapses"], facts["actions"]),
                         (earlier["baseline"], earlier["relapses"], earlier["actions"]))
        # Regeneration reads the archived tasks again, from their archives, and unpacks nothing.
        _retro, rebuilt = self.refresh(rebuild=True)
        self.assertEqual(len(rebuilt["moved"]), 5)
        self.assertEqual(self.facts(), facts)
        self.assertEqual(sorted(path.name for path in self.home.supervision("a").iterdir()), [".lock", "records.html", "task.json"])
        # A wider window reaches into the archive the same way; what it now needs stays archived.
        wide = self.retro()
        wide.scope("all", window=5)
        wide.refresh(render)
        self.assertEqual((self.window(), self.facts()["tasks"][0]["ledger"]["chain"],
                          bool(self.facts()["tasks"][0]["archive"]), self.facts()["tasks"][-1]["archive"]),
                         (["a", "b", "c0", "c1", "c2"], "intact", True, ""))
        # A later task that records the plan as written into the skill resolves the action.
        self.close("z", 2000, plans=[dict(PLAN, status="promoted")])
        self.refresh()
        self.assertEqual(self.facts()["actions"], [])

    def test_what_may_be_archived_does_not_depend_on_one_report(self):
        for index, repo in enumerate(("o/old", "o/old", "", "", "", "")):
            self.close("t%d" % index, 1000 + index, repo=repo)
        running = Task.create(self.home, "Running", 3000, "running")
        Ledger(running.dir, self.clock).append("task", {})
        retro = self.retro()
        retro.keep(2)
        retro.scope("all", window=2)
        retro.scope("old", window=2, repo="o/old")
        retro.reconcile()
        self.assertEqual(retro.cold(), ["t2", "t3"])  # not the other scope's window, not the latest two
        retro.scope("all", window=1)  # a narrower report archives nothing more
        self.assertEqual(retro.cold(), ["t2", "t3"])
        retro.fixture(["t4"])  # nor does naming a fixture: the latest two stay raw
        self.assertEqual(retro.cold(), ["t2", "t3"])
        def records():
            return {task_id: {path.name: path.read_bytes() for path in self.home.supervision(task_id).rglob("*")
                              if path.is_file() and path.name != "records.html"}
                    for task_id in ("t0", "t1", "t4", "t5", "running")}

        before = records()
        result = retro.refresh(render, rollover=True)
        self.assertEqual(result["archived"], ["t2: archived", "t3: archived"])
        self.assertFalse((running.dir / "records.html").exists())
        after = records()
        self.assertEqual(after, before)  # running tasks and tasks inside a window are untouched
        retro.scope("old", drop=True)
        self.assertEqual((retro.cold(), retro.archivable()), (["t0", "t1", "t2", "t3"], ["t0", "t1"]))

    def test_a_task_whose_archive_fails_is_reported_and_the_others_go_on(self):
        for index in range(3):
            self.close("t%d" % index, 1000 + index)
        retro = self.retro()
        retro.keep(1)
        retro.scope("all", window=1)
        store = Archive.store

        def failing(archive, task_id, meta):
            if task_id == "t0":
                raise OSError(28, "No space left on device")
            return store(archive, task_id, meta)

        with mock.patch.object(Archive, "store", failing):
            result = retro.refresh(render, rollover=True)
        self.assertEqual((result["archived"], len(result["failed"])), (["t1: archived"], 1))
        self.assertIn("t0: [Errno 28] No space left on device", self.facts()["failed"][0])
        self.assertTrue((self.home.supervision("t0") / "ledger.jsonl").exists())
        _retro, retried = self.refresh(rollover=True)
        self.assertEqual((retried["archived"], retried["failed"], self.facts()["failed"]), (["t0: archived"], [], []))

    def test_a_situation_that_did_not_arise_is_not_encountered_never_avoided(self):
        self.close("quiet", 1000, applied={"k": "r1"})
        self.close("seen", 1001, applied={"k": "r1"}, applicable=["k"])
        self.close("hit", 1002, applied={"k": "r1"}, sightings=[("k", "blocked", 20.0, "r1")])
        self.close("dodged", 1003, applied={"k": "r1"}, sightings=[("k", "avoided", 0.0, "r1")])
        self.close("loose", 1004, sightings=[("k", "inefficient", 5.0, ""), ("k", "avoided", 0.0, "r0")])
        self.refresh()
        facts = self.facts()
        self.assertEqual(facts["revisions"], [
            {"key": "k", "revision": "r0", "exposed": [], "hit": [], "avoided": ["loose"], "clear": []},
            {"key": "k", "revision": "r1", "exposed": ["seen", "hit"], "hit": ["hit"], "avoided": ["dodged"],
             "clear": ["quiet"]}])
        self.assertEqual(facts["matrix"][0]["cells"], ["clear", "clear", "blocked", "avoided", "inefficient"])
        self.assertEqual((facts["unattributed"], facts["totals"]["avoided"]), (1, 1))
        self.assertEqual([item["tasks"] for item in facts["repeated"]], [["hit", "loose"]])
        self.assertEqual((facts["repeated"][0]["cost"], facts["repeated"][0]["history"]), (25.0, 2))

    def test_supervisor_origin_is_listed_only_where_it_was_recorded(self):
        self.close("mine", 1000, sightings=[("bad-criterion", "inefficient", 30.0, "")], origin="supervisor")
        self.close("other", 1001, sightings=[("flaky", "blocked", 0.0, "")])
        self.refresh()
        origins = self.facts()["origins"]
        self.assertEqual((origins["recorded"], origins["of"]), (1, 2))
        self.assertEqual(origins["supervisor"], [{"task": "mine", "key": "bad-criterion", "hits": 1, "costed": 1,
                                                  "title": "Obstacle bad-criterion", "cost": 30.0}])


class CursorTest(RetroCase):
    """DRAFT-FINDINGS-3: an integrity change always moves a cursor."""

    def chain(self):
        return self.facts()["tasks"][0]["ledger"]

    def test_an_evidence_file_replaced_at_the_same_length_is_noticed(self):
        task = self.close("a", 1000)
        self.refresh()
        self.assertEqual((self.chain()["chain"], self.facts()["warnings"]), ("intact", []))
        proof = sorted((task.dir / "evidence").iterdir())[0]
        proof.write_bytes(b"x" * proof.stat().st_size)
        _retro, result = self.refresh()
        self.assertEqual(result["moved"], ["a: evidence"])
        self.assertEqual(self.chain()["chain"], "broken")
        self.assertIn("a: entry 2: evidence evidence/00002-send.txt was modified", self.facts()["warnings"])

    def test_a_tampered_head_record_is_noticed(self):
        task = self.close("a", 1000)
        self.refresh()
        (task.dir / "ledger.head").write_text(json.dumps({"seq": 2, "hash": "0" * 64}))
        _retro, result = self.refresh()
        self.assertEqual(result["moved"], ["a: ledger.head"])
        self.assertEqual(self.chain()["chain"], "broken")
        self.assertIn("a: ledger has 3 entries but its head records 2", self.facts()["warnings"][0])
        (task.dir / "ledger.head").write_text("{ not json")
        self.refresh()
        self.assertEqual(self.facts()["tasks"][0]["ledger"], None)

    def test_a_corrupt_or_missing_archive_invalidates_what_was_cached_about_it(self):
        for index in range(2):
            self.close("t%d" % index, 1000 + index)
        retro = self.retro()
        retro.keep(1)
        retro.scope("all", window=1)
        retro.refresh(render, rollover=True)
        retro.scope("all", window=2)  # the archived task is back in a window, read from its archive
        retro.refresh(render)
        self.assertEqual((self.facts()["tasks"][0]["ledger"]["chain"], self.facts()["warnings"]), ("intact", []))
        packed = sorted(self.home.archive.glob("t0.*.tar.gz"))[0]
        intact = packed.read_bytes()
        packed.write_bytes(b"x" * len(intact))
        _retro, result = self.refresh()
        self.assertEqual(result["moved"], ["t0: archive"])
        self.assertEqual(self.facts()["tasks"][0]["ledger"], None)  # no stale "intact"
        self.assertIn("the archive of t0 is corrupt", "\n".join(self.facts()["warnings"]))
        packed.unlink()
        self.refresh()
        self.assertIn("the archive of t0 is missing", "\n".join(self.facts()["warnings"]))
        packed.write_bytes(intact)
        self.refresh()
        self.assertEqual((self.facts()["tasks"][0]["ledger"]["chain"], self.facts()["warnings"]), ("intact", []))


class PublicationTest(RetroCase):
    """DRAFT-FINDINGS-5 and 6: a refresh cut short anywhere is finished by the next
    one, with the new content in the latest entry and no duplicate in the history."""

    def test_an_interruption_at_every_publication_boundary_is_repaired_by_a_normal_refresh(self):
        import autopilot.retro as module
        write = module.write_atomic
        for boundary in ("history.jsonl", ".html.gz", "facts.json", "index.html", "state.json", "index.json"):
            with self.subTest(boundary):
                self.home = Home.from_env(home_env(self.root / ("user-" + boundary.strip(".").replace(".", "-"))))
                self.close("old", 1000)
                self.refresh()
                self.close("new", 2000)

                def cut(path, data, boundary=boundary):
                    if path.name.endswith(boundary):
                        raise OSError("interrupted at %s" % path.name)
                    return write(path, data)

                with mock.patch.object(module, "write_atomic", cut):
                    with self.assertRaisesRegex(OSError, "interrupted at"):
                        self.refresh()
                self.clock.now += 777  # the retry happens at another time
                _retro, result = self.refresh()
                latest = (self.home.retro / "all" / "index.html").read_bytes()
                history = self.history()
                self.assertIn(b"2 task(s), last new", latest)
                self.assertEqual(self.window(), ["old", "new"])
                self.assertEqual(len({row["digest"] for row in history}), len(history))
                self.assertEqual([row["window"] for row in history], [["old"], ["old", "new"]])
                snapshots = sorted(path.name for path in (self.home.retro / "all").glob("*.html.gz"))
                self.assertEqual(snapshots, sorted(row["snapshot"] for row in history))
                committed = self.home.retro / "all" / history[-1]["snapshot"]
                self.assertEqual(gzip.decompress(committed.read_bytes()), latest)
                self.assertEqual(self.refresh()[1]["rendered"], [])

    def test_a_damaged_or_missing_snapshot_is_published_again_from_the_same_commit(self):
        self.close("a", 1000)
        self.refresh()
        row = self.history()[0]
        snapshot = self.home.retro / "all" / row["snapshot"]
        latest = (self.home.retro / "all" / "index.html").read_bytes()
        self.clock.now += 99
        for damage in (lambda: snapshot.write_bytes(b"not gzip"), snapshot.unlink,
                       lambda: (self.home.retro / "all" / "index.html").write_bytes(b"stale")):
            damage()
            self.assertEqual(self.refresh()[1]["rendered"], ["all"])
            self.assertEqual((gzip.decompress(snapshot.read_bytes()), self.history()), (latest, [row]))
            self.assertEqual((self.home.retro / "all" / "index.html").read_bytes(), latest)


class SynthesisTest(RetroCase):
    def test_repeated_relapsed_and_newly_validated_evidence_ask_for_a_synthesis_once(self):
        self.close("a", 1000, sightings=[("k", "blocked", 10.0, "")])
        retro, result = self.refresh()
        self.assertEqual(result["synthesis"], {"needed": False, "id": "", "reasons": [], "covered": [], "since": ""})
        self.close("b", 1010, sightings=[("k", "inefficient", 10.0, "")])
        _retro, result = self.refresh()
        first = result["synthesis"]
        self.assertEqual((first["needed"], first["reasons"], first["since"]),
                         (True, ["repeated:k:2"], "2027-01-15T08:00:00Z"))
        self.assertEqual(self.facts()["synthesis"], {key: first[key] for key in ("needed", "id", "reasons", "since")})
        before = self.tree()
        self.clock.now += 500  # unchanged evidence stays quiet: same request, same time, nothing written
        self.assertEqual(self.refresh()[1]["synthesis"], first)
        self.assertEqual(self.tree(), before)
        (self.home.retro / "analysis.json").write_text(json.dumps({"covers": first["id"], "summary": "Seen."}))
        _retro, result = self.refresh()
        self.assertEqual((result["synthesis"]["needed"], result["synthesis"]["covered"], self.facts()["analysis_current"]),
                         (False, ["repeated:k:2"], True))
        lessons = LessonBook(self.home)
        lessons.candidates.put(Entry(id="k", title="K", tags=["always"], body="Do it right."))
        revision = lessons.revision("k")
        self.close("c", 1020, sightings=[("k", "avoided", 0.0, revision)])
        self.close("d", 1030, sightings=[("k", "avoided", 0.0, revision)])
        _retro, result = self.refresh()
        self.assertEqual((result["synthesis"]["needed"], result["synthesis"]["reasons"]),
                         (True, ["validated:k:%s" % revision]))
        self.assertFalse(self.facts()["analysis_current"])
        self.close("e", 1040, sightings=[("k", "blocked", 0.0, revision)])
        _retro, result = self.refresh()
        self.assertEqual(result["synthesis"]["reasons"], ["relapsed:k:e", "repeated:k:3"])
        (self.home.retro / "analysis.json").write_text(json.dumps({"covers": result["synthesis"]["id"]}))
        self.assertFalse(self.refresh()[1]["synthesis"]["needed"])


class CrossAnalysisTest(Case):
    def test_problems_name_every_defect(self):
        problems = CrossAnalysis({
            "covers": "abc", "extra": 1, "summary": {"en": "ok"}, "findings": "nope",
            "actions": [{"title": "", "leverage": "huge"}, {"title": 5, "detail": {"zh": "细节"}, "leverage": "low"}],
            "supervisor_errors": [{"title": "Mine"}]}).problems(["en", "zh"])
        self.assertEqual(problems, [
            "unknown key 'extra'", "summary has no 'zh' text", "findings must be a list of objects",
            "actions[0].title is required", "actions[0].leverage must be one of high, medium, low",
            "actions[1].title must be text or {language: text}", "actions[1].detail has no 'en' text"])
        self.assertEqual(CrossAnalysis({}).problems(["en"]), [])
        self.assertEqual((english({"zh": "只有中文"}), english(None), english("plain")), ("只有中文", "", "plain"))


class CrossReportTest(RetroCase):
    def html(self, scope="all"):
        return (self.home.retro / scope / "index.html").read_text(encoding="utf-8")

    def build(self):
        self.env["LANG"] = "zh_CN.UTF-8"
        self.close("a", 1000, sightings=[("slow-ci", "avoided", 0.0, "r1")], plans=[PLAN], applied={"slow-ci": "r1"})
        self.close("b", 1010, sightings=[("slow-ci", "blocked", 45.0, "r1")], applied={"slow-ci": "r1"})
        self.close("c", 1020, outcome="partial", sightings=[("slow-ci", "inefficient", 0.0, ""),
                                                             ("typo", "blocked", 30.0, "")], origin="supervisor",
                   plans=[{"title": "Later", "leverage": "odd", "status": "mystery"}])
        failed = self.close("d", 1030, outcome="failed", applied={"slow-ci": "r1"})
        (failed.dir / "ledger.jsonl").unlink()
        (failed.dir / "ledger.head").unlink()
        reported = self.close("e", 1040)
        (reported.dir / "reports").mkdir()
        (reported.dir / "reports" / "index.html").write_text("<html>e</html>")
        broken = self.close("f", 1050)
        (broken.dir / "ledger.head").write_text(json.dumps({"seq": 1, "hash": "x"}))
        (self.home.supervision("lost")).mkdir()
        (self.home.supervision("lost") / "task.json").write_text("{ not json")
        Task.create(self.home, "Running <now>", 3000, "running").save()

    def test_the_report_is_self_contained_bilingual_and_has_every_section(self):
        self.build()
        app = self.app()
        retro = app.retro
        retro.keep(2)
        retro.scope("all", window=4)
        result = app._refresh(retro, rollover=True)
        self.assertEqual(result["archived"], ["a: archived", "b: archived"])
        html = self.html()
        # One inline script, which only remembers language and theme (tests/test_report_prefs.py).
        self.assertEqual((html.count("<script>"), html.count("<script")), (1, 1))
        self.assertNotIn("$", re.sub(r"<style>.*?</style>", "", html, flags=re.S))
        self.assertIn('id="lang-zh"', html)
        for anchor in ("window", "tasks", "matrix", "costs", "repeated", "revisions", "supervisor", "baseline",
                       "actions", "synthesis", "evidence"):
            self.assertIn('<section id="%s">' % anchor, html)
        self.assertEqual((html.count('class="tag by-computed"'), html.count('class="tag by-analysis"')), (10, 1))
        for expected in (
                '<span data-l="en">Cross-task report</span><span data-l="zh">跨任务报告</span>',
                "Latest 4 closed tasks", "the latest 4 closed tasks were asked for; 4 are in the window, out of 6",
                "closed from 1970-01-01T00:17:00Z to 1970-01-01T00:17:30Z; the last task is f",
                "0 closed task(s) excluded", "<code>running</code>", "<code>lost</code>",
                "Partly achieved", "Not achieved", '<a href="../../e/records.html"><span data-l="en">report and records',
                '<a href="../../f/records.html"><span data-l="en">records (no report was rendered)', "Obstacle slow-ci<small>slow-ci</small>",
                "1 of 2 hits carry a cost; the others are unknown, not zero",
                "from 3 of 4 ledgers; a ledger that cannot be read counts as unknown",
                "hit again in b at 1970-01-01T00:16:00Z", '<span data-l="en">outside the window</span>',
                "No obstacle was hit in more than one task of this window.",
                "<code>slow-ci</code><small>r1</small>", "(of which hit: 0)", "Obstacle typo",
                "hit 1 time(s) in c; recorded with origin supervisor",
                "An origin is recorded for 2 of the 2 obstacle records hit in this window",
                "Insufficient sample: the preceding window holds 2 task(s) where 4 are needed",
                'Fix the cache</span><span data-l="zh">修复缓存', "High leverage", ">mystery<",
                '<span data-l="en">Owner</span><span data-l="zh">负责人</span>: supervisor',
                "not recorded", "<code>relapsed:slow-ci:b</code>", "Synthesis needed",
                "The supervisor has written no synthesis. This report states computed facts only",
                "hash chain broken", "<code>autopilot ledger f</code>",
                "d: ledger.jsonl is missing or empty", "lost: task.json cannot be read"):
            self.assertIn(expected, html)
        stated = html.replace("it tells no story and claims no improvement", "")
        for claim in ("improv", "better than", "faster than", "regress", "改进", "提升"):
            self.assertNotIn(claim, stated.replace("也不声称有任何改进", "").lower())
        report = self.home.retro / "all" / "index.html"
        for target in re.findall(r'href="([^"]+)"', html):
            self.assertTrue((report.parent / target).resolve().exists(), target)  # every link resolves
        wide = app.retro
        wide.scope("all", window=6)
        app._refresh(wide, rollover=False)
        html = self.html()
        self.assertIn('<a href="../../a/records.html"><span data-l="en">records (no report was rendered)</span>', html)
        self.assertIn('<span class="tag"><span data-l="en">archived</span>', html)
        self.assertIn("<code>autopilot ledger a</code>", html)
        self.assertNotIn("archive/", html)  # no storage location that a restore could remove
        self.assertNotIn(".tar.gz", html)
        self.assertIn("There is no earlier closed task in this scope", html)
        self.assertIn("hit in 2 of 6 tasks of the window, and in 2 over the whole history", html)
        for target in re.findall(r'href="([^"]+)"', html):
            self.assertTrue((report.parent / target).resolve().exists(), target)

    def assert_links_resolve(self, html, base):
        targets = re.findall(r'href="([^"]+)"', html)
        self.assertTrue(targets)
        for target in targets:
            page = (base / target).resolve()
            self.assertTrue(page.exists(), target)
            for inner in re.findall(r'href="([^"]+)"', page.read_text(encoding="utf-8")):
                self.assertTrue((page.parent / inner).resolve().exists(), "%s -> %s" % (target, inner))

    def test_a_retained_snapshot_still_leads_to_the_records_after_a_restore_and_a_new_archive(self):
        """DRAFT-FINDINGS-7: a report names a task's records by an address that does
        not move, so restoring or re-archiving the task breaks no link of an old snapshot."""
        for index, task_id in enumerate(("a", "b", "c")):
            task = self.close(task_id, 1000 + index)
            (task.dir / "reports").mkdir()
            (task.dir / "reports" / "index.html").write_text("<html>%s</html>" % task_id)
        app = self.app()
        retro = app.retro
        retro.keep(1)
        retro.scope("all", window=1)
        self.assertEqual(app._refresh(retro, rollover=True)["archived"], ["a: archived", "b: archived"])
        wide = app.retro
        wide.scope("all", window=3)
        app._refresh(wide, rollover=False)
        folder = self.home.retro / "all"
        # The wide window's snapshot is the one the last history row names.  Not the last
        # file name: both snapshots here are of one second, so their names differ only in
        # the digest, and the digest covers the skill's version (release pull request 46
        # failed on this line, the first time the version was 0.5.0).
        packed = folder / self.history()[-1]["snapshot"]
        self.assertEqual([row["window"] for row in self.history()], [["c"], ["a", "b", "c"]])
        self.assertEqual(len({row["snapshot"][:16] for row in self.history()}), 1)  # one second
        opened = packed.with_suffix("")  # what `gunzip -k` leaves: the page beside index.html
        opened.write_bytes(gzip.decompress(packed.read_bytes()))
        self.assertEqual((opened.parent, opened.suffix), (folder, ".html"))
        self.assertNotEqual(opened.name, "index.html")
        snapshot = opened.read_text(encoding="utf-8")
        self.assertIn('href="../../a/records.html"', snapshot)
        locator = self.home.supervision("a") / "records.html"
        first = app.archive.entry("a")["archive"]
        self.assertIn('archived in <a href="../archive/%s">' % first, locator.read_text())
        self.assertIn("<code>reports/index.html</code> sha256 <code>", locator.read_text())
        self.assert_links_resolve(snapshot, folder)
        app.archive.restore("a")  # the archive file the locator named is gone
        self.assertFalse((self.home.archive / first).exists())
        self.assertIn('<a href="reports/index.html">reports/index.html</a>', locator.read_text())
        self.assert_links_resolve(snapshot, folder)
        Ledger(self.home.supervision("a"), self.clock).append("note", {"text": "added after the restore"})
        narrow = app.retro
        narrow.scope("all", window=1)
        self.assertEqual(app._refresh(narrow, rollover=True)["archived"], ["a: archived"])
        second = app.archive.entry("a")["archive"]
        self.assertNotEqual(second, first)  # archived again, under another name
        self.assertIn('archived in <a href="../archive/%s">' % second, locator.read_text())
        self.assert_links_resolve(snapshot, folder)
        (self.home.archive / second).unlink()  # now something really is missing
        again = app.retro
        again.scope("all", window=3)
        app._refresh(again, rollover=False)
        self.assertIn("The archive of this task is missing (%s)" % second, locator.read_text())
        self.assertIn("the archive of a is missing", "\n".join(self.facts()["warnings"]))
        self.assertIn("the archive of a is missing", self.html())
        self.assertIn('<span class="chip st-unknown"><i></i>Unknown</span>', self.html())
        for target in re.findall(r'href="([^"]+)"', snapshot):
            self.assertTrue((folder / target).resolve().exists(), target)

    def test_the_supervisor_s_synthesis_has_its_own_section_and_is_marked_when_it_is_stale(self):
        self.build()
        app = self.app()
        token = app._refresh(app.retro, rollover=False)["synthesis"]["id"]
        analysis = {
            "covers": token,
            "summary": {"en": "Reads kept stopping.\n\nTwo causes.", "zh": "读取总是停下。\n\n两个原因。"},
            "findings": [{"title": "CI is shared", "detail": "Queue.", "evidence": "ledger #00012"}, {"title": "Bare"}],
            "actions": [{"title": "Later", "leverage": "low", "status": "odd"},
                        {"title": {"en": "Cache first", "zh": "先做缓存"}, "detail": "d", "leverage": "high",
                         "status": "trial", "owner": "supervisor", "verify": "task n13"}],
            "supervisor_errors": [{"title": "Criterion named `main`", "tasks": "c"}]}
        (self.home.retro / "analysis.json").write_text(json.dumps(analysis))
        app._refresh(app.retro, rollover=False)
        html = self.html()
        for expected in ("Synthesis covers the evidence", "<p>Reads kept stopping.</p><p>Two causes.</p>",
                         "CI is shared", "ledger #00012", "Bare", "Errors the supervisor attributes to itself",
                         "Criterion named <code>main</code>", "task n13", ">odd<", "On trial"):
            self.assertIn(expected, html)
        self.assertLess(html.index("Cache first"), html.index(">odd<"))
        self.assertNotIn("The supervisor has written no synthesis", html)
        self.assertNotIn("was written for evidence", html)
        (self.home.retro / "analysis.json").write_text(json.dumps({"covers": "earlier"}))
        app._refresh(app.retro, rollover=False)
        self.assertIn("This synthesis was written for evidence earlier, before the evidence above", self.html())
        (self.home.retro / "analysis.json").write_text(json.dumps({"summary": 5}))
        with self.assertRaisesRegex(ValueError, "analysis.json needs fixing: summary must be text"):
            app._refresh(app.retro, rollover=False)

    def test_an_empty_window_and_a_full_baseline_render_without_inventing_anything(self):
        app = self.app()
        app._refresh(app.retro, rollover=False)
        html = self.html()
        for expected in ("No closed task is in this window.", "No obstacle was recorded in this window.",
                         "no closed task in this scope yet", "No synthesis asked for", "Unknown",
                         "No unresolved action is on record in this scope.", "No relapse is on record",
                         "No task of this window carried or exercised a lesson revision.",
                         "None: every source of this window and of its baseline could be read"):
            self.assertIn(expected, html)
        self.assertNotIn('name="lang"', html)
        for index in range(4):
            self.close("t%d" % index, 1000 + index)
        retro = app.retro
        retro.scope("all", window=2, languages=["zh", "tlh"])  # no dictionary for tlh: left out
        app._refresh(retro, rollover=False)
        html = self.html()
        self.assertIn("Preceding window", html)
        self.assertNotIn("Insufficient sample", html)
        self.assertIn("<code>t0</code>, <code>t1</code>", html)
        self.assertEqual(html.count('name="lang"'), 2)


class AnyVersionTest(unittest.TestCase):
    """Release pull request 46 (v0.5.0) was the first to run these tests under another
    version, and one failed: the version is rendered into the page, so it moves every
    digest and with it whatever a test (or the product) takes from a file name's order.
    The tests that render through the app are therefore run again under versions no
    release has had yet, so a release is never again the first to find out."""

    VERSIONS = ("0.5.0", "1.0.0", "12.34.56")

    def test_the_tests_that_render_pass_whatever_version_the_skill_declares(self):
        loader = unittest.TestLoader()
        for version in self.VERSIONS:
            suite = unittest.TestSuite(loader.loadTestsFromTestCase(case)
                                       for case in (CrossReportTest, LifecycleTest))
            result = unittest.TestResult()
            with mock.patch.object(Skill, "version", new_callable=mock.PropertyMock, return_value=version):
                suite.run(result)
            problems = ["%s under version %s: %s" % (case.id(), version, trace.strip().splitlines()[-1][:160])
                        for case, trace in result.failures + result.errors]
            self.assertEqual((problems, result.testsRun > 10), ([], True))


class LifecycleTest(CliCase):
    """Criterion 10: the trigger is part of the lifecycle commands."""

    def retro(self):
        return self.app().retro

    def facts(self):
        return json.loads((self.home.retro / "all" / "facts.json").read_text(encoding="utf-8"))

    def history(self):
        return (self.home.retro / "all" / "history.jsonl").read_text().splitlines()

    def closed(self, task_id, *obstacles):
        self.clock.now += 100
        self.ok("task", "new", "--title", "Task " + task_id, "--id", task_id, "--agent", "claude")
        for key, status in obstacles:
            self.ok("obstacle", task_id, key, "--status", status, "--title", "Obstacle " + key, "--note", "seen")
        return self.ok("stop", task_id, "--outcome", "achieved", "--quality-review", self.quality_review(task_id))

    def test_round_then_stop_refreshes_the_aggregates_and_the_report(self):
        self.launched()
        self.ok("prompt", "t1", "--goal", "Do it", "--accept", "done")
        self.sim.screens = [IDLE, "pasted", BUSY]
        self.ok("dispatch", "t1")
        self.assertFalse(self.home.retro.exists())
        self.ok("round", "t1", "achieved", "checked", "--quality-review", self.quality_review("t1"))
        self.assertFalse(self.home.retro.exists())  # a round closes no task
        out = self.ok("stop", "t1", "--outcome", "achieved", "--quality-review", self.quality_review("t1"))
        self.assertIn("retro: refreshed all; archived 0; synthesis not needed", out)
        self.assertEqual(([task["id"] for task in self.facts()["tasks"]], self.facts()["totals"]["rounds"]),
                         (["t1"], 1))
        self.assertIn("Task", (self.home.retro / "all" / "index.html").read_text(encoding="utf-8"))
        self.assertEqual((self.retro().state["pending"], len(self.history())), (None, 1))

    def test_an_analysis_and_a_report_written_after_the_task_closed_are_picked_up(self):
        self.closed("t1")
        # the report exists from the task's first command on; the analysis is the supervisor's to write
        self.assertEqual((self.facts()["totals"]["analyses"], self.facts()["totals"]["reports"]), (0, 1))
        (self.home.supervision("t1") / "analysis.json").write_text(json.dumps({"summary": "Fine.", "plans": [PLAN]}))
        self.assertIn("unreconciled:\n  t1\n", self.ok("retro", "status"))
        out = self.ok("report", "t1")
        self.assertIn("records: raw", out)
        self.assertIn("retro: refreshed all; archived 0", out)
        facts = self.facts()
        self.assertEqual((facts["totals"]["analyses"], facts["totals"]["reports"], len(facts["actions"])), (1, 1, 1))
        self.assertIn("unreconciled:\n  (none: every source cursor is current)", self.ok("retro", "status"))
        self.assertEqual(self.app().retro.index["cursors"]["t1"],
                         self.app().retro.cursor("t1", self.app().archive.entries()))

    def test_a_deliberately_interrupted_update_is_recovered_by_the_preflight_without_duplicates(self):
        self.assertNotIn("retro", self.ok("doctor", "--agent", "claude"))  # no task: nothing to resume
        for task_id in ("t1", "t2"):
            self.closed(task_id)
        self.ok("retro", "archive", "--keep", "1")
        self.ok("retro", "refresh", "--window", "1")
        with mock.patch.object(Archive, "_take", side_effect=RuntimeError("power cut")):
            out = self.closed("t3")
        self.assertIn("outcome: achieved", out)  # the task is closed whatever happens to the update
        self.assertIn("retro: QUEUED, not refreshed (power cut)", out)
        status = self.ok("retro", "status")
        self.assertRegex(status, r"pending: closure of t3, queued 20\d\d-")
        self.assertEqual(len(list(self.home.archive.glob("t1.*.tar.gz"))), 1)
        self.assertTrue((self.home.supervision("t1") / "ledger.jsonl").exists())  # nothing unverified was deleted
        out = self.ok("doctor", "--agent", "claude")
        self.assertIn("ok       retro: refreshed all; archived 2; synthesis not needed", out)
        self.assertEqual((self.retro().state["pending"], sorted(self.app().archive.entries())), (None, ["t1", "t2"]))
        self.assertEqual(len(list(self.home.archive.glob("*.tar.gz"))), 2)
        self.assertFalse((self.home.supervision("t1") / "ledger.jsonl").exists())
        rows = self.history()
        self.assertIn("retro: refreshed nothing (no input changed); archived 0",
                      self.ok("doctor", "--agent", "claude"))
        self.assertEqual((self.history(), len(list(self.home.archive.glob("*.tar.gz")))), (rows, 2))
        self.assertIn("chain: intact", self.ok("ledger", "t1"))
        self.home.retro.joinpath("state.json").write_text("{ not json")
        self.assertRegex(self.ok("doctor", "--agent", "claude"), r"absent   retro: QUEUED, not refreshed \(.+\)")

    def test_a_repeated_or_relapsed_obstacle_asks_for_a_synthesis_and_unchanged_evidence_stays_quiet(self):
        self.assertIn("synthesis not needed", self.closed("t1", ("slow-ci", "blocked")))
        self.assertIn("synthesis NEEDED (`autopilot retro status`)", self.closed("t2", ("slow-ci", "inefficient")))
        status = self.ok("retro", "status")
        self.assertRegex(status, r'synthesis: NEEDED since 2027-\S+ \(evidence [0-9a-f]{12}\): write .+analysis\.json')
        self.assertIn("reasons:\n  repeated:slow-ci:2\n", status)
        asked = self.retro().state["synthesis"]
        self.assertIn("synthesis NEEDED", self.closed("t3"))  # another closure, the same evidence
        self.assertEqual(self.retro().state["synthesis"], asked)  # the same request: no second decision
        (self.home.retro / "analysis.json").write_text(json.dumps({"covers": asked["id"], "summary": "Known."}))
        self.assertIn("synthesis: not needed", self.ok("retro", "refresh"))
        self.assertIn("synthesis not needed", self.closed("t4", ("slow-ci", "avoided")))
        out = self.closed("t5", ("slow-ci", "blocked"))  # a relapse, and a third task hit
        self.assertIn("synthesis NEEDED", out)
        self.assertIn("reasons:\n  relapsed:slow-ci:t5\n  repeated:slow-ci:3\n", self.ok("retro", "status"))

    def archived(self):
        for task_id in ("t1", "t2", "t3"):
            self.closed(task_id)
        self.ok("retro", "refresh", "--window", "1")
        out = self.ok("retro", "archive", "--keep", "1")
        self.assertIn("archived:\n  t1: archived\n  t2: archived\n", out)
        return out

    def test_the_retro_commands(self):
        self.assertIn("archivable:\n  (none)", self.ok("retro", "status"))
        out = self.archived()
        self.assertRegex(out, r"bytes: \d+ before, \d+ after \(raw records, archives and indexes\)")
        self.assertIn("archivable:\n  (none)\nkeep: 1\n", self.ok("retro", "archive", "--dry-run"))
        status = self.ok("retro", "status", "--verify")
        for expected in ("all: latest 1 closed, 1 in the window (t3)", "pending: nothing", "problems:\n  none",
                         "archive: 2 task(s) in ", "fixtures:\n  (none)", "synthesis: not needed"):
            self.assertIn(expected, status)
        self.assertIn("records: archived (`autopilot retro restore t1` brings them back)", self.ok("status", "t1"))
        ledger = self.ok("ledger", "t1", "--tail", "1")
        self.assertIn("records: archived\nchain: intact", ledger)
        self.assertIn("#00003 ", ledger)
        self.assertEqual(sorted(path.name for path in self.home.supervision("t1").iterdir()), [".lock", "records.html", "task.json"])
        self.assertIn("fixtures:\n  t2\n", self.ok("retro", "fixture", "t2"))
        self.assertIn("fixtures:\n  (none)\n", self.ok("retro", "fixture", "t2", "--remove"))
        self.env["LANG"] = "zh_CN.UTF-8"
        out = self.ok("retro", "refresh", "--scope", "web", "--repo", "o/web", "--window", "3", "--lang", "ja", "--open")
        self.assertIn("rendered:\n  all\n  web\n", out)
        self.assertEqual(self.runner.calls[-1][0], ["open", str(self.home.retro / "web" / "index.html")])
        self.assertIn("web: latest 3 closed of o/web, 0 in the window (none yet)", self.ok("retro", "status"))
        self.ok("retro", "refresh", "--scope", "web", "--open", system="Linux")
        self.assertEqual(self.runner.calls[-1][0][0], "xdg-open")
        out = self.ok("retro", "refresh", "--scope", "web", "--drop")
        self.assertIn("report: %s" % (self.home.retro / "all" / "index.html"), out)
        self.assertIn("moved:\n  t1: read again\n", self.ok("retro", "refresh", "--rebuild"))
        self.assertIn("rendered:\n  (nothing changed: no new snapshot)", self.ok("retro", "refresh"))
        out = self.ok("retro", "restore", "t1")
        self.assertIn("files: 4", out)  # ledger, head, quality evidence and report
        self.assertIn("records: raw", self.ok("status", "t1"))
        self.assertIn("archivable:\n  t1\n", self.ok("retro", "archive", "--dry-run"))
        self.assertEqual(self.run_cli("retro", "restore", "t1"),
                         (2, "error: task t1 is not archived: its records are in %s\n" % self.home.supervision("t1")))
        self.assertEqual(self.run_cli("retro", "restore", "nope"), (2, "error: unknown task 'nope'\n"))
        self.assertEqual(self.run_cli("retro", "refresh", "--window", "0")[0], 2)

    def test_a_report_of_an_archived_task_restores_it_and_the_next_closure_archives_it_again(self):
        self.archived()
        out = self.ok("report", "t1")
        self.assertIn("records: restored from the archive; the next closure archives them again", out)
        self.assertIn("chain: intact", out)
        self.assertTrue(self.home.report("t1").exists())
        self.assertIn("entries: 4\nrecords: raw\nchain: intact", self.ok("ledger", "t1"))
        self.assertIn("retro: refreshed all; archived 2", self.closed("t4"))  # t1 again, and t3
        self.assertFalse(self.home.report("t1").exists())
        self.assertIn("entries: 4\nrecords: archived\nchain: intact", self.ok("ledger", "t1"))
        self.assertEqual(self.app().archive.cold("t1")("reports/index.html")[:15], b"<!doctype html>")
        self.assertEqual(self.run_cli("ledger", "t2", "--recover", "nothing is wrong"),
                         (2, "error: the ledger matches its head record: there is nothing to recover\n"))

    def test_a_raw_ledger_that_contradicts_its_archive_is_said_everywhere_and_loses_nothing(self):
        """CHECKPOINT 1: `ledger <task>`, `retro status`, the rollover and the report all say so."""
        self.archived()
        archived = self.app().archive.cold("t1")("ledger.jsonl")
        raw = self.home.supervision("t1") / "ledger.jsonl"
        forged = "one malformed line that is not the archived ledger\n"
        raw.write_text(forged)  # DRAFT-FINDINGS-9: it cannot even be parsed, and that hides nothing
        code, out = self.run_cli("ledger", "t1", "--tail", "1")
        self.assertEqual(code, 1)
        packed = self.home.archive / self.app().archive.entry("t1")["archive"]
        for expected in (
                "entries: 3\nrecords: CONFLICT: raw append-only records stand beside the archive and contradict "
                "it; the archived chain is shown\nchain: BROKEN\n",
                "t1: the raw ledger.jsonl contradicts its archived copy and is not an extension of it.",
                "neither replaces the other and nothing was merged: both are kept (raw: %s; archived: in %s, "
                "which opens with `tar xzf`)" % (raw, packed),
                "until you have compared them and moved the wrong one away", "#00003 "):
            self.assertIn(expected, out)
        self.assertNotIn("error:", out)
        self.assertEqual(len([line for line in out.splitlines() if line.startswith("  t1: ")]), 1)
        self.assertIn("t1: the raw ledger.jsonl contradicts its archived copy", self.ok("retro", "status"))
        self.assertEqual(self.run_cli("retro", "restore", "t1")[0], 2)
        self.assertEqual(self.run_cli("note", "t1", "anything")[0], 2)
        out = self.closed("t4")  # a rollover: it archives nothing for t1 and removes nothing
        self.assertIn("retro: refreshed all; archived 1", out)
        self.assertIn("failed:\n  t1: t1: the raw ledger.jsonl contradicts", self.ok("retro", "archive"))
        self.ok("retro", "refresh", "--window", "4")
        html = (self.home.retro / "all" / "index.html").read_text(encoding="utf-8")
        self.assertIn("t1: the raw ledger.jsonl contradicts its archived copy", html)
        self.assertEqual(raw.read_text(), forged)
        self.assertEqual(self.app().archive.cold("t1")("ledger.jsonl"), archived)

    def test_supervisor_commands_that_race_a_rollover_continue_the_archived_chain(self):
        """DRAFT-FINDINGS-6: the task is archived between the command's start and its write."""
        self.archived()
        task = Task.load(self.home, "t1")
        task.start_round("R1", self.clock())
        task.save()
        load = Task.load

        def load_then_archive(home, task_id):
            loaded = load(home, task_id)
            Archive(home.supervisor, self.clock).store(task_id, {})
            return loaded

        entries = 3
        (self.home.supervision("t1") / "analysis.json").write_text(json.dumps({"summary": "Late."}))
        for command in (["note", "t1", "found later"],
                        ["obstacle", "t1", "late", "--status", "blocked", "--title", "Late", "--origin", "supervisor"],
                        ["round", "t1", "partial", "checked"],
                        ["prompt", "t1", "--goal", "Again", "--accept", "done"],
                        ["report", "t1"]):
            with self.subTest(command[0]):
                with mock.patch("autopilot.cli.Task.load", load_then_archive):
                    out = self.ok(*command)
                entries += 1
                verified = self.ok("ledger", "t1")
                self.assertIn("entries: %d\nrecords: raw\nchain: intact" % entries, verified)
                ledger = Ledger(self.home.supervision("t1"), self.clock)
                self.assertEqual([entry["seq"] for entry in ledger.entries()], list(range(1, entries + 1)))
        self.assertIn("records: restored from the archive", out)
        self.assertEqual(Task.load(self.home, "t1").obstacles.get("late")["origin"], "supervisor")
        self.assertTrue((self.home.supervision("t1") / "prompts" / "round-2.md").exists())
        self.assertEqual(self.app().archive.problems(deep=True), [])
