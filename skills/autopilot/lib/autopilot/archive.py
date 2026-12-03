"""The cold archive: the raw records of closed tasks, compressed.

    supervisor/archive/manifest.json             what is archived, searchable without opening anything
    supervisor/archive/<task-id>.<hash>.tar.gz   one task's records: ledger, evidence, prompts, analysis, report

``task.json`` is never archived.  It is the small index the rest of autopilot
reads (the task list, lesson validation across tasks), so it stays where it is.

The manifest is the commit record: an archive counts only once the manifest
names it, and an archive's file name carries the hash of its content, so a
new archive never overwrites the one the manifest still names.  The order of
``store`` is the safety argument, and nothing may be reordered:

1. the source files are read once: that snapshot is what gets archived;
2. the archive is packed, read back and compared with the snapshot byte for
   byte, then written under its own name through a scratch file;
3. the manifest is replaced, atomically, by one that names the new archive;
4. the archive the manifest named before, if any, is removed;
5. only then are source files removed, one by one (``_take``), and only
   those that still hold exactly the archived bytes.

All five steps run under the task's lock (``lock.task_lock``), the one every
writer of a task's records in this library holds while it writes.  That lock,
not a check, is what keeps a write from being deleted: a writer either
finishes before step 1, and its bytes are in the snapshot, or starts after
step 5 and finds the task archived (the ledger then refuses to append and
names ``retro restore``).  A program that does not take the lock, a hand edit
for example, is not protected by it; ``_take`` narrows what that can cost (a
file is renamed out of its place and compared there, and put back when it
differs), and the hashes show it afterwards.

A failed write, a full disk or a failed verification ends before step 3 and
deletes nothing.  An interruption between two steps leaves a state ``recover``
repairs from what is on disk: an archive the manifest does not name is removed
when the records it holds are provably elsewhere (in the archive the manifest
does name, or raw), a quarantined file is put back, a scratch file is dropped.
The archive has a lock of its own, so two rollovers cannot interleave their
changes to the manifest.  Reading (``cold``)
decompresses one task into memory and extracts nothing to disk; ``restore``
writes the files back, verified, and drops the archive, so raw and compressed
copies do not both stay for good.
"""
from __future__ import annotations

import contextlib
import gzip
import hashlib
import io
import json
import os
import tarfile
import tempfile
import uuid
import zlib
from html import escape
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional
from urllib.parse import quote

from .ledger import iso
from .lock import LOCK, locked, task_lock

FORMAT, VERSION = "tar+gzip", 1
LOCATOR = "records.html"  # where a task's records are now: the address reports link to
RETAINED = ("task.json", LOCATOR)
LEDGER, HEAD, EVIDENCE = "ledger.jsonl", "ledger.head", "evidence/"  # append-only by contract
IGNORED = (".DS_Store", LOCK)
SCRATCH = ".aptmp"       # a write in progress: `.<name>.<random>.aptmp`
QUARANTINE = ".apgone"   # a source taken out of its place: `.<name>.<random>.apgone`
PACKED = ".tar.gz"
STALE_SCRATCH = 3600.0
ANY_AGE = float("-inf")  # under the lock no write is in progress: every scratch file is a leftover
Reader = Callable[[str], Optional[bytes]]


