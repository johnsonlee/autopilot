import contextlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path
from unittest import mock

from tests.support import (ASK, BUSY, DEVIN_ASK, DEVIN_BUSY, DEVIN_DONE, DEVIN_IDLE, DEVIN_TOOLS, DEVIN_TRUST,
                           DONE, IDLE, ROOT, SKILL, Case, TmuxSim, remote_tags)
from tests.test_compounding import make_skill
from tests.test_foundations import png

from autopilot.cli import SKILL_ROOT, App, _arguments_first, build_parser, emit, main
from autopilot.console import Console
from autopilot.playbook import Entry
from autopilot.pr_template import PullRequestTemplate
from autopilot.prompt import BASE_POLICIES, NO_SUBAGENTS
from autopilot.redact import PngImage
from autopilot.runner import Result, Runner
from autopilot.skill import Skill
from autopilot.task import Task


class CliCase(Case):
    def setUp(self):
        super().setUp()
        self.machine()
        self.sim = TmuxSim(self.runner)

    def ok(self, *argv, **overrides):
        code, out = self.run_cli(*argv, **overrides)
        self.assertEqual(code, 0, out)
        return out

    def new_task(self, *extra):
        return self.ok("task", "new", "--title", "Demo", "--id", "t1", "--agent", "claude", *extra)

    def launched(self):
        self.new_task()
        self.ok("launch", "t1", "--", "claude")
        return Task.load(self.home, "t1")


class BasicsTest(CliCase):
    def test_default_app_uses_the_real_environment(self):
        app = App()
        self.assertEqual((app.installed.root, SKILL_ROOT), (SKILL, SKILL))
        self.assertIsInstance(app.runner, Runner)
        self.assertEqual(app.launcher, str(SKILL / "bin" / "autopilot"))

    def test_the_cli_is_a_command_not_an_argument_to_an_interpreter(self):
        executable = SKILL / "bin" / "autopilot"
        self.assertTrue(os.access(executable, os.X_OK))
        self.assertEqual(executable.read_text().splitlines()[0], "#!/usr/bin/env python3")
        spaced = self.app(skill_root=self.root / "my skills" / "autopilot").launcher
        self.assertEqual(spaced, "'%s'" % (self.root / "my skills" / "autopilot" / "bin" / "autopilot"))

    def test_every_entry_point_says_what_autopilot_is_in_the_same_words(self):
        positioning = "Turn user intent into deliverable outcomes without a human in the loop"
        manifest = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        description = [line for line in manifest.splitlines() if line.startswith("description: ")][0]
        opening = manifest.split("# Autopilot\n", 1)[1].split("\n\n")[0].replace("\n", " ")
        self.assertEqual(build_parser().description, positioning + ".")
        self.assertIn("**%s**" % positioning, (ROOT / "README.md").read_text(encoding="utf-8"))
        for text in (description, opening):
            self.assertIn(positioning, text)
            self.assertIn("general purpose", text)
            self.assertIn("repetitive, long-horizon tasks that iterate over many versions", text)
            self.assertIn("keeps evolving itself through its own compounding system", text)
        self.assertIn('Use when the user says "autopilot"', description)
        for document in sorted(SKILL.rglob("*.md")):
            if document.name != "CHANGELOG.md":
                self.assertNotRegex(document.read_text(encoding="utf-8"), r"(?i)\bcoding.agent", document)

    def test_main_reads_the_process_arguments(self):
        with mock.patch("sys.argv", ["autopilot", "version"]):
            self.assertEqual(main(None, app=self.app()), 0)
        self.assertIn("version: ", self.out.getvalue())

    def test_quality_review_gates_achieved_round_and_task_before_closing(self):
        self.new_task()
        task = Task.load(self.home, "t1")
        task.start_round("review", self.clock())
        task.save()
        path = Path(self.quality_review(task.id))
        valid = json.loads(path.read_text())
        for command in (("round", task.id, "achieved"), ("stop", task.id, "--outcome", "achieved")):
            self.assertIn("requires --quality-review", self.run_cli(*command)[1])
            for changes, error in (({"round": 0}, "current task and round"),
                                   ({"task": "other"}, "current task and round"),
                                   ({"verdict": "meets"}, "exceeds"),
                                   ({"observed": "  "}, "nonempty observed"),
                                   ({"evidence": "absent.txt"}, "absent.txt")):
                path.write_text(json.dumps({**valid, **changes}))
                code, out = self.run_cli(*command, "--quality-review", str(path))
                self.assertEqual(code, 2, out)
                self.assertIn(error, out)
            self.assertTrue(Task.load(self.home, task.id).round_open)
        path.write_text(json.dumps(valid))
        evidence = self.root / valid["evidence"]
        evidence.write_text("")
        self.assertIn("file is empty", self.run_cli(*command, "--quality-review", str(path))[1])
        self.test_observation = "Observed the delivered revision under the recorded conditions."
        evidence.write_text(self.test_observation)
        self.ok(*command, "--quality-review", str(path))
        evidence.unlink()
        entries = [json.loads(line) for line in (task.dir / "ledger.jsonl").read_text().splitlines()]
        record, = (entry for entry in entries if entry["kind"] == "quality_review")
        self.assertIn("Observed the delivered revision", (task.dir / record["evidence"]["file"]).read_text())

    def test_actual_dispatch_and_both_completion_commands_reject_three_false_claims(self):
        self.launched()
        self.ok("prompt", "t1", "--goal", "Deliver", "--accept", "Both transitions work")
        self.sim.screens = [IDLE, "pasted", BUSY]
        self.ok("dispatch", "t1")
        task = Task.load(self.home, "t1")
        self.assertIn("Frozen quality bar", task.prompt_path(1).read_text())
        path = Path(self.quality_review(task.id))
        original = json.loads(path.read_text())
        for command in (("round", "t1", "achieved"), ("stop", "t1", "--outcome", "achieved")):
            def refuse(message):
                code, out = self.run_cli(*command, "--quality-review", str(path))
                self.assertEqual(code, 2, out)
                self.assertIn(message, out)
                self.assertTrue(Task.load(self.home, "t1").round_open)
            (self.root / original["evidence"]).write_text("nonempty")
            refuse("evidence differs")
            (self.root / original["evidence"]).write_text(self.test_observation)
            self.test_revision = "a different revision"
            refuse("different deliverable revision")
            self.test_revision = self.verified_revision
            path.write_text(json.dumps({**original, "minimum": "File exists"}))
            refuse("pre-dispatch quality bar")
            path.write_text(json.dumps(original))
            with mock.patch("autopilot.cli.authority", return_value={"contract": self.test_floor}):
                refuse("receipt is missing")
            with mock.patch("autopilot.cli.authority", return_value={"contract": {**self.test_floor, "minimum": "lower"}}):
                refuse("no matching pre-dispatch")
        self.ok("round", task.id, "achieved", "--quality-review", str(path))
        self.ok("stop", task.id, "--outcome", "achieved", "--quality-review", str(path))

    def test_a_retry_cannot_replace_the_frozen_contract(self):
        self.launched()
        self.ok("prompt", "t1", "--goal", "Deliver", "--accept", "Works")
        self.sim.screens = [ASK]
        self.assertEqual(self.run_cli("dispatch", "t1")[0], 2)
        self.test_floor["minimum"] = "lower"
        self.assertIn("changed after the first dispatch", self.run_cli("dispatch", "t1")[1])

    def test_version_and_notes(self):
        out = self.ok("version")
        self.assertIn("version: " + Skill(SKILL).version, out)
        self.assertIn("origin: (not cloned)", out)
        released = make_skill(self.root / "released")
        self.assertEqual(self.ok("version", "--notes", skill_root=released.root), "### Added\n\n- First.\n")
        shutil.copytree(SKILL, self.clone / "skills" / "autopilot")
        self.assertIn("origin_version: " + Skill(SKILL).version, self.ok("version"))

    def test_a_pull_request_that_changes_the_version_fails_the_check(self):
        skill = make_skill(self.root / "pr")
        base = self.root / "base-SKILL.md"
        base.write_text(skill.manifest.read_text())
        self.assertIn("problem: none", self.ok("version", "--base-manifest", str(base), skill_root=skill.root))
        base.write_text(skill.manifest.read_text().replace("0.3.1", "0.3.0"))
        code, out = self.run_cli("version", "--base-manifest", str(base), skill_root=skill.root)
        self.assertEqual(code, 1)
        self.assertIn("a pull request must not change the version", out)
        code, out = self.run_cli("version", "--base-manifest", str(self.root / "absent"), skill_root=skill.root)
        self.assertEqual(code, 1)
        self.assertIn("base branch has 0.0.0", out)

    def test_release_is_what_sets_a_version(self):
        skill = make_skill(self.root / "merged")
        code, out = self.run_cli("release", skill_root=skill.root)
        self.assertEqual((code, out), (2, "error: release writes the skill's own files and %s is not a development "
                                          "checkout (no .git in %s): run it from a checkout of the repository\n"
                                          % (skill.root, skill.repo_root)))
        self.assertNotIn("0.4.0", skill.manifest.read_text() + skill.changelog.read_text())
        (skill.repo_root / ".git").mkdir()
        self.assertEqual(self.ok("release", skill_root=skill.root), "version: 0.3.1\nreleased: False\n")
        skill.record("Added", ["A new thing."])
        self.assertEqual(self.ok("release", "--date", "2026-05-05", skill_root=skill.root),
                         "version: 0.4.0\nreleased: True\n")
        self.assertIn("## [0.4.0] - 2026-05-05", skill.changelog.read_text())
        skill.record("Fixed", ["A bug."])
        self.ok("release", skill_root=skill.root)
        self.assertIn("## [0.4.1] - 2027-01-15", skill.changelog.read_text())

    def test_the_release_workflow_proposes_the_release_as_a_pull_request(self):
        skill = make_skill(self.root / "merged")
        skill.record("Added", ["A new thing."])
        self.assertEqual(self.run_cli("release", "--propose", skill_root=skill.root)[0], 2, "not a checkout")
        self.assertEqual(self.runner.argvs("gh"), [])
        (skill.repo_root / ".git").mkdir()
        remote_tags(self.runner, ["git", "-C", str(skill.repo_root)])
        self.runner.on(["gh", "pr", "list"], Result(0, "[]"))
        self.runner.on(["gh", "pr", "create"], Result(0, "https://github.com/o/autopilot/pull/12\n"))
        self.runner.on(["gh", "pr", "view"], Result(0, '{"state": "MERGED", "mergeCommit": {"oid": "abc"}}'))
        out = self.ok("release", "--propose", "--base", "trunk", "--settle", "0", "--wait", "60",
                      skill_root=skill.root)
        for expected in ("version: 0.4.0", "released: True", "pull_request: https://github.com/o/autopilot/pull/12",
                         "tag: v0.4.0"):
            self.assertIn(expected, out)
        self.assertIn("trunk", self.runner.argvs("gh", "pr", "create")[0])

    def test_emit_formats(self):
        out = io.StringIO()
        emit({"a": 1, "screen": "x\ny", "items": ["p", "q"], "map": {"k": "v"}, "notes": "raw\n"}, False, out)
        self.assertEqual(out.getvalue(), 'a: 1\n--- screen ---\nx\ny\nitems:\n  p\n  q\nmap: {"k": "v"}\nraw\n')
        code, text = self.run_cli("--json", "status")
        self.assertEqual(json.loads(text), {"tasks": ["(none)"]})

    def test_doctor(self):
        self.runner.on(["claude", "mcp", "list"], Result(0, "github: ok\n"))
        out = self.ok("doctor", "--agent", "claude")
        self.assertIn("agent: claude", out)
        self.assertIn("ok       mcp: github", out)
        # Devin for Terminal 3000.16.11, with what its two commands printed on 2026-12-03
        self.runner.on(["devin", "--version"], Result(0, "devin 3000.16.11 (75828d707425)\n"))
        self.runner.on(["devin", "mcp", "list"],
                       Result(0, "No MCP servers configured. Use 'devin mcp add' to add servers.\n"))
        out = self.ok("doctor", "--agent", "devin")
        self.assertIn("ok       devin: devin 3000.16.11 (75828d707425)", out)
        self.assertIn("absent   mcp: no MCP servers; fall back to scripts and API calls", out)
        self.runner.missing = {"tmux"}
        code, out = self.run_cli("doctor", "--agent", "codex", "--fix")
        self.assertEqual(code, 1)
        self.assertIn("installed tmux with Homebrew", out)
        self.assertIn("MISSING  tmux", out)

    def test_agents(self):
        # several other CLIs installed: the user chooses
        out = self.ok("agents", "--current", "devin")
        self.assertIn("available: claude, codex\n", out)
        self.assertIn("agent: (ask)\n", out)
        self.assertIn("decision: ASK the user to choose one of: claude, codex\n", out)
        # one other CLI installed: it is the choice
        self.runner.missing = {"codex"}
        chosen = json.loads(self.ok("--json", "agents", "--current", "devin"))
        self.assertEqual(chosen, {"current": "devin", "available": "claude", "agent": "claude",
                                  "decision": "the only other agent CLI installed"})
        self.runner.missing = {"claude"}
        self.assertIn("agent: codex\n", self.ok("agents", "--current", "devin"))
        # none: the supervisor's own CLI, whether or not it has a recipe
        self.runner.missing = {"claude", "codex", "devin"}
        for current in ("devin", "other"):
            out = self.ok("agents", "--current", current)
            self.assertIn("available: (none)\n", out)
            self.assertIn("agent: %s\n" % current, out)
        # a CLI with no recipe counts every installed CLI that has one
        self.runner.missing = set()
        self.assertIn("one of: claude, codex, devin\n", self.ok("agents", "--current", "other"))
        # a candidate launch recipe makes its CLI a choice too
        self.ok("lesson", "add", "launch-other", "--audience", "outer", "--tag", "launch", "--only-agent", "other",
                "--title", "Launch recipe for other", "--body", "Launch it.")
        self.assertIn("available: claude, codex, other\n", self.ok("agents", "--current", "devin"))

    def test_resources(self):
        out = self.ok("resources", "--sample", "0")
        self.assertIn("level: green", out)
        self.assertIn("python3 cpu 12% mem 1.0%", out)
        self.assertIn("rx 0.00 Mbps, tx 0.00 Mbps\n", out)
        self.assertIn("github.com in 20 ms", self.ok("resources", "--sample", "0", "--host", "github.com"))
        self.runner.on(["tmux", "list-sessions"], Result(0, "autopilot-x\n"))
        import autopilot.resources as resources
        original, resources.tcp_rtt = resources.tcp_rtt, lambda host, timeout=3.0: None
        self.addCleanup(setattr, resources, "tcp_rtt", original)
        out = self.ok("resources", "--sample", "0", "--host", "example.com")
        self.assertIn("example.com unreachable", out)
        self.assertIn("level: red", out)

    def test_errors_become_messages(self):
        code, out = self.run_cli("status", "nope")
        self.assertEqual((code, out), (2, "error: unknown task 'nope'\n"))
        code, out = self.run_cli("peek", "Bad Id")
        self.assertIn("invalid task id", out)


