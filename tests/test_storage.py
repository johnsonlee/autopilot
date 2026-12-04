"""Policy and filesystem boundaries for managed storage."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

from tests.support import Case

from autopilot import storage
from autopilot.home import Home
from autopilot.storage import (Busy, Inventory, Policy, Preserve, bounded_command, checked,
                               component, durable_json, lease, open_directory, read_regular,
                               require_unused, tree_files, unlink_regular, validate_roots)


class StorageTest(Case):
    def config(self, content):
        path = self.home.config / "maintenance.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(content))

    def test_defaults_and_strict_policy_validation(self):
        self.assertEqual(Policy.load(self.home), Policy(7, 30, 60, 180, None, True))
        self.config({"cache_days": 4, "archive_days": 5, "cache_bytes": 0, "automatic": False})
        self.assertEqual(Policy.load(self.home), Policy(4, 30, 60, 5, 0, False))
        for content, message in (
                ([], "keys"), ({"unrecognized": 1}, "keys"),
                ({"clone_days": 0}, "integer"), ({"worktree_days": True}, "integer"),
                ({"cache_days": 36501}, "integer"), ({"archive_days": 7}, "greater"),
                ({"archive_days": 6}, "greater"), ({"cache_bytes": -1}, "nonnegative"),
                ({"cache_bytes": 1.5}, "nonnegative"), ({"automatic": 1}, "true or false")):
            with self.subTest(content=content):
                self.config(content)
                with self.assertRaisesRegex(Preserve, message):
                    Policy.load(self.home)

    def test_rejects_traversal_non_directories_and_symlinked_or_overlapping_roots(self):
        self.assertEqual(component("owner.repo-1"), "owner.repo-1")
        for invalid in ("..", ".", "/tmp", "", "relative/name"):
            with self.assertRaises(Preserve):
                component(invalid)
        with self.assertRaises(Preserve):
            checked(Path("relative"))
        with self.assertRaises(Preserve):
            checked(self.root / "sub" / ".." / "private")
        with self.assertRaises(FileNotFoundError):
            checked(self.root / "absent")
        regular = self.root / "regular"
        regular.write_text("ordinary data")
        with self.assertRaises(Preserve):
            checked(regular / "sub")
        alternate = self.root / "destination"
        alternate.mkdir()
        alias = self.root / "alias"
        alias.symlink_to(alternate)
        with self.assertRaises(Preserve):
            checked(alias / "managed", missing=True)
        symlinked = Home(self.home.root, self.home.data, self.home.config, alias)
        with self.assertRaisesRegex(Preserve, "symbolic"):
            validate_roots(symlinked)
        for overlap in (self.home.root, self.home.root / "nested"):
            nested = Home(self.home.root, self.home.data, self.home.config, overlap)
            with self.assertRaisesRegex(Preserve, "overlapping"):
                validate_roots(nested)
        self.assertEqual(regular.read_text(), "ordinary data")

    def test_anchored_reads_and_removal_compare_file_identity(self):
        original = self.root / "original"
        original.write_bytes(b"small")
        self.assertEqual(read_regular(original), b"small")
        with self.assertRaises(Preserve):
            read_regular(original, 2)
        with self.assertRaises(Preserve):
            read_regular(self.root)
        path = self.root / "alias"
        path.symlink_to(original)
        with self.assertRaises(OSError):
            read_regular(path, anchors=False)
        path.unlink()
        os.link(original, path)
        with self.assertRaises(Preserve):
            read_regular(original)
        path.unlink()
        snapshot = original.lstat()
        original.write_bytes(b"different")
        with self.assertRaisesRegex(Preserve, "changed"):
            unlink_regular(original, snapshot)
        unlink_regular(original, original.lstat())
        self.assertFalse(original.exists())
        for name in (Path("relative"), self.root / "parent" / ".."):
            with self.assertRaises(Preserve):
                with open_directory(name):
                    self.fail("unsafe descriptor")
        destination = self.root / "data.json"
        durable_json(destination, {"safe": True})
        self.assertEqual(json.loads(destination.read_text()), {"safe": True})
        with mock.patch.object(storage, "MAX_METADATA", 2):
            with self.assertRaises(Preserve):
                durable_json(destination, {"safe": False})
        self.assertEqual(json.loads(destination.read_text()), {"safe": True})
        with mock.patch.object(os, "replace", side_effect=OSError("disk failure")):
            with self.assertRaises(OSError):
                durable_json(destination, {"safe": False})
        self.assertEqual(list(self.root.glob(".storage-*")), [])

    def test_lease_conflict_and_unsafe_lock_identity(self):
        with lease(self.home, "short"):
            with lease(self.home, "short"):
                with self.assertRaises(Busy):
                    with lease(self.home, "short", exclusive=True, blocking=False):
                        self.fail("lease must belong to the reader")
        with lease(self.home, "short", exclusive=True, blocking=False):
            with self.assertRaises(Busy):
                with lease(self.home, "short", blocking=False):
                    self.fail("lease must belong to the writer")
        root = self.home.root / "maintenance" / "leases"
        lock_file, = root.iterdir()
        os.link(lock_file, root / "other")
        with self.assertRaises(Preserve):
            with lease(self.home, "short"):
                self.fail("invalid lease")

    def test_process_probes_have_time_output_and_exit_limits(self):
        argv = [sys.executable, "-c"]
        code, output, error = bounded_command([*argv, "import sys; print('out'); print('err', file=sys.stderr)"])
        self.assertEqual((code, output, error), (0, b"out\n", b"err\n"))
        with self.assertRaises(Preserve):
            bounded_command([*argv, "print('x'*20000)"], limit=1024)
        with self.assertRaises(Preserve):
            bounded_command([*argv, "import time; time.sleep(5)"], timeout=.05)
        with self.assertRaises(Preserve):
            bounded_command([*argv, "import os,time; os.close(1); os.close(2); time.sleep(5)"], timeout=.1)
        path = self.root / "file"
        path.write_text("data")
        for probe in ((0, b"pid\n", b""), (1, b"", b"unsafe"), (2, b"", b""), (1, b"", b"")):
            with mock.patch("shutil.which", return_value="/lsof"), \
                    mock.patch.object(storage, "bounded_command", return_value=probe):
                if probe == (1, b"", b""):
                    require_unused(path)
                else:
                    with self.assertRaises(Preserve):
                        require_unused(path)
        with mock.patch("shutil.which", return_value=None), mock.patch.object(Path, "is_dir", return_value=False):
            with self.assertRaisesRegex(Preserve, "unavailable"):
                require_unused(path)

    def test_candidate_tree_does_not_cross_symlinks_and_has_finite_budgets(self):
        tree = self.root / "tree"
        tree.mkdir()
        inner = tree / "inner"
        inner.mkdir()
        payload = inner / "bytes"
        payload.write_bytes(b"some")
        inventory = Inventory()
        self.assertEqual(list(tree_files(tree, inventory, directories=True)), [inner, payload])
        self.assertEqual((inventory.paths, inventory.bytes), (2, 4))
        with mock.patch.object(storage, "MAX_FILES", 1), self.assertRaises(Preserve):
            list(tree_files(tree, Inventory()))
        with mock.patch.object(storage, "MAX_BYTES", 3), self.assertRaises(Preserve):
            list(tree_files(tree, Inventory()))
        bad = inner / "bad"
        bad.symlink_to(self.root)
        with self.assertRaises(Preserve):
            list(tree_files(tree, Inventory()))
        bad.unlink()
        with self.assertRaises(Preserve):
            list(tree_files(payload, Inventory()))
        branch = tree
        for _ in range(34):
            branch /= "a"
            branch.mkdir()
        with self.assertRaisesRegex(Preserve, "nesting"):
            list(tree_files(tree, Inventory()))

    def test_linux_probe_preserves_open_and_mapped_paths_and_ambiguous_processes(self):
        proc = self.root / "proc"
        child = proc / "123"
        fds = child / "fd"
        fds.mkdir(parents=True)
        (proc / "self").mkdir()
        held = self.root / "held"
        held.mkdir()
        file = held / "file"
        file.write_text("unrelated file")
        for name in ("cwd", "root", "exe"):
            (child / name).symlink_to(self.root)
        (child / "maps").write_text("4000-4006 rw-p 00 00:00 0\n")
        (child / "stat").write_text("123 (example) R")
        storage._require_unused_proc(held, proc)
        (fds / "1").symlink_to(file)
        with self.assertRaises(Busy):
            storage._require_unused_proc(held, proc)
        (fds / "1").unlink()
        (child / "maps").write_text("4000-4006 rw-p 00 00:00 0 " + str(file) + "\n")
        with self.assertRaises(Busy):
            storage._require_unused_proc(held, proc)
        (child / "maps").unlink()
        with self.assertRaisesRegex(Preserve, "lost a live process path"):
            storage._require_unused_proc(held, proc)
        (child / "stat").write_text("123 (example) Z")
        storage._require_unused_proc(held, proc)
        with mock.patch.object(os, "geteuid", return_value=os.geteuid() + 1):
            storage._require_unused_proc(held, proc)
        with mock.patch("time.monotonic", side_effect=[0, 10]):
            with self.assertRaisesRegex(Preserve, "inspection exceeded"):
                storage._require_unused_proc(held, proc)
        with mock.patch("shutil.which", return_value=None), mock.patch.object(
                Path, "is_dir", return_value=True), mock.patch.object(storage, "_require_unused_proc") as fallback:
            require_unused(held)
        fallback.assert_called_once_with(held)

    def test_directory_pages_decode_both_supported_kernel_formats(self):
        import ctypes
        import struct
        from types import SimpleNamespace
        from autopilot.directory_page import directory_page

        folder = self.root / "directory"
        folder.mkdir()
        info = folder.stat()
        identity = info.st_dev, info.st_ino, info.st_mtime_ns
        with self.assertRaisesRegex(Preserve, "changed during discovery"):
            directory_page(folder, 0, (0, 0, 0))

        def packet(size=32, name_at=19, name=b"test"):
            buf = bytearray(32)
            struct.pack_into("=H", buf, 16, size)
            buf[name_at:name_at + len(name)] = name
            return bytes(buf)

        for platform, label, data, outcome in (
                ("linux", "getdents64", packet(), ["test"]),
                ("darwin", "__getdirentries64", packet(name_at=21), ["test"]),
                ("linux", "getdents64", packet(name=b".."), []),
                ("linux", "getdents64", packet(size=10), Preserve),
                ("darwin", "__getdirentries64", None, OSError),
                ("invalid", "getdents64", packet(), Preserve),
                ("darwin", "unavailable", packet(), Preserve)):
            def read(_fd, buffer, _length, *rest):
                if data is None:
                    return -1
                ctypes.memmove(buffer, data, len(data))
                return len(data)

            with self.subTest(platform=platform, data=data), mock.patch("sys.platform", platform), \
                    mock.patch.object(ctypes, "CDLL", return_value=SimpleNamespace(**{label: read})):
                if isinstance(outcome, type):
                    with self.assertRaises(outcome):
                        directory_page(folder, 0, identity)
                else:
                    names, _, done = directory_page(folder, 0, identity)
                    self.assertEqual(names, outcome)
                    self.assertFalse(done)

    def test_managed_read_rejects_growth_and_tree_scan_rejects_mount_crossing(self):
        from types import SimpleNamespace

        folder = self.root / "folder"
        folder.mkdir()
        file = folder / "data"
        file.write_bytes(b"payload grew")
        info = file.lstat()
        with mock.patch.object(os, "fstat", return_value=SimpleNamespace(
                st_mode=info.st_mode, st_nlink=1, st_size=1)):
            with self.assertRaisesRegex(Preserve, "read budget"):
                read_regular(file, 2)
        lstat = type(folder).lstat

        def stdev(path):
            info = lstat(path)
            if path == folder:
                return SimpleNamespace(st_dev=info.st_dev + 1, st_mode=info.st_mode)
            return info

        with mock.patch.object(type(folder), "lstat", autospec=True, side_effect=stdev):
            with self.assertRaisesRegex(Preserve, "crosses a filesystem"):
                list(tree_files(folder, Inventory()))
        self.assertTrue(file.exists())

    def test_directory_changed_during_read_and_process_disappeared(self):
        from types import SimpleNamespace
        from autopilot.directory_page import directory_page

        folder = self.root / "dir"
        folder.mkdir()
        info = folder.lstat()
        original = (info.st_dev, info.st_ino, info.st_mtime_ns)
        changed = SimpleNamespace(st_dev=info.st_dev, st_ino=info.st_ino,
                                  st_mtime_ns=info.st_mtime_ns + 1)
        with mock.patch.object(os, "fstat", side_effect=[info, changed]):
            with self.assertRaisesRegex(Preserve, "changed during discovery"):
                directory_page(folder, 0, original)
        process = self.root / "proc/123"
        process.mkdir(parents=True)
        # Model an exit between listing the PID and reading its paths.
        with mock.patch.object(type(process), "exists", return_value=False):
            storage._require_unused_proc(folder, process.parent)

    def test_candidate_inspection_refuses_a_nested_foreign_device(self):
        from types import SimpleNamespace

        root = self.root / "managed"
        root.mkdir()
        child = root / "foreign"
        child.mkdir()
        info = child.stat()
        entry = SimpleNamespace(path=str(child), stat=lambda **_: SimpleNamespace(
            st_dev=info.st_dev + 1, st_mode=info.st_mode))

        class Listing:
            def __enter__(self):
                return iter((entry,))

            def __exit__(self, *error):
                return False

        with mock.patch.object(os, "scandir", return_value=Listing()):
            with self.assertRaisesRegex(Preserve, "crosses a filesystem"):
                list(tree_files(root, Inventory()))
        self.assertTrue(child.is_dir())
