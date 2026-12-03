import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.playbook import AWKWARD, SCRIPTS, load, run_as_command

gh_fields = load("gh_fields")

# A stand-in for gh: it records the arguments it was given, then answers as planned.
FAKE_GH = """#!%s
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "argv.json"), "w") as record:
    json.dump(sys.argv[1:], record)
with open(os.path.join(here, "plan.json")) as planned:
    plan = json.load(planned)
sys.stdout.write(plan["answer"])
sys.stderr.write(plan["complaint"])
sys.stdout.flush()
sys.stderr.flush()
if plan["signal"]:
    os.kill(os.getpid(), plan["signal"])
sys.exit(plan["status"])
"""

RUNS = {"total_count": 2, "workflow_runs": [
    {"id": 11, "name": "CI", "conclusion": "success", "head": {"sha": "abc"}, "draft": False,
     "labels": [{"name": "a"}, {"name": "b"}], "note": None},
    {"id": 12, "name": "Release run", "conclusion": "failure", "head": {"sha": "def"}, "draft": True,
     "labels": [], "note": "line one\nline\ttwo"}]}


class GhFieldsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.bin = Path(self.tmp.name).resolve() / "bin"
        self.bin.mkdir()
        (self.bin / "gh").write_text(FAKE_GH % sys.executable, encoding="utf-8")
        (self.bin / "gh").chmod(0o755)
        self.env = {"PATH": str(self.bin)}
        self.answers(RUNS)

    def answers(self, answer, status=0, complaint="", signal=0):
        text = answer if isinstance(answer, str) else json.dumps(answer)
        (self.bin / "plan.json").write_text(json.dumps(
            {"answer": text, "status": status, "complaint": complaint, "signal": signal}))

    def received(self):
        return json.loads((self.bin / "argv.json").read_text())

    def run_script(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        code = gh_fields.main(list(argv), env=self.env, out=out, err=err)
        return code, out.getvalue(), err.getvalue()

    def test_usage_is_shown_when_there_is_no_command(self):
        for argv in ([], ["--fields", "id"]):
            code, out, err = self.run_script(*argv)
            self.assertEqual((code, err), (2, ""))
            self.assertIn("usage: python3 gh_fields.py --fields", out)
        code, out = run_as_command("gh_fields", [])
        self.assertEqual(code, 2)
        self.assertIn("usage: python3 gh_fields.py --fields", out)

    def test_picks_fields_from_the_items_of_an_object(self):
        code, out, err = self.run_script("--list", "workflow_runs", "--fields", "id,name,head.sha",
                                         "--", "gh", "api", "repos/o/r/actions/runs")
        self.assertEqual((code, out, err), (0, "11\tCI\tabc\n12\tRelease run\tdef\n", ""))
        self.assertEqual(self.received(), ["api", "repos/o/r/actions/runs"])

    def test_values_are_text_as_it_is_and_json_otherwise(self):
        code, out, _ = self.run_script("--list", "workflow_runs", "--fields", "draft,note,labels.name,labels",
                                       "--", "gh", "x")
        self.assertEqual((code, out.splitlines()), (0, [
            'false\tnull\t["a","b"]\t[{"name":"a"},{"name":"b"}]',
            'true\t"line one\\nline\\ttwo"\t[]\t[]']))

    def test_one_object_one_array_and_pages_are_all_answers(self):
        self.assertEqual(self.run_script("--fields", "total_count", "--", "gh", "x")[:2], (0, "2\n"))
        self.answers([{"n": 1}, {"n": 2}])
        self.assertEqual(self.run_script("--fields", "n", "--", "gh", "x")[:2], (0, "1\n2\n"))
        self.answers('[{"n": 1}]\n[{"n": 2}]\n\n{"n": 3}\n')
        self.assertEqual(self.run_script("--fields", "n", "--", "gh", "x", "--paginate")[:2], (0, "1\n2\n3\n"))
        self.answers('{"data": {"nodes": [{"n": 1}]}}{"data": {"nodes": [{"n": 2}]}}')
        self.assertEqual(self.run_script("--fields", "n", "--list", "data.nodes", "--", "gh", "x")[:2],
                         (0, "1\n2\n"))

    def test_a_number_picks_one_element_of_an_array(self):
        code, out, _ = self.run_script("--list", "workflow_runs", "--where", "id=11",
                                       "--fields", "labels.1.name", "--", "gh", "x")
        self.assertEqual((code, out), (0, "b\n"))
        self.assertEqual(self.run_script("--fields", "workflow_runs.1.id", "--", "gh", "x")[:2], (0, "12\n"))

    def test_where_keeps_and_unless_leaves_out(self):
        base = ["--list", "workflow_runs", "--fields", "id"]
        tail = ["--", "gh", "x"]
        for options, expected in ((["--where", "conclusion=success"], "11\n"),
                                  (["--unless", "conclusion=success"], "12\n"),
                                  (["--where", "draft=true"], "12\n"),
                                  (["--where", "note=null"], "11\n"),
                                  (["--where", "name=Release run", "--where", "id=12"], "12\n"),
                                  (["--where", "id=11", "--unless", "name=CI"], ""),
                                  (["--where", "head.sha=a=b"], "")):
            code, out, err = self.run_script(*(base + options + tail))
            self.assertEqual((code, out), (0, expected), options)
            self.assertEqual(err, "" if expected else
                             "no item: the answer holds none, or none passed --where and --unless\n")

    def test_an_answer_without_items_is_said_and_is_not_an_error(self):
        self.answers([])
        self.assertEqual(self.run_script("--fields", "id", "--", "gh", "x"),
                         (0, "", "no item: the answer holds none, or none passed --where and --unless\n"))

    def test_arguments_reach_gh_as_they_are_with_no_shell_in_between(self):
        code, out, err = self.run_script("--fields", "total_count", "--", "gh", "api", *AWKWARD)
        self.assertEqual((code, out, err), (0, "2\n", ""))
        self.assertEqual(self.received(), ["api"] + AWKWARD)
        code, _, _ = self.run_script("--fields", "total_count", "--", "gh", "api", "--", "--jq", "-q")
        self.assertEqual(self.received(), ["api", "--", "--jq", "-q"])

    def test_end_to_end_as_a_command(self):
        command = [sys.executable, str(SCRIPTS / "gh_fields.py"), "--list", "workflow_runs",
                   "--where", "name=Release run", "--fields", "id,head.sha", "--", "gh", "api"] + AWKWARD
        done = subprocess.run(command, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"12\tdef\n", b""))
        self.assertEqual(self.received(), ["api"] + AWKWARD)
        self.answers("not json", status=0)
        done = subprocess.run(command, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual((done.returncode, done.stdout), (65, b""))
        self.answers(RUNS, status=4, complaint="HTTP 401\n")
        done = subprocess.run(command, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual((done.returncode, done.stderr), (4, b"HTTP 401\n"))

    def test_the_exit_status_of_gh_is_the_exit_status(self):
        self.answers('{"message": "Not Found"}', status=1, complaint="gh: Not Found (HTTP 404)\n")
        code, out, err = self.run_script("--fields", "message", "--", "gh", "api", "nowhere")
        self.assertEqual((code, out, err), (1, '{"message": "Not Found"}', "gh: Not Found (HTTP 404)\n"))
        self.answers(RUNS, status=4)
        self.assertEqual(self.run_script("--fields", "total_count", "--", "gh", "x")[0], 4)
        self.answers(RUNS, signal=15)
        self.assertEqual(self.run_script("--fields", "total_count", "--", "gh", "x")[0], 143)

    def test_a_warning_of_a_gh_that_succeeds_is_passed_on(self):
        self.answers(RUNS, complaint="A new release of gh is available\n")
        self.assertEqual(self.run_script("--fields", "total_count", "--", "gh", "x"),
                         (0, "2\n", "A new release of gh is available\n"))

    def test_an_answer_that_is_not_json_is_an_error_that_says_so(self):
        for answer, said in (("s3cret-value is not json", "the answer is not JSON (24 characters; run the gh "
                                                         "command by itself to read it)"),
                             ('[{"id": 1}] trailing s3cret-value', "the answer is not JSON (33 characters;"),
                             ("", "the answer is not JSON: gh printed nothing"),
                             (" \n", "the answer is not JSON: gh printed nothing")):
            self.answers(answer)
            code, out, err = self.run_script("--fields", "id", "--", "gh", "x")
            self.assertEqual((code, out), (65, ""), answer)
            self.assertIn("error: " + said, err)
            self.assertNotIn("s3cret-value", err)

    def test_a_missing_field_is_an_error_that_names_it_and_prints_nothing(self):
        tail = ["--", "gh", "x"]
        for options, said in (
                (["--fields", "total_count,missing"],
                 "error: item 1 of 1: no field `missing` (it has: total_count, workflow_runs)\n"),
                (["--list", "workflow_runs", "--fields", "id,head.ref"],
                 "error: item 1 of 2: no field `head.ref` (it has: sha)\n"),
                (["--list", "workflow_runs", "--fields", "id,labels.0.name"],
                 "error: item 2 of 2: no field `labels.0.name` (`0` was looked for in an array of 0)\n"),
                (["--list", "workflow_runs", "--fields", "id.more"],
                 "error: item 1 of 2: no field `id.more` (`more` was looked for in a value that is "
                 "not an object)\n"),
                (["--list", "runs", "--fields", "id"],
                 "error: no field `runs` (it has: total_count, workflow_runs)\n"),
                (["--list", "workflow_runs", "--fields", "id", "--where", "status=done"],
                 "error: item 1 of 2: no field `status` (it has: conclusion, draft, head, id, labels, "
                 "name, note)\n"),
                (["--list", "workflow_runs", "--fields", "id", "--unless", "status=done"],
                 "error: item 1 of 2: no field `status` (it has: conclusion, draft, head, id, labels, "
                 "name, note)\n")):
            self.assertEqual(self.run_script(*(options + tail)), (65, "", said), options)
        self.answers([{"id": 1, "name": "kept"}, {"id": 2}])
        self.assertEqual(self.run_script("--fields", "id,name", *tail),
                         (65, "", "error: item 2 of 2: no field `name` (it has: id)\n"))
        self.answers([{"id": 1, "name": None}])
        self.assertEqual(self.run_script("--fields", "id,name", *tail), (0, "1\tnull\n", ""),
                         "a field that is there and null is an answer, not a missing field")

    def test_usage_errors(self):
        said = ("error: the command after `--` starts with gh, --fields names at least one field, "
                "and --where and --unless take FIELD=VALUE\n")
        for argv in (["--fields", "id", "--", "curl", "x"], ["--fields", "id", "--"],
                     ["--fields", ",", "--", "gh", "x"],
                     ["--fields", "id", "--where", "id", "--", "gh", "x"],
                     ["--fields", "id", "--unless", "=1", "--", "gh", "x"]):
            self.assertEqual(self.run_script(*argv), (2, "", said), argv)
        self.assertFalse((self.bin / "argv.json").exists(), "nothing ran")
        complaint = io.StringIO()
        with mock.patch.object(sys, "stderr", complaint), self.assertRaises(SystemExit) as stop:
            self.run_script("--list", "x", "--", "gh", "x")
        self.assertEqual(stop.exception.code, 2)
        self.assertIn("--fields", complaint.getvalue())

    def test_a_machine_without_gh_is_said(self):
        empty = self.bin.parent / "empty"
        empty.mkdir()
        self.env = {"PATH": str(empty)}
        self.assertEqual(self.run_script("--fields", "id", "--", "gh", "x"),
                         (127, "", "error: gh is not installed, or not on the PATH\n"))

    def test_the_real_environment_is_the_default(self):
        with mock.patch.dict(os.environ, {"PATH": str(self.bin)}):
            out, err = io.StringIO(), io.StringIO()
            self.assertEqual(gh_fields.main(["--fields", "total_count", "--", "gh", "x"], out=out, err=err), 0)
        self.assertEqual(out.getvalue(), "2\n")
