"""The cold archive: nothing is deleted that was not archived and verified first."""
import errno
import json
import os
import re
import threading
import time
from pathlib import Path
from unittest import mock

from tests.support import Case

from autopilot import archive as archive_module
from autopilot.archive import (LOCATOR, QUARANTINE, SCRATCH, STALE_SCRATCH, Archive, ArchiveError, pack, revive,
                               sha256, sweep_scratch, unpack, write_atomic)
from autopilot.ledger import Ledger
from autopilot.lock import LOCK, locked, task_lock

FILES = {
    "task.json": b'{"id": "t1"}\n',
    "ledger.jsonl": b'{"seq": 1}\n',
    "ledger.head": b'{"seq": 1}',
    "analysis.json": b'{"verdict": "achieved"}\n',
    "evidence/00001-prompt.txt": "screen ✔ café\n".encode("utf-8"),
    "evidence/00002-observation.txt": bytes(range(256)),
    "prompts/round-1.md": b"Do it.\n",
    "prompts/.DS_Store": b"finder",
    "reports/index.html": b"<html>report</html>\n",
}
COLD = sorted(name for name in FILES if name not in ("task.json", "prompts/.DS_Store"))


class ArchiveCase(Case):
    def setUp(self):
        super().setUp()
        self.archive = Archive(self.home.supervisor, self.clock)

    def make(self, task_id="t1", files=FILES):
        root = self.home.supervision(task_id)
        for name, data in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(data)
        return root

    def raw(self, task_id="t1"):
        root = self.home.supervision(task_id)
        return {path.relative_to(root).as_posix(): path.read_bytes()
                for path in sorted(root.rglob("*")) if path.is_file()}

    def packed(self):
        return sorted(path.name for path in self.archive.root.glob("*.tar.gz"))

    def assert_round_trip(self, expected=FILES, task_id="t1"):
        """Restoring gives back every archived file, byte for byte, and drops the archive."""
        self.archive.restore(task_id)
        raw = self.raw(task_id)
        raw.pop(LOCK, None)
        locator = raw.pop(LOCATOR).decode("utf-8")
        self.assertIn("The records of this task are raw files in this directory.", locator)
        for target in re.findall(r'href="([^"]+)"', locator):
            self.assertTrue((self.home.supervision(task_id) / target).exists(), target)
        self.assertEqual(raw, dict(expected))
        mine = [name for name in self.packed() if name.startswith(task_id + ".")]
        self.assertEqual((mine, self.archive.entry(task_id)), ([], None))


