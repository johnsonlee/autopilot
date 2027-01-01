"""Reviewed worktree removal preserves fetched commits after remote refs move."""
import subprocess
from pathlib import Path
from unittest import mock

from .support import Case
from autopilot.git_storage import GitProof, LocalChanges
from autopilot.storage import Preserve


class FetchedHistoryTest(Case):
    def git(self, directory, *args):
        return subprocess.run(["git", "-c", "user.name=Tester", "-c", "user.email=test@example.invalid",
                               *args], cwd=directory, env=self.env, capture_output=True, check=True,
                              text=True, timeout=10).stdout.strip()

    def setUp(self):
        super().setUp()
        source = self.root / "source"
        self.clone = self.root / "clone"
        self.work = self.root / "work"
        self.git(self.root, "init", "-b", "main", source)
        self.git(source, "commit", "--allow-empty", "-m", "initial")
        self.git(self.root, "clone", "--no-hardlinks", source, self.clone)
        self.git(self.clone, "worktree", "add", "-b", "review", self.work)
        # Fetch by URL so no tracking branch survives a rewrite on the remote.
        self.git(source, "commit", "--allow-empty", "-m", "fetched")
        self.git(self.work, "fetch", source, "main")
        self.git(source, "reset", "--hard", "HEAD~")
        self.oid = self.git(self.work, "rev-parse", "FETCH_HEAD")
        self.fetch = Path(self.git(self.work, "rev-parse", "--git-path", "FETCH_HEAD"))
        self.ref = "refs/autopilot/fetched/" + self.oid
        self.proof = GitProof(self.clone)

    def remove(self, **options):
        self.proof.remove_worktree(self.work, expected_branch="review", retain_branch=True, **options)

    def test_only_confirmed_removal_retains_a_fetch_only_commit_in_the_shared_clone(self):
        self.proof.inspect_worktree(self.work, "review")
        with self.assertRaisesRegex(Preserve, "FETCH_HEAD.*not verified"):
            self.proof.remove_worktree(self.work)
        self.remove(dry=True)
        self.assertEqual(list(self.proof.fetched_refs), [self.ref])
        self.assertEqual(self.git(self.clone, "for-each-ref", self.ref), "")
        self.assertTrue(self.work.exists())
        self.remove()
        self.assertFalse(self.work.exists())
        self.assertEqual(self.git(self.clone, "rev-parse", self.ref), self.oid)
        self.assertEqual(self.git(self.clone, "log", "-1", "--format=%s", self.ref), "fetched")
        with self.assertRaisesRegex(Preserve, "local-only"):
            GitProof(self.clone).verify_clone()

    def test_no_extra_ref_for_a_fetched_commit_reachable_from_the_task_branch(self):
        self.git(self.work, "merge", "--ff-only", "FETCH_HEAD")
        self.remove()
        self.assertEqual(self.git(self.clone, "for-each-ref", self.ref), "")
        self.assertEqual(self.git(self.clone, "rev-parse", "review"), self.oid)

    def test_review_binds_staged_content_even_if_files_and_status_do_not_change(self):
        file = self.work / "staged"
        file.write_text("first staged version")
        self.git(self.work, "add", file)
        file.write_text("working version")
        with self.assertRaises(LocalChanges) as changes:
            self.proof.inspect_worktree(self.work, "review")
        fingerprint = changes.exception.fingerprint
        self.remove(dry=True, discard_local=True, reviewed_fingerprint=fingerprint)
        with self.assertRaisesRegex(Preserve, "changed since review"):
            self.remove(discard_local=True, reviewed_fingerprint="incorrect")
        status = self.git(self.work, "status", "--short")
        blob = self.git(self.work, "hash-object", "-w", self.fetch)
        self.git(self.work, "update-index", "--cacheinfo", "100644," + blob + ",staged")
        self.assertEqual(self.git(self.work, "status", "--short"), status)
        with self.assertRaisesRegex(Preserve, "changed since review"):
            self.remove(discard_local=True, reviewed_fingerprint=fingerprint)
        self.assertEqual(file.read_text(), "working version")
        self.assertEqual(self.git(self.work, "rev-parse", ":staged"), blob)
        self.assertEqual(self.git(self.clone, "for-each-ref", self.ref), "")

    def test_fetch_does_not_excuse_unpublished_private_reflog_history(self):
        self.git(self.work, "reset", "--hard", self.oid)
        self.git(self.work, "reset", "--hard", "HEAD~")
        with self.assertRaisesRegex(Preserve, "unpublished"):
            self.remove(discard_local=True)
        self.assertTrue(self.work.exists())
        self.assertEqual(self.git(self.clone, "for-each-ref", self.ref), "")

    def test_unavailable_non_commit_or_excessive_records_do_not_create_refs(self):
        original = self.fetch.read_bytes()
        blob = self.git(self.work, "hash-object", "-w", self.fetch)
        for oid in ("f" * len(self.oid), "a" * 64, blob):
            with self.subTest(oid=oid):
                self.fetch.write_bytes(original + oid.encode() + b"\t\tother\n")
                with self.assertRaises(Preserve):
                    self.remove()
        self.fetch.write_bytes(original + b"".join(b"%040x\t\tother\n" % i for i in range(129)))
        with self.assertRaisesRegex(Preserve, "retention budget"):
            self.remove()
        self.assertTrue(self.work.exists())
        self.assertEqual(self.git(self.clone, "for-each-ref", "refs/autopilot"), "")

    def test_conflicting_loose_symbolic_and_packed_refs_are_never_replaced(self):
        log = self.clone / ".git" / "logs" / self.ref
        log.parent.mkdir(parents=True)
        log.write_text("leave alone")
        with self.assertRaisesRegex(Preserve, "conflicting"):
            self.remove()
        self.assertEqual(log.read_text(), "leave alone")
        log.unlink()
        self.git(self.clone, "symbolic-ref", self.ref, "refs/heads/missing")
        with self.assertRaisesRegex(Preserve, "conflicting"):
            self.remove()
        self.assertEqual(self.git(self.clone, "symbolic-ref", self.ref), "refs/heads/missing")
        self.git(self.clone, "symbolic-ref", "--delete", self.ref)
        self.git(self.clone, "update-ref", self.ref, "main")
        self.git(self.clone, "pack-refs", "--all")
        with self.assertRaisesRegex(Preserve, "conflicting"):
            self.remove()
        self.assertEqual(self.git(self.clone, "rev-parse", self.ref), self.git(self.clone, "rev-parse", "main"))
        self.assertTrue(self.work.exists())

    def test_failed_or_interrupted_pin_can_be_retried_without_overwriting_any_ref(self):
        git = self.proof.git

        def omit_write(*args, **kwargs):
            if args[0] == "update-ref":
                return b""
            return git(*args, **kwargs)

        with mock.patch.object(self.proof, "git", omit_write), self.assertRaisesRegex(Preserve, "could not retain"):
            self.remove()
        self.assertTrue(self.work.exists())
        original = self.fetch.read_bytes()

        def change_fetch(*args, **kwargs):
            result = git(*args, **kwargs)
            if args[0] == "update-ref":
                self.assertEqual(args, ("update-ref", "--no-deref", self.ref, self.oid, "0" * len(self.oid)))
                self.fetch.write_bytes(original * 2)
            return result

        with mock.patch.object(self.proof, "git", change_fetch), self.assertRaisesRegex(Preserve, "FETCH_HEAD.*changed"):
            self.remove()
        self.assertTrue(self.work.exists())
        self.assertEqual(self.git(self.clone, "rev-parse", self.ref), self.oid)
        self.remove()
        self.assertFalse(self.work.exists())
