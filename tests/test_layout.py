"""Where things live and who owns them: the XDG roots, the built-ins of the running skill,
the candidate overlay, a user's dictionaries, and that nothing strays from its place."""
import contextlib
import json
import os
import pathlib
import re
import shlex
import shutil
import sys
from pathlib import Path
from unittest import mock

import tests
from tests.support import BUSY, IDLE, SKILL, Case, TmuxSim, home_env
from tests.test_compounding import make_skill

from autopilot.cli import App
from autopilot.home import BASES, Home, xdg_base
from autopilot.repo import SharedRepository
from autopilot.runner import Result, Runner
from autopilot.skill import Origin, Skill
from autopilot.task import Task

DEFAULTS = {"state": ".local/state", "data": ".local/share", "config": ".config", "cache": ".cache"}
VERSION = Skill(SKILL).version
SEEN = []  # every path a watched stretch of a test opened, listed, made, moved or removed
WATCHING = []


def _audit(event, args):
    if WATCHING and (event == "open" or event.startswith(("os.", "shutil.", "glob."))):
        paths = args[:1] if event == "open" else args[:2]
        SEEN.extend(os.fsdecode(arg) for arg in paths if isinstance(arg, (str, bytes, os.PathLike)))


sys.addaudithook(_audit)  # a hook cannot be taken out again: it records only while WATCHING


class Watched:
    """Records every path touched in the block: what the interpreter audits (open, list,
    scan, make, rename, remove, link) and, since a look is not audited, every stat."""

    def __enter__(self):
        del SEEN[:]
        patches = [mock.patch("os.%s" % name, self._recording(getattr(os, name)))
                   for name in ("stat", "lstat")]
        # Before Python 3.11 pathlib keeps references of its own in `_NormalAccessor`, so
        # `Path.exists` never looks the name up in `os`.  Which ones differs by version (3.9 has
        # `stat` and `lstat`, 3.10 only `stat`), so each one that is there is patched too.
        accessor = getattr(pathlib, "_NormalAccessor", None)
        patches += [mock.patch.object(accessor, name, staticmethod(self._recording(getattr(os, name))))
                    for name in ("stat", "lstat") if hasattr(accessor, name)]
        self.stack = contextlib.ExitStack()
        with self.stack:  # a patch that does not start takes the started ones down with it
            for patch in patches:
                self.stack.enter_context(patch)
            self.stack = self.stack.pop_all()
        WATCHING.append(True)
        return self

    @staticmethod
    def _recording(function):
        def looked(path, *args, **kwargs):
            if isinstance(path, (str, bytes, os.PathLike)):
                SEEN.append(os.fsdecode(path))
            return function(path, *args, **kwargs)
        return looked

    def __exit__(self, *exc):
        WATCHING.pop()
        self.stack.close()
        self.paths = sorted({os.path.abspath(path) for path in SEEN})

    def under(self, directory):
        return [path for path in self.paths if path == str(directory) or path.startswith(str(directory) + os.sep)]


def tree(directory):
    """Every entry below ``directory`` with what it holds and when it was last changed."""
    return sorted((str(path.relative_to(directory)), path.stat().st_mtime_ns,
                   path.read_bytes() if path.is_file() else b"") for path in directory.rglob("*"))