class TaskFlowTest(CliCase):
    def test_new_task_records_the_inner_cli_and_defaults_effort(self):
        with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
            self.run_cli("task", "new", "--title", "No agent")
        self.ok("task", "new", "--title", "Demo", "--id", "t1", "--agent", "devin", "--model", "swe-1-6")
        data = Task.load(self.home, "t1").data
        self.assertEqual((data["agent"], data["model"], data["effort"]), ("devin", "swe-1-6", "medium"))
        self.assertFalse(data["allow_subagents"])
        entry = json.loads((self.home.supervision("t1") / "ledger.jsonl").read_text())
        self.assertEqual(entry["kind"], "task")

    def test_new_task_creates_worktrees(self):
        git = Runner()
        upstream = self.root / "upstream"
        upstream.mkdir()
        for args in (["init", "-q", "-b", "main"],
                     ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "i"]):
            git.run(["git", "-C", str(upstream)] + args, check=True)
        out = self.ok("task", "new", "--title", "Demo", "--id", "t1", "--agent", "codex", "--effort", "high",
                      "--allow-subagents", "--repo", "%s@fix/x" % upstream, "--base", "HEAD", runner=git)
        tree = self.home.worktree("t1", "upstream")
        self.assertIn(str(tree), out)
        self.assertEqual(git.run(["git", "-C", str(tree), "branch", "--show-current"]).out.strip(), "fix/x")
        data = Task.load(self.home, "t1").data
        self.assertEqual((data["repos"][0]["slug"], data["allow_subagents"]), ("local/upstream", True))
        other = self.ok("task", "new", "--title", "Two", "--id", "t2", "--agent", "codex",
                        "--repo", str(upstream), runner=git)
        self.assertEqual(Task.load(self.home, "t2").data["repos"][0]["branch"], "autopilot/t2")
        self.runner.on(["tmux", "has-session"], Result(1))
        with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
            self.run_cli("stop", "t2")  # the outcome is never assumed
        self.ok("stop", "t2", "--outcome", "achieved", "--quality-review", self.quality_review("t2"), "--remove-worktrees", runner=git)
        self.assertFalse(self.home.worktree("t2", "upstream").exists())

    def test_worktree_setup_failure_does_not_leave_open_console_task(self):
        git = Runner()
        first, second = self.root / "first", self.root / "second"
        for upstream in (first, second):
            upstream.mkdir()
            git.run(["git", "-C", str(upstream), "init", "-q", "-b", "main"], check=True)
            git.run(["git", "-C", str(upstream), "-c", "user.name=t", "-c", "user.email=t@t",
                     "commit", "-q", "--allow-empty", "-m", "initial"], check=True)
        self.new_task()
        code, out = self.run_cli("task", "new", "--title", "Broken checkout", "--id", "broken",
                                 "--agent", "codex", "--repo", str(first), "--repo", "%s@main" % second,
                                 runner=git)
        self.assertEqual(code, 2, out)
        self.assertIn("fatal:", out)
        failed = Task.load(self.home, "broken")
        self.assertEqual((failed.data["status"], failed.data["outcome"]), ("closed", "failed"))
        self.assertEqual([repo["slug"] for repo in failed.data["repos"]], ["local/first"])
        self.assertTrue(self.home.worktree("broken", "first").is_dir())
        self.assertFalse(self.home.worktree("broken", "second").exists())
        console = Console(self.home, self.runner, SKILL / "assets" / "console")
        # The failed task stays closed. Its first checkout is still available for cleanup.
        rows = console.overview()["tasks"]
        self.assertEqual([(row["id"], row["status"]) for row in rows], [("t1", "open"), ("broken", "closed")])

    def test_prompt_carries_playbook_entries_and_load(self):
        self.new_task()
        self.ok("lesson", "add", "plain", "--title", "Plain commands", "--body", "Run plain commands.",
                "--detect", "requires approval", "--applies", "Ran \\d+ shell command", "--task", "t1")
        self.assertEqual(self.app().lessons.candidates.get("plain").applies, "Ran \\d+ shell command")
        self.ok("lesson", "add", "be-brief", "--title", "Brief", "--kind", "policy", "--body", "Be brief.",
                "--tag", "docs")
        self.ok("lesson", "add", "outer", "--title", "Outer", "--audience", "outer", "--body", "Watch.")
        goal = self.root / "goal.md"
        goal.write_text("Write the docs")
        self.machine(load=15.0)
        out = self.ok("prompt", "t1", "--goal-file", str(goal), "--accept", "docs build", "--pr",
                         "--policy", "Stay in docs/", "--tip", "Use make docs", "--tag", "docs", "--lesson", "plain")
        self.assertIn("round: 1", out)
        self.assertIn("machine: yellow", out)
        text = Task.load(self.home, "t1").prompt_path(1).read_text()
        for expected in ("Write the docs", "- Stay in docs/", "- Be brief.", "- Use make docs",
                         "- Run plain commands.", "under load (load 15.0 on 16 cores)", "until it is merged",
                         "says what produced it: `claude (model CLI default, effort medium)`",
                         "`%s pr status <pr>`" % self.app().launcher,
                         "`%s pr body --file <body>`" % self.app().launcher):
            self.assertIn(expected, text)
        self.assertNotIn("python3 %s" % (SKILL / "bin"), text)
        self.assertNotIn("Watch.", text)
        applied = Task.load(self.home, "t1").applied(1)
        self.assertTrue({"be-brief", "plain"} <= set(applied))
        revision = self.app().lessons.revision("plain")
        self.assertEqual(applied["plain"]["revision"], revision)
        self.assertIn("Run plain commands.", applied["plain"]["entry"])
        self.ok("obstacle", "t1", "plain", "--status", "blocked", "--title", "Approval stop")
        self.assertEqual(Task.load(self.home, "t1").obstacles.get("plain")["sightings"][-1]["revision"], revision)
        code, out = self.run_cli("prompt", "t1", "--goal", "x")
        self.assertIn("acceptance criterion", out)

    def test_a_prompt_for_claude_names_only_requested_scripts_under_tips(self):
        """Even an explicit selection respects task scope."""
        self.new_task()
        scripts = SKILL / "playbook" / "scripts"
        lines = {name: "- `python3 %s`: %s" % (scripts / name, says) for name, says in (
            ("autopilot_sandbox.py", "runs a checkout's own `autopilot` in a throwaway"),
            ("gh_fields.py", "runs a `gh` command that prints JSON and prints the fields"))}
        for tags, named in (([], ["gh_fields.py"]),
                            (["--tag", "changes-autopilot", "--lesson", "autopilot-sandbox"],
                             ["autopilot_sandbox.py", "gh_fields.py"])):
            self.ok("prompt", "t1", "--goal", "Do it", "--accept", "done", "--lesson", "gh-fields", *tags)
            task = Task.load(self.home, "t1")
            text = task.prompt_path(1).read_text()
            tips = text.split("## Tips\n", 1)[1].split("\n## Acceptance criteria", 1)[0].splitlines()
            self.assertEqual(sorted(name for name, line in lines.items()
                                    if len([tip for tip in tips if tip.startswith(line)]) == 1), named)
            self.assertEqual("playbook/scripts/autopilot_sandbox.py" in text, "autopilot_sandbox.py" in named)
            self.assertEqual(len([tip for tip in tips if tip.startswith("- Run one plain command per call")]), 1)
            self.assertEqual(sorted(task.applied(1)),
                             sorted(["exit-status", "gh-fields", "plain-commands"]
                                    + ["autopilot-sandbox"] * (len(named) - 1)))

    def test_criteria_that_name_a_command_come_from_a_file_untouched(self):
        """Task d1-self-update, obstacle backticks-in-arguments: `--accept "<text>"` with a
        command in backticks is command substitution, so the shell runs the command and
        passes its output as the criterion."""
        marker = self.root / "ran"
        criterion = "`touch %s` exits 0 with $(echo 100)%% line and branch coverage" % marker
        shell = subprocess.run(["sh", "-c", 'printf %%s "%s"' % criterion],
                               capture_output=True, text=True, check=True)
        self.assertTrue(marker.exists())  # the shell ran what the criterion only names
        self.assertEqual(shell.stdout, " exits 0 with 100% line and branch coverage")
        marker.unlink()
        self.new_task()
        accept, policy, tip = self.root / "accept.md", self.root / "policy.md", self.root / "tip.md"
        accept.write_text("- %s\n\n* SKILL.md has at most 200 lines\n" % criterion)
        policy.write_text("Never run `rm -rf $HOME`\n")
        tip.write_text("`make check` picks the interpreter\n")
        self.ok("prompt", "t1", "--goal", "Do it", "--accept", "the pull request is merged",
                "--accept-file", str(accept), "--accept-file", "-", "--policy-file", str(policy),
                "--tip-file", str(tip), stdin=io.StringIO("`git grep -n TODO` prints nothing\n"))
        text = Task.load(self.home, "t1").prompt_path(1).read_text()
        self.assertFalse(marker.exists())
        self.assertIn("## Acceptance criteria\n- the pull request is merged\n- %s\n"
                      "- SKILL.md has at most 200 lines\n- `git grep -n TODO` prints nothing\n" % criterion, text)
        self.assertIn("## Policy\n- Never run `rm -rf $HOME`\n", text)
        self.assertIn("## Tips\n- `make check` picks the interpreter\n", text)
        code, out = self.run_cli("prompt", "t1", "--goal", "Do it", "--accept-file", str(self.root / "absent"))
        self.assertEqual(code, 2)
        self.assertIn("No such file", out)

    def test_serve_and_launch_use_the_same_supervisor_option(self):
        parser = build_parser()
        for command in (["serve"], ["launch", "t1"]):
            self.assertIsNone(parser.parse_args(command).supervisor_agent)
            for agent in ("codex", "claude", "devin"):
                self.assertEqual(parser.parse_args(command + ["--agent", agent]).supervisor_agent, agent)
            for options in (["--agent", "unknown"], ["--supervisor-agent", "claude"]):
                with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
                    parser.parse_args(command + options)

    def test_launch_agent_selects_the_supervisor_and_preserves_worker_options(self):
        self.new_task()
        self.ok("launch", "t1", "--agent", "devin", "--", "claude", "--agent", "reviewer")
        self.assertEqual(self.app().shared_supervisor.agent, "devin")
        self.assertEqual(Task.load(self.home, "t1").data["agent"], "claude")
        self.assertIn("env claude --agent reviewer", self.runner.argvs("tmux", "new-session")[0])
        with mock.patch("autopilot.cli.serve") as serve:
            code, error = self.run_cli("serve", "--agent", "codex")
            self.assertEqual(code, 2)
            self.assertIn("already uses devin", error)
            serve.assert_not_called()

    def test_launch_dispatch_watch_and_stop(self):
        self.new_task("--model", "fable")
        self.ok("prompt", "t1", "--goal", "Do it", "--accept", "done")
        code, out = self.run_cli("launch", "t1")
        self.assertEqual((code, out), (2, "error: no command to launch: pass the inner CLI and its arguments "
                                          "after `--`\n"))
        out = self.ok("launch", "t1", "--goal-command", "/goal", "--goal-limit", "4000", "--unset", "CLAUDECODE",
                      "--attention", "Goal achieved", "--prompt-identity", "Goal achieved.*",
                      "--working", "esc to interrupt", "--", "claude",
                      "--model", "fable", "--dangerously-skip-permissions")
        self.assertEqual(Task.load(self.home, "t1").data["identity"], "Goal achieved.*")
        self.assertEqual(Task.load(self.home, "t1").data["working"], "esc to interrupt")
        self.assertEqual(Task.load(self.home, "t1").data["goal_limit"], 4000)
        self.assertIn("session: autopilot-t1", out)
        self.assertIn("state: ready", out)
        self.assertIn("env -u CLAUDECODE claude --model fable --dangerously-skip-permissions",
                      self.runner.argvs("tmux", "new-session")[0])
        self.sim.screens = [IDLE, "pasted", BUSY]
        brief = Task.load(self.home, "t1").prompt_path(1)
        brief.write_text("Do it\n\n## Policy\n- Keep scope\n\n## Tips\n- Verify changes\n\n"
                         "## Acceptance criteria\n- Done", encoding="utf-8")
        self.assertIn("submitted: True", self.ok("dispatch", "t1", "--label", "ENG-1"))
        self.assertEqual(self.sim.sent[1], ["<paste>", brief.read_text().strip()])
        self.assertEqual(self.sim.sent[0], ["/goal "])
        self.sim.screens = [BUSY, BUSY + "\nstep", DONE]
        self.assertIn("event: attention", self.ok("watch", "t1", "--timeout", "60", "--interval", "5"))
        self.assertIn("event: quiet", self.ok("watch", "t1", "--timeout", "60", "--quiet", "4"))
        self.assertIn("state: quiet", self.ok("peek", "t1", "--lines", "3", "--record"))
        status = self.ok("status", "t1")
        for expected in ("standing: running\n", "session: autopilot-t1 (running)\n", "round: 1 ENG-1", "phase: quiet",
                         "last_seen: quiet, 0s ago (2027-01-15T08:00:24Z)\n",
                         "agent: claude (model fable, effort medium)"):
            self.assertIn(expected, status)
        self.assertNotIn("\nstate:", status)
        self.assertIn("t1  open  running (last seen: quiet, 0s ago (2027-01-15T08:00:24Z))  Demo", self.ok("status"))
        code, out = self.run_cli("dispatch", "t1")
        self.assertIn("round 1 has no verified outcome yet", out)
        out = self.ok("round", "t1", "achieved", "tests", "re-run:", "4", "passing", "--quality-review", self.quality_review("t1"))
        # what is avoided is the obstacle; the ids listed are the lessons applied
        self.assertEqual(out, "round: 1\noutcome: achieved\nobstacles avoided, by the lesson applied:\n")
        self.assertEqual(Task.load(self.home, "t1").data["rounds"][0]["outcome"], "achieved")
        self.assertIn("no open round to close", self.run_cli("round", "t1", "failed")[1])
        stopped = self.ok("stop", "t1", "--outcome", "partial")
        self.assertIn("outcome: partial\nobstacles avoided, by the lesson applied:\n", stopped)
        self.assertNotIn("\navoided:", stopped)
        # other programs read the JSON result: its key is unchanged
        self.assertEqual(json.loads(self.ok("--json", "stop", "t1", "--outcome", "partial"))["avoided"], [])
        # closed: the outcome, and no execution state, liveness or phase
        status = self.ok("status", "t1")
        for expected in ("status: closed\n", "standing: closed, partial\n", "session: autopilot-t1\n",
                         "outcome: partial\n"):
            self.assertIn(expected, status)
        for absent in ("last_seen", "phase", "quiet", "running", "ended", "next:"):
            self.assertNotIn(absent, status)
        self.assertIn("t1  closed  partial  Demo\n", self.ok("status"))
        self.assertEqual(json.loads(self.ok("--json", "status", "t1"))["facts"],
                         {"task": "t1", "status": "closed", "liveness": "closed", "standing": "closed, partial",
                          "outcome": "partial"})

    def test_dispatch_that_does_not_submit(self):
        self.launched()
        self.ok("prompt", "t1", "--goal", "Goal", "--accept", "verified")
        code, out = self.run_cli("dispatch", "t1")
        self.assertEqual(code, 5)
        self.assertIn("submitted: False", out)
        code, out = self.run_cli("launch", "t1", "--", "claude")
        self.assertIn("already running", out)

    def test_interventions(self):
        self.launched()
        code, out = self.run_cli("send", "t1", "hello", "world")
        self.assertEqual((code, self.sim.sent), (2, []))
        self.assertIn("names no text its CLI shows only while it works", out)
        self.assertIn("sent: 11", self.ok("send", "t1", "hello", "world", "--working", "esc to interrupt"))
        self.ok("send", "t1", "draft", "--no-enter", "--now")
        self.assertIn("keys: Escape Enter", self.ok("keys", "t1", "Escape", "Enter"))
        self.sim.screens = [ASK]
        self.assertIn("chosen", self.ok("choose", "t1", r"1\. Yes"))
        code, out = self.run_cli("choose", "t1", "Missing")
        self.assertEqual(code, 2)

    def test_send_waits_for_the_turn_unless_told_to_send_now(self):
        self.new_task()
        self.ok("launch", "t1", "--working", "esc to interrupt", "--attention", r"proceed\?", "--", "claude")
        self.sim.sent.clear()
        self.sim.screens = [BUSY]
        code, out = self.run_cli("send", "t1", "use the cache", "--timeout", "30")
        self.assertEqual((code, self.sim.sent), (2, []))
        self.assertIn("not seen to end within 30s: nothing was sent", out)
        self.assertEqual(self.ok("send", "t1", "stop:", "wrong", "branch", "--now"), "sent: 18\nwaited: 0s\n")
        self.sim.screens = [BUSY, BUSY + "\nstep", IDLE]
        self.assertEqual(self.ok("send", "t1", "use the cache"), "sent: 13\nwaited: 6s\n")
        self.assertEqual(self.sim.sent[-2:], [["<paste>", "use the cache"], ["Enter"]])
        self.sim.screens = ["     Do you want to proceed?\n" + BUSY, ASK]
        self.assertIn("event: quiet", self.ok("watch", "t1", "--attention", "", "--quiet", "4"))
        self.assertIn("event: attention", self.ok("watch", "t1", "--quiet", "4"))

    def test_send_and_dispatch_type_nothing_into_a_standing_prompt(self):
        """Task n15-release-wait: `send <task> --file <guidance> --now` at an approval dialog
        printed `sent: 450, waited: 0s`, and its Enter had confirmed `1. Yes`."""
        self.new_task()
        self.ok("prompt", "t1", "--goal", "Do it", "--accept", "done")
        self.ok("launch", "t1", "--working", "esc to interrupt", "--attention", r"proceed\?", "--", "claude")
        guidance = self.root / "guidance.md"
        guidance.write_text("wait for the release pull request\n")
        self.sim.sent.clear()
        self.sim.screens = [ASK]
        named = ("error: a prompt stands on the screen (from the line \"Do you want to proceed?\" down: "
                 "your --attention pattern), so the %s would be typed into it: %s. Answer it first "
                 "(`choose`, `keys`); ")
        for how in (["--now"], [], ["--now", "--no-enter"], ["--no-enter"]):
            code, out = self.run_cli("send", "t1", "--file", str(guidance), *how)
            self.assertEqual((code, self.sim.sent), (2, []), how)
            self.assertTrue(out.startswith(named % ("text", "nothing was sent")), out)
            self.assertTrue(out.endswith("pass --answer\n"), out)
        code, out = self.run_cli("dispatch", "t1")
        self.assertEqual((code, self.sim.sent), (2, []))
        self.assertTrue(out.startswith(named % ("goal", "nothing was typed and no round was started")), out)
        self.assertTrue(out.endswith("pass --no-guard\n"), out)
        self.assertEqual(self.runner.argvs("tmux", "load-buffer"), [])
        entries = [json.loads(line) for line in (self.home.supervision("t1") / "ledger.jsonl").read_text().splitlines()]
        self.assertEqual([(entry["kind"], entry["data"].get("action")) for entry in entries[-5:]],
                         [("refused", "send")] * 4 + [("refused", "dispatch")])
        self.assertNotIn("send", [entry["kind"] for entry in entries])
        self.assertIn("prompt: STANDING from the line \"Do you want to proceed?\" down", self.ok("peek", "t1"))
        # the deliberate ways in: an option with `choose`, free text as a stated answer
        self.assertIn("chosen", self.ok("choose", "t1", r"1\. Yes"))
        self.assertEqual(self.sim.sent, [["Enter"]])
        self.sim.sent.clear()
        self.assertEqual(self.ok("send", "t1", "use", "the", "cache", "--answer"), "sent: 13\nwaited: 0s\n")
        self.assertEqual(self.sim.sent, [["<paste>", "use the cache"], ["Enter"]])
        self.assertIn("submitted: False", self.run_cli("dispatch", "t1", "--no-guard")[1])
        self.assertEqual(self.sim.sent[2], ["<paste>", Task.load(self.home, "t1").prompt_path(1).read_text().strip()])

    def test_help_says_what_send_does_at_a_standing_prompt(self):
        shown = io.StringIO()
        with contextlib.redirect_stdout(shown), self.assertRaises(SystemExit):
            self.run_cli("send", "--help")
        text = " ".join(shown.getvalue().split())
        for said in ("types nothing when a prompt stands at the bottom of the screen",
                     "The only way send types into one; options are answered with choose or keys",
                     "no other prompt is seen, so look (peek) before you send"):
            self.assertIn(said, text)
        self.assertNotIn("type it at once", text)
        shown = io.StringIO()
        with contextlib.redirect_stdout(shown), self.assertRaises(SystemExit):
            self.run_cli("--help")
        self.assertIn("nothing is typed into a prompt that stands", " ".join(shown.getvalue().split()))

    def test_text_that_names_a_command_reaches_send_note_obstacle_and_round_from_a_file(self):
        """The shell never sees it: the file is written with a file tool and only its path is an argument."""
        self.launched()
        text = "run `make check` and paste what $(git status) prints, not \"ok\""
        source = self.root / "text.md"
        source.write_text(text + "\n")
        self.sim.sent.clear()
        self.assertIn("sent: %d" % len(text), self.ok("send", "t1", "--file", str(source), "--now"))
        self.assertEqual(self.sim.sent[0], ["<paste>", text])
        self.ok("send", "t1", "--file", "-", "--now", stdin=io.StringIO(text))
        self.assertEqual(self.sim.sent[2], ["<paste>", text])
        self.ok("note", "t1", "--file", str(source), "--kind", "decision")
        self.ok("obstacle", "t1", "make-check-approval", "--status", "blocked", "--title", "Approval stop",
                "--cause-file", str(source), "--note-file", str(source))
        task = Task.load(self.home, "t1")
        self.assertEqual(task.obstacles.get("make-check-approval")["cause"], text)
        self.assertEqual(task.obstacles.get("make-check-approval")["sightings"][-1]["note"], text)
        task.start_round("R1", self.clock())
        task.save()
        self.ok("round", "t1", "partial", "--note-file", str(source))
        entries = [json.loads(line) for line in (self.home.supervision("t1") / "ledger.jsonl").read_text().splitlines()]
        by_kind = {entry["kind"]: entry["data"] for entry in entries}
        self.assertEqual((by_kind["note"]["text"], by_kind["round"]["note"], by_kind["obstacle"]["note"]),
                         (text, text, text))
        for command in (["send", "t1", "also this", "--file", str(source)],
                        ["note", "t1", "also this", "--file", str(source)],
                        ["obstacle", "t1", "k", "--status", "blocked", "--cause", "c", "--cause-file", str(source)]):
            code, out = self.run_cli(*command)
            self.assertEqual(code, 2, command)
            self.assertIn("as arguments or with --", out)
        self.assertEqual(self.run_cli("send", "t1"),
                         (2, "error: nothing to send: pass the text, or a file that holds it\n"))
        self.assertEqual(self.run_cli("note", "t1"),
                         (2, "error: nothing to note: pass the text, or a file that holds it\n"))

    def test_secret_sources_never_reveal_the_value(self):
        self.launched()
        self.runner.on(["security"], Result(0, "s3cr3t-value\n"))
        out = self.ok("secret", "t1", "--keychain", "svc", "--account", "me", "--enter")
        self.assertEqual(out, "secret: sent from keychain:svc\n")
        self.assertEqual(self.runner.argvs("security")[0][-2:], ["-a", "me"])
        self.env["TOKEN"] = "env-value"
        self.ok("secret", "t1", "--env", "TOKEN")
        path = self.root / "secret.txt"
        path.write_text("file-value\n")
        self.ok("secret", "t1", "--file", str(path))
        self.assertEqual([sent[1] for sent in self.sim.sent if sent[0] == "<paste>"],
                         ["s3cr3t-value", "env-value", "file-value"])
        stored = (self.home.supervision("t1") / "ledger.jsonl").read_text()
        for value in ("s3cr3t-value", "env-value", "file-value"):
            self.assertNotIn(value, stored)
        self.runner.on(["security"], Result(44))
        for source in (["--keychain", "svc"], ["--env", "UNSET"], ["--file", str(self.root / "none")]):
            code, out = self.run_cli("secret", "t1", *source)
            self.assertEqual(code, 2)
            self.assertIn("no secret available", out)


