"""Isolated task deletion checks against local Git origins and linked checkouts."""
import subprocess
from unittest import mock

from .support import Case, Task
from autopilot.git_storage import GitProof
from autopilot.storage import Busy, lease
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
        self.git(self.root, "clone", source, clone)
        self.git(clone, "worktree", "add", "-b", "review", path)
        return path

    def remove(self):
        with lease(self.home, "launch:" + self.task.id, exclusive=True, blocking=False), \
                lease(self.home, "retro-membership", exclusive=True, blocking=False):
            return task_worktrees(self.home, self.task, remove=True)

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
            self.assertEqual(row["state"], "blocked")
            self.assertIn("ignored", row["reason"])
            self.assertIn("untracked", row["reason"])
            self.assertNotIn(private.name, row["reason"])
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
        self.assertEqual(self.git(clone, "rev-parse", "review"), revision)
        self.assertEqual(self.remove()[0]["state"], "missing")
        self.assertEqual(self.task.data["status"], "open")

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

        def race(path, *, dry, expected_branch):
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

        def preflight(path, *, dry, expected_branch):
            self.assertTrue(dry)
            if path == second:
                first.rename(first.with_name("previous"))
                first.mkdir()

        with mock.patch.object(GitProof, "remove_worktree", side_effect=preflight), \
                self.assertRaisesRegex(ValueError, "identity changed"):
            self.remove()
        self.assertTrue(first.exists() and second.exists())
