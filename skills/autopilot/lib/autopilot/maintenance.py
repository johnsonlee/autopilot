"""Bounded storage sweeps and the managed cache producer contract."""
from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import re
import sqlite3
import stat
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from .archive import Archive, ArchiveError, ExpirySavings
from .directory_page import directory_page
from .git_storage import GitProof
from .home import Home
from .repo import worktree_names
from .retro import Retro
from .storage import (DAY, Busy, Inventory, Policy, Preserve, bounded_command, checked, component, durable_json,
                      lease, open_directory, read_regular, remove_empty_worktree_dir, require_unused, storage_state,
                      tree_files, unlink_regular)
from .task import check_task_id

KINDS = ("cache", "worktree", "clone", "archive")
BATCH = 16
CACHE_PRESSURE_LIMIT = 1024
DISCOVERY_LIMIT = 32768
ARCHIVE_NAME = re.compile(r"([a-z0-9][a-z0-9-]{0,63})\.[0-9a-f]{12}\.tar\.gz\Z")


def repo_key(slug: str) -> str:
    owner, name = slug.split("/")
    return "repo:" + component(owner) + "/" + component(name)


def _identity(path: Path) -> tuple:
    info = path.lstat()
    return info.st_dev, info.st_ino


def _file_version(info: os.stat_result) -> tuple:
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _catalog(home: Home) -> sqlite3.Connection:
    root = home.root.resolve() / storage_state(home).name
    checked(root, missing=True)
    root.mkdir(parents=True, exist_ok=True)
    path = root / "catalog.sqlite"
    for suffix in ("", "-journal", "-wal", "-shm"):
        checked(path.with_name(path.name + suffix), missing=True)
    db = sqlite3.connect(str(path), timeout=0.5)
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS candidates ("
                   "id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, name TEXT, used REAL, "
                   "device INTEGER, inode INTEGER, bytes INTEGER, generation INTEGER DEFAULT 0, "
                   "UNIQUE(kind, name))")
        db.execute("CREATE INDEX IF NOT EXISTS cache_use ON candidates(kind,used,id)")
        db.execute("CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS discovery ("
                   "kind TEXT, folder TEXT, value TEXT, retry_at REAL DEFAULT 0, PRIMARY KEY(kind,folder))")
    return db


@contextlib.contextmanager
def catalog(home: Home) -> Iterator[sqlite3.Connection]:
    with contextlib.closing(_catalog(home)) as db:
        yield db


def register(db: sqlite3.Connection, kind: str, name: str, path: Path,
             used: float, size: int = 0, *, touch: bool = False) -> None:
    device, inode = _identity(path)
    action = ("DO UPDATE SET used=excluded.used,device=excluded.device,"
              "inode=excluded.inode,bytes=excluded.bytes,generation=generation+1"
              if touch else "DO NOTHING")
    db.execute("INSERT INTO candidates(kind,name,used,device,inode,bytes) VALUES(?,?,?,?,?,?) "
               "ON CONFLICT(kind,name) " + action, (kind, name, used, device, inode, size))


@contextlib.contextmanager
def repository_use(home: Home, slug: str, clock: Callable[[], float]) -> Iterator[None]:
    key = repo_key(slug)
    with lease(home, key):
        yield
        path = home.repository(*slug.split("/")).resolve()
        if path.is_dir():
            with catalog(home) as db, db:
                register(db, "clone", slug, path, clock(), touch=True)


class ManagedCache:
    """Explicit ownership for disposable blobs. Readers and writers take the same lease."""
    def __init__(self, home: Home, clock: Callable[[], float] = time.time):
        self.home, self.clock = home, clock

    def path(self, name: str) -> Path:
        return self.home.cache / "managed" / component(name)

    @contextlib.contextmanager
    def writer(self, name: str) -> Iterator[Path]:
        import tempfile

        Policy.load(self.home)
        path = self.path(name)
        with lease(self.home, "cache:" + name, exclusive=True):
            checked(path, missing=True)
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix=".write-", dir=path.parent) as folder:
                output = Path(folder) / "payload"
                yield output
                info = output.lstat()
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise Preserve("managed cache producer must supply a regular file")
                with catalog(self.home) as db, db:
                    if path.exists():
                        existing = db.execute("SELECT device,inode FROM candidates WHERE kind='cache' "
                                              "AND name=?", (name,)).fetchone()
                        if existing != _identity(path):
                            raise Preserve("cache destination contains an unmanaged entry")
                    os.replace(output, path)
                    register(db, "cache", name, path, self.clock(), info.st_size, touch=True)

    @contextlib.contextmanager
    def reader(self, name: str) -> Iterator[Path]:
        path = self.path(name)
        with lease(self.home, "cache:" + name):
            checked(path)
            with catalog(self.home) as db, db:
                entry = db.execute("SELECT device,inode,bytes FROM candidates WHERE kind='cache' "
                                   "AND name=?", (name,)).fetchone()
                if entry is None or entry[:2] != _identity(path):
                    raise Preserve("cache entry is unmanaged")
                register(db, "cache", name, path, self.clock(), entry[2], touch=True)
            yield path