class BasesTest(Case):
    def test_each_variable_is_used_when_absolute_and_is_its_default_otherwise(self):
        user = self.root / "a user"
        for kind, (variable, default) in BASES.items():
            self.assertEqual(default, DEFAULTS[kind])
            spaced = self.root / "with spaces" / ("%s base" % kind)
            for what, env, expected in (
                    ("unset", {}, user / default),
                    ("empty", {variable: ""}, user / default),
                    ("relative", {variable: "relative/%s" % kind}, user / default),
                    ("relative with a dot", {variable: "./%s" % kind}, user / default),
                    ("absolute", {variable: "/srv/%s" % kind}, Path("/srv") / kind),
                    ("absolute with spaces", {variable: str(spaced)}, spaced)):
                with self.subTest(kind=kind, value=what):
                    env = dict(env, HOME=str(user))
                    self.assertEqual(xdg_base(env, kind), expected)
                    roots = dict(Home.from_env(env).roots())
                    self.assertEqual(roots[kind], expected / "autopilot")
                    others = {name: user / DEFAULTS[name] / "autopilot" for name in DEFAULTS if name != kind}
                    self.assertEqual({name: roots[name] for name in others}, others,
                                     "one variable moves one root")
        self.assertFalse((self.root / "with spaces").exists())

    def test_without_home_in_the_environment_the_defaults_are_below_the_users_home(self):
        self.assertEqual(xdg_base({}, "state"), Path(os.path.expanduser("~")) / ".local" / "state")
        self.assertEqual(Home.from_env({}).root, Path(tests.ISOLATED["HOME"]) / ".local" / "state" / "autopilot")

    def test_the_layout_below_the_four_roots(self):
        user = self.root / "user"
        home = Home.from_env({"HOME": str(user)})
        state = user / ".local" / "state" / "autopilot"
        data = user / ".local" / "share" / "autopilot"
        self.assertEqual(home.roots(), [("state", state), ("data", data),
                                        ("config", user / ".config" / "autopilot"),
                                        ("cache", user / ".cache" / "autopilot")])
        self.assertEqual(Origin.path(home, "https://github.com/johnsonlee/autopilot"),
                         home.repository("johnsonlee", "autopilot"),
                         "the skill's own repository is one of the shared clones: no place of its own, no branch")
        self.assertEqual(home.supervisor, state / "supervisor")
        self.assertEqual((home.retro, home.archive, home.lessons),
                         (state / "supervisor" / "retro", state / "supervisor" / "archive",
                          state / "supervisor" / "playbook"))
        self.assertEqual((home.supervision("t"), home.task_dir("t")), (state / "supervisor" / "t", state / "tasks" / "t"))
        self.assertEqual((home.repository("o", "r"), home.worktree("t", "r")),
                         (data / "repositories" / "o" / "r", data / "worktrees" / "t" / "r"),
                         "the user's work is data")
        self.assertEqual(home.locales, user / ".config" / "autopilot" / "locales")
        self.assertEqual(home.cache, user / ".cache" / "autopilot")
        home.ensure()
        self.assertEqual(sorted(path.name for path in state.iterdir()), ["supervisor", "tasks"])
        self.assertEqual(sorted(path.name for path in data.iterdir()), ["repositories", "worktrees"])
        self.assertEqual(sorted(path.name for path in (user / ".local" / "share").iterdir()), ["autopilot"],
                         "one directory of autopilot's below the data base")
        self.assertTrue(home.cache.is_dir())
        self.assertFalse((user / ".config").exists(), "configuration is a person's: nothing is made there")

    def test_there_is_one_layout_whatever_else_the_environment_holds(self):
        """Nothing but HOME and the four XDG variables decides a path: not the runtime
        directory, and not the variable that once named a second layout."""
        user = self.root / "user"
        plain = Home.from_env({"HOME": str(user)})
        env = {"HOME": str(user), "XDG_RUNTIME_DIR": str(self.root / "runtime"),
               "AUTOPILOT_" + "HOME": str(self.root / "one root")}
        home = Home.from_env(env).ensure()
        self.assertEqual(home.roots(), plain.roots())
        self.assertEqual((home.locales, home.data, home.lessons), (plain.locales, plain.data, plain.lessons))
        self.assertFalse((self.root / "runtime").exists() or (self.root / "one root").exists())
        self.assertFalse([name for name in dir(Home) if "origin" in name],
                         "no path of the clone is made from a branch name")


class LayoutCase(Case):
    """An App with fakes for the machine and for tmux, in the test's own user home."""

    def setUp(self):
        super().setUp()
        self.env["LANG"] = "en_US.UTF-8"
        self.machine()
        self.sim = TmuxSim(self.runner)

    def ok(self, *argv, **overrides):
        code, out = self.run_cli(*argv, **overrides)
        self.assertEqual(code, 0, out)
        return out

    def new_task(self, task_id="t1"):
        self.ok("task", "new", "--title", "Demo", "--id", task_id, "--agent", "claude")

    def prompt(self, *extra):
        out = self.ok("prompt", "t1", "--goal", "Do it", "--accept", "done", *extra)
        return out, Task.load(self.home, "t1").prompt_path(1).read_text()

    def flow(self):
        """A task from its creation to its report and closure."""
        self.ok("doctor", "--agent", "claude")
        self.new_task()
        self.ok("lesson", "add", "plain", "--title", "Plain", "--body", "Run plain commands.", "--task", "t1")
        self.ok("prompt", "t1", "--goal", "Do it", "--accept", "done", "--checkpoint")
        self.ok("launch", "t1", "--", "claude")
        self.sim.screens = [IDLE, "pasted", BUSY]
        self.ok("dispatch", "t1")
        self.sim.screens = [IDLE]
        self.ok("checkpoint", "enter", "--dir", str(self.home.task_dir("t1")), "--note", "look")
        self.ok("round", "t1", "achieved", "checked", "--quality-review", self.quality_review("t1"))
        self.ok("report", "t1")
        self.ok("stop", "t1", "--outcome", "achieved", "--quality-review", self.quality_review("t1"))
        for command in (["status"], ["status", "t1"], ["ledger", "t1"], ["lesson", "list"], ["retro", "status"],
                        ["playbook", "list"], ["version"], ["resources", "--sample", "0"]):
            self.ok(*command)


