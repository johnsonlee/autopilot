import subprocess
from types import SimpleNamespace
from unittest.mock import patch

from tests.support import BUSY, IDLE, Case, TmuxSim
from autopilot.acceptance import authority, digest
from autopilot.local_acceptance import prepare, verify
from autopilot.task import Task


class LocalAcceptanceTest(Case):
    def setUp(self):
        super().setUp()
        self.machine()
        self.sim = TmuxSim(self.runner)
        provider = patch("autopilot.cli.authority", authority)
        provider.start()
        self.addCleanup(provider.stop)
        self.product = self.root / "decision.txt"
        self.product.write_text("A decision with owner")
        self.probe = self.root / "check.py"
        self.probe.write_text('import sys\nfrom pathlib import Path\n'
                              'sys.exit(0 if "owner" in Path(sys.argv[1]).read_text() else 1)\n')

    def start(self, checked=True):
        self.assertEqual(self.run_cli("task", "new", "--id", "sample", "--title", "Sample", "--agent", "codex")[0], 0)
        args = ["prompt", "sample", "--goal", "Help the reader act", "--accept", "Identify the decision"]
        if checked:
            args += ["--check", 'python3 "' + str(self.probe) + '" {artifact}', "--artifact", str(self.product)]
        self.assertEqual(self.run_cli(*args)[0], 0)
        self.assertEqual(self.run_cli("launch", "sample", "--", "codex")[0], 0)
        self.sim.screens = [IDLE, "pasted", BUSY]
        self.assertEqual(self.run_cli("dispatch", "sample")[0], 0)
        return Task.load(self.home, "sample")

    def test_default_dispatch_and_prose_only_outcome(self):
        task = self.start(checked=False)
        self.assertIn("no pre-dispatch check", self.run_cli("round", task.id, "achieved")[1])
        with self.assertRaisesRegex(ValueError, "self-authored"):
            authority("verify", task, 1)
        task.data.pop("local_quality_plans")
        self.assertIn("Identify the decision", authority("freeze", task, 1)["contract"]["minimum"])

    def test_both_gates_run_the_frozen_check_and_bind_the_revision(self):
        task = self.start()
        for cmd in (["round", task.id, "achieved"], ["stop", task.id, "--outcome", "achieved"]):
            self.assertIn("omit --quality-review", self.run_cli(*cmd, "--quality-review", "fake.json")[1])
            self.product.write_text("Below the floor")
            self.assertIn("failed its pre-dispatch check", self.run_cli(*cmd)[1])
        self.product.write_text("Decision and owner")
        self.assertEqual(self.run_cli("round", task.id, "achieved")[0], 0)
        self.product.write_text("Changed decision and owner")
        self.assertIn("changed after", self.run_cli("stop", task.id, "--outcome", "achieved")[1])
        self.product.write_text("Decision and owner")
        self.assertEqual(self.run_cli("stop", task.id, "--outcome", "achieved")[0], 0)

    def test_cannot_replace_the_check_or_weaken_the_frozen_contract(self):
        task = self.start()
        floor = task.data["local_quality_plans"]["1"]
        with patch("autopilot.local_acceptance.subprocess.run", side_effect=subprocess.TimeoutExpired("x", 1)):
            with self.assertRaisesRegex(ValueError, "timed out"):
                verify(task, floor, None)
        with patch("autopilot.local_acceptance.subprocess.run", return_value=SimpleNamespace(returncode=0)):
            with self.assertRaisesRegex(ValueError, "empty control"):
                verify(task, floor, None)
        self.probe.write_text("pass")
        with self.assertRaisesRegex(ValueError, "check changed"):
            verify(task, floor, None)
        floor["minimum"] = "anything"
        with self.assertRaisesRegex(ValueError, "quality bar differs"):
            verify(task, floor, None)
        task.data["quality_bars"]["2"] = "already frozen"
        task.save()
        self.assertIn("already has a frozen brief", self.run_cli("prompt", task.id, "--goal", "new", "--accept", "new")[1])
        with self.assertRaisesRegex(ValueError, "together"):
            prepare("grep", None)
        with self.assertRaisesRegex(ValueError, "executable not found"):
            prepare("invalid-command-not-installed", str(self.product))

    def test_merged_deliverable_is_read_from_git(self):
        task = self.start()
        floor = task.data["local_quality_plans"]["1"]
        delivery = SimpleNamespace(url="https://github.com/test/test/pull/1", merge_commit="")
        with self.assertRaisesRegex(ValueError, "merged revision"):
            verify(task, floor, delivery)
        def git(*args):
            return subprocess.check_output(["git", "-C", str(self.root), *args], text=True)
        git("init", "-q")
        git("add", self.product.name)
        git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "fixture")
        delivery.merge_commit = git("rev-parse", "HEAD").strip()
        expected = digest(self.product.read_bytes())
        self.product.write_text("unreviewed working copy")
        self.assertEqual(verify(task, floor, delivery)[0], {"sha256": expected, "pr": delivery.url,
                                                          "merge_commit": delivery.merge_commit})
        delivery.merge_commit = "0" * 40
        with self.assertRaisesRegex(ValueError, "unavailable"):
            verify(task, floor, delivery)