class StoreTest(ArchiveCase):
    def test_every_archived_file_round_trips_byte_for_byte_with_matching_hashes(self):
        root = self.make()
        result = self.archive.store("t1", {"title": "Demo", "outcome": "achieved"})
        self.assertEqual((result["action"], result["kept"]), ("archived", []))
        self.assertEqual(result["raw_bytes"], sum(len(FILES[name]) for name in COLD))
        self.assertEqual(sorted(self.raw()), [LOCK, "prompts/.DS_Store", LOCATOR, "task.json"])
        self.assertFalse((root / "evidence").exists() or (root / "reports").exists())
        self.assertTrue((root / "prompts").is_dir())  # still holds a file that is not a record
        entry = self.archive.entry("t1")
        self.assertEqual((entry["title"], entry["outcome"], entry["format"], entry["version"]),
                         ("Demo", "achieved", "tar+gzip", 1))
        self.assertEqual({name: meta["sha256"] for name, meta in entry["files"].items()},
                         {name: sha256(FILES[name]) for name in COLD})
        self.assertEqual(entry["archive"], "t1.%s.tar.gz" % entry["archive_sha256"][:12])
        self.assertEqual(entry["archive_bytes"], (self.archive.root / entry["archive"]).stat().st_size)
        cold = self.archive.cold("t1")
        self.assertEqual({name: cold(name) for name in COLD}, {name: FILES[name] for name in COLD})
        self.assertIsNone(cold("task.json"))
        self.assertIsNone(self.archive.cold("never-archived"))
        self.assertEqual(self.archive.problems(deep=True) + self.archive.problems(), [])
        self.assert_round_trip()
        with self.assertRaisesRegex(ArchiveError, "t1 is not archived"):
            self.archive.restore("t1")

    def test_the_same_members_always_pack_to_the_same_bytes(self):
        members = {"evidence/b.txt": b"b", "ledger.jsonl": b"l", "analysis.json": b"a"}
        self.assertEqual(pack(members), pack(dict(reversed(list(members.items())))))
        self.assertEqual(unpack(pack(members)), members)

    def test_a_repeated_run_creates_no_second_archive_and_does_not_grow_disk_use(self):
        self.make()
        self.archive.store("t1", {})
        before = {path: path.read_bytes() for path in sorted(self.home.supervisor.rglob("*")) if path.is_file()}
        again = self.archive.store("t1", {})
        self.assertEqual((again["action"], again["raw_bytes"]), ("unchanged", 0))
        after = {path: path.read_bytes() for path in sorted(self.home.supervisor.rglob("*")) if path.is_file()}
        self.assertEqual(after, before)
        self.assertEqual(len(self.packed()), 1)
        self.assertEqual(self.archive.store("empty", {})["action"], "unchanged")
        self.assertIsNone(self.archive.entry("empty"))

    def test_an_interruption_between_publishing_and_cleanup_loses_nothing(self):
        self.make()
        with mock.patch.object(Archive, "_take", side_effect=RuntimeError("power cut")):
            with self.assertRaisesRegex(RuntimeError, "power cut"):
                self.archive.store("t1", {})
        self.assertEqual({name: self.raw()[name] for name in FILES}, FILES)  # every source still raw
        self.assertEqual(len(self.packed()), 1)
        cold = self.archive.cold("t1")
        self.assertEqual({name: cold(name) for name in COLD}, {name: FILES[name] for name in COLD})
        size = (self.archive.root / self.packed()[0]).stat().st_size
        resumed = self.archive.store("t1", {})
        self.assertEqual((resumed["action"], resumed["kept"]), ("cleaned", []))
        self.assertEqual(sorted(self.raw()), [LOCK, "prompts/.DS_Store", LOCATOR, "task.json"])
        self.assertEqual((len(self.packed()), (self.archive.root / self.packed()[0]).stat().st_size), (1, size))
        self.assert_round_trip()

    def test_a_full_disk_or_failed_write_publishes_nothing_and_deletes_nothing(self):
        self.make()
        full = OSError(errno.ENOSPC, "No space left on device")
        with mock.patch("autopilot.archive.os.fsync", side_effect=full):
            with self.assertRaises(OSError):
                self.archive.store("t1", {})
        self.assertEqual({name: self.raw()[name] for name in FILES}, FILES)
        self.assertEqual([path.name for path in self.archive.root.iterdir()], [LOCK])  # no archive, no scratch
        self.assertIsNone(self.archive.entry("t1"))
        with mock.patch("autopilot.archive.unpack", return_value={"ledger.jsonl": b"other"}):
            with self.assertRaisesRegex(ArchiveError, "did not read back as written"):
                self.archive.store("t1", {})
        self.assertEqual({name: self.raw()[name] for name in FILES}, FILES)
        self.assertEqual(self.packed(), [])

    def test_a_corrupt_missing_or_unknown_archive_is_reported_and_nothing_is_deleted_for_it(self):
        root = self.make()
        self.archive.store("t1", {})
        packed = self.archive.root / self.packed()[0]
        intact = packed.read_bytes()
        packed.write_bytes(b"not a gzip stream")
        with self.assertRaisesRegex(ArchiveError, "archive of t1 is corrupt"):
            self.archive.cold("t1")("ledger.jsonl")
        self.assertIn("archive of t1 is corrupt", self.archive.problems(deep=True)[0])
        self.assertIn("missing or not the size", self.archive.problems()[0])
        (root / "ledger.jsonl").write_bytes(b"raw again\n")
        with self.assertRaisesRegex(ArchiveError, "corrupt"):
            self.archive.store("t1", {})
        self.assertEqual((root / "ledger.jsonl").read_bytes(), b"raw again\n")  # unverified: not deleted
        with self.assertRaisesRegex(ArchiveError, "corrupt"):
            self.archive.restore("t1")
        packed.write_bytes(pack({"ledger.jsonl": b"forged"}))
        with self.assertRaisesRegex(ArchiveError, "does not match its manifest"):
            self.archive.cold("t1")("ledger.jsonl")
        packed.unlink()
        with self.assertRaisesRegex(ArchiveError, "archive of t1 is missing"):
            self.archive.cold("t1")("ledger.jsonl")
        self.assertIn("missing", self.archive.problems()[0])
        packed.write_bytes(intact)
        (root / "ledger.jsonl").unlink()
        stray = self.archive.root / "t1.000000000000.tar.gz"
        stray.write_bytes(b"garbage")
        orphan = self.archive.root / "t9.111111111111.tar.gz"
        orphan.write_bytes(pack({"ledger.jsonl": b"found nowhere else"}))
        self.assertEqual(self.archive.recover(), [])  # neither is provably held elsewhere: left alone
        self.assertEqual([problem.split(":")[0] for problem in self.archive.problems()],
                         ["unknown archive %s" % stray, "unknown archive %s" % orphan])
        stray.unlink()
        orphan.unlink()
        self.assert_round_trip()

    def test_a_corrupt_manifest_is_unknown_not_empty(self):
        self.make()
        self.archive.store("t1", {})
        self.archive.index.write_text("{ not json")
        self.assertEqual(self.archive.entries(), {})
        self.assertIsNone(self.archive.cold("t1"))
        self.assertIn("which tasks are archived is unknown", self.archive.problems()[0])
        self.make("t2")
        for call in (lambda: self.archive.store("t2", {}), lambda: self.archive.entry("t1"),
                     lambda: self.archive.restore("t1"), self.archive.recover):
            with self.assertRaisesRegex(ArchiveError, "is corrupt"):
                call()
        self.assertEqual(sorted(self.raw("t2")), sorted(list(FILES) + [LOCK]))