class RootsTest(LayoutCase):
    def test_a_whole_task_stays_in_the_state_root_the_data_root_and_the_cache(self):
        self.flow()
        state = self.user / ".local" / "state" / "autopilot"
        self.assertEqual(sorted(path.name for path in self.user.iterdir()), [".cache", ".local"])
        self.assertEqual(sorted(path.name for path in (self.user / ".local").iterdir()), ["share", "state"])
        self.assertEqual(list((self.user / ".local" / "share").iterdir()), [self.user / ".local" / "share" / "autopilot"])
        self.assertEqual(sorted(path.name for path in (self.user / ".local" / "share" / "autopilot").iterdir()),
                         ["repositories", "worktrees"])
        self.assertEqual(list((self.user / ".local" / "share" / "autopilot" / "repositories").iterdir()), [],
                         "nothing clones the skill's repository but `origin sync` or a task that names it")
        wal_files = {"autopilot.sqlite3-shm", "autopilot.sqlite3-wal"}
        self.assertEqual({path.name for path in state.iterdir()} - wal_files,
                         {"autopilot.sqlite3", "maintenance", "supervisor", "tasks"})
        self.assertEqual(list((self.user / ".cache").iterdir()), [self.user / ".cache" / "autopilot"])
        for relative in ("supervisor/t1/task.json", "supervisor/t1/ledger.jsonl", "supervisor/t1/prompts/round-1.md",
                         "supervisor/t1/reports/index.html", "supervisor/retro/all/index.html",
                         "supervisor/retro/state.json", "supervisor/playbook/entries/plain.md",
                         "tasks/t1/checkpoints/1.entered.json"):
            self.assertTrue((state / relative).exists(), relative)
        prompt = (state / "supervisor" / "t1" / "prompts" / "round-1.md").read_text()
        self.assertIn("Keep a journal in %s" % (state / "tasks" / "t1" / "JOURNAL.md"), prompt)
        self.assertIn("scripts in %s/" % (state / "tasks" / "t1" / "scripts"), prompt)
        self.assertIn("checkpoint enter --dir %s " % (state / "tasks" / "t1"), prompt)

    def test_doctor_names_the_four_roots(self):
        out = self.ok("doctor", "--agent", "claude")
        for name, path in (("state", ".local/state"), ("data", ".local/share"), ("config", ".config"),
                           ("cache", ".cache")):
            self.assertIn("ok       %s: %s\n" % (name, self.user / path / "autopilot"), out)
        self.assertNotIn(" home: ", out)

    def test_the_skills_own_clone_is_the_shared_clone_of_its_repository_whatever_the_branch(self):
        clone = self.user / ".local" / "share" / "autopilot" / "repositories" / "o" / "autopilot"
        running = make_skill(self.root / "running")
        self.runner.on(["git", "ls-remote"], Result(0, "ref: refs/heads/trunk\tHEAD\nabc\tHEAD\n"))
        self.runner.on(["git", "clone"], lambda argv, _: make_skill(Path(argv[-1])) and Result(0))
        self.assertIn("origin: (not cloned)", self.ok("version"))
        out = self.ok("origin", "sync", skill_root=running.root)
        self.assertIn("origin: %s\n" % clone, out)
        self.assertEqual(self.runner.argvs("git", "clone")[-1][-3:], ["trunk", running.repository, str(clone)])
        self.assertEqual(clone, SharedRepository(self.home, self.runner, "o/autopilot").path,
                         "where a task that names the repository clones it: one remote, one clone")
        self.assertEqual(sorted(path.name for path in (self.user / ".local" / "share").iterdir()), ["autopilot"])
        self.assertEqual([path.name for path in (self.user / ".local" / "share" / "autopilot").iterdir()],
                         ["repositories"], "one namespace for the user's code, nothing beside it")
        self.assertEqual(Origin.local_skill(self.home, running.repository).root, clone / "skills" / "autopilot")
        self.assertIn("origin: %s\n" % (clone / "skills" / "autopilot"), self.ok("version", skill_root=running.root))
        self.assertIn("origin: (not cloned)", self.ok("version"), "the clone of another repository is not this skill's")
        self.runner.on(["git", "-C", str(clone), "remote", "get-url"], Result(0, running.repository + "\n"))
        self.runner.on(["git", "ls-remote"], Result(0, "ref: refs/heads/renamed\tHEAD\nabc\tHEAD\n"))
        self.ok("origin", "sync", skill_root=running.root)
        self.assertEqual(len(self.runner.argvs("git", "clone")), 1, "a renamed default branch makes no second clone")
        self.assertEqual(self.runner.argvs("git", "-C", str(clone), "pull")[-1][-2:], ["origin", "renamed"])
        self.env["XDG_DATA_HOME"] = str(self.root / "my data")
        self.assertIn("origin: (not cloned)", self.ok("version", skill_root=running.root))
        self.ok("origin", "sync", skill_root=running.root)
        self.assertEqual(self.runner.argvs("git", "clone")[-1][-1],
                         str(self.root / "my data" / "autopilot" / "repositories" / "o" / "autopilot"))