class ArchiveError(RuntimeError):
    """An archive or its manifest is unknown, missing, corrupt or busy; the message says which."""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_atomic(path: Path, data: bytes) -> bool:
    """Put ``data`` at ``path`` through a scratch file of its own and one rename.

    Returns ``False``, having touched nothing, when the file already holds it.
    The scratch name is unique, so two writers never share one; a failed
    write leaves the previous content and no scratch file.
    """
    if path.exists() and path.read_bytes() == data:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, scratch = tempfile.mkstemp(prefix=".%s." % path.name, suffix=SCRATCH, dir=str(path.parent))
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(scratch, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(scratch)
    return True


def sweep_scratch(directory: Path, older_than: float, now: float) -> List[str]:
    """Remove scratch files a crashed write left under ``directory``.

    Only files with the scratch suffix, and only those last written more than
    ``older_than`` seconds ago: a younger one may belong to a write in progress.
    """
    removed = []
    for path in sorted(directory.rglob("*" + SCRATCH)):
        if now - path.stat().st_mtime >= older_than:
            path.unlink()
            removed.append(str(path))
    return removed


def _order(name: str) -> Any:
    """Small top-level records first, so a reader meets the ledger before the evidence."""
    return ("/" in name, name)


def pack(members: Dict[str, bytes]) -> bytes:
    """A gzip-compressed tar of ``members``; the same members give the same bytes."""
    packed = io.BytesIO()
    with gzip.GzipFile(filename="", fileobj=packed, mode="wb", mtime=0) as stream:
        with tarfile.open(fileobj=stream, mode="w", format=tarfile.PAX_FORMAT) as tar:
            for name in sorted(members, key=_order):
                info = tarfile.TarInfo(name)
                info.size = len(members[name])
                tar.addfile(info, io.BytesIO(members[name]))
    return packed.getvalue()


def unpack(packed: bytes) -> Dict[str, bytes]:
    """Every member of an archive, in memory."""
    with tarfile.open(fileobj=io.BytesIO(packed), mode="r:gz") as tar:
        return {member.name: tar.extractfile(member).read()  # type: ignore[union-attr]
                for member in tar.getmembers()}


def revive(directory: Path, clock: Callable[[], float]) -> bool:
    """Restore the task whose supervisor directory is ``directory`` if it is archived.

    For a writer of that task's records, called while it holds the task's
    lock: the one step that keeps a write from landing beside an archive
    instead of after its content.  ``False`` when there was nothing to restore.

    A manifest that cannot be read stops the write of a task whose ledger is
    not here although its locator page says its records were moved once: its
    chain may be in an archive.  A task whose ledger is raw in its directory
    (every running task) and a task that never had a locator (a new one) are
    not held up by it.
    """
    directory = Path(directory)
    archive = Archive(directory.parent, clock)
    try:
        archived = archive.entry(directory.name) is not None
    except ArchiveError:
        if (directory / "ledger.jsonl").exists() or not (directory / LOCATOR).exists():
            return False
        raise
    if archived:
        archive.restore(directory.name, held=True)
    return archived


class Archive:
    def __init__(self, supervisor: Path, clock: Callable[[], float]):
        """``supervisor`` is the directory that holds the tasks' directories
        (``Home.supervisor``); the archive is its ``archive``."""
        self.supervisor = Path(supervisor)
        self.clock = clock
        self.root = self.supervisor / "archive"
        self.index = self.root / "manifest.json"

    # -- the manifest ------------------------------------------------------

    def manifest(self) -> Dict[str, Any]:
        if not self.index.exists():
            return {"format": FORMAT, "version": VERSION, "tasks": {}}
        try:
            return json.loads(self.index.read_text(encoding="utf-8"))
        except ValueError as error:
            raise ArchiveError(
                "%s is corrupt (%s): which tasks are archived is unknown. The archives beside it "
                "are untouched and open with `tar xzf`; restore the manifest from a backup, or "
                "unpack them by hand and remove it" % (self.index, error))

    def entries(self) -> Dict[str, Dict[str, Any]]:
        """The archived tasks, for reading: nothing is known when the manifest is corrupt
        (``problems`` says so), and nothing is assumed."""
        try:
            return self.manifest()["tasks"]
        except ArchiveError:
            return {}

    def entry(self, task_id: str) -> Optional[Dict[str, Any]]:
        return self.manifest()["tasks"].get(task_id)

    def _save(self, manifest: Dict[str, Any]) -> None:
        write_atomic(self.index, (json.dumps(manifest, sort_keys=True, ensure_ascii=False,
                                             separators=(",", ":")) + "\n").encode("utf-8"))

    @contextlib.contextmanager
    def _locked(self, task_id: str) -> Iterator[None]:
        """The task's lock, which every writer of its records holds while it writes
        (``lock``), then the archive's own (one change to the manifest at a time).
        Always in this order: a writer that revives its task takes them the same way."""
        with task_lock((self.supervisor / task_id)), locked(self.root / LOCK):
            yield

    # -- reading -----------------------------------------------------------

    def _load(self, task_id: str, entry: Dict[str, Any]) -> Dict[str, bytes]:
        """One task's archived files, each checked against the hash in the manifest."""
        path = self.root / entry["archive"]
        if not path.exists():
            raise ArchiveError("the archive of %s is missing (%s): its records are unknown, not "
                               "empty" % (task_id, path))
        try:
            members = unpack(path.read_bytes())
        except (OSError, EOFError, tarfile.TarError, zlib.error) as error:
            raise ArchiveError("the archive of %s is corrupt (%s: %s)" % (task_id, path, error))
        expected = {name: meta["sha256"] for name, meta in entry["files"].items()}
        if {name: sha256(data) for name, data in members.items()} != expected:
            raise ArchiveError("the archive of %s does not match its manifest (%s): a file was "
                               "changed, added or removed" % (task_id, path))
        return members

    def cold(self, task_id: str) -> Optional[Reader]:
        """A reader of one archived task's files by their path in the task directory,
        ``None`` for a task that is not archived.

        The archive is decompressed into memory at the first read and kept for
        this reader's lifetime: one task at a time, nothing written to disk.
        """
        entry = self.entries().get(task_id)
        if entry is None:
            return None
        members: Dict[str, bytes] = {}

        def read(relative: str) -> Optional[bytes]:
            if not members:
                members.update(self._load(task_id, entry))
            return members.get(relative)
        return read

    # -- archiving ---------------------------------------------------------

    def cold_files(self, task_id: str) -> List[str]:
        """The raw files of a task that belong in the archive, as paths in its directory."""
        root = (self.supervisor / task_id)
        names = [path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file()]
        return sorted(name for name in names
                      if name not in RETAINED and not name.endswith((SCRATCH, QUARANTINE, ".tmp"))
                      and name.rsplit("/", 1)[-1] not in IGNORED)

    def store(self, task_id: str, meta: Dict[str, Any]) -> Dict[str, Any]:
        """Archive the raw records of one closed task; see the module text for the order.

        ``meta`` is what the manifest keeps about the task (title, dates,
        outcome, source metadata).  Returns what was done: ``archived`` (a new
        archive was committed), ``cleaned`` (the sources were already in the
        archive and only removed) or ``unchanged`` (there was nothing raw).
        """
        with self._locked(task_id):
            self._recover(task_id)
            root = (self.supervisor / task_id)
            manifest = self.manifest()
            entry = manifest["tasks"].get(task_id)
            snapshot = {name: (root / name).read_bytes() for name in self.cold_files(task_id)}
            result = {"task": task_id, "action": "unchanged", "kept": [],
                      "raw_bytes": sum(len(data) for data in snapshot.values())}
            if not snapshot:
                return result
            archived = self._load(task_id, entry) if entry else {}
            self._refuse_conflicts(task_id, entry)
            if all(archived.get(name) == data for name, data in snapshot.items()):
                result["action"] = "cleaned"
            else:
                members = dict(archived, **snapshot)
                packed = pack(members)
                if unpack(packed) != members:
                    raise ArchiveError("the archive of %s did not read back as written: nothing "
                                       "was published and nothing removed" % task_id)
                name = "%s.%s%s" % (task_id, sha256(packed)[:12], PACKED)
                write_atomic(self.root / name, packed)
                manifest["tasks"][task_id] = dict(
                    meta, archive=name, archive_sha256=sha256(packed), archive_bytes=len(packed),
                    raw_bytes=sum(len(data) for data in members.values()),
                    format=FORMAT, version=VERSION, archived_at=iso(self.clock()),
                    files={name: {"sha256": sha256(data), "bytes": len(data)}
                           for name, data in sorted(members.items())})
                self._save(manifest)
                if entry and entry["archive"] != name:  # superseded only now that the manifest moved on
                    (self.root / entry["archive"]).unlink()
                result["action"] = "archived"
            result["kept"] = [name for name, data in snapshot.items()
                              if not self._take(root / name, data)]
            for folder in sorted({(root / name).parent for name in snapshot} - {root}, reverse=True):
                if not any(folder.iterdir()):
                    folder.rmdir()
            self._locate(task_id, manifest["tasks"][task_id])
            return result

    @staticmethod
    def _take(path: Path, archived: bytes) -> bool:
        """Remove a source that holds exactly the archived bytes; ``False`` when it was kept.

        The caller holds the task's lock, which is what excludes this
        library's writers.  For a program that ignores the lock, the file is
        renamed out of its place first and compared there: bytes written
        through its path before the rename are seen by the comparison, and a
        write through the path after it makes a new file, which is never
        touched.  That does not cover a program that keeps the file open
        across the rename.  A file that differs goes back under its name,
        unless a new one is there, in which case it stays beside it under
        its quarantine name for a person to merge, and ``problems`` reports it.
        """
        gone = path.with_name(".%s.%s%s" % (path.name, uuid.uuid4().hex[:8], QUARANTINE))
        os.rename(path, gone)
        if gone.read_bytes() == archived:
            gone.unlink()
            return True
        with contextlib.suppress(FileExistsError):
            os.link(gone, path)
            gone.unlink()
        return False

    def _recover(self, task_id: str) -> List[str]:
        """Repair what an interrupted run left for one task, from what is on disk.

        - A quarantined source goes back under its name when that name is free.
        - A scratch file in the task's directory is dropped (the lock is held,
          so no restore is writing one).
        - An archive of this task the manifest does not name is removed when
          every file in it is provably elsewhere, byte for byte: in the archive
          the manifest names, or raw in the task's directory.  That rolls back
          a publication that never reached the manifest and finishes one whose
          predecessor was not removed yet.  An archive that holds anything not
          found elsewhere is left alone and reported by ``problems``.
        """
        done = []
        root = (self.supervisor / task_id)
        for gone in sorted(root.rglob(".*" + QUARANTINE)):
            path = gone.with_name(gone.name[1:].rsplit(".", 2)[0])
            with contextlib.suppress(FileExistsError):
                os.link(gone, path)
                gone.unlink()
                done.append("put back %s" % path)
        done += ["dropped %s" % name for name in sweep_scratch(root, ANY_AGE, self.clock())]
        entry = self.manifest()["tasks"].get(task_id)
        named = entry["archive"] if entry else ""
        for path in sorted(self.root.glob("%s.*%s" % (task_id, PACKED))):
            if path.name == named:
                continue
            try:
                extra = unpack(path.read_bytes())
                known = self._load(task_id, entry) if entry else {}
            except (ArchiveError, OSError, EOFError, tarfile.TarError, zlib.error):
                continue
            raw = {name: root / name for name in extra}
            if all(known.get(name) == data or (raw[name].is_file() and raw[name].read_bytes() == data)
                   for name, data in extra.items()):
                path.unlink()
                done.append("removed %s" % path)
        return done

    def restore(self, task_id: str, held: bool = False) -> Dict[str, Any]:
        """Write an archived task's files back, verified, then drop its archive.

        A raw file that is already there stays: it is the same as its archived
        copy, a record that is legitimately rewritten, or a ledger that extends
        the archived one.  A raw append-only record that contradicts its
        archived copy stops the restore (``conflicts``): the archive is the
        only place the archived version exists, so it is not dropped.
        ``held``: the caller already holds the task's lock (a writer reviving
        its task, see ``revive``).
        """
        with locked(self.root / LOCK) if held else self._locked(task_id):
            manifest = self.manifest()
            entry = manifest["tasks"].get(task_id)
            if entry is None:
                raise ArchiveError("task %s is not archived: its records are in %s"
                                   % (task_id, (self.supervisor / task_id)))
            members = self._load(task_id, entry)
            self._refuse_conflicts(task_id, entry)
            root = (self.supervisor / task_id)
            for name, data in members.items():
                if not (root / name).exists():
                    write_atomic(root / name, data)
            del manifest["tasks"][task_id]
            self._save(manifest)
            (self.root / entry["archive"]).unlink()
            self._locate(task_id, None)
            return {"task": task_id, "files": len(members), "directory": str(root)}

    def recover(self) -> List[str]:
        """Repair every task an interrupted run may have left half done; say what was repaired."""
        with locked(self.root / LOCK):
            done = sweep_scratch(self.root, ANY_AGE, self.clock())
            tasks = set(self.manifest()["tasks"])
            tasks |= {path.name.split(".")[0] for path in self.root.glob("*" + PACKED)}
        for task_id in sorted(tasks):
            with self._locked(task_id):
                done += self._recover(task_id)
        return done

    # -- append-only records -----------------------------------------------

    def conflicts(self, task_id: str, entry: Optional[Dict[str, Any]]) -> List[str]:
        """Raw append-only records of an archived task that contradict their archived copy.

        The ledger, its head and the evidence files are append-only by
        contract, so a raw one never replaces an archived one that differs:

        - an evidence file that differs from its archived copy is a conflict;
        - a raw ``ledger.jsonl`` that begins with exactly the archived bytes is
          an extension and supersedes it; one that does not is a conflict;
        - a raw ``ledger.head`` that differs is a conflict unless the raw
          ledger is such an extension, whose head it then is.

        Other records (``analysis.json``, reports, prompts) are rewritten
        legitimately, and the raw file is the current one.  Decided from the
        hashes and sizes in the manifest: nothing is decompressed.
        """
        files = (entry or {"files": {}})["files"]
        root = (self.supervisor / task_id)

        def differs(name: str) -> bool:
            path = root / name
            return name in files and path.is_file() and sha256(path.read_bytes()) != files[name]["sha256"]

        found = [name for name in sorted(files) if name.startswith(EVIDENCE) and differs(name)]
        extended = False
        if differs(LEDGER):
            raw = (root / LEDGER).read_bytes()
            extended = sha256(raw[:files[LEDGER]["bytes"]]) == files[LEDGER]["sha256"]
            if not extended:
                found.append(LEDGER)
        if differs(HEAD) and not extended:
            found.append(HEAD)
        return found

    def conflict_problems(self, task_id: str, entry: Optional[Dict[str, Any]]) -> List[str]:
        return ["%s: the raw %s contradicts its archived copy and is not an extension of it. These "
                "records are append-only, so neither replaces the other and nothing was merged: "
                "both are kept (raw: %s; archived: in %s, which opens with `tar xzf`). Nothing is "
                "archived, restored or removed for this task until you have compared them and "
                "moved the wrong one away" % (
                    task_id, name, (self.supervisor / task_id) / name,
                    self.root / entry["archive"])  # type: ignore[index]
                for name in self.conflicts(task_id, entry)]

    def _refuse_conflicts(self, task_id: str, entry: Optional[Dict[str, Any]]) -> None:
        found = self.conflict_problems(task_id, entry)
        if found:
            raise ArchiveError("; ".join(found))

    # -- where a task's records are ----------------------------------------

    def _locate(self, task_id: str, entry: Optional[Dict[str, Any]]) -> None:
        """Write the task's locator page; the caller holds the task's lock.

        ``supervisor/<task-id>/records.html`` is the one address of a task's
        records that never moves: it is never archived, and it is rewritten
        whenever the records move (archived, restored, archived again under
        another name).  Reports link to it and never to a raw file or to an
        archive, so a link in a report of any age still leads to the records.
        """
        root = (self.supervisor / task_id)
        name = escape(task_id)
        if entry is None:
            state = "The records of this task are raw files in this directory."
            rows = ['<li><a href="%s">%s</a></li>' % (quote(path), escape(path))
                    for path in self.cold_files(task_id)]
        else:
            packed = self.root / entry["archive"]
            state = ('The records of this task are archived in <a href="../%s/%s">%s</a> (%s, %d files, '
                     "%d bytes raw, archived %s)." % (
                         self.root.name, quote(entry["archive"]), escape(entry["archive"]),
                         escape(entry["format"]), len(entry["files"]), entry["raw_bytes"],
                         escape(entry["archived_at"])))
            if not packed.exists():
                state = ("<strong>The archive of this task is missing (%s): its records are unknown, "
                         "not empty.</strong>" % escape(entry["archive"]))
            rows = ["<li><code>%s</code> sha256 <code>%s</code></li>" % (escape(path), meta["sha256"])
                    for path, meta in entry["files"].items()]
        page = (
            '<!doctype html>\n<html lang="en"><head><meta charset="utf-8"><title>%s · records</title>'
            "</head><body>\n<h1>%s</h1>\n<p>%s</p>\n<ul>\n%s\n</ul>\n"
            "<p><code>autopilot ledger %s</code> verifies the evidence chain wherever the records are. "
            "<code>autopilot report %s</code> renders the task's report, and <code>autopilot retro "
            "restore %s</code> writes archived records back as raw files; both are verified against "
            "the hashes above.</p>\n</body></html>\n" % (name, name, state, "\n".join(rows), name, name, name))
        write_atomic(root / LOCATOR, page.encode("utf-8"))

    def locate(self, task_id: str) -> None:
        """Bring a task's locator page up to date with where its records are now."""
        with task_lock((self.supervisor / task_id)):
            self._locate(task_id, self.entries().get(task_id))

    # -- honesty -----------------------------------------------------------

    def problems(self, deep: bool = False) -> List[str]:
        """Unknown, missing and corrupt archives.  ``deep`` also decompresses each one
        and checks every file's hash; without it only presence and size are checked."""
        try:
            tasks = self.manifest()["tasks"]
        except ArchiveError as error:
            return [str(error)]
        found = []
        for task_id, entry in sorted(tasks.items()):
            path = self.root / entry["archive"]
            try:
                if deep:
                    self._load(task_id, entry)
                elif not path.exists() or path.stat().st_size != entry["archive_bytes"]:
                    raise ArchiveError("the archive of %s is missing or not the size its manifest "
                                       "records (%s)" % (task_id, path))
            except ArchiveError as error:
                found.append(str(error))
            found += self.conflict_problems(task_id, entry)
        found += ["quarantined file %s: a source that changed while it was being archived and whose "
                  "name was taken by a newer file meanwhile. It holds bytes that are in no archive: "
                  "merge it by hand, then remove it" % path
                  for path in sorted(self.supervisor.rglob(".*" + QUARANTINE))]
        named = {entry["archive"] for entry in tasks.values()}
        for path in sorted(self.root.glob("*" + PACKED)):
            if path.name not in named:
                found.append("unknown archive %s: the manifest does not name it, and it holds "
                             "records found nowhere else or cannot be read; it was left alone"
                             % path)
        return found