class RecordingTest(CliCase):
    def test_phase_obstacle_resolve_note_and_ledger(self):
        self.launched()
        code, out = self.run_cli("phase", "t1", "verify")
        self.assertIn("no round yet", out)
        out = self.ok("obstacle", "t1", "slow-ci", "--status", "blocked", "--title", "Slow CI",
                      "--scope", "common", "--cause", "queue", "--cost", "30", "--note", "n")
        self.assertIn("lesson: (none yet", out)
        self.assertIn("round: 1", out)
        task = Task.load(self.home, "t1")
        task.start_round("R1", self.clock())
        task.start_round("R2", self.clock())
        task.save()
        self.assertIn("phase: verify", self.ok("phase", "t1", "verify"))
        self.ok("lesson", "add", "slow-ci", "--title", "Cache deps", "--body", "Cache.")
        code, out = self.run_cli("obstacle", "t1", "slow-ci", "--status", "avoided")
        self.assertEqual(code, 2)
        self.assertIn("needs --note", out)
        out = self.ok("obstacle", "t1", "slow-ci", "--status", "avoided", "--note", "cache hit shown in the log")
        # the round's prompt did not carry the lesson, so the sighting is evidence for no revision
        self.assertEqual(Task.load(self.home, "t1").obstacles.get("slow-ci")["sightings"][-1]["revision"], "")
        self.assertIn("lesson: Cache deps", out)
        self.assertIn("round: 2", out)
        self.assertIn("round: 1", self.ok("obstacle", "t1", "slow-ci", "--status", "inefficient", "--round", "1"))
        self.assertIn("open_obstacles: 1", self.ok("status", "t1"))
        self.ok("resolve", "t1", "slow-ci", "--how", "cached")
        self.assertIn("open_obstacles: 0", self.ok("status", "t1"))
        self.assertIn("noted: #", self.ok("note", "t1", "CI", "is", "shared", "--kind", "decision"))
        out = self.ok("ledger", "t1", "--tail", "2")
        self.assertIn("chain: intact", out)
        self.assertIn(" note ", out)
        tip = out.split("tip: ")[1].split()[0]
        self.assertIn("chain: intact", self.ok("ledger", "t1", "--expect", tip[:16]))
        code, forged = self.run_cli("ledger", "t1", "--expect", "f" * 16)
        self.assertEqual(code, 1)
        self.assertIn("anchor ffffffffffffffff is not in the chain", forged)
        self.assertNotIn("tail:\n  #", self.ok("ledger", "t1"))
        ledger = self.home.supervision("t1") / "ledger.jsonl"
        intact = ledger.read_text()
        ledger.write_text("\n".join(intact.splitlines()[:-1]) + "\n")
        code, out = self.run_cli("note", "t1", "a routine entry")
        self.assertEqual(code, 2)
        self.assertIn("Nothing was appended, so the mismatch stays visible", out)
        out = self.ok("ledger", "t1", "--recover", "lost the last line in a crash")
        self.assertRegex(out, r"recovered: #\d{5}\nproblem: ledger has \d+ entries but its head records \d+")
        out = self.ok("ledger", "t1")
        self.assertRegex(out, r"recoveries:\n  #\d{5} lost the last line in a crash")
        ledger.write_text(ledger.read_text().replace("Slow CI", "Fast CI"))
        code, out = self.run_cli("ledger", "t1")
        self.assertEqual(code, 1)
        self.assertIn("chain: BROKEN", out)
        code, out = self.run_cli("resolve", "t1", "unknown")
        self.assertEqual((code, out), (2, "error: unknown obstacle 'unknown'\n"))

    def test_report(self):
        self.launched()
        out = self.ok("report", "t1")
        self.assertIn("analysis: missing", out)
        self.assertIn("  en\n", out)
        html = self.home.report("t1").read_text()
        self.assertIn("Evolution report", html)
        self.assertNotIn(str(Path.home()), html)
        self.assertEqual(Task.load(self.home, "t1").data["status"], "open")
        (self.home.supervision("t1") / "analysis.json").write_text(json.dumps({"summary": {"en": "Fine."}}))
        self.env["LANG"] = "zh_CN.UTF-8"
        code, out = self.run_cli("report", "t1")
        self.assertEqual(code, 2)
        self.assertIn("summary has no 'zh' text", out)
        self.env["LANG"] = "en_US.UTF-8"
        (self.home.supervision("t1") / "analysis.json").write_text(
            json.dumps({"summary": {"en": "Fine.", "zh": "很好。"}}))
        out = self.ok("report", "t1", "--lang", "zh", "--lang", "en", "--open")
        self.assertIn("analysis: present", out)
        self.assertEqual(self.runner.calls[-1][0][0], "open")
        self.ok("report", "t1", "--open", system="Linux")
        self.assertEqual(self.runner.calls[-1][0][0], "xdg-open")
        code, out = self.run_cli("report", "t1", "--lang", "tlh")
        self.assertEqual(code, 2)
        self.assertIn("no chrome dictionary for: tlh", out)
        ledger = self.home.supervision("t1") / "ledger.jsonl"
        ledger.write_text(ledger.read_text().replace("autopilot-t1", "autopilot-tX", 1))
        self.assertIn("chain: BROKEN", self.ok("report", "t1"))