class BuiltInsTest(LayoutCase):
    """What a version ships is read from the skill that runs, never from a clone that exists."""

    def clone_that_differs(self):
        """A clone whose template, dictionary, playbook entry, index and manifest all differ
        from the running skill's, and which holds an entry the running skill does not."""
        cloned = self.clone / "skills" / "autopilot"
        shutil.copytree(SKILL, cloned)
        template = cloned / "assets" / "report" / "template.html"
        template.write_text(template.read_text(encoding="utf-8").replace("<body", "<!-- CLONE TEMPLATE --><body"),
                            encoding="utf-8")
        english = cloned / "assets" / "locales" / "en.json"
        strings = json.loads(english.read_text(encoding="utf-8"))
        english.write_text(json.dumps({key: "CLONE WORDS" for key in strings}), encoding="utf-8")
        entry = cloned / "playbook" / "entries" / "exit-status.md"
        entry.write_text(entry.read_text(encoding="utf-8").replace("When an acceptance criterion", "CLONE ENTRY: when a"),
                         encoding="utf-8")
        (cloned / "playbook" / "entries" / "clone-only.md").write_text(
            "---\nid: clone-only\ntitle: Only in the clone\ntags: [always]\n---\nCLONE ONLY.\n", encoding="utf-8")
        (cloned / "playbook" / "INDEX.md").write_text("CLONE INDEX", encoding="utf-8")
        (cloned / "SKILL.md").write_text((SKILL / "SKILL.md").read_text(encoding="utf-8").replace(VERSION, "9.9.9"),
                                         encoding="utf-8")
        return cloned

    def test_a_clone_that_differs_changes_nothing_that_is_built_in(self):
        cloned = self.clone_that_differs()
        before = tree(cloned)
        self.assertTrue(Skill(cloned).lint(), "a lint of the clone would fail")
        self.assertIn("origin_version: 9.9.9", self.ok("version"))
        self.assertIn("version: %s\nskill: %s\n" % (VERSION, SKILL), self.ok("version"))
        self.flow()
        html = self.home.report("t1").read_text(encoding="utf-8")
        cross = (self.home.retro / "all" / "index.html").read_text(encoding="utf-8")
        for page in (html, cross):
            self.assertNotIn("CLONE", page)
            self.assertIn(VERSION, page)
            self.assertNotIn("9.9.9", page)
        self.assertIn("Evolution report", html)
        self.assertIn("dictionaries:\n  en: built-in\n", self.ok("report", "t1"))
        listing = self.ok("playbook", "list")
        self.assertNotIn("CLONE", listing)
        self.assertNotIn("clone-only", listing)
        self.assertIn("[built-in] exit-status (inner tip): When an acceptance criterion", listing)
        self.new_task("t2")
        out = self.ok("prompt", "t2", "--goal", "Do it", "--accept", "done", "--lesson", "gh-fields")
        text = Task.load(self.home, "t2").prompt_path(1).read_text()
        self.assertIn("  exit-status: built-in %s\n" % VERSION, out)
        self.assertNotIn("CLONE", text)
        self.assertNotIn(str(self.clone), text)
        self.assertIn("- `python3 %s`: " % (SKILL / "playbook" / "scripts" / "gh_fields.py"), text)
        self.assertEqual(self.ok("playbook", "lint"), "skill: %s\nproblems:\n  none\n" % SKILL)
        self.assertEqual((cloned / "playbook" / "INDEX.md").read_text(), "CLONE INDEX")
        self.assertEqual(tree(cloned), before, "and nothing was written into the clone")

    def test_a_skill_run_from_its_clone_reads_its_own_files(self):
        """Ownership, not location: the CLI that runs from the clone is the running version."""
        running = make_skill(self.clone_of("https://github.com/o/autopilot"))
        out = self.ok("version", skill_root=running.root)
        self.assertIn("version: 0.3.1\nskill: %s\norigin: %s\n" % (running.root, running.root), out)
        self.assertEqual(self.ok("playbook", "list", skill_root=running.root), "playbook:\n  (no entries)\n")
        self.assertEqual(self.ok("playbook", "lint", skill_root=running.root),
                         "skill: %s\nproblems:\n  none\n" % running.root)


class DictionariesTest(LayoutCase):
    def test_a_users_dictionary_adds_a_language_or_overrides_strings_and_the_output_says_so(self):
        self.new_task()
        code, out = self.run_cli("report", "t1", "--lang", "xx")
        locales = self.user / ".config" / "autopilot" / "locales"
        self.assertEqual(code, 2)
        self.assertIn("no chrome dictionary for: xx", out)
        self.assertIn("translate %s into %s" % (SKILL / "assets" / "locales" / "en.json", locales / "<code>.json"), out)
        self.assertFalse((self.user / ".config").exists(), "autopilot makes nothing in the configuration root")
        english = json.loads((SKILL / "assets" / "locales" / "en.json").read_text(encoding="utf-8"))
        locales.mkdir(parents=True)
        (locales / "xx.json").write_text(json.dumps(dict(english, title="Xx report")), encoding="utf-8")
        (locales / "zh.json").write_text(json.dumps({"title": "我的报告", "theme": "外观"}), encoding="utf-8")
        elsewhere = self.home.supervisor / "locales"
        elsewhere.mkdir(parents=True)
        (elsewhere / "yy.json").write_text(json.dumps(english), encoding="utf-8")
        mine = tree(self.user / ".config")
        out = self.ok("report", "t1", "--lang", "xx", "--lang", "zh")
        self.assertIn("dictionaries:\n  en: built-in\n  xx: user: %s\n  zh: built-in with 2 string(s) from %s\n"
                      % (locales / "xx.json", locales / "zh.json"), out)
        html = self.home.report("t1").read_text(encoding="utf-8")
        self.assertIn("Xx report", html)
        self.assertIn("我的报告", html)
        ledger = [json.loads(line) for line in (self.home.supervision("t1") / "ledger.jsonl").read_text().splitlines()]
        self.assertEqual(len(ledger[-1]["data"]["dictionaries"]), 3)
        self.assertEqual(self.run_cli("report", "t1", "--lang", "yy")[0], 2,
                         "a dictionary among the run-time artifacts is not a user's extension: it is not read")
        self.ok("stop", "t1", "--outcome", "achieved", "--quality-review", self.quality_review("t1"))
        self.assertIn("dictionaries:\n  en: built-in\n  zh: built-in with 2 string(s) from %s\n" % (locales / "zh.json"),
                      self.ok("retro", "refresh", "--lang", "zh"))
        self.assertIn("dictionaries:\n  (none read: nothing was rendered)\n", self.ok("retro", "refresh"))
        self.assertEqual(tree(self.user / ".config"), mine, "autopilot never writes a user's extensions")
        self.env["XDG_CONFIG_HOME"] = str(self.root / "my config")
        self.assertEqual(self.run_cli("report", "t1", "--lang", "xx")[0], 2)
        shutil.copytree(locales, self.root / "my config" / "autopilot" / "locales")
        self.ok("report", "t1", "--lang", "xx")


