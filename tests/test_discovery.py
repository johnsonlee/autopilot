"""The catalog exposes scoped tools. Searching or listing one never applies a lesson."""
import json
import shlex
from unittest import mock

from tests.support import SKILL, Task
from tests.test_cli import CliCase

from autopilot.cli import App
from autopilot.playbook import Entry


class DiscoveryTest(CliCase):
    def search(self, *args):
        return json.loads(self.ok("--json", "playbook", "search", *args))

    def add_tool(self, key="probe", *opts):
        tool = self.root / "probe.py"
        tool.write_text("raise RuntimeError('never execute a search result')\n")
        test = self.root / "test_probe.py"
        test.write_text("raise RuntimeError('never run a test on search')\n")
        self.ok("lesson", "add", key, "--title", "Probe JSON output",
                "--body", "Inspect fields.\n\nUse with nested objects.",
                "--script", str(tool), "--test", str(test), *opts)

    def prompt(self, *args):
        self.ok("prompt", "t1", "--goal", "Demo", "--accept", "checked", *args)
        task = Task.load(self.home, "t1")
        return task.prompt_path(1).read_text(), task.applied(1)

    def test_search_scripts_by_default_and_filter_by_scope(self):
        self.assertFalse(self.home.lessons.exists())
        for query in (["gh-fields"], ["GH_fields.py"], ["json", "gh"], ["tab separated"], ["gh", "fiel"]):
            match, = self.search(*query)["matches"]
            self.assertEqual((match["id"], match["source"], match["kind"]), ("gh-fields", "built-in", "script"))
            self.assertEqual(shlex.split(match["command"]),
                             ["python3", str(SKILL / "playbook" / "scripts" / "gh_fields.py")])
            self.assertIn("--fields", match["summary"])
        self.assertIn("[built-in] gh-fields", self.ok("playbook", "search", "gh"))
        self.assertIn("(no matches)", self.ok("playbook", "search", "gh", "zzunknown"))
        self.assertEqual(self.search("launch")["matches"], [])
        self.assertIn("launch-claude", self.ok("playbook", "search", "launch", "--kind", "tip",
                                               "--audience", "outer", "--agent", "claude"))
        self.assertIn("autopilot-sandbox", self.ok("playbook", "search", "changes-autopilot"))
        self.assertEqual(self.search("sandbox", "--tag", "another"), {"total": 0, "matches": []})
        self.assertEqual(self.search("sandbox", "--audience", "outer")["total"], 0)
        self.assertFalse(self.home.lessons.exists())
        for args in (("...",), ("audit", "--limit", "0")):
            self.assertEqual(self.run_cli("playbook", "search", *args)[0], 2)

    def test_order_and_limit_with_more_matches_than_fit(self):
        for key, title in (("other", "Cache JSON"), ("alpha", "Cache JSON"), ("cache", "Save files"),
                           ("body", "Store files"), ("files", "处理缓存")):
            self.ok("lesson", "add", key, "--title", title, "--body", "Cache the result.")
        result = self.search("CACHE", "--kind", "tip", "--limit", "3")
        self.assertEqual(result["total"], 5)
        self.assertEqual([m["id"] for m in result["matches"]], ["cache", "alpha", "other"])
        self.assertNotIn("command", result["matches"][0])
        self.assertEqual(self.search("缓存", "--kind", "tip")["matches"][0]["id"], "files")

    def test_search_resolves_overlays_before_filters_and_preserves_shell_arguments(self):
        self.add_tool("gh-fields", "--only-agent", "codex", "--tag", "reviews")
        self.assertEqual(self.search("gh-fields", "--agent", "claude")["total"], 0)
        self.assertEqual(self.search("tab separated")["total"], 0)
        match, = self.search("nested", "json", "--agent", "codex", "--tag", "reviews")["matches"]
        self.assertEqual(match["source"], "candidate")
        self.assertEqual(shlex.split(match["command"]), ["python3", str(self.home.lessons / "scripts/probe.py")])
        self.assertEqual(self.search("gh-fields")["total"], 1)
        self.ok("lesson", "remove", "gh-fields")
        self.assertEqual(self.search("gh-fields")["matches"][0]["source"], "built-in")

    def test_worker_catalog_uses_task_copies_and_cannot_expand_scope(self):
        self.new_task()
        self.add_tool("probe", "--only-agent", "claude", "--detect", "sensitive-pattern")
        self.ok("lesson", "add", "ignored", "--title", "Ignored", "--body", "Outside.", "--only-agent", "devin")
        work = self.home.task_dir("t1")
        text, applied = self.prompt()
        self.assertIn("playbook search --dir %s" % work, text)
        self.assertNotIn("probe.py", text)
        self.assertNotIn("probe", applied)
        self.assertNotIn("gh-fields", applied)
        catalog = work / "playbook/catalog.json"
        original = catalog.read_bytes()
        for word in (b"sensitive-pattern", b"ignored", b"autopilot-sandbox", b"lesson-audit"):
            self.assertNotIn(word, original)
        with mock.patch.object(App, "known_lessons", side_effect=AssertionError("read supervisor data")):
            match, = self.search("--dir", str(work), "probe")["matches"]
            self.assertEqual(shlex.split(match["command"]), ["python3", str(work / "playbook/scripts/probe.py")])
            self.assertEqual(self.search("--dir", str(work), "gh")["matches"][0]["source"], "built-in")
            self.assertEqual(self.search("--dir", str(work), "audit", "--audience", "outer")["total"], 0)
        self.assertEqual(catalog.read_bytes(), original)
        self.assertEqual(Task.load(self.home, "t1").applied(1), applied)
        text, pinned = self.prompt("--lesson", "probe", "--lesson", "probe")
        self.assertEqual(text.count("probe.py"), 1)
        self.assertEqual(pinned["probe"]["revision"], self.app().lessons.revision("probe"))
        self.ok("lesson", "remove", "probe")
        self.assertEqual(self.search("--dir", str(work), "probe")["total"], 1)
        self.prompt()
        self.assertEqual(self.search("--dir", str(work), "probe")["total"], 0)

    def test_broad_candidate_tips_are_available_on_demand_and_policies_stay_upfront(self):
        self.new_task()
        self.ok("lesson", "add", "rule", "--title", "Rule", "--body", "Never omit.", "--kind", "policy")
        self.ok("lesson", "add", "tip", "--title", "Context", "--body", "Only if chosen.")
        self.ok("lesson", "add", "scoped", "--title", "Scoped", "--body", "Docs only.", "--tag", "docs")
        text, applied = self.prompt("--tag", "docs")
        self.assertEqual(set(applied), {"exit-status", "plain-commands", "rule", "scoped"})
        self.assertIn("Never omit.", text.split("## Tips")[0])
        self.assertNotIn("Only if chosen.", text)
        self.assertIn("Only if chosen.", self.ok("playbook", "search", "--kind", "tip", "context"))
        text, applied = self.prompt("--lesson", "tip")
        self.assertIn("Only if chosen.", text)
        self.assertIn("tip", applied)
        for key in ("missing", "scoped", "autopilot-sandbox", "launch-claude"):
            code, out = self.run_cli("prompt", "t1", "--goal", "x", "--accept", "y", "--lesson", key)
            self.assertEqual(code, 2)
            self.assertIn("out-of-scope", out)
        self.assertEqual(Task.load(self.home, "t1").prompt_path(1).read_text(), text)

    def test_search_never_follows_a_missing_or_redirected_tool(self):
        self.new_task()
        self.add_tool()
        tool = self.home.lessons / "scripts/probe.py"
        tool.unlink()
        self.assertEqual(self.run_cli("playbook", "search", "probe")[0], 2)
        self.prompt()
        self.assertEqual(self.search("--dir", str(self.home.task_dir("t1")), "probe")["total"], 0)
        self.assertEqual(self.run_cli("prompt", "t1", "--goal", "x", "--accept", "y", "--lesson", "probe")[0], 2)
        tool.symlink_to(self.root / "probe.py")
        self.assertEqual(self.run_cli("playbook", "search", "probe")[0], 2)
        tool.unlink()
        tool.write_text("print(42)")
        (self.home.task_dir("t1") / "playbook").rename(self.root / "previous")
        (self.home.task_dir("t1") / "playbook").symlink_to(self.root, target_is_directory=True)
        code, message = self.run_cli("prompt", "t1", "--goal", "x", "--accept", "y")
        self.assertEqual(code, 2)
        self.assertIn("unexpected link", message)
        self.assertFalse((self.root / "catalog.json").exists())

    def test_many_tools_do_not_inflate_the_prompt(self):
        self.new_task()
        before = self.prompt()
        book = self.app().lessons.candidates
        (book.root / "entries").mkdir(parents=True)
        (book.root / "scripts").mkdir()
        for i in range(100):
            entry = Entry(id="tool-%d" % i, kind="script", title="Helper", script="scripts/tool%d.py" % i,
                          tags=["always"], body="An example. " * 40)
            (book.root / "entries" / (entry.id + ".md")).write_text(entry.dump())
            (book.root / entry.script).write_text("pass\n")
        self.assertEqual(before, self.prompt())
        result = self.search("helper", "--dir", str(self.home.task_dir("t1")))
        self.assertEqual((result["total"], len(result["matches"])), (100, 5))

    def test_script_credit_requires_selection_a_successful_round_and_evidence(self):
        self.new_task()
        self.add_tool()
        self.prompt("--lesson", "probe")
        claim = ("obstacle", "t1", "probe", "--title", "Check", "--status", "avoided", "--note")
        self.assertIn("needs --note", self.run_cli(*claim, "  ")[1])
        self.assertIn("achieved round", self.run_cli(*claim, "Too early")[1])
        task = Task.load(self.home, "t1")
        task.start_round("trial", self.clock())
        task.save()
        self.assertIn("open round", self.run_cli("prompt", "t1", "--goal", "x", "--accept", "y")[1])
        self.assertIn("achieved round", self.run_cli(*claim, "Still running")[1])
        task.finish_round("failed", self.clock())
        task.save()
        self.assertIn("achieved round", self.run_cli(*claim, "Failed")[1])
        self.prompt("--lesson", "probe")
        task = Task.load(self.home, "t1")
        task.start_round("retry", self.clock())
        task.finish_round("achieved", self.clock())
        task.save()
        self.ok(*claim, "Observed the probe report before retrying.")
        book = self.app().lessons
        self.assertEqual(book.verdict("probe").avoided_in, ("t1",))
        self.assertIn("supervisor's evidence", book.case(book.candidates.get("probe")).pull_request_body(
            {"t1": "test"}, "trial", "1.0.0"))
        self.ok("obstacle", "t1", "probe", "--status", "blocked")
        self.assertIn("without a hit", self.run_cli(*claim, "Blocked")[1])
        self.assertEqual(book.verdict("probe").avoided_in, ())

    def test_old_detector_sightings_do_not_validate_a_tool(self):
        self.add_tool()
        book = self.app().lessons
        revision = book.revision("probe")
        for key in ("a", "b"):
            task = Task.create(self.home, key, self.clock(), key)
            task.start_round("history", self.clock())
            task.finish_round("achieved", self.clock())
            task.apply(1, {"probe": {"revision": revision}})
            for by, note, recorded in (("detector", "", revision), ("supervisor", " ", revision),
                                       ("supervisor", "unknown version", "old")):
                task.obstacles.sight("probe", "avoided", 1, self.clock(), title="Probe",
                                     by=by, revision=recorded, note=note)
            task.save()
        self.assertEqual(book.sightings("probe"), [])
        self.assertFalse(book.verdict("probe").validated)