class Maintenance:
    def __init__(self, home: Home, clock: Callable[[], float], archive: Archive, retro: Retro,
                 executing_skill: Path):
        self.home, self.clock = home, clock
        self.archive, self.retro = archive, retro
        self.executing_skill = executing_skill.resolve()

    def _discover(self, db: sqlite3.Connection, errors: Optional[list] = None, *, durable: bool = False) -> bool:
        """Enroll baseline paths using persisted filesystem pages and a bounded queue."""
        roots = {"clone": self.home.data / "repositories",
                 "worktree": self.home.data / "worktrees", "archive": self.archive.root}
        for kind in roots:
            db.execute("INSERT OR IGNORE INTO discovery(kind,folder,value) VALUES (?, '', '{}')", (kind,))
        deadline = time.monotonic() + 3
        budget = DISCOVERY_LIMIT
        while budget and time.monotonic() < deadline:
            row = db.execute(
                "SELECT kind,folder,value FROM discovery WHERE value!='done' AND retry_at<=? "
                "ORDER BY rowid LIMIT 1", (self.clock(),)
            ).fetchone()
            if row is None:
                return bool(db.execute("SELECT 1 FROM discovery WHERE value!='done' LIMIT 1").fetchone())
            kind, folder, raw = row
            state = json.loads(raw)
            try:
                consumed = self._discover_folder(db, roots[kind], kind, folder, state, budget)
            except (OSError, Preserve, ValueError) as error:
                if errors is None:
                    raise
                if len(errors) < 32:
                    errors.append({"kind": kind, "name": folder or "(root)",
                                   "reason": "directory discovery: " + type(error).__name__})
                db.execute("UPDATE discovery SET retry_at=? WHERE kind=? AND folder=?",
                           (self.clock() + 900, kind, folder))
                consumed = 1
            budget -= max(1, consumed)
            if durable:
                db.commit()
        return True

    def _discover_folder(self, db: sqlite3.Connection, root: Path, kind: str,
                         folder: str, state: dict, budget: int) -> int:
        path = root / component(folder) if folder else root
        checked(path, missing=True)
        try:
            info = path.lstat()
        except FileNotFoundError:
            db.execute("UPDATE discovery SET value='done' WHERE kind=? AND folder=?", (kind, folder))
            return 0
        identity = (info.st_dev, info.st_ino, info.st_mtime_ns)
        if state.get("identity") != list(identity):
            state = {"identity": list(identity), "offset": 0, "page": []}
        if not state["page"]:
            names, offset, finished = directory_page(path, state["offset"], identity)
            if finished:
                db.execute("UPDATE discovery SET value='done' WHERE kind=? AND folder=?", (kind, folder))
                return 0
            state.update(offset=offset, page=names)
        pending = state["page"]
        for name in pending[:budget]:
            self._enroll(db, kind, folder, path, name)
        count = min(budget, len(pending))
        state["page"] = pending[count:]
        db.execute("UPDATE discovery SET value=? WHERE kind=? AND folder=?",
                   (json.dumps(state), kind, folder))
        return count

    def _enroll(self, db: sqlite3.Connection, kind: str, folder: str, path: Path, name: str) -> None:
        child = path / name
        try:
            component(name)
            info = child.lstat()
        except (FileNotFoundError, Preserve):
            return
        if name.startswith(".retired-"):
            return
        if kind == "archive":
            match = ARCHIVE_NAME.fullmatch(name)
            if match and stat.S_ISREG(info.st_mode):
                register(db, kind, match[1], child, 0)
        elif stat.S_ISDIR(info.st_mode):
            if not folder:
                db.execute("INSERT OR IGNORE INTO discovery(kind,folder,value) VALUES (?, ?, '{}')",
                           (kind, name))
                return
            marker = child / ".git"
            try:
                checked(marker)
                used = max(info.st_mtime, marker.lstat().st_mtime)
            except (FileNotFoundError, Preserve):
                return
            if kind == "clone":
                for label in ("HEAD", "index", "FETCH_HEAD", "logs/HEAD"):
                    activity = marker / label
                    try:
                        checked(activity)
                        used = max(used, activity.stat().st_mtime)
                    except FileNotFoundError:
                        pass
                    except Preserve:
                        used = self.clock()
            register(db, kind, folder + "/" + name, child, used)

    def _closed(self, task_id: str) -> dict:
        path = self.home.supervision(check_task_id(task_id)) / "task.json"
        task = json.loads(read_regular(path))
        if (task["id"] != task_id or task["status"] != "closed"
                or type(task["closed"]) not in (int, float) or not math.isfinite(task["closed"])):
            raise Preserve("task is not verifiably closed")
        session = task.get("session")
        if session:
            code, out, err = bounded_command(["tmux", "has-session", "-t", "=" + session])
            if code == 0:
                raise Busy("task still has a running session")
            absent = re.fullmatch(
                rb"(?:can't find session: [^\r\n]+|no server running on [^\r\n]+|"
                rb"error connecting to [^\r\n]+ \(No such file or directory\))\r?\n?",
                err)
            if code != 1 or out or absent is None:
                raise Preserve("task session liveness could not be established")
        return task

    def _worktree(self, name: str, policy: Policy, dry: bool, *, immediate: bool = False,
                  identity: Optional[tuple] = None) -> int:
        task_id, repository = name.split("/")
        component(repository)
        path = self.home.worktree(check_task_id(task_id), repository)
        checked(path)
        with lease(self.home, "launch:" + task_id, exclusive=True, blocking=False):
            task = self._closed(task_id)
            if not immediate and self.clock() - task["closed"] < policy.worktree_days * DAY:
                raise Preserve("worktree is younger than retention")
            matches = [repo for repo in task["repos"] if repo["path"] == str(path)]
            if len(matches) != 1 or repository not in worktree_names(matches[0]["slug"]):
                raise Preserve("worktree ownership is unknown")
            slug = matches[0]["slug"]
            with lease(self.home, repo_key(slug), exclusive=True, blocking=False):
                if identity is not None and _identity(path) != identity:
                    raise Preserve("managed worktree identity changed")
                proof = GitProof(self.home.repository(*slug.split("/")), expected_slug=slug)
                reclaimed = proof.remove_worktree(path, dry=dry, expected_branch=matches[0]["branch"])
                if not dry:
                    remove_empty_worktree_dir(self.home, task_id)
                return reclaimed

    def stop_worktree(self, task_id: str, repo: dict) -> dict:
        try:
            policy = Policy.load(self.home)
            reclaimed = self._worktree(task_id + "/" + Path(repo["path"]).name, policy,
                                       False, immediate=True)
        except (Preserve, OSError, ValueError, KeyError) as error:
            return {"result": "preserved", "reason": str(error), "path": repo["path"]}
        return {"result": "reclaimed", "bytes": reclaimed, "path": repo["path"]}

    def _ensure_current(self, kind: str, name: str, used: float, identity: tuple,
                        size: int = 0, generation: Optional[int] = None) -> None:
        with catalog(self.home) as db:
            current = db.execute("SELECT used,device,inode,bytes,generation FROM candidates "
                                 "WHERE kind=? AND name=?", (kind, name)).fetchone()
        if (current is None or current[:4] != (used, *identity, size)
                or (generation is not None and current[4] != generation)):
            raise Preserve("managed resource use changed during inspection")

    def _cache(self, name: str, used: float, identity: tuple, size: int, policy: Policy,
               dry: bool, cache_total: int, *, generation: Optional[int] = None) -> int:
        path = ManagedCache(self.home).path(name)
        with lease(self.home, "cache:" + name, exclusive=True, blocking=False):
            if not dry:
                self._ensure_current("cache", name, used, identity, size, generation)
            checked(path)
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or _identity(path) != identity or info.st_size != size):
                raise Preserve("managed cache identity changed")
            if self.clock() - used < policy.cache_days * DAY and (
                    policy.cache_bytes is None or cache_total <= policy.cache_bytes):
                raise Preserve("cache entry is younger than retention")
            require_unused(path)
            if not dry:
                unlink_regular(path, info)
            return size

    def _clone(self, name: str, used: float, identity: tuple, policy: Policy, dry: bool, *,
               generation: Optional[int] = None) -> int:
        key = repo_key(name)
        path = self.home.repository(*name.split("/"))
        path_id = hashlib.sha256(os.fsencode(name)).hexdigest()
        intent = storage_state(self.home) / ("retire-" + path_id + ".json")
        staging = path.with_name(".retired-" + path_id)
        with lease(self.home, key, exclusive=True, blocking=False):
            if not dry:
                self._ensure_current("clone", name, used, identity, generation=generation)
            if any(candidate == self.executing_skill or candidate in self.executing_skill.parents
                   for candidate in (path, staging)):
                raise Preserve("shared clone contains the executing skill")
            checked(staging, missing=True)
            if staging.exists():
                return self._finish_clone(intent, staging, name, dry)
            checked(path)
            if _identity(path) != identity:
                raise Preserve("shared clone identity changed")
            if self.clock() - used < policy.clone_days * DAY:
                raise Preserve("shared clone is younger than retention")
            snapshot, _ = self._clone_snapshot(path)
            inventory = GitProof(path, expected_slug=name).verify_clone()
            require_unused(path)
            after, _ = self._clone_snapshot(path)
            if after != snapshot or _identity(path) != identity:
                raise Preserve("shared clone changed during Git proof")
            if not dry:
                durable_json(intent, {"name": name, "device": identity[0], "inode": identity[1],
                                      "files": snapshot})
                with open_directory(path.parent) as parent:
                    current = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
                    if (current.st_dev, current.st_ino) != identity:
                        raise Preserve("shared clone changed before retirement")
                    os.rename(path.name, staging.name, src_dir_fd=parent, dst_dir_fd=parent)
                    os.fsync(parent)
                return self._finish_clone(intent, staging, name, dry)
            return inventory.bytes

    @staticmethod
    def _clone_snapshot(root: Path) -> tuple:
        inventory = Inventory()
        snapshot = {}
        deadline = time.monotonic() + 3
        for path in tree_files(root, inventory, directories=True):
            info = path.lstat()
            identity = [info.st_dev, info.st_ino, info.st_mode]
            if stat.S_ISREG(info.st_mode):
                digest = hashlib.sha256()
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(fd, "rb") as stream:
                    if _file_version(os.fstat(stream.fileno())) != _file_version(info):
                        raise Preserve("clone changed during retirement inspection")
                    for block in iter(lambda: stream.read(256 * 1024), b""):
                        if time.monotonic() >= deadline:
                            raise Preserve("clone retirement hashing exceeded its budget")
                        digest.update(block)
                    if _file_version(os.fstat(stream.fileno())) != _file_version(info):
                        raise Preserve("clone changed during retirement hashing")
                identity.extend([info.st_size, info.st_mtime_ns, digest.hexdigest()])
            snapshot[path.relative_to(root).as_posix()] = identity
        return snapshot, inventory.bytes

    def _finish_clone(self, intent: Path, staging: Path, name: str, dry: bool) -> int:
        saved = json.loads(read_regular(intent))
        if saved["name"] != name or (saved["device"], saved["inode"]) != _identity(staging):
            raise Preserve("staged clone does not match its retirement intent")
        observed, amount = self._clone_snapshot(staging)
        if any(saved["files"].get(path) != identity for path, identity in observed.items()):
            raise Preserve("staged clone contains new or changed content")
        require_unused(staging)
        if not dry:
            with open_directory(staging) as root:
                root_info = os.fstat(root)
                if (root_info.st_dev, root_info.st_ino) != (saved["device"], saved["inode"]):
                    raise Preserve("staged clone changed before removal")
                for relative, identity in sorted(observed.items(),
                                                 key=lambda item: item[0].count("/"), reverse=True):
                    self._unlink_staged(root, relative, identity, observed)
            with open_directory(staging.parent) as parent:
                info = os.stat(staging.name, dir_fd=parent, follow_symlinks=False)
                if (info.st_dev, info.st_ino) != (saved["device"], saved["inode"]):
                    raise Preserve("staged clone path changed before removal")
                os.rmdir(staging.name, dir_fd=parent)
                os.fsync(parent)
            intent.unlink()
        return amount

    @staticmethod
    def _unlink_staged(root: int, relative: str, identity: list, observed: dict) -> None:
        parts = Path(relative).parts
        parent = os.dup(root)
        try:
            for index, part in enumerate(parts[:-1], 1):
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
                os.close(parent)
                parent = child
                info = os.fstat(parent)
                if [info.st_dev, info.st_ino, info.st_mode] != observed["/".join(parts[:index])]:
                    raise Preserve("staged clone parent changed during removal")
            info = os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
            current = [info.st_dev, info.st_ino, info.st_mode]
            if len(identity) > 3:
                current.extend([info.st_size, info.st_mtime_ns])
            if current != identity[:len(current)]:
                raise Preserve("staged clone changed during removal")
            if stat.S_ISDIR(info.st_mode):
                os.rmdir(parts[-1], dir_fd=parent)
            else:
                os.unlink(parts[-1], dir_fd=parent)
        finally:
            os.close(parent)

    def _archive(self, name: str, policy: Policy, dry: bool) -> ExpirySavings:
        with lease(self.home, "retro-membership", exclusive=True, blocking=False):
            already_expired = self.archive.expiry(name)
            if already_expired is None:
                self._closed(name)
                self._protect_archive(name)
            try:
                return self.archive.expire(name, policy.archive_days * DAY,
                                           lambda members: self.retro.facts(
                                               name, {"reports/index.html": members.get("reports/index.html")},
                                               snapshot=members.get),
                                           dry_run=dry)
            except BlockingIOError as error:
                raise Busy("archive or task records have an active lease") from error

    def _protect_archive(self, name: str) -> None:
        """Recompute scope ranks from authoritative task metadata within a fixed budget."""
        from .retro import DEFAULT_SCOPE

        try:
            state = json.loads(read_regular(self.retro.state_path))
        except FileNotFoundError:
            state = self.retro.state
        scopes = state["scopes"]
        if (state["version"] != 1 or not isinstance(scopes, dict)
                or DEFAULT_SCOPE not in scopes or len(scopes) > 128
                or type(state["keep"]) is not int or state["keep"] < 1):
            raise Preserve("retrospective membership cannot be established")
        if any(type(scope["window"]) is not int or scope["window"] < 1 for scope in scopes.values()):
            raise Preserve("retrospective scope window is invalid")
        if state.get("pending") or state["synthesis"]["needed"]:
            raise Preserve("retrospective has pending evidence synthesis")
        fixtures = set(state["fixtures"])
        rows = []
        deadline = time.monotonic() + 2
        with os.scandir(self.home.supervisor) as directory:
            for index, entry in enumerate(directory):
                if index >= DISCOVERY_LIMIT or time.monotonic() >= deadline:
                    raise Preserve("scope membership inspection exceeds its budget")
                if entry.name not in self.home.RESERVED and entry.is_dir(follow_symlinks=False):
                    with contextlib.suppress(FileNotFoundError):
                        task = json.loads(read_regular(Path(entry.path) / "task.json"))
                        if task["status"] == "closed":
                            rows.append((task["closed"], task["id"], {repo["slug"] for repo in task["repos"]}))
        rows.sort(key=lambda row: row[:2])
        keep = state["keep"]
        if keep and name in {row[1] for row in rows[-keep:]}:
            raise Preserve("archive is in the retrospective keep set")
        for scope in scopes.values():
            window, repo = scope["window"], scope["repo"]
            eligible = [row for row in rows if row[1] not in fixtures and (not repo or repo in row[2])]
            if name in {row[1] for row in eligible[-2 * window:]}:
                raise Preserve("archive is in a retrospective window or baseline")

    def _cache_pressure(self, db: sqlite3.Connection, policy: Policy) -> tuple:
        """Measure only owned, currently matching entries before applying a byte target."""
        if policy.cache_bytes is None:
            return 0, []
        rows = db.execute("SELECT * FROM candidates WHERE kind='cache' ORDER BY used,id LIMIT ?",
                          (CACHE_PRESSURE_LIMIT + 1,)).fetchall()
        if len(rows) > CACHE_PRESSURE_LIMIT:
            return 0, []
        live = []
        total = 0
        cache = ManagedCache(self.home)
        for row in rows:
            _, _, name, _, device, inode, size, _ = row
            try:
                path = cache.path(name)
                checked(path)
                info = path.lstat()
            except (OSError, Preserve):
                continue
            if (stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and
                    (info.st_dev, info.st_ino, info.st_size) == (device, inode, size)):
                total += size
                live.append(row)
        return total, live[:BATCH // 4] if total > policy.cache_bytes else []

    def run(self, *, dry: bool = False, automatic: bool = False) -> dict:
        policy = Policy.load(self.home)
        checked(storage_state(self.home), missing=True)
        now = self.clock()
        result: dict[str, Any] = {"policy": asdict(policy), "dry_run": dry,
                                  "kinds": {kind: {"count": 0, "logical_bytes": 0} for kind in KINDS},
                                  "preserved": [], "errors": [], "remaining": False}
        result["kinds"]["archive"].update(removed_payload_bytes=0, retained_logical_delta_bytes=0)
        with lease(self.home, "sweep", exclusive=True, blocking=False):
            with catalog(self.home) as db:
                due = db.execute("SELECT value FROM state WHERE key='due'").fetchone()
                if automatic and (not policy.automatic or (due and now < float(due[0]))):
                    return dict(result, skipped="automatic sweep is not due")
                before = self._free_space()
                discovery_pending = self._discover(db, result["errors"], durable=not dry)
                if not dry:
                    db.commit()
                cursor = db.execute("SELECT value FROM state WHERE key='cursor'").fetchone()
                after = int(cursor[0]) if cursor else 0
                candidates = db.execute("SELECT * FROM candidates WHERE id>? ORDER BY id LIMIT ?",
                                        (after, BATCH + 1)).fetchall()
                cache_total, priority = self._cache_pressure(db, policy)
                prioritized = {row[0] for row in priority}
                batch = priority + [row for row in candidates if row[0] not in prioritized]
                deadline = time.monotonic() + 20
                visited = set()
                retry = bool(result["errors"])
                for row in batch[:BATCH]:
                    if visited and time.monotonic() >= deadline:
                        break
                    number, kind, name, used, device, inode, size, generation = row
                    visited.add(number)
                    try:
                        if kind == "cache":
                            amount = self._cache(name, used, (device, inode), size, policy, dry,
                                                 cache_total, generation=generation)
                            cache_total -= amount
                        elif kind == "worktree":
                            amount = self._worktree(name, policy, dry, identity=(device, inode))
                        elif kind == "clone":
                            amount = self._clone(name, used, (device, inode), policy, dry,
                                                 generation=generation)
                        elif kind == "archive":
                            savings = self._archive(name, policy, dry)
                            result["kinds"]["archive"]["removed_payload_bytes"] += savings.removed_bytes
                            result["kinds"]["archive"]["retained_logical_delta_bytes"] += savings.retained_bytes
                            amount = savings.net_bytes
                        else:
                            raise Preserve("unknown maintenance candidate kind")
                        if amount or kind in ("cache", "clone"):
                            result["kinds"][kind]["count"] += 1
                            result["kinds"][kind]["logical_bytes"] += amount
                        replacement = kind == "clone" and self.home.repository(*name.split("/")).exists()
                        if not dry and not replacement:
                            db.execute("DELETE FROM candidates WHERE id=? AND generation=?",
                                       (number, generation))
                            db.commit()
                    except Preserve as error:
                        retry |= isinstance(error, Busy)
                        result["preserved"].append({"kind": kind, "name": name, "reason": str(error)})
                    except (ArchiveError, OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
                        retry = True
                        result["errors"].append({"kind": kind, "name": name,
                                                 "reason": type(error).__name__})
                last = after
                for row in candidates:
                    if row[0] not in visited:
                        break
                    last = row[0]
                result["remaining"] = discovery_pending or any(row[0] > last for row in candidates)
                if not dry:
                    db.execute("INSERT OR REPLACE INTO state VALUES ('cursor',?)",
                               (str(last if result["remaining"] else 0),))
                    if automatic:
                        result["next_at"] = self.clock() + (30 if result["remaining"] else 900 if retry else DAY)
                        db.execute("INSERT OR REPLACE INTO state VALUES ('due',?)",
                                   (str(result["next_at"]),))
                    db.commit()
                after_space = self._free_space()
                result["filesystem_free_delta_bytes"] = {
                    device: after_space[device] - start
                    for device, start in before.items() if device in after_space}
                if automatic:
                    durable_json(storage_state(self.home) / "latest.json", result)
        return result

    def _free_space(self) -> dict:
        result = {}
        for _, path in self.home.roots():
            try:
                checked(path)
                device = str(path.stat().st_dev)
                info = os.statvfs(path)
                result[device] = info.f_bavail * info.f_frsize
            except (OSError, Preserve):
                continue
        return result