class OverlayTest(LayoutCase):
    """The candidates are the one override of the built-in playbook, and every listing,
    prompt record and report row says which of the two an entry is."""

    def revision(self, playbook_root, key):
        return Skill(SKILL).playbook.get(key).revision(playbook_root) if playbook_root == SKILL / "playbook" \
            else self.app().lessons.revision(key)

    def test_listings_prompts_and_reports_say_built_in_or_candidate(self):
        self.new_task()
        self.ok("lesson", "add", "plain", "--title", "Plain", "--body", "Run plain commands.")
        listing = self.ok("playbook", "list")
        self.assertIn("[candidate] plain (inner tip): Run plain commands.", listing)
        self.assertIn("[built-in] gh-fields (inner script): ", listing)
        self.assertNotIn("NOT IN FORCE", listing)
        out, text = self.prompt("--lesson", "plain", "--lesson", "gh-fields")
        local = self.revision(None, "plain")
        self.assertIn("playbook:\n  exit-status: built-in %s\n  gh-fields: built-in %s\n  plain-commands: built-in %s\n"
                      "  plain: candidate %s\nmachine" % (VERSION, VERSION, VERSION, local), out)
        task = Task.load(self.home, "t1")
        self.assertEqual({key: snapshot["source"] for key, snapshot in task.applied(1).items()},
                         {"exit-status": "built-in " + VERSION, "gh-fields": "built-in " + VERSION,
                          "plain-commands": "built-in " + VERSION, "plain": "candidate " + local})
        ledger = [json.loads(line) for line in (task.dir / "ledger.jsonl").read_text().splitlines()]
        recorded = [entry["data"] for entry in ledger if entry["kind"] == "prompt"][-1]
        self.assertEqual(recorded["playbook"], ["exit-status", "gh-fields", "plain-commands", "plain"])
        self.assertEqual(recorded["sources"][-1], "plain: candidate " + local)
        self.assertEqual(recorded["sources"][0], "exit-status: built-in " + VERSION)
        for key in ("plain", "exit-status", "nobody-wrote-this"):
            self.assertIn("obstacle: %s" % key, self.ok(
                "obstacle", "t1", key, "--status", "avoided", "--title", "Seen " + key, "--note", "shown"))
        self.assertIn("lesson: Plain (candidate)\n", self.ok(
            "obstacle", "t1", "plain", "--status", "avoided", "--note", "again"))
        self.assertIn("(built-in)\n", self.ok("obstacle", "t1", "exit-status", "--status", "avoided", "--note", "again"))
        self.ok("report", "t1")
        html = self.home.report("t1").read_text(encoding="utf-8")
        self.assertRegex(html, r">plain · (<span[^>]*>)?candidate: a local lesson on trial<")
        self.assertRegex(html, r">exit-status · (<span[^>]*>)?built-in: shipped with this version<")
        self.assertIn('<div class="m">nobody-wrote-this</div>', html, "a row with no lesson names no source")

    def test_every_path_a_prompt_names_is_in_a_directory_the_launch_line_gives(self):
        """The prompt and the launch line of the shipped recipe, checked against each other,
        for a task that runs in a worktree and carries a candidate script."""
        git = Runner()
        upstream = self.root / "upstream"
        upstream.mkdir()
        for args in (["init", "-q", "-b", "main"],
                     ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "i"]):
            git.run(["git", "-C", str(upstream)] + args, check=True)
        made = json.loads(self.ok("--json", "task", "new", "--title", "Demo", "--id", "t1", "--agent", "claude",
                                  "--repo", str(upstream), runner=git))
        script, test = self.root / "probe_tool.py", self.root / "test_probe_tool.py"
        script.write_text("print('probe')\n")
        test.write_text("assert 1 == 1\n")
        self.ok("lesson", "add", "probe-tool", "--title", "Probe", "--kind", "script", "--body", "probes it.",
                "--script", str(script), "--test", str(test))
        _out, text = self.prompt("--pr", "--checkpoint", "--tag", "changes-autopilot",
                                 "--lesson", "autopilot-sandbox", "--lesson", "gh-fields",
                                 "--lesson", "probe-tool")
        # the two directories the shipped recipe and the references tell a supervisor to pass
        recipe = (SKILL / "playbook" / "entries" / "launch-claude.md").read_text(encoding="utf-8")
        self.assertIn("add `--add-dir <work_dir>` (printed by `task new` and `status`)", recipe)
        self.assertIn("`--add-dir <the skill directory>` (the `skill` path printed by `AP version`", recipe)
        reference = (SKILL / "references" / "agent-clis.md").read_text(encoding="utf-8")
        self.assertIn("give the CLI the task\n     directory (`work_dir`) too", reference)
        self.assertIn("the skill directory the prompt names", reference)
        layout = (SKILL / "references" / "layout.md").read_text(encoding="utf-8")
        self.assertIn("`--add-dir <work_dir>`", layout)
        self.assertIn("`--add-dir <skill>`", layout)
        self.assertIn("`<work_dir>/playbook/scripts/<name>.py`", layout)
        skill = json.loads(self.ok("--json", "version"))["skill"]
        self.ok("launch", "t1", "--", "claude", "--add-dir", made["work_dir"], "--add-dir", skill)
        asked = self.runner.argvs("tmux", "new-session")[-1]  # what tmux was asked to run
        self.assertEqual(asked[asked.index("-c") + 1], made["worktrees"][0])
        argv = [word for argument in asked for word in shlex.split(argument)]
        given = [Task.load(self.home, "t1").data["cwd"]]
        given += [argv[index + 1] for index, word in enumerate(argv) if word == "--add-dir"]
        self.assertEqual(given, [made["worktrees"][0], made["work_dir"], str(SKILL)])
        named = set(re.findall(r"(?<![\w.<>])/[\w./@+-]+", text))
        work = Path(made["work_dir"])
        expected = {str(work / "JOURNAL.md"), str(work / "scripts"), str(work),
                    str(work / "playbook" / "scripts" / "probe_tool.py"),
                    str(SKILL / "bin" / "autopilot"), str(SKILL / "playbook" / "scripts" / "gh_fields.py"),
                    str(SKILL / "playbook" / "scripts" / "autopilot_sandbox.py")}
        self.assertLessEqual(expected, {path.rstrip("/") for path in named})
        for path in named:
            self.assertTrue(any(path == directory or path.startswith(directory + "/") for directory in given),
                            "%s is in no directory the session is given (%s)" % (path, given))
        self.assertEqual((work / "playbook" / "scripts" / "probe_tool.py").read_text(), "print('probe')\n")
        self.assertNotIn(str(self.home.lessons), text, "the candidates are not given to the session")


