"""Failures and Git metadata boundaries for the retirement proof."""
import os
from unittest import mock

from tests.support import Case

from autopilot import git_storage
from autopilot.git_storage import GitProof
from autopilot.storage import Preserve


class GitProofTest(Case):
    def setUp(self):
        super().setUp()
        self.clone = self.root / "git-fixture"
        self.clone.mkdir()
        self.metadata = self.clone / ".git"
        self.metadata.mkdir()
        self.proof = GitProof(self.clone)
        self.oid = b"1" * 40
        self.remote_ref = self.oid + b"\trefs/heads/main\n"

    def test_git_probe_rejects_expired_budget_and_uncertain_command(self):
        self.proof.deadline = 0
        with self.assertRaisesRegex(Preserve, "time budget"):
            self.proof.git("status")
        self.proof = GitProof(self.clone)
        for result in ((1, b"", b""), (0, b"answer", b"warning")):
            with mock.patch.object(git_storage, "bounded_command", return_value=result):
                with self.assertRaisesRegex(Preserve, "could not establish"):
                    self.proof.git("status")

    def test_clone_metadata_refuses_unknown_content_and_allows_git_bookkeeping(self):
        with mock.patch.object(self.proof, "git", side_effect=[b"/wrong\n"]):
            with self.assertRaisesRegex(Preserve, "unrecognized shared"):
                self.proof.layout()
        child = self.metadata / "opaque"
        child.write_text("leave custom state alone")
        with mock.patch.object(self.proof, "git", side_effect=[os.fsencode(self.clone)]):
            with self.assertRaisesRegex(Preserve, "unrecognized Git metadata"):
                self.proof.layout()
        child.unlink()
        info = self.metadata / "objects" / "info"
        info.mkdir(parents=True)
        (info / "packs").touch()
        (info / "commit-graph").touch()
        alternates = info / "alternates"
        alternates.write_text("unrecognized alternate")
        with mock.patch.object(self.proof, "git", side_effect=[os.fsencode(self.clone)]):
            with self.assertRaisesRegex(Preserve, "object sharing"):
                self.proof.layout()
        alternates.unlink()
        with mock.patch.object(self.proof, "git", side_effect=[os.fsencode(self.clone), b"include.path\n"]):
            with self.assertRaisesRegex(Preserve, "custom Git configuration"):
                self.proof.layout()
        with mock.patch.object(self.proof, "git", side_effect=[os.fsencode(self.clone), b"core.bare\n"]):
            self.assertEqual(self.proof.layout(), self.metadata)

    def test_hidden_index_entries_and_git_worktree_listing_fail_closed(self):
        for entry in (b"S tracked", b"h tracked", b"H 160000 index"):
            with mock.patch.object(self.proof, "git", side_effect=[b"", entry]):
                with self.assertRaisesRegex(Preserve, "hidden index"):
                    self.proof.clean(self.clone)
        listed = b"worktree " + os.fsencode(self.clone) + b"\0HEAD " + self.oid + b"\0\0"
        for output, reason in ((b"broken\0\0", "invalid"),
                               (b"worktree relative\0\0", "ambiguous"),
                               (listed * 2, "ambiguous"), (b"\0\0", "does not recognize")):
            with self.subTest(reason=reason), mock.patch.object(self.proof, "git", return_value=output):
                with self.assertRaisesRegex(Preserve, reason):
                    self.proof.worktrees()

    def test_ambiguous_remote_metadata_and_incomplete_object_graph_never_authorize_removal(self):
        url = b"https://example.invalid/owner/source\n"
        cases = (
            ([url * 2], "origin is ambiguous"),
            ([b"custom::url\n"], "unsupported origin URL"),
            ([os.fsencode(self.clone)], "origin points inside"),
            ([url, b"malformed"], "ambiguous advertised refs"),
            ([url, self.remote_ref * 2], "ambiguous advertised refs"),
            ([url, b""], "remote heads are empty"),
            ([url, self.remote_ref, Preserve("missing object")], "no advertised objects"),
            ([url, self.remote_ref, b"leaf\n" * 50001 + b"\n".join(
                ("%040x" % i).encode() for i in range(50002))], "object proof exceeds"),
        )
        for values, reason in cases:
            with self.subTest(reason=reason), mock.patch.object(self.proof, "git", side_effect=values):
                with self.assertRaisesRegex(Preserve, reason):
                    self.proof.published()
        self.proof.expected_slug = "other/source"
        with mock.patch.object(self.proof, "git", side_effect=[url]):
            with self.assertRaisesRegex(Preserve, "does not identify"):
                self.proof.published()

    def test_tracking_tip_rejects_unconfigured_or_different_name(self):
        refs = {b"refs/heads/main": self.oid}
        for values in ([Preserve("no configuration")],
                       [b"origin\n", b"refs/heads/other\n"],
                       [b"alternate\n", b"refs/heads/main\n"]):
            with mock.patch.object(self.proof, "git", side_effect=values):
                self.assertEqual(self.proof.tracking_tip(b"refs/heads/main", refs), b"")
        self.assertEqual(self.proof.tracking_tip(b"refs/heads/alias", refs), b"")

    def test_refuse_unknown_reflog_and_retains_ids_of_valid_entries(self):
        logs = self.metadata / "logs"
        self.assertEqual(self.proof.reflogs(logs), set())
        logs.mkdir()
        head = logs / "HEAD"
        head.write_bytes(b"bad new subject\n")
        with self.assertRaisesRegex(Preserve, "unrecognized Git reflog"):
            self.proof.reflogs(logs)
        head.write_bytes((b"0" * 40) + b" " + self.oid + b" nominal entry\n")
        self.assertEqual(self.proof.reflogs(logs), {self.oid})

    def test_fetch_head_is_bounded_regular_data_and_an_exact_record_sequence(self):
        path = self.root / "FETCH_HEAD"
        for data in (b"", self.oid + b"\t\tremote\n", b"a" * 64 + b"\tnot-for-merge\tbranch\n"):
            path.write_bytes(data)
            self.assertEqual(GitProof._fetch_head(path), data)
        for data in (b"private\n", self.oid + b"\t", self.oid + b"\tunknown\tprivate\n",
                     self.oid + b"\t\ttruncated", self.oid + b"\t\tprivate\x00\n",
                     self.oid + b"\t\tvalid\nprivate\n"):
            path.write_bytes(data)
            with self.assertRaisesRegex(Preserve, "unrecognized worktree FETCH_HEAD") as raised:
                GitProof._fetch_head(path)
            self.assertNotIn("private", str(raised.exception))
        path.unlink()
        other = self.root / "keep"
        other.write_bytes(self.oid + b"\t\tremote\n")
        for link in (os.link, os.symlink):
            link(other, path)
            with self.assertRaisesRegex(Preserve, "unsafe worktree FETCH_HEAD"):
                GitProof._fetch_head(path)
            path.unlink()
        path.write_bytes(b"x" * (1024 * 1024 + 1))
        with self.assertRaisesRegex(Preserve, "unsafe worktree FETCH_HEAD"):
            GitProof._fetch_head(path)
        path.unlink()
        path.mkdir()
        with self.assertRaisesRegex(Preserve, "unsafe worktree FETCH_HEAD"):
            GitProof._fetch_head(path)

    def test_worktree_admin_paths_and_branch_identity_must_match(self):
        worktree = self.root / "worktree"
        worktree.mkdir()
        link = worktree / ".git"
        admin = self.metadata / "worktrees" / "worktree"
        admin.mkdir(parents=True)
        link.write_text("gitdir: " + str(admin) + "\n")
        (admin / "gitdir").write_text(str(link) + "\n")
        common = admin / "commondir"
        common.write_text("../..\n")
        listing = {worktree: [b"HEAD " + self.oid, b"branch refs/heads/main"]}
        with mock.patch.object(self.proof, "worktrees", return_value=listing), \
                mock.patch.object(self.proof, "clean"):
            with self.assertRaisesRegex(Preserve, "recorded task branch"):
                self.proof.worktree_state(worktree, self.metadata, "other")
            link.write_text("unknown type")
            with self.assertRaisesRegex(Preserve, "unrecognized worktree Git file"):
                self.proof.worktree_state(worktree, self.metadata)
            link.write_text("gitdir: " + str(self.root) + "\n")
            with self.assertRaisesRegex(Preserve, "private worktree metadata"):
                self.proof.worktree_state(worktree, self.metadata)
            link.write_text("gitdir: " + str(admin) + "\n")
            unknown = admin / "unknown"
            unknown.write_text("keep")
            with self.assertRaisesRegex(Preserve, "private worktree metadata"):
                self.proof.worktree_state(worktree, self.metadata)
            unknown.unlink()
            common.write_text("wrong-place\n")
            with self.assertRaisesRegex(Preserve, "does not match"):
                self.proof.worktree_state(worktree, self.metadata)
            common.write_text("../..\n")
            (admin / "gitdir").write_text("wrong-link\n")
            with self.assertRaisesRegex(Preserve, "does not match"):
                self.proof.worktree_state(worktree, self.metadata)
            self.assertTrue(link.exists())

    def test_worktree_rechecks_identity_and_reflog_after_external_process_probe(self):
        from autopilot.storage import Inventory

        worktree = self.root / "worktree"
        worktree.mkdir()
        self.proof.worktree_evidence = {self.oid}
        with mock.patch.object(self.proof, "verify_worktree", return_value=Inventory()), \
                mock.patch.object(self.proof, "layout", return_value=self.metadata), \
                mock.patch.object(self.proof, "worktree_state", return_value=set()), \
                mock.patch("autopilot.storage.require_unused"):
            with self.assertRaisesRegex(Preserve, "private reflogs changed"):
                self.proof.remove_worktree(worktree)

        with mock.patch.object(self.proof, "verify_worktree", return_value=Inventory()), \
                mock.patch("autopilot.storage.require_unused", side_effect=[None, None]), \
                mock.patch.object(type(worktree), "lstat", autospec=True,
                                  side_effect=[worktree.lstat(), self.clone.lstat()]):
            with self.assertRaisesRegex(Preserve, "identity changed"):
                self.proof.remove_worktree(worktree)

    def test_clone_packed_loose_and_stale_ref_boundaries(self):
        objects = self.metadata / "objects"
        (objects / "info").mkdir(parents=True)
        packed = objects / "pack"
        packed.mkdir()
        loose = objects / "ab"
        loose.mkdir()
        (loose / ("b" * 38)).touch()
        (packed / ("pack-" + "a" * 40 + ".idx")).touch()
        own = self.oid + b" refs/heads/main\n"
        heads = {b"refs/heads/main": self.oid}
        with mock.patch.object(self.proof, "layout", return_value=self.metadata), \
                mock.patch.object(self.proof, "worktrees", return_value={self.clone: []}), \
                mock.patch.object(self.proof, "clean"), \
                mock.patch.object(self.proof, "published", return_value=(heads, {self.oid})):
            for outputs, reason in (([b"refs/tags/other"], "detached"),
                                    ([b"refs/heads/main", b"2" * 40 + b" refs/remotes/origin/main"], "local-only")):
                with mock.patch.object(self.proof, "git", side_effect=outputs):
                    with self.assertRaisesRegex(Preserve, reason):
                        self.proof.verify_clone()
            for bad, reason in ((packed / "foreign.idx", "packed Git metadata"),
                                (loose / "custom", "loose Git metadata")):
                bad.touch()
                with mock.patch.object(self.proof, "git", side_effect=[b"refs/heads/main", own]):
                    with self.assertRaisesRegex(Preserve, reason):
                        self.proof.verify_clone()
                bad.unlink()
            with mock.patch.object(self.proof, "git", side_effect=[b"refs/heads/main", own, self.oid]):
                self.assertGreater(self.proof.verify_clone().paths, 0)

    def test_ancestry_alone_does_not_replace_full_published_object_evidence(self):
        objects = self.metadata / "objects"
        objects.mkdir()
        original = self.oid
        upstream = b"2" * 40
        heads = {b"refs/heads/main": upstream, b"refs/heads/other": b"3" * 40}
        with mock.patch.object(self.proof, "layout", return_value=self.metadata), \
                mock.patch.object(self.proof, "worktrees", return_value={self.clone: []}), \
                mock.patch.object(self.proof, "clean"), \
                mock.patch.object(self.proof, "published", return_value=(heads, {heads[b"refs/heads/other"]})), \
                mock.patch.object(self.proof, "tracking_tip", return_value=upstream), \
                mock.patch.object(self.proof, "git", side_effect=[
                    b"refs/heads/main", original + b" refs/heads/main\n", b""]):
            with self.assertRaisesRegex(Preserve, "local-only or changed ref"):
                self.proof.verify_clone()