class ConcurrentSourceTest(ArchiveCase):
    def test_a_source_that_changes_during_archiving_is_kept_and_merged_by_the_next_run(self):
        root = self.make()
        save = Archive._save

        def save_then_write(archive, manifest):
            save(archive, manifest)
            with (root / "ledger.jsonl").open("ab") as handle:  # a program that ignores the lock
                handle.write(b'{"seq": 2}\n')

        with mock.patch.object(Archive, "_save", save_then_write):
            first = self.archive.store("t1", {})
        newer = FILES["ledger.jsonl"] + b'{"seq": 2}\n'
        self.assertEqual((first["action"], first["kept"]), ("archived", ["ledger.jsonl"]))
        self.assertEqual(sorted(self.raw()), [LOCK, "ledger.jsonl", "prompts/.DS_Store", LOCATOR, "task.json"])
        self.assertEqual((root / "ledger.jsonl").read_bytes(), newer)
        self.assertEqual(self.archive.cold("t1")("ledger.jsonl"), FILES["ledger.jsonl"])
        second = self.archive.store("t1", {})
        self.assertEqual((second["action"], second["kept"], len(self.packed())), ("archived", [], 1))
        self.assertEqual(self.archive.cold("t1")("ledger.jsonl"), newer)
        self.assertEqual(self.archive.problems(deep=True), [])
        self.assert_round_trip(dict(FILES, **{"ledger.jsonl": newer}))

    def test_a_raw_file_newer_than_its_archived_copy_survives_a_restore(self):
        root = self.make()
        self.archive.store("t1", {})
        (root / "analysis.json").write_bytes(b'{"verdict": "partial"}\n')
        self.assert_round_trip(dict(FILES, **{"analysis.json": b'{"verdict": "partial"}\n'}))

    def test_bytes_written_between_the_comparison_and_the_removal_are_not_deleted(self):
        """DRAFT-FINDINGS-1: a writer that puts new bytes at the path just before the
        archive side's read returns.  The file was renamed out of its place first, so
        the write makes a new file, and only the verified old one is removed."""
        root = self.make()
        path = root / "ledger.jsonl"
        read = Path.read_bytes

        def read_then_write(self_path):
            data = read(self_path)
            if self_path.name.endswith(QUARANTINE):
                path.write_bytes(b"new-unarchived-record")
            return data

        with mock.patch.object(Path, "read_bytes", read_then_write):
            self.assertTrue(Archive._take(path, FILES["ledger.jsonl"]))
        self.assertEqual(path.read_bytes(), b"new-unarchived-record")
        self.assertEqual(list(root.glob(".*" + QUARANTINE)), [])

    def test_a_changed_file_goes_back_or_stays_beside_a_newer_one_and_recovery_puts_it_back(self):
        root = self.make()
        path = root / "ledger.jsonl"
        self.assertFalse(Archive._take(path, b"what was archived"))
        self.assertEqual((path.read_bytes(), list(root.glob(".*" + QUARANTINE))), (FILES["ledger.jsonl"], []))
        rename = os.rename

        def rename_then_recreate(source, target):
            rename(source, target)
            path.write_bytes(b"a newer file")

        with mock.patch("autopilot.archive.os.rename", rename_then_recreate):
            self.assertFalse(Archive._take(path, b"what was archived"))
        quarantined = list(root.glob(".*" + QUARANTINE))
        self.assertEqual((path.read_bytes(), quarantined[0].read_bytes()), (b"a newer file", FILES["ledger.jsonl"]))
        self.assertNotIn(quarantined[0].name, self.archive.cold_files("t1"))
        self.archive.store("t0", {})  # makes the archive's directory
        self.assertEqual(self.archive._recover("t1"), [])  # the name is taken: both stay
        path.unlink()
        self.assertEqual(self.archive._recover("t1"), ["put back %s" % path])
        self.assertEqual((path.read_bytes(), list(root.glob(".*" + QUARANTINE))), (FILES["ledger.jsonl"], []))

    def test_a_writer_that_holds_the_file_open_when_archiving_starts_has_its_bytes_archived(self):
        """DRAFT-FINDINGS-4: the ledger append and the archive take the same lock, so
        archiving waits for a write in progress and archives what it wrote."""
        root = self.make(files={"task.json": b"{}"})
        ledger = Ledger(root, self.clock)
        ledger.append("first", {})
        opened, release = threading.Event(), threading.Event()
        open_file = Path.open

        def open_and_hold(path, *args, **kwargs):
            handle = open_file(path, *args, **kwargs)
            if path.name == "ledger.jsonl" and args[:1] == ("a",):
                opened.set()
                release.wait(10)
            return handle

        results = {}
        with mock.patch.object(Path, "open", open_and_hold):
            writer = threading.Thread(target=lambda: results.update(entry=ledger.append("late", {})))
            writer.start()
            self.assertTrue(opened.wait(10))
            archiver = threading.Thread(target=lambda: results.update(stored=self.archive.store("t1", {})))
            archiver.start()
            time.sleep(0.3)
            self.assertTrue(archiver.is_alive())  # waiting for the writer's lock, nothing read yet
            release.set()
            writer.join(10)
            archiver.join(10)
        self.assertEqual((results["entry"]["seq"], results["stored"]["action"], results["stored"]["kept"]),
                         (2, "archived", []))
        self.assertFalse((root / "ledger.jsonl").exists())
        archived = Ledger(root, self.clock, cold=self.archive.cold("t1"))
        self.assertEqual([entry["kind"] for entry in archived.entries()], ["first", "late"])
        self.assertEqual(archived.verify(), [])

    def test_a_writer_that_existed_before_archiving_continues_the_archived_chain(self):
        """DRAFT-FINDINGS-6: no second chain from seq 1 over the archived one."""
        root = self.make(files={"task.json": b"{}"})
        writer = Ledger(root, self.clock)
        first = writer.append("before-archive", {}, evidence="screen")
        self.archive.store("t1", {})
        self.assertFalse((root / "ledger.jsonl").exists())
        second = writer.append("after-archive", {})
        self.assertEqual((second["seq"], second["prev"]), (2, first["hash"]))
        self.assertIsNone(self.archive.entry("t1"))  # restored inside the same lock
        reader = Ledger(root, self.clock, cold=self.archive.cold("t1"))
        self.assertEqual([entry["kind"] for entry in reader.entries()], ["before-archive", "after-archive"])
        self.assertEqual(reader.verify(), [])
        (root / "ledger.head").write_text(json.dumps({"seq": 9, "hash": "x"}))  # a mismatch, then archived
        self.archive.store("t1", {})
        recovered = writer.recover("head was edited")
        self.assertEqual((recovered["seq"], recovered["prev"]), (3, second["hash"]))
        self.archive.store("t1", {})
        self.archive.index.write_text("{ not json")
        with self.assertRaisesRegex(ArchiveError, "is corrupt"):
            writer.append("blind", {})  # an archive that cannot be read: nothing is appended
        self.assertFalse((root / "ledger.jsonl").exists())
        running = Ledger(self.make("t2", files={"task.json": b"{}"}), self.clock)
        self.assertEqual(running.append("task", {})["seq"], 1)  # a new task was never archived
        self.assertEqual(running.append("note", {})["seq"], 2)  # and a raw ledger is not held up

    def test_revive_only_concerns_a_task_directory_of_a_home(self):
        elsewhere = self.root / "elsewhere" / "t1"
        self.assertFalse(revive(elsewhere, self.clock))
        self.assertEqual(Ledger(elsewhere, self.clock).append("note", {})["seq"], 1)
        root = self.make()
        self.assertFalse(revive(root, self.clock))
        self.archive.store("t1", {})
        with task_lock(root):
            self.assertTrue(revive(root, self.clock))
        self.assertEqual((root / "ledger.jsonl").read_bytes(), FILES["ledger.jsonl"])


