"""Script lessons must be reusable without damaging another lesson or a working revision."""
import json

from tests.support import Case, Task


class ScriptLessonTest(Case):
    def setUp(self):
        super().setUp()
        self.script = self.root / "probe.py"
        self.test = self.root / "check.py"
        self.script.write_text("raise RuntimeError('script executed during registration')\n")
        self.test.write_text("raise RuntimeError('test executed during registration')\n")
        self.pair = ("--script", str(self.script), "--test", str(self.test))

    def add(self, key, *options):
        return self.run_cli("lesson", "add", key, "--title", "Probe", "--body", "Probe the result.", *options)

    def snapshot(self):
        return {path: path.read_bytes() for path in self.home.lessons.rglob("*") if path.is_file()}

    def test_pair_infers_script_in_the_entry_and_task_record_and_same_key_can_revise_it(self):
        task = Task.create(self.home, "Probe", self.clock(), "probe-task")
        self.assertEqual(self.add("probe", *self.pair, "--task", task.id)[0], 0)
        lessons = self.app().lessons
        entry = lessons.candidates.get("probe")
        self.assertEqual((entry.kind, entry.script), ("script", "scripts/probe.py"))
        events = [json.loads(line) for line in (task.dir / "ledger.jsonl").read_text().splitlines()]
        self.assertEqual([e["data"]["kind"] for e in events if e["kind"] == "lesson"], ["script"])
        previous = lessons.revision("probe")
        self.script.write_text("VALUE = 2\n")
        self.test.write_text("from probe import VALUE\nassert VALUE == 2\n")
        self.assertEqual(self.add("probe", *self.pair)[0], 0)
        self.assertNotEqual(lessons.revision("probe"), previous)
        self.assertEqual((self.home.lessons / entry.script).read_bytes(), self.script.read_bytes())
        self.assertEqual((self.home.lessons / "tests" / "test_probe.py").read_bytes(), self.test.read_bytes())

    def test_incomplete_pairs_and_conflicting_kinds_never_become_text_lessons(self):
        for options in (self.pair[:2], self.pair[2:], ("--kind", "tip", *self.pair),
                        ("--kind", "policy", *self.pair)):
            with self.subTest(options=options):
                code, out = self.add("probe", *options)
                self.assertEqual(code, 2)
                self.assertIn("--script and --test", out)
                self.assertFalse(self.home.lessons.exists())
        self.assertEqual(self.add("probe")[0], 0)
        self.assertEqual(self.app().lessons.candidates.get("probe").kind, "tip")

    def test_invalid_revision_cannot_replace_either_file_or_the_index(self):
        self.assertEqual(self.add("probe", *self.pair)[0], 0)
        before = self.snapshot()
        self.script.write_text("VALUE = 3\n")
        self.test.write_text("assert VALUE == 3\n")
        for options in (("--detect", "("), ("--task", "missing")):
            with self.subTest(options=options):
                self.assertEqual(self.add("probe", *self.pair, *options)[0], 2)
                self.assertEqual(self.snapshot(), before)
        for source in (self.test, self.script):
            with self.subTest(source=source):
                original = source.read_bytes()
                source.unlink()
                self.assertEqual(self.add("probe", *self.pair)[0], 2)
                self.assertEqual(self.snapshot(), before)
                source.write_bytes(b" \n" if source == self.script else b"")
                code, out = self.add("probe", *self.pair)
                self.assertEqual(code, 2)
                self.assertIn("nonempty", out)
                self.assertEqual(self.snapshot(), before)
                source.write_bytes(original)

    def test_a_script_name_belongs_to_one_key_including_the_shipped_playbook(self):
        self.assertEqual(self.add("probe", *self.pair)[0], 0)
        before = self.snapshot()
        self.script.write_text("VALUE = 4\n")
        for name, owner in (("probe.py", "probe"), ("gh_fields.py", "gh-fields")):
            with self.subTest(name=name):
                source = self.root / name
                source.write_bytes(self.script.read_bytes())
                code, out = self.add("other", "--script", str(source), "--test", str(self.test))
                self.assertEqual(code, 2)
                self.assertIn("%s already belongs to lesson %s" % (name, owner), out)
                self.assertEqual(self.snapshot(), before)
