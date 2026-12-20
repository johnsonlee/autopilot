import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

from tests.playbook import load, run_as_command

audit = load("lesson_audit")


def snapshot(kind, revision, source="candidate private-revision in place of built-in old"):
    return {"entry": "---\nid: private-lesson\nkind: %s\n---\nprivate text\nkind: script\n" % kind,
            "source": source, "revision": revision}


def seen(number, revision, status="avoided"):
    return {"round": number, "revision": revision, "status": status}


class LessonAuditTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "supervisor"
        self.root.mkdir()

    def task(self, name, rounds, applied, obstacles):
        path = self.root / name / "task.json"
        path.parent.mkdir()
        path.write_text(json.dumps({"rounds": rounds, "applied": applied, "obstacles": obstacles}),
                        encoding="utf-8")
        return path

    def test_only_started_rounds_and_matching_sightings_count(self):
        tip = snapshot("tip", "private-revision")
        script = snapshot("script", "v2", "built-in 1.0")
        policy = snapshot("policy", "v2", "built-in")
        rounds = [{"n": 1, "started": 0}, {"n": 2, "started": 10}, {"n": 3, "started": None}]
        path = self.task("private-task", rounds, {
            "1": {"a": tip, "b": script, "c": policy},
            "2": {"a": tip},
            "3": {"a": tip},
            "4": {"a": tip},
        }, [
            {"key": "a", "sightings": [seen(1, "private-revision"), seen(1, "private-revision"),
                                        seen(3, "private-revision"), seen(4, "private-revision")]},
            {"key": "b", "sightings": [seen(1, "v1"), seen(2, "v2"), seen(1, "")]},
            {"key": "c", "sightings": [seen(1, "v2", "blocked"), seen(1, "v2", "inefficient")]},
        ])
        self.task("private-empty", [], {"1": {"a": tip}}, [])
        before = path.read_bytes()
        code, out = run_as_command("lesson_audit", ["--supervisor", str(self.root)])
        self.assertEqual(code, 0)
        self.assertNotIn("private", out)
        self.assertEqual(before, path.read_bytes())
        result = json.loads(out)
        self.assertEqual((result["tasks"], result["started_rounds"]), (2, 2))
        self.assertEqual((result["prompt_entries"], result["without_sighting"]), (4, 2))
        self.assertEqual(result["avoided_sightings"], 2)
        self.assertEqual(result["tasks_with_avoidance"], 1)
        self.assertEqual(result["revisions_avoided_in_multiple_tasks"], 0)
        self.assertEqual(result["by_kind"]["tip"], result["by_source"]["candidate"])
        self.assertEqual(result["by_kind"]["script"]["without_sighting"], 1)
        self.assertEqual(result["by_kind"]["policy"]["without_sighting"], 0)
        self.assertEqual(result["by_source"]["built-in"]["prompt_entries"], 2)

    def test_distinct_tasks_are_counted_per_key_and_revision(self):
        for name, key, revision in (("one", "a", "v1"), ("two", "a", "v1"),
                                    ("three", "a", "v2"), ("four", "b", "v2")):
            self.task(name, [{"n": 1, "started": 10}], {"1": {key: snapshot("tip", revision)}},
                      [{"key": key, "sightings": [seen(1, revision)]}])
        result = audit.audit(self.root)
        self.assertEqual(result["tasks_with_avoidance"], 4)
        self.assertEqual(result["revisions_avoided_in_multiple_tasks"], 1)
        self.assertEqual(result["by_source"]["candidate"]["revisions_avoided_in_multiple_tasks"], 1)

    def test_missing_or_unrecognized_metadata_cannot_supply_labels_or_evidence(self):
        self.task("one", [{"n": 1, "started": 1}], {"1": {
            "a": {"entry": "---\nid: a\n---\nkind: script\n"},
            "b": snapshot("private-kind", "", "private-source"),
            "c": {},
        }}, [{"key": "b", "sightings": [seen(1, "")]}])
        result = audit.audit(self.root)
        self.assertNotIn("private", json.dumps(result))
        self.assertEqual(result["by_kind"]["unknown"]["prompt_entries"], 3)
        self.assertEqual(result["by_source"]["unknown"]["without_sighting"], 3)
        self.assertEqual(result["avoided_sightings"], 0)

    def test_ignore_links_and_unrelated_directories(self):
        other = self.root.parent / "other"
        other.mkdir()
        (other / "task.json").write_text("private text")
        (self.root / "link").symlink_to(other, target_is_directory=True)
        (self.root / "other").mkdir()
        (self.root / "other" / "task.json").symlink_to(other / "task.json")
        (self.root / "retro").mkdir()
        (self.root / "task.json").write_text("private text")
        self.assertEqual(audit.audit(self.root)["tasks"], 0)

    def test_bad_input_fails_without_printing_partial_results_or_paths(self):
        self.task("one", [], {}, [])
        path = self.task("private-task", [], {}, [])
        path.write_text("private text")
        for root in (self.root, self.root / "private-missing"):
            with redirect_stderr(io.StringIO()) as err:
                code, out = run_as_command("lesson_audit", ["--supervisor", str(root)])
            self.assertEqual((code, out), (65, ""))
            self.assertIn("task.json", err.getvalue())
            self.assertNotIn("private", err.getvalue())

    def test_supervisor_is_required(self):
        with redirect_stderr(io.StringIO()) as err:
            code, _ = run_as_command("lesson_audit", [])
        self.assertEqual(code, 2)
        self.assertIn("--supervisor", err.getvalue())