class CompoundingCliTest(CliCase):
    def avoided_in(self, *task_ids):
        for index, task_id in enumerate(task_ids):
            task = Task.create(self.home, task_id, self.clock() + index, task_id)
            task.data["agent"] = "claude"
            task.obstacles.sight("plain", "avoided", 1, self.clock() + index, title="T",
                                 revision=self.app().lessons.revision("plain"))
            task.save()

    def test_lessons_list_and_playbook_list(self):
        self.assertIn("(none)", self.ok("lesson", "list"))
        body = self.root / "body.md"
        body.write_text("Run plain commands.")
        self.ok("lesson", "add", "plain", "--title", "Plain", "--body-file", str(body), "--only-agent", "claude")
        self.assertRegex(self.ok("lesson", "list"),
                         r"plain  trial  Plain \(revision \w{16} avoided in 0 task\(s\); needs 2\)")
        self.avoided_in("a", "b")
        self.assertIn("plain  VALIDATED", self.ok("lesson", "list"))
        listing = self.ok("playbook", "list")
        self.assertIn("[candidate] plain (inner tip): Run plain commands.", listing)
        self.assertIn("(no entries)", self.ok("playbook", "list", "--audience", "outer", "--tag", "zzz"))
        # an agent with no entry of its own and a tag nobody uses: only what applies to every agent and task
        anyone = self.ok("playbook", "list", "--agent", "devin", "--tag", "zzz").splitlines()[1:]
        self.assertEqual([line.split(":")[0] for line in anyone], ["  [built-in] gh-fields (inner script)"])
        self.assertIn("plain", self.ok("playbook", "list", "--audience", "inner", "--agent", "claude"))
        # step 1 of the procedure: a CLI's launch recipe is tagged `launch`, and no tag is asked for
        for agent, others in (("claude", ("codex", "devin")), ("codex", ("claude", "devin")),
                              ("devin", ("claude", "codex"))):
            recipes = self.ok("playbook", "list", "--audience", "outer", "--agent", agent)
            self.assertIn("[built-in] launch-%s (outer tip)" % agent, recipes)
            for other in others:
                self.assertNotIn("launch-" + other, recipes)
        self.assertNotIn("[candidate] plain", self.ok("playbook", "list", "--agent", "codex"))
        self.assertNotIn("launch-claude", self.ok("playbook", "list", "--agent", "claude", "--tag", "zzz"))
        self.assertIn("removed: plain", self.ok("lesson", "remove", "plain"))
        self.assertEqual(self.run_cli("lesson", "remove", "plain"), (2, "error: no candidate lesson 'plain'\n"))

    def test_script_lessons_need_their_test(self):
        code, out = self.run_cli("lesson", "add", "tool", "--title", "Tool", "--kind", "script", "--body", "b")
        self.assertEqual((code, out), (2, "error: a script lesson needs --script and --test\n"))
        script, test = self.root / "tool.py", self.root / "check_tool.py"
        script.write_text("X = 1\n")
        test.write_text("# t\n")
        self.ok("lesson", "add", "tool", "--title", "Tool", "--kind", "script", "--body", "Does it.",
                "--script", str(script), "--test", str(test))
        self.assertTrue((self.home.lessons / "scripts" / "tool.py").exists())
        self.assertTrue((self.home.lessons / "tests" / "test_tool.py").exists())

    def test_a_clean_lesson_is_stored_as_written_and_nothing_is_reported(self):
        out = self.ok("lesson", "add", "plain", "--title", "Plain", "--body", "Run plain commands.",
                      "--detect", "requires approval", "--applies", "Ran [0-9]+ shell commands?")
        self.assertEqual(out, "lesson: plain\nfile: %s\nstatus: on trial\n"
                         % (self.home.lessons / "entries" / "plain.md"))
        stored = self.app().lessons.candidates.get("plain")
        self.assertEqual((stored.title, stored.body, stored.detect, stored.applies),
                         ("Plain", "Run plain commands.", "requires approval", "Ran [0-9]+ shell commands?"))

    def test_a_lesson_naming_a_home_path_a_task_and_an_address_is_masked_and_says_so(self):
        self.ok("task", "new", "--title", "T", "--id", "t1", "--agent", "claude")
        text = ("In task 20261203-101112-billing-export the build under /Users/dana/work/billing failed; "
                "dana@example.com cleared the lock.")
        body = self.root / "body.md"
        body.write_text(text)
        out = self.ok("lesson", "add", "stale-lock", "--title", "Clear the lock of 20261203-101112-billing-export",
                      "--body-file", str(body), "--task", "t1")
        stored = self.app().lessons.candidates.get("stale-lock")
        self.assertEqual(stored.title, "Clear the lock of <task>")
        self.assertEqual(stored.body, "In task <task> the build under ~/work/billing failed; "
                                      "[REDACTED:email] cleared the lock.")
        self.assertIn("masked: title: task-id 1; body: email 1, home-path 1, task-id 1. The stored lesson differs "
                      "from the text you passed, which is unchanged where you keep it: read the file, then record "
                      "the lesson again, written for its class of situation (references/compounding.md, "
                      "\"Writing a lesson\")\n", out)
        self.assertIn("file: %s\n" % (self.home.lessons / "entries" / "stale-lock.md"), out)
        self.assertNotIn("check:", out)
        self.assertEqual(body.read_text(), text, "what the writer passed is still where they keep it")
        ledger = (self.home.supervision("t1") / "ledger.jsonl").read_text()
        self.assertIn('"masked": {"body": {"email": 1, "home-path": 1, "task-id": 1}, "title": {"task-id": 1}}',
                      ledger)
        stored_file = (self.home.lessons / "entries" / "stale-lock.md").read_text()
        for leaked in ("dana", "20261203-101112-billing-export"):
            for where in (out, stored_file, ledger):
                self.assertNotIn(leaked, where)
        # recorded again as it now stands, there is nothing left to mask
        again = self.ok("lesson", "add", "stale-lock", "--title", stored.title, "--body", stored.body)
        self.assertNotIn("masked", again)

    def test_what_only_looks_identifying_is_left_alone(self):
        kept = ("Pass the order id 20261202000017 and the device 3f2b8c1e-9d4a-4f6b-8a2e-1c7d5e9f0a3b complete; "
                "clone git@github.com:<owner>/<repository>.git, pin pkg@1.2.3, read /homepage/index and "
                "~/.config/<tool>, keep the log stamped 20261203-101112, and write Token scopes: 'repo'.")
        out = self.ok("lesson", "add", "kept", "--title", "Keep 290 tokens and task n15-release-wait", "--body", kept)
        stored = self.app().lessons.candidates.get("kept")
        self.assertEqual((stored.title, stored.body), ("Keep 290 tokens and task n15-release-wait", kept))
        self.assertNotIn("masked", out)
        self.assertNotIn("check", out)

    def test_patterns_are_reported_and_never_rewritten(self):
        skill = make_skill(self.clone)
        named, general = r"/Users/dana/\.cache is locked", r"/Users/[^/]+/\.cache"
        out = self.ok("lesson", "add", "locked", "--title", "Locked cache", "--body", "Remove the stale lock.",
                      "--detect", named, "--applies", general)
        check = ("check: detect: home-path 1; applies: home-path 1. A pattern is stored as written, never masked: "
                 "make sure it names the class of situation and no user, machine or task\n")
        self.assertIn(check, out)
        self.assertNotIn("\nmasked: ", out)
        stored = self.app().lessons.candidates.get("locked")
        self.assertEqual((stored.detect, stored.applies), (named, general))
        out = self.ok("playbook", "promote", "locked", "--force", "reviewed", "--no-commit")
        self.assertIn(check, out)
        self.assertEqual(skill.playbook.get("locked").applies, general)

    def test_promotion_refuses_a_candidate_that_was_never_desensitized_and_writes_nothing(self):
        skill = make_skill(self.clone)
        body = "Ask dana@example.com about /home/dana/x."
        candidates = self.app().lessons.candidates
        candidates.put(Entry(id="old", title="Old", tags=["always"], body=body))  # recorded before, or edited by hand
        before = {str(path): path.read_bytes() for path in self.clone.rglob("*") if path.is_file()}
        code, out = self.run_cli("playbook", "promote", "old", "--force", "reviewed", "--no-commit")
        self.assertEqual((code, out), (2, "error: old names what a lesson must not carry (body: email 1, "
                                          "home-path 1), so nothing was written and nothing is published: record "
                                          "it again with `lesson add old`, generalized and desensitized "
                                          "(references/compounding.md, \"Writing a lesson\"), and promote that "
                                          "revision. The candidate stays in force as it is\n"))
        self.assertEqual({str(path): path.read_bytes() for path in self.clone.rglob("*") if path.is_file()}, before)
        self.assertEqual(candidates.get("old").body, body, "the refusal rewrites nothing")
        self.assertIn("masked: body: email 1, home-path 1.", self.ok("lesson", "add", "old", "--title", "Old",
                                                                     "--body", body))
        self.assertIn("committed: False", self.ok("playbook", "promote", "old", "--force", "reviewed", "--no-commit"))
        self.assertEqual(skill.playbook.get("old").body, "Ask [REDACTED:email] about ~/x.")

    def test_lint_counts_manifest_bytes_including_frontmatter_and_crlf(self):
        skill = make_skill(self.root)
        header = skill.manifest.read_bytes().split(b"# Body")[0].replace(b"\n", b"\r\n")
        prefix = header + "한".encode("utf-8")
        for size in (13999, 14000, 14001):
            with self.subTest(size=size):
                skill.manifest.write_bytes(prefix + b"x" * (size - len(prefix)))
                code, out = self.run_cli("playbook", "lint", skill_root=skill.root)
                if size <= 14000:
                    self.assertEqual(code, 0)
                else:
                    self.assertEqual(code, 1)
                    self.assertIn("SKILL.md has about 4001 tokens (limit 4000, estimated at 3.5 bytes a token "
                                  "from 14001 bytes): move detail", out)

    def test_lint_and_index_work_on_the_running_skill_and_index_only_in_a_checkout(self):
        skill = make_skill(self.root / "running")
        clone = make_skill(self.clone)
        clone.playbook.index_path.write_text("a clone is not what runs")
        self.assertEqual(self.ok("playbook", "lint", skill_root=skill.root),
                         "skill: %s\nproblems:\n  none\n" % skill.root)
        skill.playbook.index_path.write_text("stale")
        code, out = self.run_cli("playbook", "lint", skill_root=skill.root)
        self.assertEqual(code, 1)
        self.assertIn("INDEX.md is stale", out)
        self.assertEqual(skill.playbook.index_path.read_text(), "stale", "lint reads only")
        code, out = self.run_cli("playbook", "index", skill_root=skill.root)
        self.assertEqual((code, out), (2, "error: playbook index writes the skill's own files and %s is not a "
                                          "development checkout (no .git in %s): run it from a checkout of the "
                                          "repository\n" % (skill.root, skill.repo_root)))
        self.assertEqual(skill.playbook.index_path.read_text(), "stale", "an installed copy is never rewritten")
        (skill.repo_root / ".git").write_text("gitdir: elsewhere\n")  # a worktree's .git is a file
        self.assertIn(str(skill.playbook.index_path), self.ok("playbook", "index", skill_root=skill.root))
        self.ok("playbook", "lint", skill_root=skill.root)
        self.assertEqual(clone.playbook.index_path.read_text(), "a clone is not what runs")

    def test_promote_writes_back_commits_and_records(self):
        skill = make_skill(self.clone)
        code, out = self.run_cli("playbook", "promote", "plain")
        self.assertEqual((code, out), (2, "error: no candidate lesson 'plain'\n"))
        self.ok("lesson", "add", "plain", "--title", "Plain", "--body", "Run plain commands.")
        code, out = self.run_cli("playbook", "promote", "plain")
        self.assertEqual(code, 3)
        self.assertRegex(out, r"is not validated: revision \w{16} avoided in 0 task\(s\)")
        self.avoided_in("a", "b")
        clone = self.upstream(push="true")
        out = self.ok("playbook", "promote", "plain")
        for expected in ("committed: True", "branch: playbook/plain",
                         "contribution: open https://github.com/o/autopilot/pull/3"):
            self.assertIn(expected, out)
        self.assertEqual((skill.playbook.get("plain").evidence, skill.version), (["a", "b"], "0.3.1"))
        self.assertIn("validated in a, b", skill.notes("Unreleased"))
        self.assertEqual(self.runner.argvs(*clone, "switch")[0][-2:], ["-c", "playbook/plain"])
        self.assertEqual(self.runner.argvs(*clone, "commit")[0][-1], "feat(playbook): add plain")
        body = self.runner.argvs("gh", "pr", "create")[0][-1]
        self.assertEqual(PullRequestTemplate.find(ROOT).problems(body), [])
        self.assertIn("- Avoided with this revision applied: 2 task(s): `a`, `b`.", body)
        self.assertIn("- `a` by claude (model CLI default, effort CLI default)", body)
        self.assertIn("Contributed by autopilot %s." % Skill(SKILL).version, body)
        self.assertNotIn("without cross-task validation", body)
        self.assertIsNotNone(self.app().lessons.candidates.get("plain"), "the candidate stays in force")
        self.assertRegex(self.ok("lesson", "list"), r"plain  VALIDATED  Plain \(.*\); in force; promoted: open "
                                                     r"https://github.com/o/autopilot/pull/3\n")
        entries = (self.home.supervision("a") / "ledger.jsonl").read_text()
        self.assertIn('"kind": "promotion"', entries)
        self.runner.on(["gh", "pr", "view"], Result(0, '{"url": "https://github.com/o/autopilot/pull/3", '
                                                       '"state": "MERGED"}'))
        self.assertIn("plain: merged https://github.com/o/autopilot/pull/3", self.ok("playbook", "publish"))
        self.runner.calls.clear()
        self.assertIn("plain: merged", self.ok("playbook", "publish"))
        self.assertEqual(self.runner.argvs("gh"), [])

    def upstream(self, push):
        clone = ["git", "-C", str(self.clone)]
        self.runner.on(clone + ["diff"], Result(1))
        self.runner.on(["git", "ls-remote"], Result(0, "ref: refs/heads/main\tHEAD\n"))
        self.runner.on(["gh", "api", "repos/johnsonlee/autopilot"], Result(0, push + "\n"))
        self.runner.on(["gh", "pr", "view"], Result(1, "", "no pull requests found"))
        self.runner.on(["gh", "pr", "create"], Result(0, "https://github.com/o/autopilot/pull/3\n"))
        return clone

    def test_a_write_back_branch_that_a_tasks_worktree_holds_is_refused_before_anything_is_written(self):
        skill = make_skill(self.clone)
        clone = self.upstream(push="true")
        self.ok("lesson", "add", "plain", "--title", "Plain", "--body", "Run plain commands.")
        held = self.home.worktree("t1", "autopilot")
        listing = "worktree %s\nHEAD abc\nbranch refs/heads/%s\n\nworktree %s\nHEAD def\nbranch refs/heads/%s\n\n"
        self.runner.on(clone + ["worktree", "list"], Result(0, listing % (self.clone, "main", held, "playbook/plain")))
        before = {str(path): path.read_bytes() for path in self.clone.rglob("*") if path.is_file()}
        code, out = self.run_cli("playbook", "promote", "plain", "--force", "reviewed")
        self.assertEqual((code, out), (2, "error: the branch playbook/plain is checked out in the worktree %s, so "
                                          "the write-back cannot be committed on it and nothing was written: finish "
                                          "or remove that worktree, or pass --no-commit. The candidate stays in "
                                          "force as it is\n" % held))
        self.assertEqual({str(path): path.read_bytes() for path in self.clone.rglob("*") if path.is_file()}, before,
                         "the shared checkout is as it was")
        for step in ("switch", "add", "commit", "push"):
            self.assertEqual(self.runner.argvs(*clone, step), [], step)
        self.assertIsNotNone(self.app().lessons.candidates.get("plain"))
        self.assertNotIn("promoted", self.ok("lesson", "list"))
        # the clone's own checkout on that branch is no holder: a retry of a write-back goes on
        self.runner.on(clone + ["worktree", "list"], Result(0, listing % (self.clone, "playbook/plain", held, "x")))
        self.assertIn("committed: True", self.ok("playbook", "promote", "plain", "--force", "reviewed"))
        self.assertIsNotNone(skill.playbook.get("plain"))

    def test_a_write_back_stays_local_without_push_access_and_can_be_retried(self):
        skill = make_skill(self.clone)
        clone = self.upstream(push="false")
        self.assertIn("(none)", self.ok("playbook", "publish"))
        self.ok("lesson", "add", "plain", "--title", "Plain", "--body", "Run plain commands.")
        out = self.ok("playbook", "promote", "plain", "--force", "reviewed")
        self.assertIn("contribution: local no push access to https://github.com/johnsonlee/autopilot", out)
        self.assertEqual(self.runner.argvs(*clone, "push"), [])
        self.assertIsNotNone(skill.playbook.get("plain"))
        self.assertIn("plain: local no push access", self.ok("playbook", "publish"))
        self.ok("lesson", "add", "other", "--title", "Other", "--body", "b")
        out = self.ok("playbook", "promote", "other", "--force", "reviewed", "--no-publish")
        self.assertIn("contribution: local adopted locally; contribution not attempted", out)
        self.runner.on(["gh", "api", "repos/johnsonlee/autopilot"], Result(0, "true\n"))
        out = self.ok("playbook", "publish")
        self.assertIn("plain: open https://github.com/o/autopilot/pull/3", out)
        self.assertIn("other: open https://github.com/o/autopilot/pull/3", out)
        self.assertIn("- Promoted without cross-task validation: reviewed",
                      self.runner.argvs("gh", "pr", "create")[0][-1])
        self.assertEqual(self.runner.argvs(*clone, "push")[-1][-1], "playbook/other")
        self.runner.on(["gh", "pr", "view"], Result(1, "", "network"))
        self.assertIn("plain: open https://github.com/o/autopilot/pull/3", self.ok("playbook", "publish"))

    def test_forced_promotion_of_a_script_without_committing(self):
        skill = make_skill(self.clone)
        script, test = self.root / "tool.py", self.root / "check_tool.py"
        script.write_text("X = 1\n")
        test.write_text("# t\n")
        self.ok("lesson", "add", "tool", "--title", "Tool", "--kind", "script", "--body", "Does it.",
                "--script", str(script), "--test", str(test))
        out = self.ok("playbook", "promote", "tool", "--force", "reviewed by hand", "--no-commit")
        self.assertIn("committed: False", out)
        self.assertIn("contribution: local adopted locally; not committed", out)
        self.assertIn("(none)", self.ok("playbook", "publish"))
        self.assertTrue((skill.root / "playbook" / "scripts" / "tool.py").exists())
        self.assertTrue((skill.repo_root / "tests" / "playbook" / "test_tool.py").exists())
        self.assertEqual(self.runner.argvs("git"), [])

    def test_a_write_back_goes_to_the_clone_and_never_into_the_running_skill(self):
        self.ok("lesson", "add", "plain", "--title", "Plain", "--body", "b")
        running = make_skill(self.root / "running")
        (running.repo_root / ".git").mkdir()  # even a development checkout is not written into
        before = sorted(str(path) for path in running.root.rglob("*"))
        code, out = self.run_cli("playbook", "promote", "plain", "--force", "x", skill_root=running.root)
        self.assertEqual((code, out), (2, "error: no clone of the skill to write into: run `origin sync` first. "
                                          "The candidate stays in force as it is\n"))
        code, out = self.run_cli("playbook", "publish", skill_root=running.root)
        self.assertIn("run `origin sync` first", out)
        self.assertEqual(sorted(str(path) for path in running.root.rglob("*")), before)
        self.assertIn("plain  trial  Plain", self.ok("lesson", "list", skill_root=running.root))
        self.assertIn("[candidate] plain (inner tip): b", self.ok("playbook", "list", skill_root=running.root))
        make_skill(self.clone)  # the clone of another repository is not this skill's
        code, out = self.run_cli("playbook", "promote", "plain", "--force", "x", skill_root=running.root)
        self.assertIn("run `origin sync` first", out)
        clone = make_skill(self.clone_of(running.repository))
        out = self.ok("playbook", "promote", "plain", "--force", "x", "--no-commit", skill_root=running.root)
        self.assertIn("skill: %s" % clone.root, out)
        self.assertIsNotNone(clone.playbook.get("plain"))
        self.assertIn("| [plain](entries/plain.md) |", clone.playbook.index_path.read_text(), "the clone's index is part of the write-back")
        self.assertEqual(sorted(str(path) for path in running.root.rglob("*")), before)

    def test_origin_sync(self):
        self.runner.on(["git", "ls-remote"], Result(0, "ref: refs/heads/main\tHEAD\n"))
        installed = make_skill(self.root / "installed")

        def clone(argv, _):
            make_skill(Path(argv[-1]))
            return Result(0)
        self.runner.on(["git", "clone"], clone)
        out = self.ok("origin", "sync", skill_root=installed.root)
        self.assertIn("origin: %s\n" % self.home.repository("o", "autopilot"), out)
        self.assertEqual(self.runner.argvs("git", "clone")[0][-2], "https://github.com/o/autopilot")


