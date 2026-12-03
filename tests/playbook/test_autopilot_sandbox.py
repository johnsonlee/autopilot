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

sandbox = load("autopilot_sandbox")

# A stand-in for a checkout's CLI: it reports what it was given, then ends as its environment says.
FAKE_CLI = """import json, os, sys
print(json.dumps({"argv": sys.argv[1:], "home": os.environ.get("HOME"),
                  "xdg": [os.environ.get("XDG_%s_HOME" % kind) for kind in ("STATE", "DATA", "CONFIG", "CACHE")],
                  "cwd": os.getcwd(), "extra": os.environ.get("EXTRA")}))
sys.stderr.write(os.environ.get("COMPLAINT", ""))
sys.stdout.flush()
sys.stderr.flush()
if os.environ.get("SIGNAL"):
    os.kill(os.getpid(), int(os.environ["SIGNAL"]))
sys.exit(int(os.environ.get("STATUS", "0")))
"""


class AutopilotSandboxTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.checkout = self.root / "checkout"
        cli = self.checkout / "skills" / "autopilot" / "bin" / "autopilot"
        cli.parent.mkdir(parents=True)
        cli.write_text(FAKE_CLI, encoding="utf-8")
        self.real = self.root / "user" / ".local" / "state" / "autopilot"
        (self.real / "supervisor" / "t1").mkdir(parents=True)
        (self.real / "supervisor" / "t1" / "task.json").write_text("{}")
        (self.real / "tasks" / "t1").mkdir(parents=True)
        self.env = {"HOME": str(self.root / "user"), "PATH": os.environ.get("PATH", "")}
        self.home = self.root / "scratch" / "home"

    def real_content(self):
        return sorted(str(path.relative_to(self.real)) for path in self.real.rglob("*"))

    def run_script(self, *argv, checkout=True):
        out, err = io.StringIO(), io.StringIO()
        lead = ["--checkout", str(self.checkout)] if checkout else []
        code = sandbox.main(lead + list(argv), env=self.env, out=out, err=err)
        return code, out.getvalue(), err.getvalue()

    def refused(self, *argv):
        before = self.real_content()
        code, out, err = self.run_script(*(list(argv) + ["--", "status"]))
        self.assertEqual((code, out), (2, ""), "the CLI must not have run")
        self.assertTrue(err.startswith("refused: "), err)
        self.assertEqual(self.real_content(), before)
        return err

    def test_usage_is_shown_when_there_is_no_command(self):
        for argv in ([], ["--home", str(self.home)]):
            code, out, err = self.run_script(*argv)
            self.assertEqual((code, err), (2, ""))
            self.assertIn("usage: python3 autopilot_sandbox.py --checkout <dir> --home <dir>", out)
        code, out = run_as_command("autopilot_sandbox", [])
        self.assertEqual(code, 2)
        self.assertIn("What is refused, before the CLI starts (exit status 2, nothing run):", out)
        self.assertIn("not an operating-system sandbox", out)
        self.assertFalse(self.home.exists())

    def test_runs_the_checkouts_cli_against_the_throwaway_home(self):
        code, out, err = self.run_script("--home", str(self.home), "--", "task", "list")
        self.assertEqual((code, err), (0, ""))
        told = json.loads(out)
        self.assertEqual((told["argv"], told["home"], told["extra"]), (["task", "list"], str(self.home), None))
        self.assertEqual(told["xdg"], [str(self.home / below) for below in (
            ".local/state", ".local/share", ".config", ".cache")], "the one layout, in a home of its own")
        self.assertEqual(told["cwd"], os.getcwd())
        self.assertTrue((self.home / ".autopilot-sandbox").is_file())
        (self.home / "supervisor").mkdir()
        code, out, _ = self.run_script("--home", str(self.home), "--cwd", str(self.checkout),
                                       "--set", "EXTRA=a=b c", "--", "status")
        told = json.loads(out)
        self.assertEqual((code, told["cwd"], told["extra"]), (0, str(self.checkout), "a=b c"),
                         "a home this script made is used again")

    def test_the_inherited_roots_never_reach_the_cli(self):
        for variable in ("XDG_STATE_HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
            self.env[variable] = str(self.root / "inherited" / variable)
        code, out, _ = self.run_script("--home", str(self.home), "--", "status")
        told = json.loads(out)
        self.assertEqual((code, told["home"]), (0, str(self.home)))
        self.assertEqual(told["xdg"], [str(self.home / below) for below in (
            ".local/state", ".local/share", ".config", ".cache")])
        self.assertFalse((self.root / "inherited").exists())

    def test_arguments_reach_the_cli_as_they_are_with_no_shell_in_between(self):
        code, out, _ = self.run_script("--home", str(self.home), "--", "send", *AWKWARD)
        self.assertEqual((code, json.loads(out)["argv"]), (0, ["send"] + AWKWARD))
        code, out, _ = self.run_script("--home", str(self.home), "--", "--", "--home", "x")
        self.assertEqual(json.loads(out)["argv"], ["--", "--home", "x"])

    def test_the_exit_status_of_the_cli_is_the_exit_status(self):
        code, out, err = self.run_script("--home", str(self.home), "--set", "STATUS=7",
                                         "--set", "COMPLAINT=error: no such task\n", "--", "status", "x")
        self.assertEqual((code, err, json.loads(out)["argv"]), (7, "error: no such task\n", ["status", "x"]))
        code, _, _ = self.run_script("--home", str(self.home), "--set", "SIGNAL=15", "--", "status")
        self.assertEqual(code, 143)

    def test_save_keeps_the_command_its_status_and_its_output(self):
        saved = self.root / "evidence.txt"
        code, out, _ = self.run_script("--home", str(self.home), "--save", str(saved), "--set", "STATUS=3",
                                       "--set", "COMPLAINT=warned", "--", "task", "list")
        text = saved.read_text(encoding="utf-8")
        self.assertEqual(code, 3)
        for expected in ("'task', 'list']", "home: %s\n" % self.home, "exit status: 3\n",
                         "-- stdout --\n" + out, "-- stderr --\nwarned"):
            self.assertIn(expected, text)

    def test_end_to_end_as_a_command(self):
        command = [sys.executable, str(SCRIPTS / "autopilot_sandbox.py"), "--checkout", str(self.checkout)]
        env = dict(self.env, STATUS="5")
        done = subprocess.run(command + ["--home", str(self.home), "--", "send"] + AWKWARD, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual((done.returncode, done.stderr), (5, b""))
        told = json.loads(done.stdout.decode("utf-8"))
        self.assertEqual((told["argv"], told["home"]), (["send"] + AWKWARD, str(self.home)))
        before = self.real_content()
        for home in (["--home", str(self.real)], []):
            done = subprocess.run(command + home + ["--", "status"], env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertEqual((done.returncode, done.stdout), (2, b""))
            self.assertIn(b"refused: ", done.stderr)
        self.assertEqual(self.real_content(), before)

    def test_refuses_the_real_home_given_explicitly(self):
        self.assertEqual(self.refused("--home", str(self.real)),
                         "refused: %s is the real state root of autopilot\n" % self.real)
        self.assertIn("is the real state root of autopilot", self.refused("--home", str(self.real) + "/"))
        self.assertIn("is the real state root of autopilot",
                      self.refused("--home", str(self.real / "tasks" / ".." / ".")))

    def test_refuses_when_no_home_is_given_because_the_default_is_the_real_one(self):
        user = self.root / "user"
        self.assertEqual(self.refused(), "refused: no --home was given, and %s holds the real cache root of "
                         "autopilot %s\n" % (user, user / ".cache" / "autopilot"))
        self.assertIn("holds the real", self.refused("--home", str(user)))

    def test_refuses_every_root_of_the_real_layout_wherever_the_variables_put_it(self):
        user = self.root / "user"
        defaults = {"data": user / ".local" / "share", "config": user / ".config",
                    "state": user / ".local" / "state", "cache": user / ".cache"}
        variables = {"data": "XDG_DATA_HOME", "config": "XDG_CONFIG_HOME",
                     "state": "XDG_STATE_HOME", "cache": "XDG_CACHE_HOME"}
        for kind, variable in variables.items():
            default = defaults[kind] / "autopilot"
            custom = self.root / "custom bases" / kind
            for value, real in (("", default), ("relative/base", default), (str(custom), custom / "autopilot")):
                with self.subTest(kind=kind, value=value):
                    self.env[variable] = value
                    self.assertEqual(self.refused("--home", str(real)),
                                     "refused: %s is the real %s root of autopilot\n" % (real, kind))
                    self.assertIn("holds the real %s root of autopilot %s" % (kind, real),
                                  self.refused("--home", str(real.parent)))
                    inside = self.refused("--home", str(real / "skills"))
                    self.assertIn("lies inside the real %s root of autopilot %s" % (kind, real), inside)
                    self.assertEqual("only a folder below tasks/<task-id>/" in inside, kind == "state")
                    self.assertIn("lies inside the real", self.refused("--home", str(real / "tasks" / "t1")))
            del self.env[variable]
            self.assertIn("is the real %s root" % kind, self.refused("--home", str(default)))
        self.assertFalse((self.root / "relative").exists())
        self.assertFalse((self.root / "custom bases").exists())

    def test_refuses_a_symbolic_link_that_resolves_to_the_real_home(self):
        link = self.root / "looks-harmless"
        link.symlink_to(self.real, target_is_directory=True)
        self.assertEqual(self.refused("--home", str(link)),
                         "refused: %s (%s resolved) is the real state root of autopilot\n" % (self.real, link))
        chain = self.root / "second-link"
        chain.symlink_to(link, target_is_directory=True)
        self.assertIn("is the real state root of autopilot", self.refused("--home", str(chain)))
        into = self.root / "into-supervisor"
        into.symlink_to(self.real / "supervisor", target_is_directory=True)
        self.assertIn("lies inside the real state root of autopilot", self.refused("--home", str(into)))

    def reused(self):
        """A sandbox an earlier run made: it carries the marker."""
        self.assertEqual(self.run_script("--home", str(self.home), "--", "status")[0], 0)
        return self.home

    def test_refuses_a_reused_home_whose_inside_links_into_the_real_home(self):
        """GUIDANCE-1 of task n17-plain-rule: `--home` resolved fine, `supervisor` inside it was a
        link to the real home's, and `task new` wrote its task.json there."""
        home = self.reused()
        (home / "supervisor").symlink_to(self.real / "supervisor", target_is_directory=True)
        self.assertEqual(
            self.refused("--home", str(home)),
            "refused: %s holds the symbolic link supervisor, which leads out of it, to %s: a throwaway "
            "home is accepted only when every link in it stays inside it\n" % (home, self.real / "supervisor"))

    def real_cli(self, home, task_id):
        """`task new` by the repository's own CLI, through the script as a command."""
        command = [sys.executable, str(SCRIPTS / "autopilot_sandbox.py"), "--checkout", str(SCRIPTS.parents[3]),
                   "--home", str(home), "--", "task", "new", "--title", "isolated-review", "--id", task_id,
                   "--agent", "claude"]
        return subprocess.run(command, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def marked(self, name):
        home = self.root / "scratch" / name
        home.mkdir(parents=True)
        (home / ".autopilot-sandbox").write_text("")
        return home

    def test_a_route_through_a_linked_directory_is_refused_with_the_repositorys_own_cli(self):
        """GUIDANCE-2 of task n17-plain-rule, the reviewer's reproduction end to end: `supervisor` in
        the home led to a directory outside it, and a link that already stood in that directory led
        on into the real home, where `task new` wrote.  No link in the home named the real home."""
        (self.real / "supervisor" / "meta-proof").mkdir()
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "meta-proof").symlink_to(self.real / "supervisor" / "meta-proof", target_is_directory=True)
        home = self.marked("routed")
        (home / "supervisor").symlink_to(outside, target_is_directory=True)
        before = self.real_content()
        done = self.real_cli(home, "meta-proof")
        self.assertEqual((done.returncode, done.stdout), (2, b""))
        self.assertIn(b"holds the symbolic link supervisor, which leads out of it, to %s"
                      % str(outside).encode(), done.stderr)
        self.assertEqual(self.real_content(), before)
        self.assertEqual(list((self.real / "supervisor" / "meta-proof").iterdir()), [])
        self.assertEqual(list(outside.iterdir()), [outside / "meta-proof"])

    def test_the_nested_link_is_refused_with_the_repositorys_own_cli(self):
        """The reviewer's reproduction, end to end: the real CLI, a fake user home, a temp directory."""
        done = self.real_cli(self.home, "meta-symlink-proof")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((self.home / ".local" / "state" / "autopilot" / "supervisor" / "meta-symlink-proof"
                         / "task.json").is_file())
        before = self.real_content()
        other = self.marked("linked")
        (other / "supervisor").symlink_to(self.real / "supervisor", target_is_directory=True)
        done = self.real_cli(other, "meta-symlink-proof")
        self.assertEqual((done.returncode, done.stdout), (2, b""))
        self.assertIn(b"holds the symbolic link supervisor", done.stderr)
        self.assertEqual(self.real_content(), before)
        self.assertFalse((self.real / "supervisor" / "meta-symlink-proof").exists())

    def test_a_home_is_a_closed_tree_every_link_that_leaves_it_is_refused_wherever_it_leads(self):
        (self.root / "elsewhere").mkdir()
        for name, leads_to in (
                ("tasks", self.real / "tasks"),
                ("cache", self.real),
                ("worktrees/t1/repo/up", self.root / "user"),
                ("supervisor/t9", self.real / "supervisor" / "not-there-yet"),
                ("supervisor/retro/state.json", self.real / "supervisor" / "t1" / "task.json"),
                (".autopilot-sandbox", self.real / "supervisor" / "t1" / "task.json"),
                ("cache", self.root / "elsewhere"),
                ("dangling", self.root / "nowhere"),
                ("own", self.real / "tasks" / "t1" / "notes"),
                ("up", self.root / "scratch")):
            home = self.marked("home-%s-%s" % (name.replace("/", "-"), leads_to.name))
            link = home / name
            link.parent.mkdir(parents=True, exist_ok=True)
            if name == ".autopilot-sandbox":
                link.unlink()
            link.symlink_to(leads_to)
            self.assertEqual(self.refused("--home", str(home)),
                             "refused: %s holds the symbolic link %s, which leads out of it, to %s: a throwaway "
                             "home is accepted only when every link in it stays inside it\n"
                             % (home, name, leads_to))
        self.assertEqual((self.real / "supervisor" / "t1" / "task.json").read_text(), "{}")

    def test_a_chain_of_links_is_judged_by_where_it_ends(self):
        home = self.marked("chained")
        (home / "supervisor").mkdir()
        (home / "first").symlink_to(home / "second")
        (home / "second").symlink_to(self.real / "supervisor", target_is_directory=True)
        self.assertIn("holds the symbolic link first, which leads out of it, to %s" % (self.real / "supervisor"),
                      self.refused("--home", str(home)))

    def test_links_that_stay_inside_the_home_are_left_alone_and_loops_do_no_harm(self):
        home = self.reused()
        (home / "supervisor" / "t1").mkdir(parents=True)
        (home / "again").symlink_to(home / "supervisor", target_is_directory=True)
        (home / "supervisor" / "t1" / "back").symlink_to(home, target_is_directory=True)
        (home / "supervisor" / "t1" / "relative").symlink_to(Path("..") / ".." / "tasks")
        (home / "later").symlink_to(home / "not" / "there" / "yet")
        (home / "loop-a").symlink_to(home / "loop-b")
        (home / "loop-b").symlink_to(home / "loop-a")
        (home / "itself").symlink_to(home / "itself")
        code, out, err = self.run_script("--home", str(home), "--", "status")
        self.assertEqual((code, err, json.loads(out)["home"]), (0, "", str(home)))

    def test_refuses_what_holds_the_real_home_and_what_lies_inside_it(self):
        self.assertIn("holds the real", self.refused("--home", str(self.root / "user")))
        self.assertIn("holds the real", self.refused("--home", str(self.root)))
        for inside in ("supervisor", "supervisor/t1/x", "tasks", "tasks/t1", "sandbox", "worktrees/t1/x/y"):
            self.assertIn("only a folder below tasks/<task-id>/ may be a throwaway home there",
                          self.refused("--home", str(self.real / inside)), inside)
        own = self.real / "tasks" / "t1" / "sandbox-home"
        code, out, _ = self.run_script("--home", str(own), "--", "status")
        self.assertEqual((code, json.loads(out)["home"]), (0, str(own)),
                         "the inner agent's own task directory may hold one")

    def test_refuses_content_it_did_not_make(self):
        other = self.root / "another-home"
        (other / "supervisor").mkdir(parents=True)
        self.assertEqual(self.refused("--home", str(other)),
                         "refused: %s has content this script did not make (no .autopilot-sandbox in it)\n"
                         % other)
        afile = self.root / "a-file"
        afile.write_text("x")
        self.assertEqual(self.refused("--home", str(afile)), "refused: %s is not a directory\n" % afile)
        empty = self.root / "empty"
        empty.mkdir()
        self.assertEqual(self.run_script("--home", str(empty), "--", "status")[0], 0)

    def test_usage_errors_run_nothing(self):
        code, out, err = self.run_script("--checkout", str(self.root), "--home", str(self.home),
                                         "--", "status", checkout=False)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("is not a checkout of autopilot", err)
        for pair, said in (("EXTRA", "error: --set takes NAME=VALUE, not 'EXTRA'\n"),
                           ("1X=2", "error: --set takes NAME=VALUE, not '1X=2'\n"),
                           ("HOME=%s" % self.real,
                            "error: --set cannot name HOME: the home is what --home says\n"),
                           ("XDG_STATE_HOME=%s" % self.real.parent,
                            "error: --set cannot name XDG_STATE_HOME: the home is what --home says\n")):
            self.assertEqual(self.run_script("--home", str(self.home), "--set", pair, "--", "status"),
                             (2, "", said))
        self.assertFalse(self.home.exists())
        complaint = io.StringIO()
        with mock.patch.object(sys, "stderr", complaint), self.assertRaises(SystemExit) as stop:
            self.run_script("--home", str(self.home), "--", "status", checkout=False)
        self.assertEqual(stop.exception.code, 2)
        self.assertIn("--checkout", complaint.getvalue())

    def test_the_real_environment_is_the_default(self):
        with mock.patch.dict(os.environ, self.env):
            out, err = io.StringIO(), io.StringIO()
            code = sandbox.main(["--checkout", str(self.checkout), "--", "status"], out=out, err=err)
        self.assertEqual((code, out.getvalue()), (2, ""))
        self.assertIn("no --home was given", err.getvalue())