class LifecycleTest(LayoutCase):
    """A promoted lesson from its promotion to the version that ships it."""

    BUILT_IN = SKILL / "playbook"

    def shipped(self, key="exit-status"):
        entry = Skill(SKILL).playbook.get(key)
        return entry, entry.revision(self.BUILT_IN)

    def test_a_candidate_the_running_version_ships_as_it_is_gives_way_to_the_built_in(self):
        """Case (a): the same id, identical content."""
        entry, revision = self.shipped()
        candidates = self.app().lessons.candidates
        (candidates.root / "entries").mkdir(parents=True)
        shutil.copyfile(self.BUILT_IN / "entries" / "exit-status.md", candidates.root / "entries" / "exit-status.md")
        self.assertEqual(self.app().lessons.revision("exit-status"), revision)
        listed = self.ok("lesson", "list")
        self.assertIn("exit-status  trial  %s (" % entry.title, listed)
        self.assertIn("; SHIPPED: the running version %s has it as it is here, so the built-in entry is in force; "
                      "`lesson remove exit-status` retires this copy\n" % VERSION, listed)
        listing = self.ok("playbook", "list")
        self.assertIn("[built-in] exit-status (inner tip): ", listing)
        self.assertIn("[candidate] exit-status (inner tip) (NOT IN FORCE: the running version ships it as it is "
                      "here): ", listing)
        self.new_task()
        out, _text = self.prompt()
        self.assertIn("  exit-status: built-in %s\n" % VERSION, out)
        self.assertNotIn("candidate", out, "the local copy is never presented as the built-in or beside it")
        self.assertEqual(Task.load(self.home, "t1").applied(1)["exit-status"]["source"], "built-in " + VERSION)
        self.ok("lesson", "remove", "exit-status")
        self.assertEqual(self.ok("lesson", "list"), "candidates:\n  (none)\n")
        self.assertIn("  exit-status: built-in %s\n" % VERSION, self.prompt()[0])

    def test_a_candidate_that_differs_from_the_built_in_of_its_id_stays_in_force_and_both_are_shown(self):
        """Case (b): the same id, different content.  The candidate wins: it was written here
        on purpose and only `lesson remove` ends it; what it stands in for is always said."""
        _entry, revision = self.shipped()
        self.ok("lesson", "add", "exit-status", "--title", "Exit status, my way", "--body", "LOCAL WORDING.")
        local = self.app().lessons.revision("exit-status")
        self.assertNotEqual(local, revision)
        listed = self.ok("lesson", "list")
        self.assertIn("; in force as revision %s IN PLACE OF built-in %s of the running version %s; "
                      "`lesson remove exit-status` puts the built-in entry in force\n" % (local, revision, VERSION),
                      listed)
        listing = self.ok("playbook", "list")
        self.assertIn("[built-in] exit-status (inner tip) (NOT IN FORCE: a candidate stands in for it): ", listing)
        self.assertIn("[candidate] exit-status (inner tip): LOCAL WORDING.", listing)
        self.new_task()
        out, text = self.prompt("--lesson", "exit-status")
        self.assertIn("  exit-status: candidate %s in place of built-in %s\n" % (local, revision), out)
        self.assertIn("- LOCAL WORDING.\n", text)
        self.assertNotIn("When an acceptance criterion names an exit status", text)
        applied = Task.load(self.home, "t1").applied(1)["exit-status"]
        self.assertEqual((applied["revision"], applied["source"]),
                         (local, "candidate %s in place of built-in %s" % (local, revision)))
        self.ok("lesson", "remove", "exit-status")
        out, text = self.prompt()
        self.assertIn("  exit-status: built-in %s\n" % VERSION, out)
        self.assertIn("When an acceptance criterion names an exit status", text)

    def test_a_candidate_that_applies_elsewhere_than_the_built_in_is_not_the_built_in(self):
        """The revision says what a lesson says and does, not where it applies: a local change
        of agents, tags or audience keeps the revision (and its evidence) and stays in force."""
        text = (self.BUILT_IN / "entries" / "exit-status.md").read_text(encoding="utf-8")
        _entry, revision = self.shipped()
        self.assertIn("\naudience: inner\ntags: [always]\nagents: [claude]\n", text)
        candidates = self.app().lessons.candidates
        (candidates.root / "entries").mkdir(parents=True)
        self.new_task()
        self.ok("task", "new", "--title", "Other CLI", "--id", "t9", "--agent", "devin")
        for what, changed, claude_gets_it in (
                ("agents", text.replace("agents: [claude]", "agents: [devin]"), False),
                ("tags", text.replace("tags: [always]", "tags: [docs]"), False),
                ("audience", text.replace("audience: inner", "audience: outer"), False),
                ("the order of its tags only", text.replace("tags: [always]", "tags: [ always ]"), True)):
            with self.subTest(what):
                (candidates.root / "entries" / "exit-status.md").write_text(changed, encoding="utf-8")
                self.assertEqual(self.app().lessons.revision("exit-status"), revision, "the evidence is not reset")
                listed, listing, (out, _text) = self.ok("lesson", "list"), self.ok("playbook", "list"), self.prompt()
                if claude_gets_it:
                    self.assertIn("; SHIPPED: ", listed)
                    self.assertIn("  exit-status: built-in %s\n" % VERSION, out)
                    continue
                self.assertIn("; in force as revision %s IN PLACE OF built-in %s of the running version %s (the same "
                              "revision, applied elsewhere: audience, tags or agents differ); " % (
                                  revision, revision, VERSION), listed)
                self.assertIn("[built-in] exit-status (inner tip) (NOT IN FORCE: a candidate stands in for it): ", listing)
                self.assertNotIn("exit-status", out, "the local scope decides: this claude task is outside it")
        (candidates.root / "entries" / "exit-status.md").write_text(
            text.replace("agents: [claude]", "agents: [devin]"), encoding="utf-8")
        devin = self.ok("prompt", "t9", "--goal", "Do it", "--accept", "done")
        self.assertIn("  exit-status: candidate %s in place of built-in %s (the same revision, applied elsewhere: "
                      "audience, tags or agents differ)\n" % (revision, revision), devin)

    def test_a_promoted_candidate_stays_in_force_until_a_version_that_ships_it_runs(self):
        """Case (c): no clone, no push access, and no installation after the promotion."""
        self.ok("lesson", "add", "plain", "--title", "Plain", "--body", "Run plain commands.")
        local = self.app().lessons.revision("plain")
        self.new_task()

        def in_force():
            out, text = self.prompt("--lesson", "plain")
            self.assertIn("  plain: candidate %s\n" % local, out)
            self.assertIn("- Run plain commands.\n", text)
            self.assertEqual(self.app().lessons.revision("plain"), local)
            self.assertIn("[candidate] plain (inner tip): Run plain commands.", self.ok("playbook", "list"))

        code, out = self.run_cli("playbook", "promote", "plain", "--force", "reviewed")
        self.assertEqual((code, out), (2, "error: no clone of the skill to write into: run `origin sync` first. "
                                          "The candidate stays in force as it is\n"))
        in_force()
        cloned = make_skill(self.clone_of("https://github.com/o/autopilot"))
        clone = ["git", "-C", str(cloned.repo_root)]
        self.runner.on(clone + ["diff"], Result(1))
        self.runner.on(["git", "ls-remote"], Result(0, "ref: refs/heads/main\tHEAD\n"))
        self.runner.on(["gh", "api", "repos/o/autopilot"], Result(0, "false\n"))
        out = self.ok("playbook", "promote", "plain", "--force", "reviewed", skill_root=cloned.root)
        self.assertIn("contribution: local no push access to https://github.com/o/autopilot", out)
        self.assertEqual(self.runner.argvs(*clone, "push"), [])
        self.assertIsNotNone(cloned.playbook.get("plain"), "the write-back is in the clone")
        in_force()
        self.assertRegex(self.ok("lesson", "list"), r"plain  trial  Plain \(.*\); in force; promoted: local "
                                                    r"playbook/plain\n")
        self.assertNotIn("[plain](", (SKILL / "playbook" / "INDEX.md").read_text(), "and nothing was installed")
        # a later version ships it as it was promoted: only then does the built-in take over
        released = self.root / "released" / "skills" / "autopilot"
        shutil.copytree(cloned.root, released)
        listed = self.ok("lesson", "list", skill_root=released)
        self.assertIn("; SHIPPED: the running version 0.3.1 has it as it is here, so the built-in entry is in force; "
                      "`lesson remove plain` retires this copy; promoted: local playbook/plain\n", listed)
        self.assertIn("playbook:\n  plain: built-in 0.3.1\n",
                      self.ok("prompt", "t1", "--goal", "Do it", "--accept", "done", skill_root=released))


