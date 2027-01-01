"""Git proofs for managed repository and worktree retirement."""
from __future__ import annotations

import hashlib
import os
import re
import stat
import time
from pathlib import Path
from typing import Optional, Set

from .storage import (Inventory, Preserve, bounded_command, checked, open_directory,
                      read_regular, tree_files)

OBJECT = re.compile(rb"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
MAX_ROOTS = 128
GIT_INTERNAL = {
    "HEAD", "branches", "config", "description", "hooks", "index", "info", "logs", "objects",
    "packed-refs", "refs", "FETCH_HEAD", "ORIG_HEAD", "AUTO_MERGE", "COMMIT_EDITMSG", "worktrees",
}
# Earlier versions locked Devin's messaging configuration with this file, in ``info/``:
# it was only ever opened, never written, so the exact name, empty, is autopilot's own.
LEGACY_MESSAGING_LOCK = "autopilot-messaging.lock"
WORKTREE_INTERNAL = {"HEAD", "ORIG_HEAD", "commondir", "gitdir", "index", "logs", "COMMIT_EDITMSG"}


def _empty(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size == 0


class LocalChanges(Preserve):
    """Expose only categories. Filenames can contain secrets or control characters."""

    def __init__(self, status: bytes, index: bytes):
        kinds = {b"??": "untracked", b"!!": "ignored"}
        self.changes = sorted({kinds.get(row[:2], "tracked changes") for row in status.split(b"\0") if row})
        self.index = index
        super().__init__("working checkout contains local files or changes (" + ", ".join(self.changes) + ")")


def _review_fingerprint(inventory: Inventory, index: bytes) -> str:
    return hashlib.sha256(inventory.fingerprint + index).hexdigest()


class GitProof:
    def __init__(self, path: Path, timeout: float = 20, *, expected_slug: str = ""):
        self.path = path
        self.expected_slug = expected_slug
        self.fetched_refs: dict = {}
        self.deadline = time.monotonic() + timeout
        self.env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
                        GIT_OPTIONAL_LOCKS="0", GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1",
                        GIT_ALLOW_PROTOCOL="file:https:ssh", LC_ALL="C")

    def git(self, *args: str, at: Optional[Path] = None) -> bytes:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise Preserve("Git inspection exceeded its time budget")
        command = ["git", "-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false",
                   "-C", str(at or self.path), *args]
        code, out, err = bounded_command(command, timeout=min(remaining, 8), env=self.env)
        if code or err:
            raise Preserve("Git could not establish safe state (%s)" % args[0])
        return out

    def layout(self, *, linked: bool = False) -> Path:
        metadata = self.path / ".git"
        checked(metadata)
        if not metadata.is_dir() or self.git("rev-parse", "--show-toplevel").rstrip(b"\n") != os.fsencode(self.path):
            raise Preserve("unrecognized shared repository")
        for child in metadata.iterdir():
            if child.name not in GIT_INTERNAL:
                # A linked checkout owns its private admin directory only.
                # Leave unrelated project directories in the shared clone alone.
                if linked and stat.S_ISDIR(child.lstat().st_mode):
                    continue
                raise Preserve("unrecognized Git metadata")
        for subpath in ("objects/info", "info", "hooks"):
            folder = metadata / subpath
            if folder.exists():
                checked(folder)
                for entry in folder.iterdir():
                    if subpath == "hooks" and entry.name.endswith(".sample"):
                        continue
                    if subpath == "info" and entry.name == "exclude":
                        continue
                    if linked and subpath == "info" and entry.name == "refs":
                        # update-server-info writes this shared advertisement.
                        if stat.S_ISREG(entry.lstat().st_mode):
                            continue
                    if subpath == "info" and entry.name == LEGACY_MESSAGING_LOCK and _empty(entry):
                        continue
                    if subpath == "objects/info" and entry.name in ("packs", "commit-graph"):
                        continue
                    raise Preserve("custom Git hooks, metadata or object sharing")
        config = self.git("config", "--local", "--no-includes", "--name-only", "--list").splitlines()
        allowed = re.compile(rb"(?:core\.(?:repositoryformatversion|filemode|bare|logallrefupdates|"
                             rb"ignorecase|precomposeunicode|symlinks)|remote\.origin\.(?:url|fetch)|"
                             rb"branch\..+\.(?:remote|merge)|user\.(?:name|email))\Z")
        if any(not allowed.fullmatch(key) for key in config):
            raise Preserve("custom Git configuration")
        return metadata

    def clean(self, directory: Path, *, discard_local: bool = False) -> bytes:
        status = self.git("status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all",
                          "--ignored=matching", "--ignore-submodules=none", at=directory)
        entries = self.git("ls-files", "-v", "--stage", "-z", at=directory)
        if any(line.startswith((b"S ", b"H 160000 ")) or line[:1].islower() for line in entries.split(b"\0")):
            raise Preserve("checkout has submodules or hidden index entries")
        # The staged blob can change without touching a file or its status code.
        index = status and hashlib.sha256(status + entries).digest()
        if status and not discard_local:
            raise LocalChanges(status, index)
        return index

    def worktrees(self) -> dict:
        listing = self.git("worktree", "list", "--porcelain", "-z")
        worktrees = {}
        for block in listing.split(b"\0\0"):
            fields = block.strip(b"\0").split(b"\0")
            if fields == [b""]:
                continue
            if not fields[0].startswith(b"worktree "):
                raise Preserve("invalid Git worktree listing")
            path = Path(os.fsdecode(fields[0][len(b"worktree "):]))
            if path in worktrees or not path.is_absolute():
                raise Preserve("ambiguous Git worktree listing")
            worktrees[path] = fields[1:]
        if self.path not in worktrees:
            raise Preserve("Git does not recognize the shared checkout")
        return worktrees

    def _advertised(self, *patterns: str) -> dict:
        refs = {}
        for row in self.git("ls-remote", "--refs", "--", "origin", *patterns).splitlines():
            oid, sep, name = row.partition(b"\t")
            if not sep or not OBJECT.fullmatch(oid) or name in refs:
                raise Preserve("ambiguous advertised refs")
            refs[name] = oid
        return refs

    def _pull_commits(self) -> Set[bytes]:
        """A deleted topic branch may still have a published pull request head."""
        refs = self._advertised("refs/pull/*/head")
        # Bound both argv and history. Skip unavailable tips without fetching.
        # Never trust local pull refs, synthetic merge commits or arbitrary names.
        numbered = [name for name in refs if re.fullmatch(rb"refs/pull/[1-9][0-9]*/head", name)]
        recent = sorted(numbered, key=lambda name: (len(name), name), reverse=True)[:1024]
        if not recent:
            return set()
        tips = [os.fsdecode(refs[name]) for name in recent]
        local = self.git("rev-list", "--no-walk=unsorted", "--ignore-missing", *tips, "--")
        known = set(local.splitlines())
        roots = [tip for tip in tips if os.fsencode(tip) in known][:MAX_ROOTS]
        if not roots:
            return set()
        return set(self.git("rev-list", "--max-count=25000", *roots, "--").splitlines())

    def published(self) -> tuple:
        url_rows = self.git("config", "--local", "--get-all", "remote.origin.url").splitlines()
        if len(url_rows) != 1:
            raise Preserve("origin is ambiguous")
        url = os.fsdecode(url_rows[0])
        if not (url.startswith(("https://", "ssh://", "git@", "file://")) or Path(url).is_absolute()):
            raise Preserve("unsupported origin URL")
        if self.expected_slug:
            from .repo import parse_source

            owner, name, _ = parse_source(url[7:] if url.startswith("file://") else url)
            if self.expected_slug != owner + "/" + name:
                raise Preserve("origin does not identify the managed repository")
        if url.startswith(("file://", "/")):
            remote = Path(url[7:] if url.startswith("file://") else url).resolve()
            if remote == self.path or self.path in remote.parents:
                raise Preserve("origin points inside its own checkout")
        refs = self._advertised("refs/heads/*", "refs/tags/*")
        if not any(name.startswith(b"refs/heads/") for name in refs) or len(refs) > MAX_ROOTS:
            raise Preserve("remote heads are empty or exceed inspection budget")
        objects = set()
        # An origin can have new refs whose objects are absent locally; those
        # refs cannot supply proof, but other advertised roots still can.
        for oid in sorted(set(refs.values())):
            try:
                graph = self.git("rev-list", "--objects", "--no-object-names", os.fsdecode(oid), "--")
            except Preserve:
                continue
            objects.add(oid)
            objects.update(graph.splitlines())
            if len(objects) > 50000:
                raise Preserve("remote object proof exceeds inspection budget")
        if not objects:
            raise Preserve("no advertised objects can be verified locally")
        return refs, objects

    def tracking_tip(self, name: bytes, refs: dict) -> bytes:
        """Return the fresh tip of this branch's configured origin upstream."""
        if name not in refs:
            return b""
        branch = os.fsdecode(name[len(b"refs/heads/"):])
        try:
            remote = self.git("config", "--local", "--get", "branch." + branch + ".remote")
            merge = self.git("config", "--local", "--get", "branch." + branch + ".merge")
        except Preserve:
            return b""
        upstream = merge.rstrip(b"\n")
        if remote != b"origin\n" or upstream != name:
            return b""
        return refs[name]

    @staticmethod
    def reflogs(directory: Path) -> Set[bytes]:
        found: Set[bytes] = set()
        if directory.exists():
            for path in tree_files(directory, Inventory()):
                for line in read_regular(path).splitlines():
                    old, new, *_ = line.split(b" ", 2)
                    if not OBJECT.fullmatch(old) or not OBJECT.fullmatch(new):
                        raise Preserve("unrecognized Git reflog")
                    found.update(oid for oid in (old, new) if oid.strip(b"0"))
        return found

    @staticmethod
    def _fetch_head(path: Path) -> bytes:
        # Git fetch writes one tab-delimited record per ref, or an empty file.
        # Never include the description (possibly a private URL) in a diagnostic.
        try:
            data = read_regular(path)
        except (Preserve, OSError) as error:
            raise Preserve("unsafe worktree FETCH_HEAD file") from error
        for row in data.splitlines(keepends=True):
            oid, _, rest = row.partition(b"\t")
            marker, sep, description = rest.partition(b"\t")
            if (not OBJECT.fullmatch(oid) or marker not in (b"", b"not-for-merge") or not sep
                    or not description.endswith(b"\n") or b"\0" in description):
                raise Preserve("unrecognized worktree FETCH_HEAD record")
        return data

    def worktree_state(self, target: Path, metadata: Path, expected_branch: str = "", *,
                       discard_local: bool = False) -> tuple:
        fields = self.worktrees().get(target, [])
        heads = [line[5:] for line in fields if line.startswith(b"HEAD ")]
        branches = [line[7:] for line in fields if line.startswith(b"branch refs/heads/")]
        if len(fields) != 2 or len(heads) != 1 or len(branches) != 1:
            raise Preserve("worktree is detached, locked or unrecognized")
        if expected_branch and branches[0] != b"refs/heads/" + os.fsencode(expected_branch):
            raise Preserve("worktree branch differs from the recorded task branch")
        gitfile = read_regular(target / ".git").rstrip(b"\n")
        prefix = b"gitdir: "
        if not gitfile.startswith(prefix):
            raise Preserve("unrecognized worktree Git file")
        admin = Path(os.fsdecode(gitfile[len(prefix):]))
        checked(admin)
        if admin.parent != metadata / "worktrees":
            raise Preserve("unrecognized private worktree metadata")
        fetched = None
        for child in admin.iterdir():
            if child.name == "FETCH_HEAD":
                fetched = self._fetch_head(child)
            elif child.name == "refs":
                # Files-backend worktree initialization in Git 2.56 creates
                # this empty stub. Any private ref is still user data.
                try:
                    with open_directory(child) as directory, os.scandir(directory) as entries:
                        if next(entries, None) is not None:
                            raise Preserve("worktree holds private Git refs")
                except OSError as error:
                    raise Preserve("unrecognized private worktree refs directory") from error
            elif child.name not in WORKTREE_INTERNAL:
                raise Preserve("unrecognized private worktree metadata")
            else:
                checked(child)
        if (read_regular(admin / "gitdir").rstrip(b"\n") != os.fsencode(target / ".git")
                or read_regular(admin / "commondir").rstrip(b"\n") != b"../.."):
            raise Preserve("worktree metadata does not match its checkout")
        seen = set(heads) | self.reflogs(admin / "logs")
        # HEAD can move between two commits already in the reflog without
        # changing the set. Compare the exact tip again before removal.
        return seen, fetched, self.clean(target, discard_local=discard_local), heads[0]

    @staticmethod
    def _inventory(target: Path, discard_local: bool) -> Inventory:
        inventory = Inventory()
        for _ in tree_files(target, inventory, discard_checkout=discard_local):
            pass
        return inventory

    def inspect_worktree(self, target: Path, expected_branch: str = "") -> None:
        """Local preflight only. Confirmation also verifies retained history."""
        protocols = self.env["GIT_ALLOW_PROTOCOL"]
        self.env["GIT_ALLOW_PROTOCOL"] = ""
        try:
            self.worktree_state(target, self.layout(linked=True), expected_branch)
        except LocalChanges as error:
            error.fingerprint = _review_fingerprint(self._inventory(target, True), error.index)
            raise
        finally:
            self.env["GIT_ALLOW_PROTOCOL"] = protocols

    def _missing_fetched_refs(self) -> list:
        """A retry may reuse an exact direct ref, including a packed one."""
        missing = []
        for ref, oid in self.fetched_refs.items():
            path = self.path / ".git" / ref
            checked(path, missing=True)
            # Git can omit broken symbolic refs from for-each-ref. Never replace one.
            if path.exists() and read_regular(path) not in (oid, oid + b"\n"):
                raise Preserve("conflicting local ref for a fetched commit")
            row = self.git("for-each-ref", "--format=%(objectname) %(refname)", ref)
            if not row:
                # update-ref may append to an existing log even for a new ref.
                log = self.path / ".git" / "logs" / ref
                checked(log, missing=True)
                if log.exists():
                    raise Preserve("conflicting local reflog for a fetched commit")
                missing.append(ref)
            elif row != oid + b" " + os.fsencode(ref) + b"\n":
                raise Preserve("conflicting local ref for a fetched commit")
        return missing

    def verify_worktree(self, target: Path, expected_branch: str = "", *, discard_local: bool = False,
                        retain_branch: bool = False) -> Inventory:
        metadata = self.layout(linked=True)
        inventory = self._inventory(target, discard_local or retain_branch)
        evidence = self.worktree_state(target, metadata, expected_branch, discard_local=discard_local)
        seen, fetched, _, head = evidence
        fetch_ids = {row.partition(b"\t")[0] for row in (fetched or b"").splitlines()}
        _, objects = self.published()
        # Removing a linked worktree leaves the recorded branch in the shared
        # clone. Only its reachable commits survive by that guarantee. Private
        # reflog entries after reset/amend still need independent remote proof.
        if retain_branch and not (seen | fetch_ids).issubset(objects):
            tip = self.git("show-ref", "--verify", "--hash", "refs/heads/" + expected_branch).strip()
            if tip != head:
                raise Preserve("recorded branch tip changed during inspection")
            history = self.git("rev-list", "--max-count=25000", os.fsdecode(tip), "--")
            objects.update(history.splitlines())
        if not (seen | fetch_ids).issubset(objects):
            objects = objects | self._pull_commits()
        if not seen.issubset(objects):
            raise Preserve("worktree has unpublished HEAD or reflog history")
        orphaned = fetch_ids - objects
        if orphaned and not retain_branch:
            raise Preserve("worktree FETCH_HEAD includes history not verified on origin")
        # A force-pushed or deleted remote ref can leave FETCH_HEAD as the only
        # record of a commit. A reviewed deletion must keep that commit reachable.
        if len(orphaned) > MAX_ROOTS:
            raise Preserve("worktree FETCH_HEAD exceeds the local retention budget")
        self.fetched_refs = {}
        for oid in sorted(orphaned):
            if len(oid) != len(head) or self.git("cat-file", "-t", os.fsdecode(oid)) != b"commit\n":
                raise Preserve("worktree FETCH_HEAD does not identify a local commit")
            self.fetched_refs["refs/autopilot/fetched/" + os.fsdecode(oid)] = oid
        self._missing_fetched_refs()
        self.worktree_evidence = evidence
        return inventory

    def remove_worktree(self, target: Path, *, dry: bool = False, expected_branch: str = "",
                        discard_local: bool = False, retain_branch: bool = False,
                        reviewed_fingerprint: str = "") -> int:
        from .storage import require_unused

        identity = target.lstat()
        require_unused(target)
        inventory = self.verify_worktree(target, expected_branch, discard_local=discard_local,
                                         retain_branch=retain_branch)
        if reviewed_fingerprint and _review_fingerprint(inventory, self.worktree_evidence[2]) != reviewed_fingerprint:
            raise Preserve("worktree files changed since review")
        if not dry and self.fetched_refs:
            for ref in self._missing_fetched_refs():
                oid = os.fsdecode(self.fetched_refs[ref])
                self.git("update-ref", "--no-deref", ref, oid, "0" * len(oid))
        require_unused(target)
        if not dry:
            current = target.lstat()
            if (identity.st_dev, identity.st_ino) != (current.st_dev, current.st_ino):
                raise Preserve("worktree identity changed during inspection")
            evidence = self.worktree_state(target, self.layout(linked=True), expected_branch,
                                           discard_local=discard_local)
            if evidence != self.worktree_evidence:
                raise Preserve("worktree status, HEAD, FETCH_HEAD or private reflogs changed during inspection")
            if (discard_local or retain_branch) and self._inventory(target, True) != inventory:
                raise Preserve("worktree files changed during inspection")
            if self._missing_fetched_refs():
                raise Preserve("could not retain fetched commits in the shared clone")
            # A single --force discards local changes but cannot remove a locked
            # worktree. Never pass it for a clean checkout or automatic cleanup.
            flags = ["--force"] if discard_local and evidence[2] else []
            self.git("worktree", "remove", *flags, "--", str(target))
        return inventory.bytes

    def verify_clone(self) -> Inventory:
        inventory = Inventory()
        for _ in tree_files(self.path, inventory):
            pass
        metadata = self.layout()
        if len(self.worktrees()) != 1:
            raise Preserve("shared clone has linked worktrees")
        self.clean(self.path)
        if not self.git("symbolic-ref", "--quiet", "HEAD").startswith(b"refs/heads/"):
            raise Preserve("shared checkout is detached")
        refs, objects = self.published()
        local_refs = self.git("for-each-ref", "--format=%(objectname) %(refname)").splitlines()
        for row in local_refs:
            oid, _, name = row.partition(b" ")
            if name.startswith(b"refs/remotes/origin/"):
                if oid in objects:
                    continue
            elif refs.get(name) == oid:
                continue
            elif name.startswith(b"refs/heads/"):
                upstream = self.tracking_tip(name, refs)
                if upstream:
                    try:
                        self.git("merge-base", "--is-ancestor", os.fsdecode(oid),
                                 os.fsdecode(upstream))
                    except Preserve as error:
                        raise Preserve("tracking branch ancestry cannot be proven from its "
                                       "freshly advertised origin tip") from error
                    if oid in objects:
                        continue
            raise Preserve("shared clone has a local-only or changed ref")
        for folder in (metadata / "objects").iterdir():
            if folder.name == "pack":
                if any(not re.fullmatch(r"pack-[0-9a-f]{40,64}\.(?:pack|idx|rev|bitmap)", item.name)
                       for item in folder.iterdir()):
                    raise Preserve("unrecognized packed Git metadata")
            elif folder.name != "info" and (
                    not re.fullmatch(r"[0-9a-f]{2}", folder.name) or not folder.is_dir()
                    or any(not re.fullmatch(r"(?:[0-9a-f]{38}|[0-9a-f]{62})", item.name)
                           for item in folder.iterdir())):
                raise Preserve("unrecognized loose Git metadata")
        local_objects = self.git("cat-file", "--batch-all-objects", "--batch-check=%(objectname)").splitlines()
        if not (set(local_objects) | self.reflogs(metadata / "logs")).issubset(objects):
            raise Preserve("shared clone holds local-only Git objects or reflog history")
        return inventory
