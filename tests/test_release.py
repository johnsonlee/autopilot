import json
import re

from tests.support import ROOT, Case
from tests.test_compounding import make_skill

from autopilot.release import BRANCH_PREFIX, Releaser
from autopilot.runner import CommandError, Result

PR = "https://github.com/o/autopilot/pull/12"


class ReleaserTest(Case):
    def releaser(self, version="0.3.1", unreleased=("Added", "A new thing.")):
        self.skill = make_skill(self.root, version)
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
