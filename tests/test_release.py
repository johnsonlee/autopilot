import contextlib
import io
import json
import re

from tests.support import ROOT, Case
from tests.test_compounding import make_skill

from autopilot.release import BRANCH_PREFIX, Outdated, Releaser
from autopilot.runner import CommandError, Result

PR = "https://github.com/o/autopilot/pull/12"


class ReleaserTest(Case):
    def releaser(self, version="0.3.1", unreleased=("Added", "A new thing.")):
        self.skill = make_skill(self.root, version)
        (self.root / ".git").mkdir()  # `release` acts on a development checkout only
        if unreleased:
            self.skill.record(unreleased[0], [unreleased[1]])
        self.git = ["git", "-C", str(self.root)]
        # the version the skill starts from is tagged; the one being released is not
        self.runner.on(self.git + ["ls-remote"],
                       lambda argv, _: Result(0, "abc\t" + argv[-1]) if argv[-1].endswith("/v" + version) else Result(2))
        self.runner.on(["gh", "release", "view"],
                       lambda argv, _: Result(0) if argv[-1] == "v" + version else Result(1, "", "release not found"))
        self.runner.on(["gh", "pr", "list"], Result(0, "[]"))
        self.runner.on(["gh", "pr", "create"], Result(0, PR + "\n"))
        self.runner.on(["gh", "pr", "view"], Result(0, json.dumps({"state": "MERGED", "mergeCommit": {"oid": "abc123"}})))
        return Releaser(self.skill, self.runner, self.clock, self.clock.sleep, "main")

    def test_a_release_is_a_pull_request_that_merges_itself_and_is_then_tagged(self):
        releaser = self.releaser()
        result = releaser.run("2026-06-06", settle=0, wait=600)
        self.assertEqual(result, {"version": "0.4.0", "released": True, "pull_request": PR, "tag": "v0.4.0",
                                  "superseded": []})
        git = [argv[3:] for argv in self.runner.argvs(*self.git)]
        self.assertEqual(git[:2], [["fetch", "origin", "main"], ["reset", "--hard", "FETCH_HEAD"]])
        self.assertIn(["switch", "-c", "release/v0.4.0"], git)
        self.assertIn(["add", "--", "skills/autopilot"], git)
        self.assertIn(["push", "--force", "origin", "release/v0.4.0"], git)
        self.assertNotIn(["push", "origin", "main"], git)
        commit = next(argv for argv in git if "commit" in argv)
        self.assertEqual((commit[0], commit[-1]), ("-c", "chore(release): v0.4.0"))
        self.assertEqual(git[-2:], [["tag", "v0.4.0", "abc123"], ["push", "origin", "v0.4.0"]])
        created = self.runner.argvs("gh", "pr", "create")[0]
        self.assertEqual(created[3:9], ["--head", "release/v0.4.0", "--base", "main", "--title",
                                        "chore(release): v0.4.0"])
        self.assertEqual(created[-1], "### Added\n\n- A new thing.")
        self.assertEqual(self.runner.argvs("gh", "workflow"), [])
        self.assertEqual(self.runner.argvs("gh", "pr", "merge")[0][3:], [PR, "--auto", "--squash"])
        published = self.runner.argvs("gh", "release", "create")[0]
        self.assertEqual((published[3], published[-1]), ("v0.4.0", "### Added\n\n- A new thing."))
        self.assertEqual(self.skill.version, "0.4.0")

    def test_nothing_unreleased_means_nothing_to_do(self):
        releaser = self.releaser(unreleased=None)
        result = releaser.run("2026-06-06", settle=0, wait=600)
        self.assertEqual(result, {"version": "0.3.1", "released": False, "pull_request": "(none)", "tag": "(none)",
                                  "superseded": []})
        self.assertEqual(self.runner.argvs("gh"), [["gh", "release", "view", "v0.3.1"]])

    def test_a_tag_whose_release_failed_is_completed_without_recreating_the_tag(self):
        """The tag was pushed, then creating the GitHub release failed once."""
        releaser = self.releaser(unreleased=None)
        remote_tags = set()
        self.runner.on(self.git + ["ls-remote"], lambda argv, _: Result(0 if argv[-1] in remote_tags else 2))
        self.runner.on(self.git + ["push"], lambda argv, _: remote_tags.add("refs/tags/" + argv[-1]) or Result(0))
        self.runner.on(["gh", "release", "view"], Result(1, "", "release not found"))
        self.runner.on(["gh", "release", "create"], Result(1, "", "HTTP 502"))
        with self.assertRaisesRegex(CommandError, "HTTP 502"):
            releaser.run("2026-06-06", settle=0, wait=600)
        self.assertEqual(remote_tags, {"refs/tags/v0.3.1"})
        self.runner.calls.clear()
        self.runner.on(["gh", "release", "create"], Result(0))
        self.assertEqual(releaser.run("2026-06-07", settle=0, wait=600)["tag"], "v0.3.1")
        git = [argv[3:] for argv in self.runner.argvs(*self.git)]
        self.assertNotIn(["tag", "v0.3.1", "HEAD"], git)
        self.assertNotIn(["push", "origin", "v0.3.1"], git)
        self.assertEqual(len(self.runner.argvs("gh", "release", "create")), 1)

    def test_a_release_merged_while_nobody_waited_is_tagged_on_the_next_run(self):
        releaser = self.releaser(unreleased=None)
        self.runner.on(self.git + ["ls-remote"], Result(2))
        self.runner.on(["gh", "release", "view"], Result(1, "", "release not found"))
        self.assertEqual(releaser.run("2026-06-06", settle=0, wait=600)["tag"], "v0.3.1")
        self.assertIn(["tag", "v0.3.1", "HEAD"], [argv[3:] for argv in self.runner.argvs(*self.git)])
        self.assertEqual(self.runner.argvs("gh", "release", "create")[0][-1], "### Added\n\n- First.")

    def test_a_skill_that_was_never_released_has_nothing_to_tag(self):
        releaser = self.releaser(version="0.0.0", unreleased=None)
        self.assertEqual((releaser.tag(), releaser.propose("2026-06-06")), ("", ""))
        self.assertEqual(self.runner.calls, [])

    def test_settle_waits_for_a_merge_that_is_about_to_land(self):
        releaser = self.releaser(unreleased=None)
        fetches = []

        def fetch(argv, _):
            fetches.append(argv)
            if len(fetches) == 3:
                self.skill.record("Fixed", ["A bug."])
            return Result(0)
        self.runner.on(self.git + ["fetch"], fetch)
        self.assertTrue(releaser.settle(120))
        self.assertEqual((len(fetches), self.clock.slept), (3, [15.0, 15.0]))
        self.skill.changelog.write_text("# Changelog\n")
        self.assertFalse(releaser.settle(30))

    def standing(self, parent, head="base-head", branch="release/v0.4.0"):
        self.runner.on(["gh", "pr", "list"], Result(0, json.dumps([
            {"number": 9, "headRefName": branch, "url": PR}, {"number": 8, "headRefName": "feat/x", "url": "u"}])))
        self.runner.on(self.git + ["rev-parse"],
                       lambda argv, _: Result(0, (parent if argv[-1] == "FETCH_HEAD~1" else head) + "\n"))

    def test_a_release_pull_request_that_is_still_current_is_reused_not_reopened(self):
        """The earlier run timed out waiting for it; this run must not close it and open another."""
        releaser = self.releaser()
        self.standing(parent="base-head")
        resets = []

        def reset(argv, _):
            resets.append(argv)
            if len(resets) == 2:  # the checkout now holds the merged release
                self.skill.release("2026-06-06")
            return Result(0)
        self.runner.on(self.git + ["reset"], reset)
        result = releaser.run("2026-06-06", settle=0, wait=600)
        self.assertEqual((result["pull_request"], result["superseded"], result["released"], result["tag"]),
                         (PR, [], True, "v0.4.0"))
        self.assertEqual(self.runner.argvs("gh", "pr", "create"), [])
        self.assertEqual(self.runner.argvs("gh", "pr", "close"), [])
        git = [argv[3:] for argv in self.runner.argvs(*self.git)]
        self.assertIn(["fetch", "origin", "release/v0.4.0"], git)
        self.assertNotIn(["switch", "-c", "release/v0.4.0"], git)
        self.assertEqual(git[-2:], [["tag", "v0.4.0", "abc123"], ["push", "origin", "v0.4.0"]])

    def test_a_release_pull_request_behind_the_base_is_replaced(self):
        releaser = self.releaser()
        self.standing(parent="an-older-base")
        result = releaser.run("2026-06-06", settle=0, wait=600)
        self.assertEqual(result["superseded"], ["release/v0.4.0"])
        self.assertEqual(self.runner.argvs("gh", "pr", "close"), [["gh", "pr", "close", "9", "--delete-branch"]])
        self.assertEqual(len(self.runner.argvs("gh", "pr", "create")), 1)

    def test_only_a_pull_request_for_this_version_whose_branch_can_be_read_stands(self):
        releaser = self.releaser()
        self.standing(parent="base-head", branch="release/v0.3.2")
        self.assertEqual(releaser.standing("0.4.0"), "")
        self.standing(parent="base-head")
        self.assertEqual(releaser.standing("0.4.0"), PR)
        self.runner.on(self.git + ["fetch", "origin", "release/v0.4.0"], Result(1, "", "gone"))
        self.assertEqual(releaser.standing("0.4.0"), "")
        self.runner.on(self.git + ["fetch", "origin", "release/v0.4.0"], Result(0))
        self.standing(parent="")
        self.assertEqual(releaser.standing("0.4.0"), "")

    def test_stale_release_pull_requests_are_superseded(self):
        releaser = self.releaser()
        self.runner.on(["gh", "pr", "list"], Result(0, json.dumps([
            {"number": 7, "headRefName": "release/v0.3.2"}, {"number": 8, "headRefName": "feat/x"}])))
        self.assertEqual(releaser.run("2026-06-06", settle=0, wait=600)["superseded"], ["release/v0.3.2"])
        self.assertEqual(self.runner.argvs("gh", "pr", "close"), [["gh", "pr", "close", "7", "--delete-branch"]])
        self.runner.on(["gh", "pr", "list"], Result(0, ""))
        self.assertEqual(releaser.supersede(), [])

    def test_waiting_for_the_merge(self):
        releaser = self.releaser()
        states = [{"state": "OPEN"}, {"state": "OPEN"}, {"state": "MERGED", "mergeCommit": {"oid": "fff"}}]
        self.runner.on(["gh", "pr", "view"], lambda argv, _: Result(0, json.dumps(states.pop(0))))
        self.assertEqual(releaser.await_merge(PR, timeout=600), "fff")
        self.assertEqual(self.clock.slept, [20.0, 20.0])
        self.runner.on(["gh", "pr", "view"], Result(0, json.dumps({"state": "CLOSED"})))
        with self.assertRaisesRegex(RuntimeError, "was closed without merging"):
            releaser.await_merge(PR, timeout=600)
        self.runner.on(["gh", "pr", "view"], Result(0, json.dumps({"state": "OPEN"})))
        with self.assertRaisesRegex(RuntimeError, "is not merged yet. If its workflow runs are waiting for approval"):
            releaser.await_merge(PR, timeout=45)

    def test_runs_held_on_the_release_pull_request_are_approved_while_waiting(self):
        """GitHub holds the checks of a pull request the workflow opened; nothing merges until they run."""
        releaser = self.releaser()
        held = ["71\n72\n"]
        states = [{"state": "OPEN", "headRefName": "release/v0.4.0"}, {"state": "MERGED", "mergeCommit": {"oid": "f"}}]
        self.runner.on(["gh", "pr", "view"], lambda argv, _: Result(0, json.dumps(states.pop(0))))
        self.runner.on(["gh", "api", "repos/{owner}/{repo}/actions/runs?branch=release/v0.4.0&status=action_required"],
                       lambda argv, _: Result(0, held.pop() if held else ""))
        self.runner.on(["gh", "api", "-X", "POST", "repos/{owner}/{repo}/actions/runs/72/approve"],
                       Result(1, "", "HTTP 403"))
        self.assertEqual(releaser.await_merge(PR, timeout=600), "f")
        posts = [argv[4] for argv in self.runner.argvs("gh", "api", "-X", "POST")]
        self.assertEqual(posts, ["repos/{owner}/{repo}/actions/runs/71/approve",
                                 "repos/{owner}/{repo}/actions/runs/72/approve"])
        held.append("71\n72\n")
        self.assertEqual(releaser.unblock("release/v0.4.0"), ["71"])
        self.runner.on(["gh", "api", "repos/{owner}/{repo}/actions/runs?branch=release/v0.4.0&status=action_required"],
                       Result(1, "", "HTTP 500"))
        self.assertEqual(releaser.unblock("release/v0.4.0"), [])

    # -- a release pull request that cannot merge as it stands ends the wait --

    COMPARE = ["gh", "api", "repos/{owner}/{repo}/compare/main...release/v0.4.0"]
    OPEN = {"state": "OPEN", "headRefName": "release/v0.4.0"}
    MERGED = {"state": "MERGED", "mergeCommit": {"oid": "abc123"}}

    def views(self, *states):
        """The pull request as each look at it finds it; the last state stays."""
        left = list(states)
        self.runner.on(["gh", "pr", "view"],
                       lambda argv, _: Result(0, json.dumps(left.pop(0) if len(left) > 1 else left[0])))

    def checks(self, *found):
        """Required checks as `gh pr checks --required --json` lists them: (name, state[, startedAt])."""
        listing = [dict(zip(("name", "state", "startedAt"), check), workflow="CI", event="pull_request")
                   for check in found]
        self.runner.on(["gh", "pr", "checks"], Result(0, json.dumps(listing)))

    def waiting(self):
        """A releaser whose every case starts over: the base as it was, an open pull request, nothing known."""
        releaser = self.releaser()
        base = {path: path.read_text() for path in (self.skill.manifest, self.skill.changelog)}

        def again():
            for path, text in base.items():
                path.write_text(text)
            self.runner.calls.clear()
            self.views(self.OPEN)
            self.runner.on(self.COMPARE, Result(0, ""))
            self.runner.on(["gh", "pr", "checks"], Result(0, ""))
            return releaser
        return again

    def merges_on_reset(self, nth):
        """The checkout holds the merged release from its ``nth`` reset to the base on."""
        resets = []

        def reset(argv, _):
            resets.append(argv)
            if len(resets) == nth:
                self.skill.release("2026-06-06")
            return Result(0)
        self.runner.on(self.git + ["reset"], reset)

    def published(self):
        """Every tag, GitHub release and pull request closing the run made."""
        git = [argv[3:] for argv in self.runner.argvs(*self.git)]
        return ([argv for argv in git if argv[0] == "tag" or argv[:2] == ["push", "origin"]],
                self.runner.argvs("gh", "release", "create"), self.runner.argvs("gh", "pr", "close"))

    def test_a_current_release_pull_request_whose_checks_pass_or_are_pending_is_waited_for_and_reused(self):
        releaser = self.releaser()
        self.standing(parent="base-head")
        self.views(self.OPEN, self.OPEN, self.MERGED)
        self.runner.on(self.COMPARE, Result(0, "0\n"))
        self.checks(("test (ubuntu-latest, python 3.9)", "SUCCESS"), ("test (macos-latest, python 3.9)", "IN_PROGRESS"),
                    ("test (ubuntu-latest, python 3.13)", "QUEUED"), ("body follows the template", "SKIPPED"))
        self.merges_on_reset(2)
        result = releaser.run("2026-06-06", settle=0, wait=600)
        self.assertEqual(result, {"version": "0.4.0", "released": True, "pull_request": PR, "tag": "v0.4.0",
                                  "superseded": []})
        self.assertEqual(self.clock.slept, [20.0, 20.0])
        self.assertEqual((self.runner.argvs("gh", "pr", "create"), self.runner.argvs("gh", "pr", "close")), ([], []))
        self.assertEqual(self.published()[0], [["tag", "v0.4.0", "abc123"], ["push", "origin", "v0.4.0"]])

    def test_an_outdated_release_pull_request_ends_the_wait_and_the_next_run_supersedes_it(self):
        """2026-12-03: run 47054239092 waited for pull request 46 while main moved from 733ca9e to
        17659be, and held the workflow's concurrency group until it was cancelled by hand."""
        releaser = self.releaser()
        base = {path: path.read_text() for path in (self.skill.manifest, self.skill.changelog)}
        self.runner.on(self.git + ["reset"],  # the checkout returns to the base, where nothing was stamped
                       lambda argv, _: [path.write_text(text) for path, text in base.items()] and Result(0))
        self.views(self.OPEN)
        behind = ["0\n", "1\n"]
        self.runner.on(self.COMPARE, lambda argv, _: Result(0, behind.pop(0)))
        result = releaser.run("2026-06-06", settle=0, wait=900)
        self.assertEqual(result, {
            "version": "0.3.1", "released": False, "pull_request": PR, "tag": "(none)", "superseded": [],
            "stopped": PR + " is outdated: main moved on after it was proposed. The next run of the "
                            "release workflow supersedes it."})
        self.assertEqual(self.clock.slept, [20.0])  # one interval after the base moved, not the 900 seconds
        self.assertEqual(self.published(), ([], [], []))
        # the following run finds it on a stale base, closes it and releases from the base as it is now
        self.runner.calls.clear()
        self.standing(parent="an-older-base")
        self.views(self.MERGED)
        self.merges_on_reset(2)
        result = releaser.run("2026-06-06", settle=0, wait=900)
        self.assertEqual((result["superseded"], result["released"], result["tag"]), (["release/v0.4.0"], True, "v0.4.0"))
        self.assertEqual(self.runner.argvs("gh", "pr", "close"), [["gh", "pr", "close", "9", "--delete-branch"]])
        self.assertEqual(len(self.runner.argvs("gh", "pr", "create")), 1)

    def test_the_base_is_read_on_the_remote_and_a_merge_of_its_own_is_not_taken_for_a_moved_base(self):
        releaser = self.releaser()
        self.views(self.OPEN)
        self.runner.on(self.COMPARE, Result(0, "1\n"))
        with self.assertRaisesRegex(Outdated, "is outdated: main moved on after it was proposed"):
            releaser.await_merge(PR, timeout=900)
        self.assertEqual(self.clock.slept, [])
        # asked of the remote, base branch against release branch: the checkout's HEAD is frozen at the run's start
        self.assertEqual(self.runner.argvs("gh", "api")[-1][2:], [self.COMPARE[2], "--jq", ".behind_by"])
        self.assertEqual(self.runner.argvs(*self.git), [])
        # squash-merged between two looks: the base is ahead by the release itself
        self.views(self.OPEN, self.MERGED)
        self.assertEqual(releaser.await_merge(PR, timeout=900), "abc123")

    def test_an_unknown_state_is_not_a_reason_to_stop_waiting(self):
        """An error, an answer that cannot be read and a check that is not reported prove nothing."""
        unknown = {
            "the comparison fails": (self.COMPARE, Result(1, "", "HTTP 502")),
            "the release branch is gone": (self.COMPARE, Result(1, "", "HTTP 404: Not Found")),
            "the comparison is unreadable": (self.COMPARE, Result(0, "null\n")),
            "the checks cannot be listed": (["gh", "pr", "checks"], Result(1, "", "HTTP 503")),
            "no check is reported yet": (["gh", "pr", "checks"],
                                         Result(1, "", "no required checks reported on the 'release/v0.4.0' branch")),
            "the checks are unreadable": (["gh", "pr", "checks"], Result(0, "<html>")),
            "no required check is listed": (["gh", "pr", "checks"], Result(0, "[]")),
            "the checks are not a list": (["gh", "pr", "checks"], Result(0, '{"name": "test", "state": "FAILURE"}')),
            "the checks are null": (["gh", "pr", "checks"], Result(0, "null")),
            "a check is not an object": (["gh", "pr", "checks"], Result(0, '["FAILURE", null, 7, {"name": "test"}]')),
        }
        again = self.waiting()
        for case, (prefix, answer) in unknown.items():
            with self.subTest(case):
                releaser = again()
                self.runner.on(prefix, answer)
                with self.assertRaisesRegex(RuntimeError, "is not merged yet. If its workflow runs are waiting"):
                    releaser.await_merge(PR, timeout=45)
                self.assertEqual(self.clock.slept[-3:], [20.0, 20.0, 20.0])

    def test_only_a_check_that_ended_in_failure_ends_the_wait(self):
        again = self.waiting()
        for state in ("PENDING", "QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED", "EXPECTED", "ACTION_REQUIRED",
                      "CANCELLED", "STALE", "SKIPPED", "NEUTRAL", "SUCCESS"):
            with self.subTest(state):
                releaser = again()
                self.views(self.OPEN, self.OPEN, self.MERGED)
                self.checks(("lint", "SUCCESS"), ("test", state))
                self.assertEqual(releaser.failed(PR), [])
                self.assertEqual(releaser.await_merge(PR, timeout=900), "abc123")
        for state in ("FAILURE", "ERROR", "TIMED_OUT", "STARTUP_FAILURE"):
            with self.subTest(state):
                releaser = again()
                self.checks(("lint", "SUCCESS"), ("test (b)", state), ("test (a)", state), ("docs", "IN_PROGRESS"))
                slept = len(self.clock.slept)
                with self.assertRaisesRegex(RuntimeError, r"cannot merge as it stands: required checks ended in "
                                                          r"failure \(test \(a\), test \(b\)\)\. Nothing was tagged"):
                    releaser.await_merge(PR, timeout=900)
                self.assertEqual(len(self.clock.slept), slept)

    def test_held_runs_are_approved_before_a_failed_check_ends_the_wait(self):
        releaser = self.releaser()
        self.views(self.OPEN)
        self.checks(("test", "FAILURE"))
        self.runner.on(["gh", "api", "repos/{owner}/{repo}/actions/runs?branch=release/v0.4.0&status=action_required"],
                       Result(0, "71\n"))
        with self.assertRaisesRegex(RuntimeError, "cannot merge as it stands"):
            releaser.await_merge(PR, timeout=900)
        self.assertEqual([argv[4] for argv in self.runner.argvs("gh", "api", "-X", "POST")],
                         ["repos/{owner}/{repo}/actions/runs/71/approve"])

    def test_a_failed_attempt_that_ran_again_is_not_a_failure(self):
        """`gh pr checks --json` lists a check once, as its latest attempt.  Observed on astral-sh/uv
        pull request 23471 (head 786c3a9): 430 check runs over two attempts, 215 entries listed, and
        for `test-integration / deadsnakes python3.9 on ubuntu` (check run 143577903814 failed, its
        re-run 143594886450 passed) one entry, SUCCESS.  So the answer is taken as it is, and a
        re-run that has not started yet (gh prints its start as year 1) is not outranked by the
        attempt it replaces."""
        again = self.waiting()
        for state, started in (("QUEUED", "0001-01-01T00:00:00Z"), ("IN_PROGRESS", "2026-12-03T06:52:00Z"),
                               ("SUCCESS", "2026-12-03T06:52:00Z")):
            with self.subTest(state):
                releaser = again()
                self.views(self.OPEN, self.OPEN, self.MERGED)
                self.checks(("lint", "SUCCESS", "2026-12-03T06:40:15Z"), ("test", state, started))
                self.assertEqual(releaser.failed(PR), [])
                self.assertEqual(releaser.await_merge(PR, timeout=900), "abc123")
        releaser = again()  # the re-run failed too: that is the check as it stands
        self.checks(("test", "FAILURE", "2026-12-03T06:52:00Z"))
        with self.assertRaisesRegex(RuntimeError, r"required checks ended in failure \(test\)"):
            releaser.await_merge(PR, timeout=900)

    def test_a_failed_check_the_merge_does_not_require_is_not_a_failure(self):
        """Only required checks are asked for, so an optional one that failed is never in the answer."""
        releaser = self.releaser()
        every = [{"name": "test", "state": "SUCCESS", "required": True},
                 {"name": "optional link check", "state": "FAILURE", "required": False}]
        self.runner.on(["gh", "pr", "checks"], lambda argv, _: Result(0, json.dumps(
            [check for check in every if check["required"] or "--required" not in argv])))
        self.views(self.OPEN, self.MERGED)
        self.assertEqual(releaser.failed(PR), [])
        self.assertEqual(releaser.await_merge(PR, timeout=900), "abc123")
        self.assertEqual(self.runner.argvs("gh", "pr", "checks")[0],
                         ["gh", "pr", "checks", PR, "--required", "--json", "name,state"])

    def test_a_state_that_cannot_be_read_is_said_once_in_the_runs_output(self):
        """Unknown keeps the wait, so a token that is refused would never show: the log has to say it."""
        refused = "GraphQL: Resource not accessible by integration (repository.pullRequest.statusCheckRollup)"
        again = self.waiting()
        again()
        answers = [Result(1, "", "no required checks reported on the 'release/v0.4.0' branch\n")]
        self.runner.on(["gh", "pr", "checks"], lambda argv, _: answers.pop() if answers else Result(1, "", refused))
        self.runner.on(self.COMPARE, Result(1, "", "gh: Not Found (HTTP 404)\n"))
        propose = ("release", "--propose", "--settle", "0", "--wait", "60")
        code, out = self.run_cli(*propose, skill_root=self.skill.root)
        self.assertEqual(len(self.runner.argvs("gh", "pr", "checks")), 4)  # four looks, each reason said once
        self.assertEqual([line for line in out.splitlines() if line.startswith("note: ")], [
            "note: could not read whether main moved on since release/v0.4.0 was proposed (exit 1): "
            "gh: Not Found (HTTP 404). Taken as unknown: the wait goes on.",
            "note: could not read the required checks of %s (exit 1): no required checks reported on the "
            "'release/v0.4.0' branch. Taken as unknown: the wait goes on." % PR,
            "note: could not read the required checks of %s (exit 1): %s. Taken as unknown: the wait goes on."
            % (PR, refused)])
        self.assertEqual(code, 2)
        self.assertIn("is not merged yet", out.splitlines()[-1])
        # an answer that exits well and cannot be read is said too; as JSON, the result stays alone on the output
        again()
        self.runner.on(["gh", "pr", "checks"], Result(0, "<html>"))
        self.runner.on(self.COMPARE, Result(0, ""))
        log = io.StringIO()
        with contextlib.redirect_stderr(log):
            code, out = self.run_cli("--json", *propose, skill_root=self.skill.root)
        self.assertEqual((code, list(json.loads(out))), (2, ["error"]))
        self.assertEqual(log.getvalue().splitlines(), [
            "note: could not read whether main moved on since release/v0.4.0 was proposed (exit 0): "
            "an empty answer. Taken as unknown: the wait goes on.",
            "note: could not read the required checks of %s (exit 0): <html>. Taken as unknown: the wait goes on."
            % PR])
        # every state read: nothing to say
        again()
        self.views(self.OPEN, self.MERGED)
        self.runner.on(["gh", "pr", "checks"], Result(0, "[]"))
        self.runner.on(self.COMPARE, Result(0, "0\n"))
        code, out = self.run_cli(*propose, skill_root=self.skill.root)
        self.assertEqual((code, "note: " in out, "released: True" in out), (0, False, True))

    def test_the_workflows_token_may_read_what_the_wait_asks(self):
        """The workflow names its token's permissions, so one it does not name is none: the checks
        query would be refused, read as unknown, and a failed check would never end the wait."""
        releaser = self.releaser()
        releaser.failed(PR)
        releaser.outdated("release/v0.4.0")
        self.assertEqual(self.runner.argvs("gh")[-2:], [  # check runs and statuses; repository contents
            ["gh", "pr", "checks", PR, "--required", "--json", "name,state"],
            ["gh", "api", "repos/{owner}/{repo}/compare/main...release/v0.4.0", "--jq", ".behind_by"]])
        workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        block = re.search(r"\npermissions:\n((?:  .+\n)+)", workflow).group(1)
        granted = dict(line.strip().split(": ") for line in block.splitlines() if not line.strip().startswith("#"))
        self.assertEqual(granted, {"contents": "write", "pull-requests": "write", "actions": "write",
                                   "checks": "read", "statuses": "read"})

    def test_a_release_that_did_not_merge_is_neither_tagged_nor_published_nor_reported_released(self):
        stops = {"outdated": lambda: self.runner.on(self.COMPARE, Result(0, "2\n")),
                 "failed": lambda: self.checks(("test", "FAILURE")),
                 "closed": lambda: self.views({"state": "CLOSED"}),
                 "timed out": lambda: None}
        again = self.waiting()
        for case, arrange in stops.items():
            with self.subTest(case):
                again()
                arrange()
                code, out = self.run_cli("release", "--propose", "--settle", "0", "--wait", "60",
                                         skill_root=self.skill.root)
                self.assertEqual(self.published(), ([], [], []))
                self.assertNotIn("released: True", out)
                self.assertNotIn("tag: v", out)
                if case == "outdated":  # nothing went wrong: the run ends well and says what it left to the next one
                    self.assertEqual(code, 0)
                    self.assertIn("released: False\n", out)
                    self.assertIn("stopped: %s is outdated" % PR, out)
                else:
                    self.assertEqual(code, 2)
                    self.assertIn("error: ", out)

    def test_the_workflow_also_starts_when_auto_merge_completes_and_not_for_its_own_release(self):
        """Pull request 44 waited for review as a draft: CI had ended, marking it ready started
        Auto-merge and no CI run, the merge followed five seconds after Auto-merge ended, and
        no release ran.  `workflow_run` finds a workflow by its `name:`, so the names listed
        are checked against the workflow files: a rename would silently stop the trigger."""
        workflows = ROOT / ".github" / "workflows"
        texts = {path.name: path.read_text(encoding="utf-8") for path in workflows.glob("*.yml")}
        names = {name: re.search(r"(?m)^name: (.+)$", text).group(1) for name, text in texts.items()}
        release = texts["release.yml"]
        listened = re.search(r"\n  workflow_run:\n    workflows: \[(.+)\]\n    types: \[completed\]\n", release)
        self.assertEqual(listened.group(1).split(", "), [names["ci.yml"], names["auto-merge.yml"]])
        condition = " ".join(re.search(r"\n    if: >-\n((?:      .+\n)+)", release).group(1).split())
        self.assertEqual(condition, (
            "${{ github.event_name != 'workflow_run' || (github.event.workflow_run.conclusion == 'success' && "
            "!(github.event.workflow_run.name == '%s' && startsWith(github.event.workflow_run.head_branch, '%s'))) }}"
            % (names["auto-merge.yml"], BRANCH_PREFIX)))
        # the merge lands seconds after Auto-merge ends, so such a run settles as one after CI does
        self.assertIn("SETTLE: ${{ github.event_name == 'workflow_run' && "
                      "github.event.workflow_run.event == 'pull_request' && '120' || '0' }}", release)

    def test_a_refused_pull_request_fails_the_run_loudly(self):
        releaser = self.releaser()
        self.runner.on(["gh", "pr", "create"], Result(1, "", "GitHub Actions is not permitted to create pull requests"))
        with self.assertRaisesRegex(CommandError, "not permitted to create pull requests"):
            releaser.run("2026-06-06", settle=0, wait=600)
