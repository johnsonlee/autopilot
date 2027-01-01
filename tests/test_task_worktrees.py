"""Isolated task deletion checks against local Git origins and linked checkouts."""
import os
import subprocess
from unittest import mock

from .support import Case, Task
from autopilot.git_storage import GitProof
from autopilot.storage import MAX_BYTES, Busy, Preserve, lease
from autopilot.task_deletion import TaskDeletion
from autopilot.task_worktrees import task_worktrees


class TaskWorktreeTest(Case):
    def setUp(self):
        super().setUp()
        self.task = Task.create(self.home, "Review", self.clock(), "release")
        self.repos = self.task.data["repos"]

    def record(self, name="source", directory=None):
        path = self.home.worktree(self.task.id, directory or name)
        self.repos.append(dict(path=str(path), branch="review", slug="local/" + name))
        return path

    def git(self, cwd, *args):
        return subprocess.run(["git", "-c", "user.name=Tester", "-c", "user.email=test@example.invalid",
                               *map(str, args)], cwd=cwd, env=self.env, capture_output=True,
                              text=True, check=True, timeout=12).stdout

    def checkout(self, name="source", directory=None):
        path = self.record(name, directory)
        source = self.root / name
        clone = self.home.repository("local", name)
        self.git(self.root, "init", "-b", "main", source)
        (source / "tracked").write_text("published")
        (source / ".gitignore").write_text("ignored\n")
        self.git(source, "add", ".")
        self.git(source, "commit", "-m", "Initial")
        self.git(self.root, "clone", "--no-hardlinks", source, clone)
        self.git(clone, "worktree", "add", "-b", "review", path)
        return path

    def remove(self, *, discard_local=None):
        with lease(self.home, "launch:" + self.task.id, exclusive=True, blocking=False), \
                lease(self.home, "retro-membership", exclusive=True, blocking=False):
            return task_worktrees(self.home, self.task, remove=True, discard_local=discard_local)

    def test_preview_does_not_probe_git_or_create_paths(self):
        with mock.patch.object(GitProof, "remove_worktree") as remove:
            self.assertEqual(self.remove(), [])
            missing = self.record("absent")
            self.assertEqual(self.remove()[0]["state"], "missing")
            checkout = self.record()
            checkout.mkdir(parents=True)
            with mock.patch("autopilot.task_worktrees.lease") as lock:
                rows = task_worktrees(self.home, self.task)
                lock.assert_not_called()
            self.assertEqual([(r["path"], r["state"]) for r in rows],
                             [(str(missing), "missing"), (str(checkout), "ready")])
            remove.assert_not_called()
            self.assertFalse(missing.exists())
            self.assertTrue(checkout.exists())

    def test_local_check_is_opt_in_and_never_fetches_or_removes(self):
        checkout = self.checkout()
        self.git(checkout, "fetch", "origin", "main")
        private = checkout / "private.env"
        private.write_text("keep me")
        (checkout / "ignored").write_text("cache")
        with mock.patch.object(GitProof, "published") as remote, \
                mock.patch.object(GitProof, "remove_worktree") as remove, \
                mock.patch("autopilot.task_worktrees.lease") as lock:
            self.assertEqual(task_worktrees(self.home, self.task)[0]["state"], "ready")
            row, = task_worktrees(self.home, self.task, check=True)
            self.assertEqual(row["state"], "ready")
            self.assertEqual(row["discard"], ["ignored", "untracked"])
            self.assertNotIn(private.name, str(row))
            self.assertEqual(private.read_text(), "keep me")
            remote.assert_not_called()
            remove.assert_not_called()
            lock.assert_not_called()
        private.unlink()
        (checkout / "ignored").unlink()
        self.assertEqual(task_worktrees(self.home, self.task, check=True)[0]["state"], "ready")
        private.write_text("appeared after local check")
        with self.assertRaisesRegex(ValueError, "untracked"):
            self.remove()
        self.assertTrue(private.exists())

    def test_local_check_requires_idle_owned_checkout_and_hides_probe_errors(self):
        checkout = self.checkout()
        with mock.patch("autopilot.task_worktrees.require_unused", side_effect=Busy("open file")), \
                mock.patch.object(GitProof, "inspect_worktree") as inspect:
            row, = task_worktrees(self.home, self.task, check=True)
            self.assertEqual(row["reason"], "open file")
            inspect.assert_not_called()
        self.repos[0]["branch"] = "other"
        self.assertIn("recorded task branch", task_worktrees(self.home, self.task, check=True)[0]["reason"])
        with mock.patch.object(GitProof, "inspect_worktree", side_effect=OSError("sensitive details")):
            row, = task_worktrees(self.home, self.task, check=True)
            self.assertEqual(row["reason"], "Cannot verify local Git data")
            self.assertTrue(checkout.exists())

    def test_refuses_malformed_unmanaged_and_ambiguous_paths(self):
        checkout = self.record()
        original = self.repos[0]
        checkout.parent.mkdir(parents=True)
        with mock.patch.object(GitProof, "remove_worktree") as remove:
            for record in [None, {}, dict(original, path=str(self.root)), dict(original, branch=""),
                           dict(original, slug="../source"), dict(original, path=str(checkout) + "/")]:
                with self.subTest(record=record):
                    self.repos[:] = [record]
                    self.assertEqual(task_worktrees(self.home, self.task)[0]["state"], "blocked")
                    with self.assertRaisesRegex(ValueError, "cleanup blocked"):
                        self.remove()
            self.repos[:] = [original]
            checkout.symlink_to(self.root)
            with self.assertRaisesRegex(ValueError, "symbolic link"):
                self.remove()
            checkout.unlink()
            checkout.touch()
            with self.assertRaisesRegex(ValueError, "not a directory"):
                self.remove()
            checkout.unlink()
            checkout.mkdir()
            self.repos.append(original.copy())
            with self.assertRaisesRegex(ValueError, "duplicate"):
                self.remove()
            self.task.data["repos"] = None
            with self.assertRaisesRegex(ValueError, "invalid task repository list"):
                self.remove()
            remove.assert_not_called()

    def test_open_task_after_worker_exit_preserves_its_branch_and_shared_clone(self):
        checkout = self.checkout(directory="local--source")
        clone = self.home.repository("local", "source")
        revision = self.git(checkout, "rev-parse", "HEAD")
        self.assertEqual(self.remove()[0]["state"], "removed")
        self.assertFalse(checkout.exists())
        self.assertFalse(checkout.parent.exists())
        self.assertEqual(self.git(clone, "rev-parse", "review"), revision)
        self.assertEqual(self.remove()[0]["state"], "missing")
        self.assertEqual(self.task.data["status"], "open")

    def test_one_id_removes_only_reviewed_worktrees_and_leaves_unregistered_siblings(self):
        first, second = self.checkout(), self.checkout("other")
        sibling = first.parent / "notes"
        sibling.write_text("keep")
        (second / "ignored").write_text("temporary")
        self.task.save()
        service = TaskDeletion(self.home, self.runner, self.clock)
        rows = service.preview(self.task.id, check=True)["worktrees"]
        self.assertEqual(rows[1]["discard"], ["ignored"])
        self.assertNotIn("discard", rows[0])
        with self.assertRaisesRegex(ValueError, "exact task ID"):
            service.confirm(self.task.id, "wrong", worktrees=rows)
        for stale in [[], rows[:1], rows[::-1], [dict(rows[0], path=str(sibling)), rows[1]]]:
            with self.assertRaisesRegex(ValueError, "Worktrees changed"):
                service.confirm(self.task.id, self.task.id, worktrees=stale)
        self.assertTrue(first.exists() and second.exists())
        result = service.confirm(self.task.id, self.task.id, worktrees=rows)
        self.assertEqual([row["state"] for row in result["worktrees"]], ["removed", "removed"])
        self.assertFalse(first.exists() or second.exists() or self.task.dir.exists())
        self.assertEqual(sibling.read_text(), "keep")

    def test_changed_ignored_files_or_new_edits_require_fresh_review(self):
        first, second = self.checkout(), self.checkout("other")
        (first / "ignored").write_text("before")
        self.task.save()
        service = TaskDeletion(self.home, self.runner, self.clock)
        rows = service.preview(self.task.id, check=True)["worktrees"]
        (first / "ignored").write_text("after")
        with self.assertRaisesRegex(ValueError, "Worktrees changed"):
            service.confirm(self.task.id, self.task.id, worktrees=rows)
        rows = service.preview(self.task.id, check=True)["worktrees"]
        (second / "local").write_text("preserve")
        with self.assertRaisesRegex(ValueError, "Worktrees changed"):
            service.confirm(self.task.id, self.task.id, worktrees=rows)
        self.assertEqual((first / "ignored").read_text(), "after")
        self.assertEqual((second / "local").read_text(), "preserve")
        self.assertTrue(self.task.dir.exists())

    def test_closed_task_preflights_all_repositories_before_removing_any(self):
        first = self.checkout()
        second = self.checkout("other")
        self.task.close("partial", self.clock())
        self.task.save()
        (second / "ignored").write_text("Keep me")
        with self.assertRaisesRegex(ValueError, "local files"):
            self.remove()
        self.assertTrue(first.exists())
        self.assertEqual((second / "ignored").read_text(), "Keep me")
        (second / "ignored").unlink()
        self.assertEqual([r["state"] for r in self.remove()], ["removed", "removed"])
        self.assertFalse(first.exists() or second.exists())

    def test_confirmed_discard_removes_all_local_changes_and_only_forces_dirty_checkout(self):
        checkout = self.checkout()
        clean = self.checkout("clean")
        self.task.close("partial", self.clock())
        self.task.save()
        service = TaskDeletion(self.home, self.runner, self.clock)
        (checkout / "tracked").write_text("staged")
        self.git(checkout, "add", "tracked")
        (checkout / "tracked").write_text("unstaged")
        (checkout / "private.env").write_text("private")
        (checkout / "ignored").write_text("build output")
        dirty, other = service.preview(self.task.id, check=True)["worktrees"]
        self.assertEqual(dirty["discard"], ["ignored", "tracked changes", "untracked"])
        self.assertNotIn("private.env", str(dirty))
        self.assertNotIn("discard", other)
        with self.assertRaisesRegex(ValueError, "exact task ID"):
            service.confirm(self.task.id, "wrong", True, discard_local=True)
        with self.assertRaisesRegex(ValueError, "local files"):
            service.confirm(self.task.id, self.task.id, True)
        self.assertTrue(self.task.dir.exists() and clean.exists())
        self.assertEqual((checkout / "tracked").read_text(), "unstaged")
        self.assertEqual(self.git(checkout, "show", ":tracked"), "staged")
        self.assertEqual((checkout / "private.env").read_text(), "private")
        self.assertEqual((checkout / "ignored").read_text(), "build output")
        with mock.patch.object(GitProof, "git", autospec=True, side_effect=GitProof.git) as git:
            result = service.confirm(self.task.id, self.task.id, True, discard_local=True)
        commands = [call.args[1:] for call in git.call_args_list if call.args[1:3] == ("worktree", "remove")]
        self.assertEqual(commands, [("worktree", "remove", "--force", "--", str(checkout)),
                                    ("worktree", "remove", "--", str(clean))])
        self.assertEqual([r["state"] for r in result["worktrees"]], ["removed", "removed"])
        self.assertNotIn("backup", str(result["worktrees"]))
        self.assertFalse((self.home.data / "worktree-backups").exists())
        self.assertFalse(checkout.exists() or clean.exists() or self.task.dir.exists())
        clone = self.home.repository("local", "source")
        self.assertEqual(self.git(clone, "show", "review:tracked"), "published")

    def test_reviewed_removal_keeps_all_unpushed_commits_and_external_link_targets(self):
        checkout = self.checkout()
        clone = self.home.repository("local", "source")
        for i in range(3):
            (checkout / "tracked").write_text(str(i))
            self.git(checkout, "commit", "-am", "Local " + str(i))
        tip = self.git(checkout, "rev-parse", "HEAD")
        external = self.root / "python"
        external.write_text("outside")
        binaries = checkout / "ignored" / "bin"
        binaries.mkdir(parents=True)
        for name in ("python", "python3", "python3.15"):
            (binaries / name).symlink_to(external)
        self.task.close("partial", self.clock())
        self.task.save()
        service = TaskDeletion(self.home, self.runner, self.clock)
        row, = service.preview(self.task.id, check=True)["worktrees"]
        self.assertEqual(row["discard"], ["ignored"])
        with self.assertRaisesRegex(ValueError, "Reload the Console"):
            service.confirm(self.task.id, self.task.id, True)
        with self.assertRaisesRegex(ValueError, "local files"):
            service.confirm(self.task.id, self.task.id, True, discard_local=False)
        self.assertTrue((binaries / "python").is_symlink())
        service.confirm(self.task.id, self.task.id, True, discard_local=True)
        self.assertFalse(checkout.exists() or self.task.dir.exists())
        self.assertEqual(external.read_text(), "outside")
        self.assertEqual(self.git(clone, "rev-parse", "refs/heads/review"), tip)
        self.assertEqual(self.git(clone, "rev-list", "--count", "main..review").strip(), "3")
        self.assertEqual(self.git(clone, "show", "review:tracked"), "2")
        with self.assertRaisesRegex(Preserve, "local-only or changed ref"):
            GitProof(clone).verify_clone()

    def test_reviewed_clean_checkout_keeps_unpushed_tip_without_discard(self):
        checkout = self.checkout()
        (checkout / "link").symlink_to("tracked")
        self.git(checkout, "add", "link")
        self.git(checkout, "commit", "-m", "Local link")
        tip = self.git(checkout, "rev-parse", "HEAD")
        self.assertNotIn("discard", task_worktrees(self.home, self.task, check=True)[0])
        self.assertEqual(self.remove(discard_local=False)[0]["state"], "removed")
        clone = self.home.repository("local", "source")
        self.assertEqual(self.git(clone, "rev-parse", "review"), tip)

    def test_moving_recorded_branch_during_proof_prevents_removal(self):
        checkout = self.checkout()
        self.git(checkout, "commit", "--allow-empty", "-m", "Local")
        published = GitProof.published

        def move(proof):
            result = published(proof)
            self.git(checkout, "reset", "--hard", "HEAD~")
            return result

        with mock.patch.object(GitProof, "published", move), self.assertRaisesRegex(ValueError, "branch tip changed"):
            self.remove(discard_local=True)
        self.assertTrue(checkout.exists())

    def test_discard_unlinks_large_ignored_trees_without_following_external_links(self):
        checkout = self.checkout()
        ignored = checkout / "ignored"
        ignored.mkdir()
        with (ignored / "large").open("wb") as sparse:
            sparse.truncate(MAX_BYTES + 1)
        with self.assertRaisesRegex(ValueError, "byte size"):
            self.remove()
        outside = self.root / "separate"
        outside.mkdir()
        secret = outside / ".git"
        secret.write_text("private")
        (ignored / "link").symlink_to(outside, target_is_directory=True)
        os.link(secret, ignored / "hardlink")
        row, = task_worktrees(self.home, self.task, check=True)
        self.assertEqual(row["state"], "ready")
        self.assertEqual(row["discard"], ["ignored"])
        self.assertEqual(secret.stat().st_nlink, 2)
        with mock.patch("autopilot.storage.MAX_CHECKOUT_PATHS", 1), self.assertRaisesRegex(ValueError, "budget"):
            self.remove(discard_local=True)
        self.assertEqual(self.remove(discard_local=True)[0]["state"], "removed")
        self.assertFalse(checkout.exists())
        self.assertEqual(secret.read_text(), "private")
        self.assertEqual(secret.stat().st_nlink, 1)

    def test_discard_refuses_nested_git_directory_or_gitfile_in_ignored_output(self):
        checkout = self.checkout()
        ignored = checkout / "ignored"
        ignored.mkdir()
        for name in (".git", ".GiT"):
            with self.subTest(name=name):
                nested = ignored / name
                if name == ".git":
                    nested.mkdir()
                else:
                    nested.write_text("private")
                row, = task_worktrees(self.home, self.task, check=True)
                self.assertEqual(row["state"], "blocked")
                self.assertNotIn("discard", row)
                with self.assertRaisesRegex(ValueError, "nested Git"):
                    self.remove(discard_local=True)
                self.assertTrue(nested.exists())
                if nested.is_dir():
                    nested.rmdir()
                else:
                    nested.unlink()

    def test_discard_still_preserves_special_files(self):
        checkout = self.checkout()
        pipe = checkout / "ignored"
        os.mkfifo(pipe)
        with self.assertRaisesRegex(ValueError, "special file"):
            self.remove(discard_local=True)
        self.assertTrue(pipe.is_fifo())

    def test_discard_preflights_all_checkouts_and_preserves_hidden_or_unpublished_work(self):
        first, second = self.checkout(), self.checkout("other")
        (first / "ignored").write_text("keep")
        (second / "ignored").write_text("also keep")
        self.git(second, "update-index", "--skip-worktree", "tracked")
        with self.assertRaisesRegex(ValueError, "hidden index"):
            self.remove(discard_local=True)
        self.git(second, "update-index", "--no-skip-worktree", "tracked")
        self.git(second, "commit", "--allow-empty", "-m", "unpublished")
        self.git(second, "reset", "--hard", "HEAD~")  # only the private reflog remembers this commit
        with self.assertRaisesRegex(ValueError, "unpublished"):
            self.remove(discard_local=True)
        self.assertEqual((first / "ignored").read_text(), "keep")
        self.assertEqual((second / "ignored").read_text(), "also keep")

    def test_discard_rechecks_status_and_inventory_at_removal(self):
        checkout = self.checkout()
        ignored = checkout / "ignored"
        ignored.mkdir()
        output = ignored / "build"
        output.write_text("old")
        new = checkout / "private"

        published = GitProof.published

        def change_during_publication(proof):
            result = published(proof)
            if not new.exists():
                new.write_text("new file")
            else:
                # Same status, path, byte count and allocation, but different inode and contents.
                replacement = self.root / "replacement"
                replacement.write_text("new")
                replacement.replace(output)
            return result

        with mock.patch.object(GitProof, "published", change_during_publication):
            with self.assertRaisesRegex(ValueError, "status"):
                self.remove(discard_local=True)
            self.assertEqual(new.read_text(), "new file")
            with self.assertRaisesRegex(ValueError, "files changed"):
                self.remove(discard_local=True)
            self.assertEqual(output.read_text(), "new")

    def test_linked_removal_preserves_shared_project_state_without_relaxing_clone_proof(self):
        checkout = self.checkout()
        clone = self.home.repository("local", "source")
        shared = clone / ".git"
        project = shared / "project-baselines"
        project.mkdir()
        (project / "data").write_text("keep")
        self.git(clone, "update-server-info")
        advertisement = shared / "info" / "refs"
        before = advertisement.read_bytes()
        with self.assertRaisesRegex(Preserve, "unrecognized Git metadata"):
            GitProof(clone).layout()
        for blocker in (shared / "shallow", shared / "info" / "grafts", shared / "hooks" / "custom",
                        shared / "objects" / "info" / "alternates"):
            blocker.touch()
            with self.assertRaises(Preserve):
                GitProof(clone).layout(linked=True)
            blocker.unlink()
        link = shared / "project-link"
        link.symlink_to(project)
        with self.assertRaisesRegex(Preserve, "unrecognized Git metadata"):
            GitProof(clone).layout(linked=True)
        link.unlink()
        advertisement.unlink()
        advertisement.symlink_to(project / "data")
        with self.assertRaisesRegex(Preserve, "custom Git"):
            GitProof(clone).layout(linked=True)
        advertisement.unlink()
        advertisement.write_bytes(before)
        self.assertEqual(task_worktrees(self.home, self.task, check=True)[0]["state"], "ready")
        self.assertEqual(self.remove()[0]["state"], "removed")
        self.assertFalse(checkout.exists())
        self.assertEqual(advertisement.read_bytes(), before)
        self.assertEqual((project / "data").read_text(), "keep")

    def test_only_fresh_pull_heads_can_prove_history_after_branch_deletion(self):
        checkout = self.checkout()
        clone = self.home.repository("local", "source")
        source = self.root / "source"
        self.git(checkout, "commit", "--allow-empty", "-m", "reviewed")
        tip = self.git(checkout, "rev-parse", "HEAD").strip()
        self.git(checkout, "commit", "--allow-empty", "-m", "follow-up")
        self.git(checkout, "push", "origin", "HEAD:refs/pull/242/head")
        self.git(checkout, "fetch", "origin", "refs/pull/242/head")
        self.git(checkout, "reset", "--hard", tip)
        self.git(clone, "update-ref", "refs/pull/242/head", tip)
        self.git(source, "update-ref", "refs/pull/242/merge", tip)
        self.git(source, "update-ref", "refs/pull/bad/head", tip)
        old = self.git(source, "rev-parse", "refs/pull/242/head").strip()
        self.git(source, "update-ref", "-d", "refs/pull/242/head")
        with self.assertRaisesRegex(ValueError, "unpublished"):
            self.remove()
        self.git(source, "commit", "--allow-empty", "-m", "unavailable locally")
        self.git(source, "update-ref", "refs/pull/243/head", "HEAD")
        self.git(source, "reset", "--hard", "HEAD~")
        with self.assertRaisesRegex(ValueError, "unpublished"):
            self.remove()
        self.git(source, "update-ref", "refs/pull/242/head", old)
        self.assertNotIn(tip.encode(), GitProof(clone).published()[1])
        self.assertEqual(self.remove()[0]["state"], "removed")
        self.assertFalse(checkout.exists())
        self.assertEqual(self.git(clone, "rev-parse", "review").strip(), tip)

    def test_active_leases_open_files_changes_and_local_history_block_cleanup(self):
        checkout = self.checkout()
        with lease(self.home, "repo:local/source"), self.assertRaisesRegex(ValueError, "active lease"):
            self.remove()
        with mock.patch("autopilot.storage.require_unused", side_effect=Busy("open file")), \
                self.assertRaisesRegex(ValueError, "open file"):
            self.remove()
        self.repos[0]["branch"] = "wrong"
        with self.assertRaisesRegex(ValueError, "recorded task branch"):
            self.remove()
        self.repos[0]["branch"] = "review"
        (checkout / "new").write_text("Untracked")
        with self.assertRaisesRegex(ValueError, "local files"):
            self.remove()
        (checkout / "new").unlink()
        (checkout / "tracked").write_text("Edited")
        with self.assertRaisesRegex(ValueError, "local files"):
            self.remove()
        self.git(checkout, "commit", "-am", "Local only")
        with self.assertRaisesRegex(ValueError, "unpublished"):
            self.remove()
        self.assertEqual((checkout / "tracked").read_text(), "Edited")

    def test_late_change_names_the_failed_and_already_removed_worktrees(self):
        first = self.record()
        second = self.record("other")
        first.mkdir(parents=True)
        second.mkdir()

        def race(path, *, dry, expected_branch, discard_local, retain_branch, reviewed_fingerprint):
            self.assertFalse(discard_local)
            if not dry:
                if path == second:
                    raise Busy("checkout reopened")
                path.rmdir()

        with mock.patch.object(GitProof, "remove_worktree", side_effect=race), \
                self.assertRaisesRegex(ValueError, "other.*checkout reopened.*Already removed source"):
            self.remove()
        self.assertEqual([r["state"] for r in task_worktrees(self.home, self.task)], ["missing", "ready"])

    def test_replacement_during_preflight_is_preserved(self):
        first = self.record()
        second = self.record("other")
        first.mkdir(parents=True)
        second.mkdir()

        def preflight(path, *, dry, expected_branch, discard_local, retain_branch, reviewed_fingerprint):
            self.assertTrue(dry and discard_local and retain_branch)
            if path == second:
                first.rename(first.with_name("previous"))
                first.mkdir()

        with mock.patch.object(GitProof, "remove_worktree", side_effect=preflight), \
                self.assertRaisesRegex(ValueError, "identity changed"):
            self.remove(discard_local=True)
        self.assertTrue(first.exists() and second.exists())