class AppendOnlyTest(ArchiveCase):
    """CHECKPOINT 1: an append-only record never replaces an archived copy that differs."""

    def archived(self):
        root = self.make()
        self.archive.store("t1", {})
        return root, self.archive.entry("t1")["archive"]

    def assert_both_kept(self, root, packed, name, raw):
        self.assertEqual((root / name).read_bytes(), raw)
        self.assertEqual(self.packed(), [packed])
        self.assertEqual(self.archive.cold("t1")(name), FILES[name])
        self.assertIn("t1: the raw %s contradicts its archived copy" % name, self.archive.problems()[0])

    def test_a_restore_keeps_the_archive_when_a_raw_ledger_contradicts_the_archived_one(self):
        root, packed = self.archived()
        (root / "ledger.jsonl").write_bytes(b'{"seq": 9}\n')
        with self.assertRaisesRegex(ArchiveError, "the raw ledger.jsonl contradicts its archived copy"):
            self.archive.restore("t1")
        self.assert_both_kept(root, packed, "ledger.jsonl", b'{"seq": 9}\n')
        with self.assertRaisesRegex(ArchiveError, "contradicts"):
            Ledger(root, self.clock).append("note", {})  # nor does a writer continue either chain
        self.assert_both_kept(root, packed, "ledger.jsonl", b'{"seq": 9}\n')
        (root / "ledger.jsonl").rename(root / "ledger.jsonl.mine")  # a person moved one away
        self.assertEqual(self.archive.problems(), [])
        self.archive.restore("t1")
        self.assertEqual((root / "ledger.jsonl").read_bytes(), FILES["ledger.jsonl"])

    def test_a_rollover_archives_nothing_when_a_raw_ledger_contradicts_the_archived_one(self):
        root, packed = self.archived()
        (root / "ledger.jsonl").write_bytes(b'{"seq": 9}\n')
        (root / "analysis.json").write_bytes(b'{"verdict": "partial"}\n')
        with self.assertRaisesRegex(ArchiveError, "the raw ledger.jsonl contradicts its archived copy"):
            self.archive.store("t1", {})
        self.assert_both_kept(root, packed, "ledger.jsonl", b'{"seq": 9}\n')
        self.assertEqual((root / "analysis.json").read_bytes(), b'{"verdict": "partial"}\n')  # nothing removed

    def test_a_raw_ledger_that_begins_with_the_archived_bytes_supersedes_it_with_its_head(self):
        root, packed = self.archived()
        longer = FILES["ledger.jsonl"] + b'{"seq": 2}\n'
        (root / "ledger.jsonl").write_bytes(longer)
        (root / "ledger.head").write_bytes(b'{"seq": 2}')
        self.assertEqual((self.archive.conflicts("t1", self.archive.entry("t1")), self.archive.problems()), ([], []))
        self.assertEqual(self.archive.store("t1", {})["action"], "archived")
        self.assertEqual((self.archive.cold("t1")("ledger.jsonl"), self.archive.cold("t1")("ledger.head")),
                         (longer, b'{"seq": 2}'))
        self.assertNotEqual(self.packed(), [packed])
        (root / "ledger.jsonl").write_bytes(longer + b'{"seq": 3}\n')
        self.assert_round_trip(dict(FILES, **{"ledger.jsonl": longer + b'{"seq": 3}\n', "ledger.head": b'{"seq": 2}'}))

    def test_an_evidence_file_or_a_head_that_differs_is_a_conflict_and_a_rewritten_record_is_not(self):
        root, packed = self.archived()
        entry = self.archive.entry("t1")
        (root / "analysis.json").write_bytes(b'{"verdict": "partial"}\n')
        (root / "ledger.jsonl").write_bytes(FILES["ledger.jsonl"])  # the same bytes: no contradiction
        (root / "evidence").mkdir()
        (root / "evidence" / "00009-new.txt").write_bytes(b"not in the archive")
        self.assertEqual(self.archive.conflicts("t1", entry), [])
        (root / "evidence" / "00001-prompt.txt").write_bytes(b"another screen")
        (root / "ledger.head").write_bytes(b'{"seq": 7}')
        self.assertEqual(self.archive.conflicts("t1", entry), ["evidence/00001-prompt.txt", "ledger.head"])
        for change in (lambda: self.archive.store("t1", {}), lambda: self.archive.restore("t1")):
            with self.assertRaisesRegex(ArchiveError, "raw evidence/00001-prompt.txt contradicts.+raw ledger.head"):
                change()
        self.assert_both_kept(root, packed, "evidence/00001-prompt.txt", b"another screen")
        self.assertEqual(self.archive.conflicts("never-archived", None), [])

    def test_a_quarantined_file_left_for_a_person_is_reported(self):
        root, _packed = self.archived()
        left = root / (".ledger.jsonl.0a1b2c3d" + QUARANTINE)
        left.write_bytes(b"bytes that are in no archive")
        (root / "ledger.jsonl").write_bytes(FILES["ledger.jsonl"])  # the name is taken: it cannot go back
        self.assertEqual(self.archive.recover(), [])
        self.assertEqual(self.archive.problems(), [
            "quarantined file %s: a source that changed while it was being archived and whose name was taken "
            "by a newer file meanwhile. It holds bytes that are in no archive: merge it by hand, then remove it"
            % left])