class HelpersTest(CliCase):
    VIEW = {"number": 7, "url": "https://git.example/pull/7", "title": "T", "state": "OPEN", "isDraft": False,
            "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN", "statusCheckRollup": []}

    def test_pr_status_and_watch(self):
        self.runner.on(["gh", "pr", "view"], Result(0, json.dumps(self.VIEW)))
        out = self.ok("pr", "status", "7", "--repo", "o/r")
        self.assertIn("verdict: clean", out)
        self.assertIn("event: status", out)
        self.runner.on(["gh", "pr", "view"], Result(0, json.dumps(dict(self.VIEW, mergeStateStatus="BEHIND"))))
        code, out = self.run_cli("pr", "watch", "7", "--timeout", "60", "--interval", "30")
        self.assertEqual(code, 1)
        self.assertIn("event: timeout", out)
        self.assertIn("not up to date with its base branch", out)
        self.runner.on(["gh", "pr", "view"], Result(1, "", "no pull requests found"))
        code, out = self.run_cli("pr", "status", "7")
        self.assertEqual(code, 2)
        self.assertIn("no pull requests found", out)

    def test_pr_status_takes_the_repository_from_the_task(self):
        """Task d1-self-update, wake-up 11: from a task directory, which on that machine is
        inside the home directory's own repository, `pr status 24` asked `gh` about the
        wrong repository until `--repo johnsonlee/autopilot` was added."""
        self.runner.on(["gh", "pr", "view"], Result(0, json.dumps(self.VIEW)))
        self.new_task()
        task = Task.load(self.home, "t1")
        task.data["repos"] = [{"slug": "johnsonlee/autopilot", "path": "/w/autopilot", "branch": "autopilot/t1"},
                              {"slug": "local/notes", "path": "/w/notes", "branch": "autopilot/t1"}]
        task.save()
        self.assertIn("verdict: clean", self.ok("pr", "status", "--task", "t1", "24"))
        view = self.runner.argvs("gh", "pr", "view")[-1]
        self.assertEqual((view[3], view[-2:]), ("24", ["--repo", "johnsonlee/autopilot"]))
        self.assertEqual(self.runner.argvs("git"), [])
        task.data["repos"].append({"slug": "johnsonlee/docs", "path": "/w/docs", "branch": "autopilot/t1"})
        task.save()
        code, out = self.run_cli("pr", "status", "--task", "t1", "24")
        self.assertEqual((code, out), (2, "error: task t1 has 2 hosted repositories (johnsonlee/autopilot, "
                                          "johnsonlee/docs): pass --repo <owner/repo>\n"))
        self.runner.on(["git", "-C", "/w/docs", "branch", "--show-current"], Result(0, "fix/docs\n"))
        self.ok("pr", "status", "--task", "t1", "--repo", "johnsonlee/docs")
        view = self.runner.argvs("gh", "pr", "view")[-1]
        self.assertEqual((view[3], view[-2:]), ("fix/docs", ["--repo", "johnsonlee/docs"]))
        code, out = self.run_cli("pr", "status", "--task", "t1", "--repo", "o/elsewhere", "24")
        self.assertIn("has 2 hosted repositories and o/elsewhere is not one of them", out)
        task.data["repos"] = task.data["repos"][1:2]
        task.save()
        code, out = self.run_cli("pr", "status", "--task", "t1", "24")
        self.assertIn("task t1 has 0 hosted repositories (none)", out)

    def test_pr_status_without_a_ref_asks_about_the_branch_the_worktree_is_on_now(self):
        """A reviewer's case, this very task: created on `autopilot/n8-supervision-defects`,
        its inner agent switched to `fix/supervision-defects` as the goal said.  The branch
        recorded at creation is stale and must never be asked about."""
        self.runner.on(["gh", "pr", "view"], Result(0, json.dumps(self.VIEW)))
        self.new_task()
        task = Task.load(self.home, "t1")
        task.data["repos"] = [{"slug": "johnsonlee/autopilot", "path": "/w/autopilot", "branch": "autopilot/t1"}]
        task.save()
        self.runner.on(["git", "-C", "/w/autopilot", "branch", "--show-current"],
                       Result(0, "fix/supervision-defects\n"))
        self.ok("pr", "watch", "--task", "t1", "--timeout", "0")
        view = self.runner.argvs("gh", "pr", "view")[-1]
        self.assertEqual((view[3], view[-2:]), ("fix/supervision-defects", ["--repo", "johnsonlee/autopilot"]))
        for unknown in (Result(0, "\n"), Result(128, "", "fatal: not a git repository")):  # detached; gone
            self.runner.calls.clear()
            self.runner.on(["git", "-C", "/w/autopilot", "branch", "--show-current"], unknown)
            code, out = self.run_cli("pr", "status", "--task", "t1")
            self.assertEqual((code, out), (2, "error: cannot tell which branch the worktree of task t1 is on "
                                              "(/w/autopilot): pass the pull request's number, URL or branch\n"))
            self.assertEqual(self.runner.argvs("gh"), [])
            self.assertNotIn("autopilot/t1", str(self.runner.calls))

    def test_pr_arguments_may_follow_its_options_on_every_python(self):
        """Before Python 3.12 argparse answered `pr status --task t1 24` with
        "unrecognized arguments: 24" (CI of this change, Python 3.9 and 3.10)."""
        self.assertEqual(_arguments_first(["--json", "pr", "status", "--task", "t1", "--timeout=5", "24"]),
                         ["--json", "pr", "status", "24", "--task", "t1", "--timeout=5"])
        self.assertEqual(_arguments_first(["pr", "body", "--file", "-", "--repo"]),
                         ["pr", "body", "--file", "-", "--repo"])
        for other in (["note", "pr", "--kind", "decision", "text"], ["--json", "status"], []):
            self.assertEqual(_arguments_first(other), other)

    def test_pr_status_needs_a_pull_request(self):
        self.assertEqual(self.run_cli("pr", "status"),
                         (2, "error: which pull request? pass its number, URL or branch\n"))

    def test_pr_body_is_checked_against_the_template(self):
        template = self.root / "template.md"
        template.write_text("## Problem\n\n<!-- why -->\n\n## Leverage\n\n<!-- check: number -->\n")
        body = self.root / "body.md"
        body.write_text("## Problem\n\nPrompts stop the agent.\n\n## Leverage\n\nA lot.\n")
        code, out = self.run_cli("pr", "body", "--template", str(template), "--file", str(body))
        self.assertEqual(code, 1)
        self.assertIn("sections:\n  Problem\n  Leverage\n", out)
        self.assertIn("section `## Leverage` needs a number: quantify it", out)
        good = "## Problem\n\nPrompts stop the agent.\n\n## Leverage\n\n20 seconds a task.\n"
        out = self.ok("pr", "body", "--template", str(template), stdin=io.StringIO(good))
        self.assertIn("problems:\n  none", out)

    def test_pr_body_finds_the_repository_template_or_has_nothing_to_check(self):
        self.assertIn("none found", self.ok("pr", "body", "--repository", str(self.root), stdin=io.StringIO("x")))
        (self.root / ".github").mkdir()
        (self.root / ".github" / "pull_request_template.md").write_text("## Problem\n")
        code, out = self.run_cli("pr", "body", "--repository", str(self.root), stdin=io.StringIO("nothing"))
        self.assertEqual(code, 1)
        self.assertIn("section `## Problem` is missing", out)

    def test_redact_text_and_image(self):
        code, out = self.run_cli("redact", "text", stdin=io.StringIO("mail jane@example.com\n"))
        self.assertEqual(out, "mail [REDACTED:email]\n")
        source, target = self.root / "in.png", self.root / "out.png"
        source.write_bytes(png(2, 1, 2, [[9] * 6]))
        out = self.ok("redact", "image", str(source), str(target), "--rect", "0,0,1,1")
        self.assertIn("masked: 1", out)
        self.assertEqual(list(PngImage.parse(target.read_bytes()).rows[0]), [0, 0, 0, 9, 9, 9])
        for bad in (["redact", "image", str(source)], ["redact", "image", str(source), str(target)]):
            code, out = self.run_cli(*bad)
            self.assertEqual(code, 2)
            self.assertIn("usage: redact image", out)