class IsolationTest(LayoutCase):
    """Neither the suite nor a command reaches a home it was not given."""

    def setUp(self):
        super().setUp()
        # The checkout itself can live inside the developer's managed data
        # root. Give the audited commands a separate copy of the built-ins.
        self.running_skill = self.root / "running-skill"
        shutil.copytree(SKILL, self.running_skill, ignore=shutil.ignore_patterns("__pycache__"))

    def app(self, **overrides):
        overrides.setdefault("skill_root", self.running_skill)
        return super().app(**overrides)

    def test_the_suite_runs_in_a_user_home_of_its_own(self):
        self.assertEqual({name: os.environ.get(name) for name in tests.ISOLATED}, tests.ISOLATED)
        self.assertEqual(os.path.expanduser("~"), tests.ISOLATED["HOME"])
        self.assertNotEqual(os.path.realpath(tests.REAL_HOME), os.path.realpath(tests.ISOLATED["HOME"]))
        for name, value in tests.ISOLATED.items():
            self.assertTrue(value.startswith(tests.USER + os.sep), name)
            self.assertFalse(value.startswith(tests.REAL_HOME + os.sep), name)
        for _name, path in App().home.roots():
            self.assertTrue(str(path).startswith(tests.USER + os.sep), path)
        for _name, path in self.app().home.roots():
            self.assertTrue(str(path).startswith(str(self.user) + os.sep), "each test has a home of its own")
        child = self.app(runner=None).runner.run([sys.executable, "-c", "import os; print(os.path.expanduser('~'))"])
        self.assertEqual(child.out.strip(), tests.ISOLATED["HOME"], "a child process inherits it")

    def decoy(self):
        """Another user's home, with a task, a clone and a dictionary nobody may look at."""
        other = self.root / "another user"
        home = Home.from_env(home_env(other)).ensure()
        home.supervision("decoy").mkdir()
        (home.supervision("decoy") / "task.json").write_text("{}")
        make_skill(Origin.path(home, Skill(SKILL).repository))
        home.locales.mkdir(parents=True)
        (home.locales / "xx.json").write_text("{}")
        return other

    def real_roots(self):
        """Where the developer's own files would be, whatever variables their session had."""
        real = Path(tests.REAL_HOME)
        return [real / default / "autopilot" for default in DEFAULTS.values()]

    def test_the_commands_of_a_whole_task_touch_no_other_home(self):
        other = self.decoy()
        before = tree(other)
        running = make_skill(self.root / "running")
        self.runner.on(["git", "ls-remote"], Result(0, "ref: refs/heads/main\tHEAD\nabc\tHEAD\n"))
        self.runner.on(["git", "clone"], lambda argv, _: make_skill(Path(argv[-1])) and Result(0))
        with Watched() as watched:
            self.flow()
            self.assertIn("(none)", self.ok("lesson", "remove", "plain") and self.ok("lesson", "list"))
            self.assertNotIn("decoy", self.ok("status"))
            self.assertEqual(self.run_cli("report", "t1", "--lang", "xx")[0], 2)
            self.assertIn("origin: %s\n" % self.clone_of(running.repository),
                          self.ok("origin", "sync", skill_root=running.root))
        self.assertTrue(watched.under(self.user), "the watch sees what the commands touch")
        for elsewhere in [other, Path(tests.USER)] + self.real_roots():
            self.assertEqual(watched.under(elsewhere), [], elsewhere)
        self.assertEqual(tree(other), before)
        self.assertEqual(sorted(path.name for path in self.user.iterdir()), [".cache", ".local"])

    def test_the_watch_fails_a_command_that_looks_outside(self):
        """The control: pointed at the other home, the same command does touch it, by a look
        alone or by a read, and the watch reports each."""
        other = self.decoy()
        self.env.update(home_env(other))
        with Watched() as watched:
            self.assertEqual(self.run_cli("status")[0], 2, "it read the decoy, which is no task")
        self.assertIn(str(other / ".local" / "state" / "autopilot" / "supervisor" / "decoy" / "task.json"),
                      watched.under(other))
        with Watched() as watched:
            self.assertFalse((self.user / "only looked at").exists())
        self.assertEqual(watched.under(self.user), [str(self.user / "only looked at")])