class CommitTest(ArchiveCase):
    def replaced_with_a_failing_manifest_save(self):
        """An archive exists; a new raw file makes the next run replace it; that run's
        manifest save fails after the new archive was written."""
        root = self.make()
        self.archive.store("t1", {})
        (root / "evidence").mkdir()
        (root / "evidence" / "00003-note.txt").write_bytes(b"written later\n")
        with mock.patch.object(Archive, "_save", side_effect=OSError("disk went away")):
            with self.assertRaisesRegex(OSError, "disk went away"):
                self.archive.store("t1", {})
        return root

    def test_a_failed_manifest_save_after_replacing_an_archive_leaves_a_consistent_pair(self):
        """DRAFT-FINDINGS-1 point 3 and DRAFT-FINDINGS-2: the retry completes and the
        ledger archived before still reads byte for byte."""
        root = self.replaced_with_a_failing_manifest_save()
        self.assertEqual(len(self.packed()), 2)  # the old pair is intact, the new archive uncommitted
        self.assertEqual((root / "evidence" / "00003-note.txt").read_bytes(), b"written later\n")
        self.assertEqual(self.archive.cold("t1")("ledger.jsonl"), FILES["ledger.jsonl"])
        reader = Ledger(root, self.clock, cold=self.archive.cold("t1"))
        self.assertEqual(reader.entries(), [{"seq": 1}])
        self.assertEqual(self.archive.problems(deep=True)[0].split(":")[0],
                         "unknown archive %s" % (self.archive.root / sorted(
                             set(self.packed()) - {self.archive.entry("t1")["archive"]})[0]))
        retried = self.archive.store("t1", {})
        self.assertEqual((retried["action"], retried["kept"], len(self.packed())), ("archived", [], 1))
        self.assertEqual(self.archive.problems(deep=True), [])
        self.assertEqual(self.archive.cold("t1")("ledger.jsonl"), FILES["ledger.jsonl"])
        self.assert_round_trip(dict(FILES, **{"evidence/00003-note.txt": b"written later\n"}))

    def test_recovery_rolls_back_an_uncommitted_archive_and_finishes_a_committed_one(self):
        self.replaced_with_a_failing_manifest_save()
        old = self.archive.root / self.archive.entry("t1")["archive"]
        kept = old.read_bytes()
        uncommitted = sorted(set(self.packed()) - {old.name})[0]
        self.assertEqual(self.archive.recover(), ["removed %s" % (self.archive.root / uncommitted)])
        self.assertEqual(self.packed(), [old.name])
        self.archive.store("t1", {})
        self.assertNotEqual(self.packed(), [old.name])
        old.write_bytes(kept)  # as if the run had stopped before removing its predecessor
        self.assertEqual(self.archive.recover(), ["removed %s" % old])
        self.assertEqual((len(self.packed()), self.archive.problems(deep=True)), (1, []))

    def test_two_publications_at_once_both_reach_the_manifest(self):
        for task_id in ("t1", "t2", "t3", "t4"):
            self.make(task_id)
        barrier = threading.Barrier(4)
        failures = []

        def publish(task_id):
            try:
                barrier.wait(10)
                Archive(self.home.supervisor, self.clock).store(task_id, {"title": task_id})
            except Exception as error:  # noqa: BLE001 - reported below
                failures.append(error)

        threads = [threading.Thread(target=publish, args=(task_id,)) for task_id in ("t1", "t2", "t3", "t4")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertEqual(failures, [])
        self.assertEqual(sorted(self.archive.entries()), ["t1", "t2", "t3", "t4"])
        self.assertEqual((len(self.packed()), self.archive.problems(deep=True)), (4, []))
        for task_id in ("t1", "t2", "t3", "t4"):
            self.assert_round_trip(task_id=task_id)

    def test_atomic_writes_use_their_own_scratch_file_and_leave_none(self):
        target = self.root / "shared" / "file.json"
        self.assertTrue(write_atomic(target, b"one"))
        self.assertFalse(write_atomic(target, b"one"))
        barrier = threading.Barrier(2)

        def write(data):
            barrier.wait(10)
            for _ in range(50):
                write_atomic(target, data)

        threads = [threading.Thread(target=write, args=(data,)) for data in (b"a" * 4096, b"b" * 4096)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertIn(target.read_bytes(), (b"a" * 4096, b"b" * 4096))
        self.assertEqual([path.name for path in target.parent.iterdir()], ["file.json"])
        with mock.patch("autopilot.archive.os.replace", side_effect=OSError("no")):
            with self.assertRaises(OSError):
                write_atomic(target, b"two")
        self.assertEqual([path.name for path in target.parent.iterdir()], ["file.json"])

    def test_leftover_scratch_files_are_swept_only_when_no_write_can_own_them(self):
        folder = self.root / "retro"
        folder.mkdir()
        old, young = folder / (".state.json.a1" + SCRATCH), folder / (".state.json.b2" + SCRATCH)
        old.write_bytes(b"left by a crash")
        young.write_bytes(b"a write in progress")
        now = time.time()
        os.utime(old, (now - STALE_SCRATCH - 5, now - STALE_SCRATCH - 5))
        self.assertEqual(sweep_scratch(folder, STALE_SCRATCH, now), [str(old)])
        self.assertEqual([path.name for path in folder.iterdir()], [young.name])
        root = self.make()
        self.archive.store("t1", {})
        mine = self.archive.root / (".manifest.json.c3" + SCRATCH)
        theirs = root / (".ledger.jsonl.d4" + SCRATCH)
        mine.write_bytes(b"x")
        theirs.write_bytes(b"y")
        self.assertEqual(self.archive.recover(), [str(mine), "dropped %s" % theirs])  # the locks are held

    def test_the_lock_excludes_and_is_released_by_an_error(self):
        path = self.root / "locks" / LOCK
        with self.assertRaises(ValueError):
            with locked(path):
                raise ValueError("inside")
        order = []

        def second():
            with locked(path):
                order.append("second")

        with locked(path):
            thread = threading.Thread(target=second)
            thread.start()
            time.sleep(0.2)
            order.append("first")
        thread.join(10)
        self.assertEqual(order, ["first", "second"])
        self.assertIs(archive_module.LOCK, LOCK)