class DevinRecipeTest(CliCase):
    """Devin for Terminal as the inner CLI, driven by the shipped recipe and by nothing else.

    The recipe was run live in task n13-devin-cli; the screens are the ones those sessions
    showed (tests/support.py), and each step below is one the live smoke task took.
    """
    IN_HELP = ["--model", "--permission-mode", "--process-model"]  # options of `devin --help`, 3000.16.11

    def recipe(self):
        return Skill(SKILL).playbook.get("launch-devin")

    def launch_line(self):
        return shlex.split(re.search(r"`AP launch <task> ([^`]+)`", self.recipe().summary).group(1))

    def test_the_recipe_says_what_was_run_and_where_each_statement_comes_from(self):
        recipe = self.recipe()
        self.assertEqual((recipe.kind, recipe.audience, recipe.tags, recipe.agents, recipe.evidence),
                         ("tip", "outer", ["launch"], ["devin"], ["n13-devin-cli", "n19-devin-handoff"]))
        self.assertTrue(recipe.summary.startswith("Launch Devin for Terminal with `AP launch <task> --goal-command"))
        line = self.launch_line()
        split = line.index("--")
        self.assertEqual(line[:split], ["--goal-command", "/goal", "--attention", "confirm · esc cancel",
                                        "--working", "esc twice to interrupt"])  # no --goal-limit: none was met
        self.assertEqual(line[split + 1], "devin")
        self.assertEqual([word for word in line[split + 1:] if word.startswith("-")], self.IN_HELP)
        for stated in ("Run live with `devin 3000.16.11`: one smoke task from `task new` to `stop`",
                       "It has also carried one supervised task with a repository (live)",
                       "verified CI and marked its pull request ready.",
                       "daily quota before it could verify the merged result, which\nits supervisor verified",
                       "(live)", "(help)", "(command)", "(docs)", "unverified",
                       "is an instruction, not an enforcement", "so one expired wait cost 3 tool calls"):
            self.assertIn(stated, recipe.body)
        # how far it was run is part of a recipe; which task, pull request, date and person is not
        for incident in ("n13-devin-cli", "n19-devin-handoff", "PR #", "2026-12-03", "Fable"):
            self.assertNotIn(incident, recipe.body)

    def test_the_recipe_line_carries_a_task_past_devins_own_screens(self):
        """The steps of the live smoke task, on the screens recorded there."""
        self.ok("task", "new", "--title", "Smoke", "--id", "s1", "--agent", "devin", "--model",
                "swe-2-flash-medium", "--effort", "")
        self.ok("prompt", "s1", "--goal", "Write hello.txt", "--accept", "hello.txt holds hello")
        text = Task.load(self.home, "s1").prompt_path(1).read_text(encoding="utf-8")
        self.sim.screens = [DEVIN_TRUST]
        out = self.ok("launch", "s1", *[word.replace("<model>", "swe-2-flash-medium") for word in self.launch_line()])
        self.assertIn("Do you trust the authors of this directory?", out)
        self.assertIn("env devin --model swe-2-flash-medium --permission-mode dangerous --process-model in-process",
                      self.runner.argvs("tmux", "new-session")[0])
        data = Task.load(self.home, "s1").data
        self.assertEqual((data["goal_command"], data["goal_limit"], data["attention"], data["working"]),
                         ("/goal", 0, "confirm · esc cancel", "esc twice to interrupt"))
        # the goal is not typed into the trust dialog
        code, out = self.run_cli("dispatch", "s1")
        self.assertEqual((code, self.sim.sent), (2, []))
        self.assertIn("a prompt stands on the screen", out)
        self.assertIn("STANDING", self.ok("peek", "s1"))
        self.assertIn("chosen: Yes, trust", self.ok("choose", "s1", "Yes, trust"))
        self.assertEqual(self.sim.sent, [["Enter"]])
        self.sim.screens = [DEVIN_IDLE, "pasted", DEVIN_BUSY]
        out = self.ok("dispatch", "s1", "--label", "hello")
        self.assertIn("submitted: True", out)
        self.assertIn("goal: inline", out)
        handed = Task.load(self.home, "s1").prompt_path(1).read_text().strip()
        self.assertTrue(handed.startswith(text.strip()))
        self.assertEqual(self.sim.sent[1:], [["/goal "], ["<paste>", handed], ["Enter"]])
        # while Devin works, guidance waits; when the goal is complete, it goes in
        self.sim.screens = [DEVIN_TOOLS]
        code, out = self.run_cli("send", "s1", "use the cache", "--timeout", "20")
        self.assertEqual((code, len(self.sim.sent)), (2, 4))
        self.assertIn("the turn was not seen to end within 20s", out)
        self.sim.screens = [DEVIN_TOOLS, DEVIN_DONE]
        self.assertTrue(self.ok("send", "s1", "use the cache").startswith("sent: 13\n"))
        self.assertEqual(self.sim.sent[4:], [["<paste>", "use the cache"], ["Enter"]])
        self.sim.screens = [DEVIN_DONE]
        self.assertIn("event: quiet", self.ok("watch", "s1", "--timeout", "60", "--quiet", "4"))
        # an approval dialog wakes the supervisor at once and takes no text
        self.sim.screens = [DEVIN_ASK]
        self.assertIn("event: attention", self.ok("watch", "s1", "--timeout", "60"))
        code, out = self.run_cli("send", "s1", "not for the dialog", "--now")
        self.assertEqual((code, len(self.sim.sent)), (2, 6))
        self.assertIn("a prompt stands on the screen", out)
        self.assertIn("agent: devin (model swe-2-flash-medium, effort CLI default)", self.ok("status", "s1"))

    def test_a_prompt_for_devin_carries_the_standing_policies(self):
        self.ok("task", "new", "--title", "Demo", "--id", "d1", "--agent", "devin", "--model", "swe", "--effort", "")
        self.ok("lesson", "add", "other-cli", "--title", "Other", "--body", "For Claude Code only.",
                "--only-agent", "claude")
        out = self.ok("prompt", "d1", "--goal", "Write hello.txt", "--accept", "hello.txt holds hello",
                      "--pr", "--checkpoint")
        # Tools are discoverable, and the shipped tips are for another CLI.
        self.assertIn("playbook:\nmachine: green", out)
        task = Task.load(self.home, "d1")
        text = task.prompt_path(1).read_text(encoding="utf-8")
        for policy in (NO_SUBAGENTS,) + BASE_POLICIES:
            self.assertIn("- " + policy, text)
        for expected in ("checkpoint enter --dir %s" % task.work_dir, "Keep a journal in %s" % task.journal,
                         "says what produced it: `devin (model swe, effort CLI default)`"):
            self.assertIn(expected, text)
        # the goal command is typed at dispatch, never composed into the prompt
        for absent in ("For Claude Code only.", "Run one plain command per call", "/goal"):
            self.assertNotIn(absent, text)
