"""Regressions for supervisor decisions, task history and worker isolation."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from tests.support import Case, ROOT

from autopilot.acceptance import digest
from autopilot.agent_messaging import configure
from autopilot.console import Console
from autopilot.doctor import Doctor
from autopilot.git_storage import GitProof
from autopilot.ledger import Ledger
from autopilot.local_acceptance import prepare
from autopilot.messaging import Messaging, Principal, SUPERVISOR, USER
from autopilot.observe import Observation
from autopilot.pr import PrStatus, PullRequest
from autopilot.pr_template import PullRequestTemplate
from autopilot.repo import SharedRepository, identity, split_branch
from autopilot.retro import _revisions, _task_facts
from autopilot.runner import Result, Runner
from autopilot.storage import Preserve
from autopilot.supervisor import Refused
from autopilot.task import Task


class IntegrityTest(Case):
    def setUp(self):
        super().setUp()
        self.task = Task.create(self.home.ensure(), "Test", 1, "example")

    def test_issue_124_late_watcher_preserves_closure_in_both_records(self):
        self.task.start_round("original", 1)
        self.task.save()
        watcher = Task.load(self.home, self.task.id)
        self.task.close("partial", 5)
        self.task.save()
        watcher.observe("quiet", 10)
        watcher.save()
        loaded = Task.load(self.home, self.task.id)
        self.assertEqual(loaded.data["status"], "closed")
        self.assertEqual(loaded.data["outcome"], "partial")
        self.assertEqual(loaded.data["marks"], self.task.data["marks"])
        db = Messaging(self.home).schedule(Principal(SUPERVISOR), self.task.id)
        self.assertEqual(db["status"], "closed")
        self.assertEqual(db["outcomes"]["task"], "partial")

    def test_issue_125_unicode_in_a_json_string_is_one_record(self):
        ledger = Ledger(self.task.dir, self.clock)
        text = "first\u2028second\u2029third\x85fourth"
        ledger.append("note", {"text": text})
        tip = ledger.tip()
        ledger.append("note", {"text": "last"})
        self.assertEqual(ledger.entries()[0]["data"]["text"], text)
        self.assertEqual(ledger.verify(tip), [])

    def test_issue_126_delayed_followup_keeps_the_original_completion(self):
        self.task.start_round("", 1)
        self.task.finish_round("partial", 5)
        self.task.start_round("", 100)
        self.task.save()
        self.assertEqual(Task.load(self.home, self.task.id).data["rounds"][0]["ended"], 5)

    def test_issue_127_open_count_on_recurrence_and_instant_resolution(self):
        obstacles = self.task.obstacles
        obstacles.sight("dep", "blocked", 1, 2, title="Dependency")
        obstacles.resolve("dep", 4)
        obstacles.resolve("dep", 4)
        obstacles.sight("dep", "blocked", 2, 6)
        obstacles.resolve("dep", 6)
        self.task.save()
        loaded = Task.load(self.home, self.task.id)
        self.assertEqual(loaded.obstacles.open_over_time(1, 8),
                         [(1, 0), (2, 1), (4, 0), (6, 1), (6, 0), (8, 0)])

    def test_issue_129_a_recurrent_dialog_needs_its_own_acknowledgement(self):
        self.task.data.update(attention="Proceed", session="autopilot-example")
        shared = self.app().shared_supervisor
        previous = {}
        screens = ["Proceed?", "Proceed?", "Proceed?", "busy", "Proceed?", "Proceed?"]
        events = [shared.event(self.task, Observation(True, "", screen), previous, now)
                  for now, screen in enumerate(screens)]
        self.assertEqual(events[1]["token"], events[2]["token"])
        self.assertNotEqual(events[1]["token"], events[5]["token"])

    def test_issue_131_file_operands_and_literal_filenames(self):
        name = "README.md"
        self.assertEqual(prepare("grep -Fx README.md", "out")["argv"][-1], name)
        script = self.root / "check.py"
        script.write_text("print('check')", encoding="utf-8")
        (self.root / "expected.json").write_text("{}", encoding="utf-8")
        before = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, before)
        (self.root / name).write_text("a file of the literal's name", encoding="utf-8")
        literal = prepare("grep -Fx README.md", "out")
        self.assertEqual(literal["argv"][1:], ["-Fx", name])
        self.assertNotIn(str((self.root / name).resolve()), literal["files"])
        # the documented form: an interpreter's script, relative, is resolved and hashed
        check = prepare("python3 check.py {artifact} check.py", "out")
        resolved = str(script.resolve())
        self.assertEqual(check["argv"][1:], [resolved, "{artifact}", "check.py"])
        self.assertEqual(check["files"][resolved], digest(script.read_bytes()))
        # any other file the check reads is declared
        check = prepare("python3 '{file:check.py}' --expect '{file:expected.json}' {artifact}", "out")
        expected = str((self.root / "expected.json").resolve())
        self.assertEqual(check["argv"][1:], [resolved, "--expect", expected, "{artifact}"])
        self.assertEqual(set(check["files"]), {check["argv"][0], resolved, expected})
        # a flag stays a flag where a file has its name
        (self.root / "-c").write_text("a file named like the flag", encoding="utf-8")
        self.assertEqual(prepare("python3 -c 'print(1)'", "out")["argv"][1:], ["-c", "print(1)"])
        # an executable given by a relative path still runs from the check's own directory
        checker = self.root / "checker"
        checker.write_text("#!/bin/sh\ngrep -q owner\n", encoding="utf-8")
        checker.chmod(0o755)
        check = prepare("./checker", "out")
        self.assertTrue(os.path.isabs(check["argv"][0]))
        self.assertEqual(check["files"], {check["argv"][0]: digest(checker.read_bytes())})
        for content, code in ((b"", 1), (b"owner", 0)):
            ran = subprocess.run(check["argv"], input=content, cwd=str(self.root.parent))
            self.assertEqual(ran.returncode, code)
        # an option is not a script, and an absolute file is hashed as written
        check = prepare("python3 -I %s" % script, "out")
        self.assertEqual((check["argv"][1:], str(script) in check["files"]), (["-I", str(script)], True))
        with self.assertRaises(ValueError):
            prepare("python3 '{file:does-not-exist}'", "out")

    def test_issue_132_examples_and_comments_do_not_supply_sections(self):
        for example in ("~~~md\n## Evidence\nsample\n~~~",
                        "````\n```\n## Evidence\nsample\n````",
                        "<!--\n## Evidence\nsample\n-->"):
            template = PullRequestTemplate("## Evidence")
            self.assertTrue(template.problems(example))
            self.assertFalse(template.problems(example + "\n## Evidence\nreal"))
            self.assertFalse(PullRequestTemplate(example).problems(""))

    def test_issue_135_retries_preserve_the_original_outcome_and_tip(self):
        supervisor = self.app().supervisor(self.task.id)
        supervisor.stop("partial")
        tip = supervisor.ledger.tip()
        closed = supervisor.task.data["closed"]
        self.clock.sleep(30)
        supervisor.stop("partial")
        with self.assertRaises(Refused):
            supervisor.stop("failed")
        self.assertEqual(supervisor.task.data["closed"], closed)
        self.assertEqual(supervisor.ledger.tip(), tip)

    def test_issue_136_short_watch_respects_the_remaining_budget(self):
        pr = PullRequest(self.runner, "1")
        state = PrStatus("", "", "OPEN", "CLEAN", {}, 0, (), "")
        start = self.clock()
        with patch.object(pr, "status", return_value=state):
            self.assertEqual(pr.watch(self.clock, self.clock.sleep, timeout=1, interval=30),
                             ("timeout", state))
        self.assertEqual(self.clock() - start, 1)

    def test_issue_137_failing_required_version_probe_is_unhealthy(self):
        doctor = Doctor(self.runner, self.home, (3, 9))
        with patch.object(self.runner, "which", return_value="/bin/tmux"), patch.object(
                self.runner, "run", return_value=Result(1, "", "probe failed")) as run:
            result = doctor._tool("tmux", ["-V"], True, "install")
        self.assertFalse(result.ok)
        self.assertIn("probe failed", result.line())
        self.assertGreater(run.call_args.kwargs["timeout"], 0)

    def test_issue_140_messaging_leaves_no_foreign_clone_metadata(self):
        repo = self.root / "repo"
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        configure(["devin"], repo, self.root / "ap", self.home)
        lock = repo / ".git/info/autopilot-messaging.lock"
        self.assertFalse(lock.exists())
        lock.touch()
        GitProof(repo).layout()
        lock.write_text("owned by someone else")
        with self.assertRaises(Preserve):
            GitProof(repo).layout()

    def test_issue_142_closed_task_refuses_launch(self):
        self.task.close("partial", 4)
        self.task.save()
        with self.assertRaises(Refused):
            self.app().supervisor(self.task.id).launch(["sleep", "10"], force=True)
        self.assertEqual(Task.load(self.home, self.task.id).data["session"], "")

    def test_issue_143_per_round_revisions_keep_separate_exposure(self):
        for i, revision in enumerate(["v1", "v2"], 1):
            self.task.apply(i, {"lesson": {"revision": revision, "entry": "text"}})
        self.task.saw_applicable(2, "lesson")
        facts = dict(_task_facts(self.task.data), id=self.task.id)
        first, second = _revisions([facts])
        self.assertEqual((first["revision"], first["clear"]), ("v1", [self.task.id]))
        self.assertEqual((second["revision"], second["exposed"]), ("v2", [self.task.id]))
        facts.pop("lessons")
        self.assertEqual(_revisions([facts]), [second])

    def _repo(self, owner):
        path = self.root / owner / "demo.git"
        path.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(path)], check=True)
        (path / "identity").write_text(owner)
        subprocess.run(["git", "-C", str(path), "add", "."], check=True)
        subprocess.run(["git", "-C", str(path), "-c", "user.name=test",
                        "-c", "user.email=test@example.org", "commit", "-qm", owner], check=True)
        return path

    def test_issue_122_a_clone_cannot_be_reused_for_another_source(self):
        first, second = self._repo("a"), self._repo("b")
        a = SharedRepository(self.home, Runner(), str(first))
        b = SharedRepository(self.home, Runner(), str(second))
        a.sync()
        with self.assertRaisesRegex(RuntimeError, "another repository"):
            b.sync()
        self.assertEqual((a.path / "identity").read_text(), "a")
        self.assertEqual(identity("https://github.com/A/Demo"), identity("git@github.com:a/demo.git"))
        self.assertNotEqual(identity("https://host/A/demo"), identity("https://host/a/demo"))

    def test_issue_123_ssh_user_is_not_the_branch_delimiter(self):
        for source in ("git@github.com:owner/demo.git", "ssh://git@github.com/owner/demo.git"):
            self.assertEqual(split_branch(source), (source, ""))
            self.assertEqual(split_branch(source + "@fix/name"), (source, "fix/name"))

    def test_issue_133_one_task_with_two_owners_and_identical_names(self):
        one, two = self._repo("a"), self._repo("b")
        repos = []
        for owner, path in (("a", one), ("b", two)):
            repo = SharedRepository(self.home, Runner(), owner + "/demo")
            repo.url = str(path)
            repo.sync()
            repos.append(repo)
        a, b = repos
        first, second = [repo.worktree("pair", "topic") for repo in repos]
        self.assertEqual([(path / "identity").read_text() for path in (first, second)], ["a", "b"])
        with self.assertRaises(RuntimeError):
            a.worktree("pair", "different")
        # each is removed on its own, through the managed removal, and the other is left
        a.remove_worktree("pair")
        self.assertEqual((first.exists(), (second / "identity").read_text()), (False, "b"))
        self.assertEqual(b.worktree("pair", "topic"), second)
        b.remove_worktree("pair")
        self.assertFalse(second.exists())
        self.assertEqual((a.worktree("pair", "topic") / "identity").read_text(), "a")
        for name in ("demo", "a--demo"):
            self.home.worktree("taken", name).mkdir(parents=True)
        with self.assertRaisesRegex(RuntimeError, "no place"):
            a.worktree("taken", "other")

    def _github(self, *owners):
        """Stand local repositories in for ``github.com/<owner>/demo``: Git rewrites both
        URL forms to them in its own child processes, so the CLI is given real remotes
        and nothing leaves this machine."""
        for owner in owners:
            self._repo(owner)
        base = self.root.resolve().as_uri() + "/"
        rewrite = {"GIT_CONFIG_COUNT": "2",
                   "GIT_CONFIG_KEY_0": "url.%s.insteadOf" % base, "GIT_CONFIG_VALUE_0": "https://github.com/",
                   "GIT_CONFIG_KEY_1": "url.%s.insteadOf" % base, "GIT_CONFIG_VALUE_1": "git@github.com:"}
        patcher = patch.dict(os.environ, rewrite)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_issue_123_task_new_clones_the_ssh_remote_on_the_branch_asked_for(self):
        self._github("one")
        git = Runner()
        for task, spec, branch in (("plain", "git@github.com:one/demo.git", "autopilot/plain"),
                                   ("branched", "git@github.com:one/demo.git@fix/x", "fix/x")):
            code, out = self.run_cli("task", "new", "--id", task, "--title", "SSH", "--agent", "codex",
                                     "--repo", spec, runner=git)
            self.assertEqual(code, 0, out)
            repo, = Task.load(self.home, task).data["repos"]
            self.assertEqual((repo["slug"], repo["branch"]), ("one/demo", branch))
            self.assertEqual((Path(repo["path"]) / "identity").read_text(), "one")
            self.assertEqual(git.run(["git", "-C", repo["path"], "branch", "--show-current"]).out.strip(), branch)
        clone = self.home.repository("one", "demo")
        self.assertEqual(git.run(["git", "-C", str(clone), "config", "--get", "remote.origin.url"]).out.strip(),
                         "git@github.com:one/demo.git", "the source as it was given, user and host intact")
        self.assertFalse((Path.cwd() / "git").exists())

    def test_issue_133_two_owners_of_one_name_in_a_task_are_placed_and_removed_apart(self):
        from autopilot.maintenance import catalog
        self._github("one", "two")
        git = Runner()
        code, out = self.run_cli("task", "new", "--id", "pair", "--title", "Pair", "--agent", "codex",
                                 "--repo", "one/demo", "--repo", "two/demo", runner=git)
        self.assertEqual(code, 0, out)
        repos = Task.load(self.home, "pair").data["repos"]
        paths = [Path(repo["path"]) for repo in repos]
        self.assertEqual([path.name for path in paths], ["demo", "two--demo"])
        self.assertEqual([(path / "identity").read_text() for path in paths], ["one", "two"])
        with catalog(self.home) as db:
            names = [row[0] for row in db.execute(
                "SELECT name FROM candidates WHERE kind='worktree' ORDER BY name")]
        self.assertEqual(names, ["pair/demo", "pair/two--demo"])

    def test_issue_142_launch_of_a_closed_task_is_refused_by_the_cli(self):
        from tests.support import TmuxSim
        self.machine()
        sim = TmuxSim(self.runner)
        self.assertEqual(self.run_cli("stop", "example", "--outcome", "partial")[0], 0)
        before = (self.task.dir / "task.json").read_bytes()
        code, out = self.run_cli("launch", "example", "--force", "--", "sleep", "60")
        self.assertEqual(code, 2, out)
        self.assertRegex(out, r"task example is closed \(partial\): nothing was launched")
        self.assertEqual((sim.sessions, self.runner.argvs("tmux", "new-session")), ({}, []))
        self.assertEqual((self.task.dir / "task.json").read_bytes(), before)
        self.assertIn("closed", self.run_cli("status", "example")[1])

    def test_issue_129_an_acknowledged_prompt_that_returns_is_in_the_inbox_again(self):
        from tests.support import TmuxSim
        self.machine()
        sim = TmuxSim(self.runner, ["Proceed?"])
        shared = self.app().shared_supervisor
        shared.root.mkdir(parents=True)
        self.task.data.update(session="autopilot-example", attention="Proceed", shared_supervisor=True,
                              shared_dispatched=True)
        self.task.start_round("R1", self.clock())
        self.task.save()
        sim.sessions["autopilot-example"] = []
        previous, tokens = {}, []

        def looks(screen, times=2):
            for _ in range(times):
                sim.screens = [screen]
                shared.collect(previous)
                self.clock.sleep(1)
            return [(event["event"], event["token"]) for event in shared.inbox(0)["events"]]

        first = looks("Proceed?")
        self.assertEqual([kind for kind, _ in first], ["attention"])
        self.assertEqual(looks("Proceed?"), first, "one uninterrupted prompt is one occurrence")
        shared.ack("example", first[0][1])
        self.assertEqual(looks("Proceed?"), [], "acknowledged, and still the same prompt")
        self.assertEqual([kind for kind, _ in looks("computing", 1)], [])
        again = looks("Proceed?")
        self.assertEqual([kind for kind, _ in again], ["attention"], "the prompt came back after work")
        self.assertNotEqual(again[0][1], first[0][1])
        shared.ack("example", again[0][1])
        self.assertEqual(looks("Proceed?"), [])

    def test_issue_130_unknown_queries_preserve_last_observation(self):
        self.machine()
        self.task.data.update(session="autopilot-example", state="active")
        self.task.save()
        self.runner.on(["tmux", "display-message"], Result(1, "", "permission denied"))
        supervisor = self.app().supervisor(self.task.id)
        self.assertEqual(supervisor.peek(2, 0, True)["state"], "unknown")
        self.assertEqual(supervisor.watch(1, 1, 5)["event"], "unknown")
        self.assertEqual(Task.load(self.home, self.task.id).data["state"], "active")
        self.runner.on(["tmux", "display-message"], Result(0, "0"))
        self.assertEqual(supervisor.peek(2, 0, True)["state"], "quiet")

    def test_issue_134_failed_kill_keeps_task_open_for_retry(self):
        self.task.data["session"] = "autopilot-example"
        self.task.save()
        self.runner.on(["tmux"], Result(1, "", "permission denied"))
        supervisor = self.app().supervisor(self.task.id)
        with self.assertRaises(Refused):
            supervisor.stop("failed")
        self.assertEqual(Task.load(self.home, self.task.id).data["status"], "open")
        self.runner.on(["tmux"], Result(1, "", "no server running on /test"))
        supervisor.stop("failed")
        self.assertEqual(Task.load(self.home, self.task.id).data["status"], "closed")

    def test_issue_128_cleanup_targets_the_test_owned_socket(self):
        from tests.independent_acceptance_smoke import isolated, cleanup
        env, socket = isolated(self.root, {"TMUX": "unrelated,123,0", "TMUX_PANE": "%0"})
        self.assertNotIn("TMUX", env)
        self.assertNotIn("TMUX_PANE", env)
        self.assertEqual(socket.parent.parent, self.root)
        with patch("subprocess.run") as run:
            cleanup(env, socket)
        self.assertEqual(run.call_args.args[0], ["tmux", "-S", str(socket), "kill-server"])

    def test_issue_128_smoke_started_inside_tmux_leaves_that_server_running(self):
        """A real server stands for the terminal the smoke is started from: TMUX names it,
        as tmux sets it in every pane, and its session must outlive the smoke's cleanup."""
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            base = Path(tmp).resolve()
            env = {name: value for name, value in os.environ.items() if name not in ("TMUX", "TMUX_PANE")}
            tmux = ["tmux", "-S", str(base / "parent")]
            subprocess.run(tmux + ["new-session", "-d", "-s", "caller", "sleep 300"], env=env, check=True)
            try:
                inside = subprocess.check_output(
                    tmux + ["display-message", "-p", "-t", "caller", "#{socket_path},#{pid},0\t#{pane_id}"],
                    env=env, text=True).strip().split("\t")
                smoke = subprocess.run(
                    [sys.executable, str(ROOT / "tests/independent_acceptance_smoke.py")],
                    env=dict(env, TMUX=inside[0], TMUX_PANE=inside[1], TMPDIR=str(base)),
                    capture_output=True, text=True, timeout=120)
                self.assertEqual((smoke.returncode, smoke.stdout[:4]), (0, "PASS"), smoke.stderr)
                sessions = subprocess.run(tmux + ["list-sessions", "-F", "#{session_name}"],
                                          env=env, capture_output=True, text=True)
                self.assertEqual((sessions.returncode, sessions.stdout.split()), (0, ["caller"]), sessions.stderr)
            finally:
                subprocess.run(tmux + ["kill-server"], env=env, capture_output=True)

    def test_issue_139_unread_closed_thread_is_listed_beyond_the_first_page(self):
        store = Messaging(self.home)
        for i in range(24):
            task = Task.create(self.home, "thread", 1, "t%d" % i)
            store.send(Principal(SUPERVISOR), task.id, USER, "reply")
            if i:
                store.conversation(Principal(USER), task.id)
            task.close("partial", 2)
            task.save()
        console = Console(self.home, self.runner, ROOT)
        first = json.loads(console.route("/api/tasks")[1])
        self.assertTrue(first["older"])
        rows = {row["id"]: row for row in first["tasks"]}
        self.assertEqual(rows["t0"]["unread"], 1)
        console.conversation("t0", "")
        after = json.loads(console.route("/api/tasks")[1])
        self.assertIn("t0", [row["id"] for row in after["tasks"]])
        full = json.loads(console.route("/api/tasks?closed=40")[1])
        self.assertFalse(full["older"])
        self.assertEqual(len(full["tasks"]), 25)
        for query in ("closed=0", "closed=1&closed=3", "wrong=1"):
            with self.assertRaises(ValueError):
                console.route("/api/tasks?" + query)

    def test_issue_141_concurrent_cli_launches_have_a_single_session(self):
        from tests.independent_acceptance_smoke import isolated, cleanup, isolated_supervisor
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            env, socket = isolated(Path(tmp).resolve())
            ap = [sys.executable, str(ROOT / "skills/autopilot/bin/autopilot"), "--json"]
            subprocess.run(ap + ["task", "new", "--id", "parallel", "--agent", "codex", "--title", "Race"],
                           check=True, env=env, capture_output=True)
            launch = ap + ["launch", "parallel", "--force",
                           "--ready-timeout", "0", "--", "sleep", "45"]
            try:
                with isolated_supervisor(env):
                    workers = [subprocess.Popen(launch, env=env, stdout=subprocess.PIPE,
                                                stderr=subprocess.PIPE) for _ in range(2)]
                    outputs = [worker.communicate(timeout=25) for worker in workers]
                self.assertEqual(sorted(worker.returncode for worker in workers), [0, 2], outputs)
                names = subprocess.check_output(["tmux", "-S", str(socket), "list-sessions",
                                                 "-F", "#{session_name}"], text=True)
                self.assertEqual(names.splitlines(), ["autopilot-parallel"])
            finally:
                cleanup(env, socket)

    def test_issue_138_recovery_finds_version_commit_despite_later_manifest_edits(self):
        from autopilot.release import Releaser
        from autopilot.skill import Skill

        repo = self._repo("release")
        local = repo / "skills/autopilot"
        local.mkdir(parents=True)
        skill = Skill(local)

        def git(*args):
            return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()

        def stamp(version, notes):
            skill.manifest.write_text('---\nmetadata:\n  version: "%s"\n---\n%s\n' % (version, notes))
            git("add", ".")
            git("-c", "user.name=test", "-c", "user.email=test@example.org", "commit", "-qm", notes)
            return git("rev-parse", "HEAD")

        stamp("2.0.0", "previous")
        expected = stamp("2.1.0", "release")
        stamp("2.1.0", "unreleased feature")
        release = Releaser(skill, Runner(), self.clock, self.clock.sleep, "main")
        self.assertEqual(release.released(), expected)

        remote = str(self.root / "remote.git")
        git("init", "--bare", "-q", remote)
        git("remote", "add", "origin", remote)
        with patch.object(release, "_gh", return_value=Result(0)):
            self.assertEqual(release.tag(), "v2.1.0")
        self.assertEqual(git("rev-parse", "v2.1.0"), expected)
        with patch.object(release, "_gh", return_value=Result(1)):
            with self.assertRaisesRegex(RuntimeError, "no release was published"):
                release.tag(git("rev-parse", "HEAD"))

    def test_issue_138_recovery_tags_the_merge_of_a_no_ff_release_from_a_shallow_checkout(self):
        """The release came in by a merge commit and a feature landed after it: the tag
        belongs on that merge, not on the tip of the release branch and not on HEAD.
        The release workflow's checkout is shallow, so the history is completed first."""
        from autopilot.release import Releaser
        from autopilot.skill import Skill

        repo = self.root / "base"
        manifest = repo / "skills/autopilot/SKILL.md"
        manifest.parent.mkdir(parents=True)
        author = ["-c", "user.name=test", "-c", "user.email=test@example.org"]

        def git(*args, cwd=repo):
            return subprocess.check_output(["git", "-C", str(cwd), *args], text=True,
                                           stderr=subprocess.PIPE).strip()

        def commit(version, notes):
            manifest.write_text('---\nmetadata:\n  version: "%s"\n---\n%s\n' % (version, notes))
            git("add", ".")
            git(*author, "commit", "-qm", notes)
            return git("rev-parse", "HEAD")

        git("init", "-q", "-b", "main")
        commit("2.0.0", "previous")
        git("switch", "-qc", "release/v2.1.0")
        tip = commit("2.1.0", "chore(release): v2.1.0")
        git("switch", "-q", "main")
        git(*author, "merge", "-q", "--no-ff", "-m", "Merge the release", "release/v2.1.0")
        merge = git("rev-parse", "HEAD")
        head = commit("2.1.0", "a feature after the release")
        self.assertEqual(len({tip, merge, head}), 3)
        release = Releaser(Skill(manifest.parent), Runner(), self.clock, self.clock.sleep, "main")
        self.assertEqual(release.released(), merge)

        checkout = self.root / "checkout"
        subprocess.run(["git", "clone", "-q", "--depth", "1", repo.as_uri(), str(checkout)], check=True)
        self.assertEqual(git("rev-parse", "--is-shallow-repository", cwd=checkout), "true")
        shallow = Releaser(Skill(checkout / "skills/autopilot"), Runner(), self.clock, self.clock.sleep, "main")
        with patch.object(shallow, "_gh", return_value=Result(1)) as gh:
            self.assertEqual(shallow.tag(), "v2.1.0")
        self.assertEqual(git("rev-parse", "v2.1.0^{commit}"), merge, "the tag pushed to the origin")
        self.assertEqual(gh.call_args.args[:2], ("release", "create"))
        self.assertEqual(git("rev-parse", "--is-shallow-repository", cwd=checkout), "false")

    def test_incomplete_history_cannot_be_tagged(self):
        from autopilot.release import Releaser
        from autopilot.skill import Skill

        release = Releaser(Skill(ROOT / "skills/autopilot"), self.runner,
                           self.clock, self.clock.sleep, "main")
        git = ["git", "-C", str(ROOT)]
        shallow = git + ["rev-parse", "--is-shallow-repository"]
        self.runner.on(shallow, Result(0, "true"))
        with self.assertRaisesRegex(RuntimeError, "incomplete"):
            release.released()
        self.assertTrue(self.runner.argvs(*git, "fetch", "--unshallow"))
        self.runner.on(shallow, Result(0, "false"))
        with self.assertRaisesRegex(RuntimeError, "no commit"):
            release.released()

    def test_concurrent_edits_merge_or_fail_before_overwriting(self):
        other = Task.load(self.home, self.task.id)
        self.task.data["title"] = "First title"
        self.task.save()
        other.data["agent"] = "devin"
        del other.data["reported"]
        other.save()
        self.assertEqual(other.data["title"], "First title")
        self.assertNotIn("reported", other.data)
        self.task.data["agent"] = "codex"
        with self.assertRaisesRegex(RuntimeError, "changed by another command.*`agent`.*Run it again"):
            self.task.save()
        self.assertEqual(Task.load(self.home, other.id).data["agent"], "devin")

    def test_issue_124_what_two_commands_add_is_all_kept_or_refused(self):
        """A watch and an obstacle command beside it: neither's records undo the other's."""
        self.task.start_round("R1", 1)
        self.task.save()
        watch, other = Task.load(self.home, self.task.id), Task.load(self.home, self.task.id)
        watch.observe("quiet", 6)
        watch.obstacles.sight("slow-ci", "blocked", 1, 6, title="Slow CI")
        watch.saw_applicable(1, "lesson-a")
        other.observe("active", 4)
        other.timeline.mark("review", 4, 1)
        other.obstacles.sight("flaky", "inefficient", 1, 4, title="Flaky test")
        other.saw_applicable(1, "lesson-b")
        other.save()
        watch.save()
        saved = Task.load(self.home, self.task.id)
        self.assertEqual([item["key"] for item in saved.data["obstacles"]], ["flaky", "slow-ci"])
        self.assertEqual([mark["at"] for mark in saved.data["marks"][-2:]], [4, 6], "in time order")
        self.assertEqual(saved.data["marks"][-2]["phase"], "review")
        self.assertEqual(saved.data["applicable"]["1"], ["lesson-b", "lesson-a"])
        self.assertEqual(saved.last_seen(), ("quiet", 6))
        self.assertIs(watch.obstacles.get("flaky"), watch.data["obstacles"][0], "the snapshot is the merge")
        # the same obstacle seen by both, or a record one of them took away: refused, kept
        first, second = Task.load(self.home, self.task.id), Task.load(self.home, self.task.id)
        first.obstacles.sight("quota", "blocked", 1, 7, title="Quota")
        second.obstacles.sight("quota", "blocked", 1, 8, title="Quota")
        first.save()
        with self.assertRaisesRegex(RuntimeError, "both changed `obstacles`.*Run it again"):
            second.save()
        third = Task.load(self.home, self.task.id)
        third.data["marks"].pop()
        first.observe("active", 9)
        first.save()
        with self.assertRaisesRegex(RuntimeError, "both changed `marks`"):
            third.save()
        self.assertEqual(Task.load(self.home, self.task.id).data, first.data)

    def test_issue_124_a_record_that_cannot_be_read_is_not_written_over(self):
        path = self.task.dir / "task.json"
        for content in ("{ torn", "[]", json.dumps(dict(self.task.data, id="another"))):
            path.write_text(content, encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "not a readable record of task example"):
                self.task.save()
            self.assertEqual(path.read_text(encoding="utf-8"), content)

    def test_issue_134_a_session_that_survives_the_kill_keeps_the_task_open(self):
        from tests.support import TmuxSim
        self.machine()
        sim = TmuxSim(self.runner)
        sim.sessions["autopilot-example"] = []
        self.task.data["session"] = "autopilot-example"
        self.task.save()
        self.runner.on(["tmux", "kill-session"], Result(1, "", "server busy"))
        supervisor = self.app().supervisor(self.task.id)
        with self.assertRaisesRegex(Refused, r"could not be stopped \(it is still there\).*Run `stop` again"):
            supervisor.stop("partial")
        refused = supervisor.ledger.entries()[-1]
        self.assertEqual((refused["kind"], Task.load(self.home, self.task.id).data["status"]), ("refused", "open"))
        self.runner.on(["tmux", "kill-session"], lambda argv, _: sim.sessions.clear() or Result(0))
        self.assertEqual(supervisor.stop("partial")["stopped"], "autopilot-example")
        self.assertEqual(Task.load(self.home, self.task.id).data["outcome"], "partial")

    def test_older_observation_cannot_replace_a_newer_one(self):
        stale = Task.load(self.home, self.task.id)
        stale.observe("active", 4)
        self.task.observe("quiet", 5)
        self.task.save()
        stale.save()
        self.assertEqual(stale.last_seen(), ("quiet", 5))

    def test_unknown_session_blocks_dispatch_until_observation_recovers(self):
        self.machine()
        self.runner.on(["tmux", "has-session"], Result(1))
        self.runner.on(["tmux", "display-message"], Result(1, "", "probe failed"))
        supervisor = self.app().supervisor(self.task.id)
        result = supervisor.launch(["echo"], ready_timeout=0)
        self.assertIn("unknown", result["state"])
        prompt = self.root / "prompt"
        prompt.write_text("goal")
        with self.assertRaisesRegex(Refused, "could not be read"):
            supervisor.dispatch(prompt, "first")
