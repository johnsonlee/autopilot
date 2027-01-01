"""Real Git, archive, process and CLI regression fixtures in a four-root home."""
import json
import os
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

from tests.support import Case, SKILL

from autopilot import maintenance
from autopilot.archive import ArchiveExpired, REPORT
from autopilot.home import BASES, Home
from autopilot.ledger import Ledger
from autopilot.maintenance import ManagedCache, catalog, register
from autopilot.storage import DAY, Policy, Preserve
from autopilot.task import Task


class MaintenanceTest(Case):
    def setUp(self):
        super().setUp()
        for kind, (variable, _) in BASES.items():
            self.env[variable] = str(self.root / "xdg" / kind)
        self.home = Home.from_env(self.env)

    def git(self, *args, cwd=None):
        process = subprocess.run(["git", *map(str, args)], cwd=cwd, env=self.env,
                                 text=True, capture_output=True, timeout=12)
        self.assertEqual(process.returncode, 0, process.stderr)
        return process.stdout

    def cli(self, *args, code=0):
        result = subprocess.run([sys.executable, str(SKILL / "bin/autopilot"), "--json", *args],
                                cwd=self.root, env=self.env, text=True, capture_output=True, timeout=50)
        self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
        return json.loads(result.stdout)

    def policy(self, **config):
        self.home.config.mkdir(parents=True, exist_ok=True)
        (self.home.config / "maintenance.json").write_text(json.dumps(config))

    def remote(self):
        remote = self.root / "source"
        self.git("init", "-b", "main", remote)
        (remote / "tracked.txt").write_text("published\n")
        self.git("add", "tracked.txt", cwd=remote)
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "commit", "-m", "initial", cwd=remote)
        return remote

    def old_archive(self, now, *, evidence=True, report_html=None):
        app = self.app(clock=lambda: now - 200 * DAY)
        task = Task.create(self.home, "History", now - 201 * DAY, "history")
        ledger = Ledger(task.dir, lambda: now - 200 * DAY)
        words = ("amber", "beech", "copper", "dahlia", "elm", "fern", "grass", "hazel", "iris", "juniper")
        payload = " ".join(random.Random(7).choices(words, k=16000)) if evidence else "original task records"
        ledger.append("task", {"title": "History"}, evidence=payload)
        task.close("achieved", now - 200 * DAY)
        task.save()
        if report_html is not False:
            report = task.dir / REPORT
            report.parent.mkdir()
            report.write_text(report_html if report_html is not None else
                              '<a href="../records.html">Task records</a>')
        app.archive.store(task.id, {})
        entry = app.archive.entry(task.id)
        recent = Task.create(self.home, "Recent", now - DAY, "recent")
        recent.close("achieved", now - DAY)
        recent.save()
        retro = app.retro
        retro.keep(1)
        retro.fixture([task.id])
        retro.save()
        return task, app.archive.root / entry["archive"]

    def test_positive_cli_removes_real_payloads_for_all_four_storage_classes(self):
        self.verify_four_class_reclamation(self.cli)

    def test_in_process_cli_reclaims_all_four_classes_and_rebuilds_history(self):
        from autopilot.runner import Runner

        def cli(*args, code=0):
            actual, text = self.run_cli("--json", *args, runner=Runner(), clock=time.time)
            self.assertEqual(actual, code, text)
            return json.loads(text)

        self.verify_four_class_reclamation(cli)

    def verify_four_class_reclamation(self, cli):
        now = time.time()
        self.policy(automatic=False)
        remote = self.remote()
        cli("task", "new", "--title", "Example", "--agent", "codex",
                 "--id", "example", "--repo", str(remote))
        worktree = self.home.worktree("example", "source")
        clone = self.home.repository("local", "source")
        self.git("push", "origin", "autopilot/example", cwd=worktree)
        task = Task.load(self.home, "example")
        task.close("achieved", now - 40 * DAY)
        task.save()
        cache = ManagedCache(self.home, lambda: now - 8 * DAY)
        with cache.writer("disposable") as output:
            output.write_bytes(b"seeded managed cache bytes")
        unknown = self.home.cache / "previously-unmanaged"
        unknown.write_bytes(b"keep")
        archived, packed = self.old_archive(now)
        with catalog(self.home) as db, db:
            db.execute("UPDATE candidates SET used=? WHERE kind='clone'", (now - 61 * DAY,))

        payloads = dict(cache=cache.path("disposable"), worktree=worktree, clone=clone, archive=packed)
        self.assertEqual({kind for kind, path in payloads.items() if path.exists()}, set(payloads))
        dry = cli("maintenance", "--dry-run")
        self.assertGreater(dry["kinds"]["worktree"]["logical_bytes"], 0)
        self.assertTrue(all(path.exists() for path in payloads.values()))
        actual = cli("maintenance")
        expected = {kind: 1 for kind in payloads}
        self.assertEqual({kind: result["count"] for kind, result in actual["kinds"].items()},
                         expected, actual)
        self.assertTrue(all(result["logical_bytes"] > 0 for result in actual["kinds"].values()))
        self.assertEqual([kind for kind, path in payloads.items() if path.exists()], [])
        self.assertEqual(unknown.read_bytes(), b"keep")
        self.assertTrue((archived.dir / REPORT).is_file())
        self.assertIn("Historical task report", (archived.dir / "records.html").read_text())
        self.assertEqual(cli("ledger", archived.id, code=1)["records"], "expired")
        self.assertEqual(cli("retro", "restore", archived.id, code=1)["records"], "expired")
        self.assertEqual(cli("report", archived.id)["records"], "expired")
        cli("retro", "refresh", "--rebuild")
        index = json.loads((self.home.retro / "index.json").read_text())
        self.assertEqual(index["facts"][archived.id]["ledger"]["historical_chain"], "intact")
        self.assertEqual(index["facts"][archived.id]["ledger"]["chain"], "expired")
        repeated = cli("maintenance")
        self.assertFalse(any(result["count"] for result in repeated["kinds"].values()))
        with self.assertRaises(ArchiveExpired):
            Ledger(archived.dir, time.time).append("task")

    def test_cache_and_clone_recheck_used_after_catalog_snapshot(self):
        store = ManagedCache(self.home, self.clock)
        with store.writer("sample") as output:
            output.write_bytes(b"data")
        with catalog(self.home) as db:
            used, device, inode, size = db.execute(
                "SELECT used,device,inode,bytes FROM candidates WHERE kind='cache'").fetchone()
        self.clock.sleep(8 * DAY)
        with store.reader("sample"):
            pass
        with self.assertRaisesRegex(Preserve, "use changed"):
            self.app().maintenance._cache("sample", used, (device, inode), size, Policy(), False, size)
        self.assertEqual(store.path("sample").read_bytes(), b"data")

        clone = self.home.repository("owner", "repo")
        clone.mkdir(parents=True)
        with catalog(self.home) as db, db:
            register(db, "clone", "owner/repo", clone, used)
            row = db.execute("SELECT device,inode FROM candidates WHERE kind='clone'").fetchone()
            register(db, "clone", "owner/repo", clone, self.clock(), touch=True)
        with self.assertRaisesRegex(Preserve, "use changed"):
            self.app().maintenance._clone("owner/repo", used, row, Policy(), False)

    def test_legacy_discovery_resumes_past_budget_after_reopening_database(self):
        manager = self.app().maintenance
        for name in ("one", "two", "three", "four", "five"):
            path = self.home.repository("owner", name)
            (path / ".git").mkdir(parents=True)
        with mock.patch.object(maintenance, "DISCOVERY_LIMIT", 2):
            for _ in range(16):
                with catalog(self.home) as db, db:
                    pending = manager._discover(db)
                if not pending:
                    break
        self.assertFalse(pending)
        with catalog(self.home) as db:
            registered = db.execute("SELECT name FROM candidates WHERE kind='clone'").fetchall()
        self.assertEqual({row[0] for row in registered},
                         {"owner/one", "owner/two", "owner/three", "owner/four", "owner/five"})

    def test_clone_recovery_preserves_added_and_modified_content(self):
        manager, clone, identity = self.stage_clone()
        with mock.patch.object(manager, "_finish_clone", side_effect=OSError("injected interruption")):
            with self.assertRaises(OSError):
                manager._clone("local/source", 0, identity, Policy(), False)
        staging, = clone.parent.glob(".retired-*")
        original = (staging / "tracked.txt").read_bytes()
        note = staging / "untracked.txt"
        note.write_text("keep this")
        with self.assertRaisesRegex(Preserve, "new or changed"):
            manager._clone("local/source", 0, identity, Policy(), False)
        self.assertTrue(note.is_file())
        note.unlink()
        tracked = staging / "tracked.txt"
        modified = tracked.stat()
        tracked.write_text("unpublished replacement")
        with self.assertRaisesRegex(Preserve, "new or changed"):
            manager._clone("local/source", 0, identity, Policy(), False)
        self.assertEqual(tracked.read_text(), "unpublished replacement")
        tracked.write_bytes(original)
        os.utime(tracked, ns=(modified.st_atime_ns, modified.st_mtime_ns))
        self.assertGreater(manager._clone("local/source", 0, identity, Policy(), False), 0)
        self.assertFalse(staging.exists())

    def test_ledger_append_through_a_symlinked_temporary_parent(self):
        with tempfile.TemporaryDirectory() as destination:
            alias = self.root / "alias"
            alias.symlink_to(destination, target_is_directory=True)
            ledger = Ledger(alias / "example", self.clock)
            ledger.append("task")
            self.assertEqual(ledger.verify(), [])

    def holder(self, path):
        process = subprocess.Popen(
            [sys.executable, "-c", "import sys; f=open(sys.argv[1],'rb'); "
             "print('ready',flush=True); sys.stdin.read()", str(path)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=self.env, text=True)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait, 5)
        self.addCleanup(process.stdin.close)
        self.assertEqual(process.stdout.readline(), "ready\n")
        return process

    def test_archive_and_recovery_preserve_payload_open_in_an_external_process(self):
        now = self.clock()
        task, packed = self.old_archive(now)
        app = self.app()
        archive = app.archive
        summarize = lambda files: app.retro.facts(
            task.id, {REPORT: files.get(REPORT)}, snapshot=files.get)
        reader = archive.cold(task.id)
        process = self.holder(packed)
        with self.assertRaisesRegex(Preserve, "open in a process"):
            archive.expire(task.id, 180 * DAY, summarize)
        self.assertIsNone(archive.expiry(task.id))
        process.stdin.close()
        process.wait(5)
        with mock.patch.object(archive, "_finish_expiry", side_effect=OSError("lost power")):
            with self.assertRaises(OSError):
                archive.expire(task.id, 180 * DAY, summarize)
        self.assertTrue(packed.exists())
        self.assertIsNotNone(archive.expiry(task.id))
        with self.assertRaises(ArchiveExpired):
            reader("ledger.jsonl")
        process = self.holder(packed)
        self.assertIn("deferred", archive.recover()[0])
        self.assertTrue(packed.exists())
        process.stdin.close()
        process.wait(5)
        self.assertIn("completed", archive.recover()[0])
        self.assertFalse(packed.exists())

    def stage_clone(self):
        source = self.remote()
        clone = self.home.repository("local", "source")
        clone.parent.mkdir(parents=True)
        self.git("clone", "--no-hardlinks", source, clone)
        manager = self.app().maintenance
        with catalog(self.home) as db, db:
            register(db, "clone", "local/source", clone, 0)
            identity = db.execute("SELECT device,inode FROM candidates").fetchone()
        return manager, clone, identity

    def test_clone_initial_retirement_keeps_data_added_after_git_proof(self):
        manager, clone, identity = self.stage_clone()
        real_probe = maintenance.require_unused

        def changed(path):
            if path == clone:
                (path / "late-note").write_text("new work")
                (path / "tracked.txt").write_text("new edits")
            return real_probe(path)

        with mock.patch.object(maintenance, "require_unused", side_effect=changed):
            with self.assertRaisesRegex(Preserve, "changed during Git proof"):
                manager._clone("local/source", 0, identity, Policy(), False)
        self.assertEqual((clone / "late-note").read_text(), "new work")
        self.assertEqual((clone / "tracked.txt").read_text(), "new edits")

    def test_staged_clone_unlink_stays_inside_root_despite_parent_symlink_swap(self):
        manager, clone, identity = self.stage_clone()
        source = self.root / "source"
        nested = source / "nested"
        nested.mkdir()
        (nested / "tracked.txt").write_text("still published")
        self.git("add", "nested/tracked.txt", cwd=source)
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "commit", "-m", "add nested file", cwd=source)
        self.git("pull", "--ff-only", cwd=clone)
        outside = self.root / "outside"
        real_unlink = manager._unlink_staged

        def swap(root, relative, snapshot, observed):
            if relative == "nested/tracked.txt":
                staged, = clone.parent.glob(".retired-*")
                (staged / "nested").rename(outside)
                (staged / "nested").symlink_to(outside, target_is_directory=True)
            return real_unlink(root, relative, snapshot, observed)

        with mock.patch.object(manager, "_unlink_staged", side_effect=swap):
            with self.assertRaises(OSError):
                manager._clone("local/source", 0, identity, Policy(), False)
        self.assertEqual((outside / "tracked.txt").read_text(), "still published")

    def test_clone_recovery_can_finish_a_partially_deleted_verified_snapshot(self):
        manager, clone, identity = self.stage_clone()
        real_unlink = manager._unlink_staged
        removed = []

        def fail_after_one(root, relative, snapshot, observed):
            if removed:
                raise OSError("injected after partial unlink")
            real_unlink(root, relative, snapshot, observed)
            removed.append(relative)

        with mock.patch.object(manager, "_unlink_staged", side_effect=fail_after_one):
            with self.assertRaises(OSError):
                manager._clone("local/source", 0, identity, Policy(), False)
        self.assertTrue(removed)
        self.assertGreater(manager._clone("local/source", 0, identity, Policy(), False), 0)
        self.assertFalse(list(clone.parent.glob(".retired-*")))

    def test_automatic_worker_progresses_during_competing_live_watch_commands(self):
        import shutil

        binary = shutil.which("tmux")
        if binary is None:
            self.skipTest("tmux is required for a real watch")
        socket = self.root / "tmux"
        socket.mkdir()
        self.env["TMUX_TMPDIR"] = str(socket)
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"
        self.env["PATH"] = os.pathsep.join((os.path.dirname(binary), "/usr/sbin", os.defpath))
        self.env.pop("TMUX", None)

        def tmux(*args):
            return subprocess.run(["tmux", *args], env=self.env, cwd=self.root,
                                  text=True, capture_output=True, timeout=10)

        self.addCleanup(tmux, "kill-server")
        for name in ("watch-one", "watch-two"):
            task = Task.create(self.home, name, time.time(), name)
            task.data["session"] = "autopilot-" + name
            task.save()
            Ledger(task.dir, time.time).append("task")
            result = tmux("new-session", "-d", "-s", task.data["session"], "sleep 30")
            self.assertEqual(result.returncode, 0, result.stderr)
        store = ManagedCache(self.home, lambda: time.time() - 8 * DAY)
        with store.writer("unattended") as output:
            output.write_bytes(b"remove during watch")
        commands = []
        for name in ("watch-one", "watch-two"):
            command = subprocess.Popen(
                [sys.executable, str(SKILL / "bin/autopilot"), "--json", "watch",
                 name, "--timeout", "8", "--interval", ".1", "--quiet", "30"],
                cwd=self.root, env=self.env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            commands.append(command)
        latest = self.home.root / "maintenance" / "latest.json"
        try:
            until = time.monotonic() + 6
            while not latest.exists() and time.monotonic() < until:
                time.sleep(.05)
            self.assertTrue(latest.exists())
            self.assertTrue(all(command.poll() is None for command in commands))
            report = json.loads(latest.read_text())
            self.assertFalse(store.path("unattended").exists(), report)
            result = report["kinds"]["cache"]
            self.assertEqual(result, {"count": 1, "logical_bytes": len(b"remove during watch")})
            for command in commands:
                output, error = command.communicate(timeout=12)
                self.assertEqual(command.returncode, 0, (output, error))
                self.assertEqual(json.loads(output)["event"], "timeout")
        finally:
            for command in commands:
                if command.poll() is None:
                    command.kill()
                    command.communicate()

    def test_closed_task_requires_specific_proof_of_tmux_absence(self):
        manager = self.app().maintenance
        task = Task.create(self.home, "Previously active", self.clock(), "previous")
        task.close("achieved", self.clock())
        task.data["session"] = "autopilot-previous"
        task.save()
        for probe, eligible in (
                ((0, b"", b""), False), ((127, b"", b""), False),
                ((1, b"", b"error connecting to /tmp/test (Permission denied)\n"), False),
                ((1, b"", b"error connecting to /tmp/test (Connection refused)\n"), False),
                ((1, b"partial", b"can't find session: =autopilot-previous\n"), False),
                ((1, b"", b"can't find session: =autopilot-previous\n"), True),
                ((1, b"", b"no server running on /tmp/test\n"), True),
                ((1, b"", b"error connecting to /tmp/test (No such file or directory)\n"), True)):
            with self.subTest(probe=probe), mock.patch.object(
                    maintenance, "bounded_command", return_value=probe):
                if eligible:
                    self.assertEqual(manager._closed(task.id)["status"], "closed")
                else:
                    with self.assertRaises(Preserve):
                        manager._closed(task.id)

    def test_in_process_cli_policy_boundaries_pressure_and_repeated_reports(self):
        self.policy(cache_days=7, worktree_days=30, clone_days=60, archive_days=180,
                    cache_bytes=7, automatic=False)
        future = self.clock()
        for name, age, contents in (("boundary", 7 * DAY, b"timed"),
                                    ("pressure", 1, b"pressure"),
                                    ("fresh", 0, b"fresh")):
            managed = ManagedCache(self.home, lambda: future - age)
            with managed.writer(name) as output:
                output.write_bytes(contents)
        code, preview = self.run_cli("--json", "maintenance", "--dry-run")
        self.assertEqual(code, 0, preview)
        self.assertEqual(json.loads(preview)["kinds"]["cache"], {"count": 2, "logical_bytes": 13})
        self.assertTrue(ManagedCache(self.home).path("boundary").exists())
        code, applied = self.run_cli("--json", "maintenance")
        self.assertEqual(code, 0, applied)
        self.assertEqual(json.loads(applied)["kinds"]["cache"], {"count": 2, "logical_bytes": 13})
        self.assertFalse(ManagedCache(self.home).path("boundary").exists())
        self.assertFalse(ManagedCache(self.home).path("pressure").exists())
        self.assertTrue(ManagedCache(self.home).path("fresh").exists())
        code, repeated = self.run_cli("--json", "maintenance")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(repeated)["kinds"]["cache"], {"count": 0, "logical_bytes": 0})
        self.policy(cache_days=2, archive_days=2)
        code, invalid = self.run_cli("--json", "maintenance")
        self.assertEqual(code, 2)
        self.assertIn("greater", json.loads(invalid)["error"])

    def test_an_expired_cache_reader_writer_and_external_file_are_preserved(self):
        old = self.clock() - 8 * DAY
        cache = ManagedCache(self.home, lambda: old)
        for name in ("leased", "in-process", "reclaim"):
            with cache.writer(name) as output:
                output.write_bytes(b"registered payload")
        unknown = cache.path("unknown")
        unknown.write_bytes(b"unmanaged")
        with self.assertRaisesRegex(Preserve, "unmanaged"):
            with cache.writer("unknown") as output:
                output.write_bytes(b"must not replace")
        with self.assertRaisesRegex(Preserve, "unmanaged"):
            with cache.reader("unknown"):
                self.fail("unknown cache must stay outside the managed API")
        with self.assertRaisesRegex(Preserve, "regular file"):
            with cache.writer("bad") as output:
                output.symlink_to(unknown)
        process = self.holder(cache.path("in-process"))
        with cache.reader("leased") as leased:
            code, run = self.run_cli("--json", "maintenance")
            self.assertEqual(code, 0, run)
            report = json.loads(run)
            self.assertEqual(report["kinds"]["cache"]["count"], 1)
            self.assertEqual({item["name"] for item in report["preserved"]}, {"in-process", "leased"})
            self.assertTrue(leased.exists())
        process.stdin.close()
        process.wait(5)
        self.assertEqual(unknown.read_bytes(), b"unmanaged")
        self.assertEqual(self.run_cli("--json", "maintenance")[0], 0)
        self.assertFalse(cache.path("leased").exists())
        self.assertFalse(cache.path("in-process").exists())

    def test_batched_reclamation_advances_past_an_active_oldest_lease(self):
        cache = ManagedCache(self.home, lambda: 0)
        for index in range(25):
            with cache.writer("entry-%02d" % index) as output:
                output.write_bytes(b"payload")
        with cache.reader("entry-00"):
            first = self.app().maintenance.run()
            self.assertTrue(first["remaining"])
            self.assertEqual(first["kinds"]["cache"]["count"], 15)
            second = self.app().maintenance.run()
            self.assertFalse(second["remaining"])
            self.assertEqual(second["kinds"]["cache"]["count"], 9)
        self.assertEqual(self.app().maintenance.run()["kinds"]["cache"]["count"], 1)

    def test_legacy_discovery_advances_through_thousands_of_entries(self):
        manager = self.app().maintenance
        home = self.home.data / "repositories" / "owner"
        home.mkdir(parents=True)
        for index in range(2048):
            (home / ("clone-%04d" % index) / ".git").mkdir(parents=True)
        pages = 0
        with mock.patch.object(maintenance, "DISCOVERY_LIMIT", 127):
            for _ in range(40):
                pages += 1
                with catalog(self.home) as db, db:
                    if not manager._discover(db):
                        break
            else:
                self.fail("legacy directory scan did not finish")
        self.assertGreater(pages, 16)
        with catalog(self.home) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM candidates").fetchone(), (2048,))

    def test_ordinary_legacy_clone_uses_default_idle_boundary(self):
        source = self.remote()
        clone = self.home.repository("local", "source")
        clone.parent.mkdir(parents=True)
        self.git("clone", "--no-hardlinks", source, clone)
        old = 1_600_000_000.0
        for item in (clone, clone / ".git", clone / ".git/HEAD", clone / ".git/index",
                     clone / ".git/logs/HEAD"):
            os.utime(item, (old, old))
        before = self.app(clock=lambda: old + 60 * DAY - 1).maintenance.run()
        self.assertEqual(before["kinds"]["clone"]["count"], 0)
        self.assertIn("younger than retention", before["preserved"][0]["reason"])
        after = self.app(clock=lambda: old + 60 * DAY).maintenance.run()
        self.assertEqual(after["kinds"]["clone"]["count"], 1, after)
        self.assertFalse(clone.exists())

    def test_issue_140_a_clone_devin_messaging_was_configured_in_is_still_retired(self):
        """configure -> worktree gone -> managed retirement, for the lock as it is kept now
        and as earlier versions left it; anything else in Git's metadata still preserves."""
        from autopilot.agent_messaging import configure

        source = self.remote()
        later = time.time() + 400 * DAY

        homes = []

        def retired(lock=None):
            homes.append(self.root / ("home-%d" % len(homes)))  # each in a home of its own
            for kind, (variable, _) in BASES.items():
                self.env[variable] = str(homes[-1] / kind)
            self.home = Home.from_env(self.env)
            clone = self.home.repository("local", "source")
            clone.parent.mkdir(parents=True)
            self.git("clone", "--no-hardlinks", source, clone)
            worktree = homes[-1] / "worktree"
            self.git("worktree", "add", "-b", "task", worktree, cwd=clone)
            configure(["devin"], worktree, self.root / "ap", self.home)
            self.assertTrue((worktree / ".devin/mcp_config.local.json").is_file())
            self.assertIn("/.devin/mcp_config.local.json", (clone / ".git/info/exclude").read_text())
            self.assertEqual(sorted(item.name for item in (clone / ".git/info").iterdir()), ["exclude"])
            self.git("worktree", "remove", "--force", worktree, cwd=clone)
            self.git("branch", "-D", "task", cwd=clone)
            if lock is not None:
                (clone / ".git/info/autopilot-messaging.lock").write_text(lock)
            result = self.app(clock=lambda: later).maintenance.run()
            return not clone.exists(), [item["reason"] for item in result["preserved"]]

        self.assertEqual(retired(), (True, []))
        self.assertEqual(retired(lock=""), (True, []), "the empty lock earlier versions left")
        self.assertEqual(retired(lock="not ours: ours was always empty"),
                         (False, ["custom Git hooks, metadata or object sharing"]))

    def test_clone_accepts_proven_behind_upstream_and_preserves_unknown_ancestry(self):
        manager, clone, identity = self.stage_clone()
        remote = self.root / "source"
        self.git("push", "origin", "HEAD:refs/heads/task", cwd=clone)
        (remote / "tracked.txt").write_text("upstream moved\n")
        self.git("add", "tracked.txt", cwd=remote)
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "commit", "-m", "advance main", cwd=remote)
        with self.assertRaisesRegex(Preserve, "tracking branch ancestry cannot be proven"):
            manager._clone("local/source", 0, identity, Policy(), False)
        self.assertTrue(clone.is_dir())
        self.git("fetch", "origin", cwd=clone)
        self.assertGreater(manager._clone("local/source", 0, identity, Policy(), False), 0)
        self.assertFalse(clone.exists())

    def test_clone_preserves_a_local_only_tracking_alias_at_a_published_commit(self):
        manager, clone, identity = self.stage_clone()
        self.git("branch", "--track", "only-local", "origin/main", cwd=clone)
        with self.assertRaisesRegex(Preserve, "local-only or changed ref"):
            manager._clone("local/source", 0, identity, Policy(), False)
        self.assertTrue(clone.exists())
        self.assertEqual(self.git("rev-parse", "only-local", cwd=clone),
                         self.git("rev-parse", "origin/main", cwd=clone))

    def test_worktree_preserves_user_work_and_legacy_stop_uses_the_same_decision(self):
        self.policy(automatic=False)
        source = self.remote()
        self.cli("task", "new", "--title", "Safe Git", "--agent", "codex",
                 "--id", "git-safety", "--repo", str(source))
        tree = self.home.worktree("git-safety", "source")
        manager = self.app().maintenance
        name = "git-safety/source"
        with self.assertRaisesRegex(Preserve, "not verifiably closed"):
            manager._worktree(name, Policy(), False)
        self.git("push", "origin", "autopilot/git-safety", cwd=tree)
        clone = self.home.repository("local", "source")
        (clone / ".git/info/exclude").write_text("private-note\n")
        (tree / "private-note").write_text("ignored user data")
        stopped = self.cli("stop", "git-safety", "--outcome", "partial", "--remove-worktrees")
        self.assertEqual(stopped["worktrees"][0]["result"], "preserved")
        self.assertEqual((tree / "private-note").read_text(), "ignored user data")
        # Keep the fake clock well beyond the real CLI closure timestamp.
        manager.clock = lambda: time.time() + 31 * DAY
        (tree / "private-note").unlink()
        (tree / "untracked").write_text("untracked work")
        with self.assertRaisesRegex(Preserve, "working checkout contains"):
            manager._worktree(name, Policy(), False)
        (tree / "untracked").unlink()
        tracked = tree / "tracked.txt"
        tracked.write_text("tracked edits")
        with self.assertRaisesRegex(Preserve, "working checkout contains"):
            manager._worktree(name, Policy(), False)
        self.git("add", "tracked.txt", cwd=tree)
        with self.assertRaisesRegex(Preserve, "working checkout contains"):
            manager._worktree(name, Policy(), False)
        self.git("reset", "--hard", "HEAD", cwd=tree)
        process = self.holder(tracked)
        with self.assertRaisesRegex(Preserve, "open in a process"):
            manager._worktree(name, Policy(), False)
        process.stdin.close()
        process.wait(5)

        self.git("switch", "--detach", cwd=tree)
        with self.assertRaisesRegex(Preserve, "detached"):
            manager._worktree(name, Policy(), False)
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "commit", "--allow-empty", "-m", "detached unpublished", cwd=tree)
        self.git("switch", "autopilot/git-safety", cwd=tree)
        with self.assertRaisesRegex(Preserve, "unpublished HEAD or reflog"):
            manager._worktree(name, Policy(), False)
        self.assertTrue(tree.exists())

    def test_clone_preserves_local_refs_objects_and_external_linked_checkout(self):
        manager, clone, identity = self.stage_clone()
        name = "local/source"
        external = self.root / "external-worktree"
        self.git("worktree", "add", "--detach", external, cwd=clone)
        with self.assertRaisesRegex(Preserve, "linked worktrees"):
            manager._clone(name, 0, identity, Policy(), False)
        self.assertTrue((external / "tracked.txt").is_file())
        self.git("worktree", "remove", external, cwd=clone)
        for ref in ("refs/tags/local-tag", "refs/heads/private", "refs/stash"):
            self.git("update-ref", ref, "HEAD", cwd=clone)
            with self.assertRaisesRegex(Preserve, "local-only"):
                manager._clone(name, 0, identity, Policy(), False)
            self.git("update-ref", "-d", ref, cwd=clone)
        unique = self.root / "unique"
        unique.write_bytes(b"unreachable local object")
        self.git("hash-object", "-w", unique, cwd=clone)
        with self.assertRaisesRegex(Preserve, "local-only Git objects"):
            manager._clone(name, 0, identity, Policy(), False)
        self.assertTrue(clone.exists())

    def test_shared_sync_create_and_launch_hold_the_sweep_lease(self):
        from types import SimpleNamespace
        from autopilot.runner import Runner

        manager, clone, identity = self.stage_clone()
        slug = "local/source"
        covered = []

        class ProbeRunner(Runner):
            def run(inner, argv, **options):
                if argv[:3] == ["git", "-C", str(clone)] and (
                        argv[3] == "fetch" or argv[3:5] == ["worktree", "add"]):
                    with self.assertRaisesRegex(Preserve, "active lease"):
                        manager._clone(slug, 0, identity, Policy(), False)
                    covered.append(argv[3])
                return super().run(argv, **options)

        code, output = self.run_cli("task", "new", "--title", "Leases", "--agent", "codex",
                                    "--id", "leases", "--repo", str(self.root / "source"),
                                    runner=ProbeRunner())
        self.assertEqual(code, 0, output)
        self.assertEqual(covered, ["fetch", "worktree"])
        self.machine()

        def open_session(*args, **kwargs):
            with self.assertRaisesRegex(Preserve, "active lease"):
                manager._worktree("leases/source", Policy(), False)
            with self.assertRaisesRegex(Preserve, "active lease"):
                manager._clone(slug, 0, identity, Policy(), False)
            return SimpleNamespace(name="autopilot-leases")

        seen = SimpleNamespace(alive=True, unknown=False, tail=lambda count: "ready")
        with mock.patch("autopilot.supervisor.TmuxSession.open", side_effect=open_session), \
                mock.patch("autopilot.supervisor.Supervisor._settle", return_value=seen):
            code, output = self.run_cli("launch", "leases", "--", "true")
        self.assertEqual(code, 0, output)
        self.assertEqual(Task.load(self.home, "leases").data["session"], "autopilot-leases")

    def test_automatic_schedule_is_daily_and_records_retry_and_io_failure(self):
        store = ManagedCache(self.home, lambda: self.clock() - 8 * DAY)
        with store.writer("automatic") as payload:
            payload.write_text("safe disposable payload")
        manager = self.app().maintenance
        with mock.patch.object(maintenance, "unlink_regular", side_effect=PermissionError("injected")):
            failed = manager.run(automatic=True)
        self.assertEqual(failed["errors"][0]["reason"], "PermissionError")
        self.assertTrue(store.path("automatic").is_file())
        self.assertEqual(failed["next_at"], self.clock() + 900)
        self.assertIn("skipped", manager.run(automatic=True))
        self.clock.sleep(900)
        success = manager.run(automatic=True)
        self.assertEqual(success["kinds"]["cache"]["count"], 1)
        self.assertEqual(success["next_at"], self.clock() + DAY)
        latest = self.home.root / "maintenance" / "latest.json"
        self.assertEqual(json.loads(latest.read_text()), success)
        self.assertIn("skipped", manager.run(automatic=True))
        self.policy(automatic=False)
        self.clock.sleep(DAY)
        self.assertIn("skipped", manager.run(automatic=True))

    def test_watch_heartbeat_is_throttled_and_passes_through_isolated_roots(self):
        app = self.app()
        app._worker_enabled = True
        app._maintenance_tick()
        self.assertIsNone(app._maintenance_worker)
        self.clock.sleep(30)
        with ManagedCache(self.home, self.clock).writer("exists") as path:
            path.write_bytes(b"seed")
        worker = mock.Mock()
        worker.poll.return_value = None
        with mock.patch("autopilot.cli.subprocess.Popen", return_value=worker) as popen:
            app._maintenance_tick()
            app._maintenance_tick()
            self.clock.sleep(30)
            app._maintenance_tick()
            popen.assert_called_once()
            self.assertEqual(popen.call_args.kwargs["env"]["XDG_STATE_HOME"], self.env["XDG_STATE_HOME"])
            worker.poll.return_value = 0
            marker = self.home.root / "maintenance" / "latest.json"
            marker.write_text(json.dumps({"next_at": self.clock() + DAY}))
            self.clock.sleep(30)
            app._maintenance_tick()
            popen.assert_called_once()
            marker.write_text("{")
            self.clock.sleep(30)
            app._maintenance_tick()
            popen.assert_called_once()
            marker.unlink()
            self.policy(automatic=False)
            self.clock.sleep(30)
            app._maintenance_tick()
            popen.assert_called_once()

    def test_archive_minimum_age_scope_baseline_and_synthesis_are_protection_gates(self):
        now = self.clock()
        task, packed = self.old_archive(now)
        manager = self.app().maintenance
        retro = self.app().retro
        retro.fixture([task.id], remove=True)
        retro.scope("all", window=1)
        retro.save()
        with self.assertRaisesRegex(Preserve, "window or baseline"):
            manager._archive(task.id, Policy(), False)
        retro.fixture([task.id])
        retro.queue("report", task.id, False)
        with self.assertRaisesRegex(Preserve, "pending evidence synthesis"):
            manager._archive(task.id, Policy(), False)
        retro.state["pending"] = None
        retro.save()
        # This receipt is from an ordinary v1 manifest whose archived_at is
        # exactly 200 days old. The longer of both clocks sets eligibility.
        self.assertTrue(packed.exists())
        with self.assertRaisesRegex(Preserve, "younger"):
            manager._archive(task.id, Policy(archive_days=201), False)
        self.assertGreater(manager._archive(task.id, Policy(archive_days=200), True).net_bytes, 0)
        self.assertIsNone(manager.archive.expiry(task.id))
        self.assertTrue(packed.exists())

    def test_missing_corrupt_and_expired_states_are_distinct_in_cli_json(self):
        task, packed = self.old_archive(self.clock())
        saved = packed.read_bytes()
        packed.unlink()
        code, output = self.run_cli("--json", "ledger", task.id)
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(output)["records"], "missing")
        packed.write_bytes(b"corrupt")
        code, output = self.run_cli("--json", "retro", "restore", task.id)
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(output)["records"], "corrupt")
        packed.write_bytes(saved)
        self.assertGreater(self.app().maintenance._archive(task.id, Policy(), False).net_bytes, 0)
        report = task.dir / REPORT
        report.write_text("changed report")
        code, output = self.run_cli("--json", "report", task.id)
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(output)["report_state"], "corrupt")
        report.unlink()
        code, output = self.run_cli("--json", "report", task.id)
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(output)["report_state"], "missing")
        code, output = self.run_cli("--json", "retro", "status")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output)["expired"], [task.id])

    def test_report_dominant_archive_retains_compact_history_and_reports_net_savings(self):
        html = '<p>verbose historical report text</p>' * 1100
        task, packed = self.old_archive(self.clock(), report_html=html)
        manager = self.app().maintenance

        def footprint():
            files = [path for path in task.dir.rglob("*") if path.is_file()]
            if packed.exists():
                files.append(packed)
            return sum(path.stat().st_size for path in files)

        before = footprint()
        raw_bytes = packed.stat().st_size
        self.assertLess(raw_bytes, len(html.encode()))
        result = manager.run()
        archive = result["kinds"]["archive"]
        self.assertEqual(archive["count"], 1, result)
        self.assertEqual(archive["removed_payload_bytes"], raw_bytes)
        self.assertEqual(archive["logical_bytes"], before - footprint())
        self.assertEqual(archive["logical_bytes"], raw_bytes - archive["retained_logical_delta_bytes"])
        self.assertGreater(archive["logical_bytes"], 0)
        self.assertFalse(packed.exists())
        report = (task.dir / REPORT).read_text()
        self.assertIn("Outcome: achieved", report)
        self.assertIn("Record provenance and ledger tip", report)
        self.assertLess(len(report), len(html))
        self.assertEqual(self.run_cli("--json", "retro", "refresh", "--rebuild")[0], 0)
        facts = json.loads((self.home.retro / "index.json").read_text())["facts"][task.id]
        self.assertEqual(facts["outcome"], "achieved")
        self.assertTrue(facts["report"])

    def test_archive_is_preserved_if_even_compact_history_would_grow_storage(self):
        task, packed = self.old_archive(self.clock(), evidence=False,
                                        report_html="<p>Compressible report</p>" * 200)
        manager = self.app().maintenance
        result = manager.run()
        self.assertEqual(result["kinds"]["archive"]["count"], 0)
        self.assertIn("no net storage savings", result["preserved"][0]["reason"])
        self.assertIsNone(manager.archive.expiry(task.id))
        self.assertTrue(packed.exists())
        self.assertFalse((task.dir / REPORT).exists())

    def test_expiry_payload_rejects_invalid_identity_bounds_and_member_changes(self):
        from autopilot import archive as archive_module
        from autopilot.archive import pack, sha256, unpack

        task, packed = self.old_archive(self.clock())
        archive = self.app().archive
        valid = archive.entry(task.id)
        actual = packed.read_bytes()

        def install(payload, metadata):
            digest = sha256(payload)
            path = archive.root / ("%s.%s.tar.gz" % (task.id, digest[:12]))
            path.write_bytes(payload)
            return dict(valid, archive=path.name, archive_sha256=digest,
                        archive_bytes=len(payload), files=metadata)

        original_files = valid["files"]
        invalid_members = {"../outside": b"not a managed member"}
        cases = (
            (dict(valid, archive="elsewhere"), "invalid archive identity"),
            (dict(valid, archive_bytes=0), "archive is corrupt"),
            (dict(valid, files={}), "unexpected archive member"),
            (dict(valid, files=dict(original_files, surplus={"sha256": "", "bytes": 0})),
             "archive is incomplete"),
            (install(pack(invalid_members), {"../outside": {"bytes": 20, "sha256": ""}}),
             "unexpected archive member"),
        )
        for entry, reason in cases:
            with self.subTest(reason=reason), self.assertRaisesRegex(Preserve, reason):
                archive.verified_members(task.id, entry)

        for limit in ("MAX_EXPIRY_MEMBERS", "MAX_EXPIRY_TAR", "MAX_EXPIRY_RAW"):
            with self.subTest(limit=limit), mock.patch.object(archive_module, limit, 1):
                with self.assertRaises(Preserve):
                    archive.verified_members(task.id, valid)
        name = next(iter(unpack(actual)))
        wrong_hash = dict(original_files, **{name: dict(original_files[name], sha256="invalid")})
        wrong_size = dict(original_files, **{name: dict(original_files[name], bytes=0)})
        for metadata, message in ((wrong_hash, "member hash"), (wrong_size, "size cannot")):
            with self.assertRaisesRegex(Preserve, message):
                archive.verified_members(task.id, dict(valid, files=metadata))
        self.assertEqual(packed.read_bytes(), actual)

    def test_expiry_rejects_bad_manifest_raw_records_and_unverifiable_ledger(self):
        from autopilot import archive as archive_module
        from autopilot.archive import EXPIRY_REPORT, LOCATOR

        task, packed = self.old_archive(self.clock())
        app = self.app()
        archive = app.archive
        summarize = lambda files: app.retro.facts(
            task.id, {REPORT: files.get(REPORT)}, snapshot=files.get)
        manifest = archive.manifest()
        entry = manifest["tasks"][task.id]
        for contents, reason in ((dict(manifest, version=-1), "manifest format"),
                                 (dict(manifest, tasks={}), "not registered")):
            archive._save(contents)
            with self.assertRaisesRegex(Preserve, reason):
                archive.expire(task.id, 180 * DAY, summarize)
        archive._save(manifest)
        task.data["status"] = "open"
        task.save()
        with self.assertRaisesRegex(Preserve, "not closed"):
            archive.expire(task.id, 180 * DAY, summarize)
        task.data["status"] = "closed"
        task.save()
        payload = b"not a gzip stream"
        digest = archive_module.sha256(payload)
        path = archive.root / ("%s.%s.tar.gz" % (task.id, digest[:12]))
        path.write_bytes(payload)
        manifest["tasks"][task.id] = dict(entry, archive=path.name, archive_bytes=len(payload),
                                          archive_sha256=digest)
        archive._save(manifest)
        with self.assertRaisesRegex(Preserve, "payload is corrupt"):
            archive.expire(task.id, 180 * DAY, summarize)
        manifest["tasks"][task.id] = entry
        archive._save(manifest)
        raw = task.dir / "user-data"
        raw.write_bytes(b"preserve this material")
        with self.assertRaisesRegex(Preserve, "raw task records remain"):
            archive.expire(task.id, 180 * DAY, summarize)
        raw.unlink()
        with self.assertRaisesRegex(Preserve, "ledger cannot be verified"):
            archive.expire(task.id, 180 * DAY, lambda files: {"ledger": None})
        record = task.dir / "task.json"
        original = record.read_bytes()
        with mock.patch.object(archive_module, "require_unused", side_effect=lambda _path: record.write_text(
                '{"new":"content"}')):
            with self.assertRaisesRegex(Preserve, "metadata changed"):
                archive.expire(task.id, 180 * DAY, summarize)
        record.write_bytes(original)
        (task.dir / EXPIRY_REPORT).write_bytes(b"unknown staged material")
        with self.assertRaisesRegex(Preserve, "unrecognized staged expiry report"):
            archive.expire(task.id, 180 * DAY, summarize)
        (task.dir / EXPIRY_REPORT).unlink()
        (task.dir / LOCATOR).unlink()
        self.assertGreater(archive.expire(task.id, 180 * DAY, summarize, dry_run=True).net_bytes, 0)
        self.assertTrue(packed.exists())

    def test_expiry_receipt_refuses_bad_hashes_and_cannot_be_replaced_by_a_new_chain(self):
        from autopilot.archive import ArchiveCorrupt, EXPIRY, LOCATOR

        task, _ = self.old_archive(self.clock())
        app = self.app()
        receipt = task.dir / EXPIRY
        for contents in ("bad-json", "{}", '{"version": 9}'):
            receipt.write_text(contents)
            with self.assertRaises(ArchiveCorrupt):
                Ledger(task.dir, self.clock).append("new")
        receipt.unlink()
        app.archive.index.unlink()
        with self.assertRaisesRegex(Exception, "previous ledger.*unavailable"):
            Ledger(task.dir, self.clock).append("new")
        self.assertIn("archived", (task.dir / LOCATOR).read_text())
        task.dir.joinpath(LOCATOR).write_text("The records of this task are raw files")
        self.assertEqual(Ledger(task.dir, self.clock).append("new")["seq"], 1)

    def test_launch_validates_selected_managed_paths_and_leases_explicit_cwd(self):
        task = Task.create(self.home, "Launch Source", self.clock(), "launch-source")
        clone = self.home.repository("owner", "source")
        clone.mkdir(parents=True)
        checkout = self.home.worktree("other-task", "source")
        checkout.mkdir(parents=True)
        manager = self.app().maintenance
        seen = []

        def launch(*args, cwd="", **kwargs):
            if cwd == str(clone):
                with self.assertRaisesRegex(Preserve, "active lease"):
                    manager._clone("owner/source", 0, (0, 0), Policy(), False)
            if cwd == str(checkout):
                with self.assertRaisesRegex(Preserve, "active lease"):
                    manager._worktree("other-task/source", Policy(), False)
            seen.append(cwd)
            return {"cwd": cwd}

        with mock.patch("autopilot.supervisor.Supervisor.launch", side_effect=launch):
            for destination in (self.root, clone.parent, clone, checkout):
                code, output = self.run_cli("launch", task.id, "--cwd", str(destination), "--", "true")
                self.assertEqual(code, 0, output)
        self.assertEqual(seen, list(map(str, (self.root, clone.parent, clone, checkout))))
        task.data["repos"] = [{"slug": "owner/source", "branch": "main", "path": str(checkout / "missing")}]
        task.save()
        code, output = self.run_cli("launch", task.id, "--", "true")
        self.assertEqual(code, 2)
        self.assertIn("worktree is unavailable", output)

    def test_expired_reports_can_open_and_rollover_does_not_restore_them(self):
        task, _ = self.old_archive(self.clock())
        self.app().maintenance._archive(task.id, Policy(), False)
        for system, command in (("Darwin", "open"), ("Linux", "xdg-open")):
            code, output = self.run_cli("--json", "report", task.id, "--open", system=system)
            self.assertEqual(code, 0, output)
            self.assertEqual(self.runner.argvs(command)[-1][-1], str(task.dir / REPORT))
        self.assertEqual(self.run_cli("retro", "archive")[0], 0)
        self.assertFalse((task.dir / "ledger.jsonl").exists())

    def test_staging_interruption_before_receipt_keeps_original_archive_valid(self):
        from autopilot import archive as archive_module
        from autopilot.archive import EXPIRY_REPORT

        task, packed = self.old_archive(self.clock())
        app = self.app()
        archive = app.archive
        summarize = lambda files: app.retro.facts(
            task.id, {REPORT: files.get(REPORT)}, snapshot=files.get)
        with mock.patch.object(archive_module, "durable_json", side_effect=OSError("receipt write failed")):
            with self.assertRaises(OSError):
                archive.expire(task.id, 180 * DAY, summarize)
        self.assertTrue(packed.exists())
        self.assertIsNone(archive.expiry(task.id))
        self.assertIsNotNone(archive.cold(task.id)(REPORT))
        self.assertTrue((task.dir / EXPIRY_REPORT).is_file())
        self.assertFalse((task.dir / REPORT).exists())
        self.assertGreater(archive.expire(task.id, 180 * DAY, summarize).net_bytes, 0)
        self.assertTrue((task.dir / REPORT).is_file())
        self.assertFalse((task.dir / EXPIRY_REPORT).exists())

    def test_fetch_head_requires_published_records_and_a_stable_final_read(self):
        from autopilot.git_storage import GitProof

        _, clone, _ = self.stage_clone()
        checkout = self.home.worktree("fetch", "source")
        checkout.parent.mkdir(parents=True)
        self.git("worktree", "add", "-b", "fixture", checkout, cwd=clone)
        self.git("fetch", "origin", "main", cwd=checkout)
        admin = Path((checkout / ".git").read_text().strip().partition("gitdir: ")[2])
        path = admin / "FETCH_HEAD"
        original = path.read_bytes()
        oid = self.git("rev-parse", "HEAD", cwd=checkout).strip().encode()
        self.assertTrue(original.startswith(oid + b"\t\t"))
        proof = GitProof(clone)
        protocols = proof.env["GIT_ALLOW_PROTOCOL"]
        with mock.patch.object(proof, "published", side_effect=AssertionError("unexpected network")):
            proof.inspect_worktree(checkout, "fixture")
            (checkout / "private-name").write_text("private")
            (checkout / "tracked.txt").write_text("edited")
            with self.assertRaisesRegex(Preserve, "tracked changes, untracked") as raised:
                proof.inspect_worktree(checkout, "fixture")
            self.assertNotIn("private-name", str(raised.exception))
            (checkout / "private-name").unlink()
            self.git("restore", "tracked.txt", cwd=checkout)
        self.assertEqual(proof.env["GIT_ALLOW_PROTOCOL"], protocols)
        self.assertGreater(proof.remove_worktree(checkout, dry=True), 0)
        secondary = b"\tnot-for-merge\tbranch 'side' of private-location\n"
        path.write_bytes(original + b"f" * len(oid) + secondary)
        with self.assertRaisesRegex(Preserve, "FETCH_HEAD.*not verified") as raised:
            proof.remove_worktree(checkout)
        self.assertNotIn("private-location", str(raised.exception))
        path.write_bytes(original + oid + secondary)
        # The ref list can change even when the set of reachable objects does not.
        def changed():
            result = GitProof(clone).published()
            path.write_bytes(original)
            return result

        with mock.patch.object(proof, "published", side_effect=changed), \
                self.assertRaisesRegex(Preserve, "FETCH_HEAD.*changed"):
            proof.remove_worktree(checkout)
        self.assertTrue(checkout.exists())
        path.write_bytes(original + oid + secondary)
        self.assertGreater(proof.remove_worktree(checkout), 0)
        self.assertFalse(checkout.exists())
        self.assertEqual(self.git("rev-parse", "fixture", cwd=clone).strip().encode(), oid)

    def test_newer_git_empty_worktree_refs_stub_is_safe_but_private_refs_are_preserved(self):
        from autopilot.git_storage import GitProof

        _, clone, _ = self.stage_clone()
        checkout = self.home.worktree("modern-git", "source")
        checkout.parent.mkdir(parents=True)
        self.git("worktree", "add", "-b", "fixture", checkout, cwd=clone)
        admin_file = (checkout / ".git").read_text().strip()
        self.assertTrue(admin_file.startswith("gitdir: "))
        admin = Path(admin_file.partition("gitdir: ")[2])
        refs = admin / "refs"
        refs.mkdir(exist_ok=True)
        proof = GitProof(clone)
        self.assertGreater(proof.remove_worktree(checkout, dry=True), 0)
        private = refs / "private"
        private.write_text(self.git("rev-parse", "HEAD", cwd=checkout))
        with self.assertRaisesRegex(Preserve, "private Git refs"):
            proof.remove_worktree(checkout)
        self.assertTrue(private.exists())
        private.unlink()
        refs.rmdir()
        elsewhere = self.root / "outside-refs"
        elsewhere.mkdir()
        refs.symlink_to(elsewhere)
        with self.assertRaisesRegex(Preserve, "unrecognized private worktree refs"):
            proof.remove_worktree(checkout)
        refs.unlink()
        refs.mkdir()
        self.assertGreater(proof.remove_worktree(checkout), 0)
        self.assertFalse(checkout.exists())
        self.assertTrue(elsewhere.is_dir())

    def test_new_ledger_and_missing_or_corrupt_archive_index_are_distinct(self):
        fresh = Task.create(self.home, "New", self.clock(), "new-ledger")
        code, result = self.run_cli("--json", "ledger", fresh.id)
        self.assertEqual((code, json.loads(result)["records"]), (0, "new"))
        expired_target, _ = self.old_archive(self.clock())
        archive = self.app().archive
        index_contents = archive.index.read_bytes()
        archive.index.unlink()
        code, result = self.run_cli("--json", "ledger", expired_target.id)
        self.assertEqual((code, json.loads(result)["records"]), (2, "missing"))
        archive.index.write_text("invalid index")
        code, result = self.run_cli("--json", "status", expired_target.id)
        self.assertEqual((code, json.loads(result)["records"]), (2, "corrupt"))
        self.assertEqual(self.run_cli("--json", "ledger", fresh.id)[0], 0)
        archive.index.write_bytes(index_contents)
        reader = archive.cold(expired_target.id)
        archive.restore(expired_target.id)
        with self.assertRaisesRegex(Exception, "changed before reading"):
            reader("ledger.jsonl")

    def test_cache_cleanup_does_not_open_the_generated_retrospective_index(self):
        cache = ManagedCache(self.home, lambda: self.clock() - 8 * DAY)
        with cache.writer("expired") as path:
            path.write_bytes(b"safe")
        self.home.retro.mkdir(parents=True, exist_ok=True)
        (self.home.retro / "index.json").write_text("corrupt generated index")
        (self.home.retro / "state.json").write_text("corrupt scope state")
        code, output = self.run_cli("--json", "maintenance")
        self.assertEqual(code, 0, output)
        self.assertFalse(cache.path("expired").exists())

    def test_discovery_io_failure_defers_its_directory_without_stalling_cache(self):
        cache = ManagedCache(self.home, lambda: self.clock() - 8 * DAY)
        with cache.writer("discard") as path:
            path.write_bytes(b"payload")
        clone = self.home.repository("owner", "repo")
        (clone / ".git").mkdir(parents=True)
        original = maintenance.directory_page

        def fail_owner(path, *args):
            if path.name == "owner":
                raise PermissionError("injected read denial")
            return original(path, *args)

        manager = self.app().maintenance
        with mock.patch.object(maintenance, "directory_page", side_effect=fail_owner):
            first = manager.run()
        self.assertTrue(first["remaining"])
        self.assertEqual(first["kinds"]["cache"]["count"], 1)
        self.assertEqual(first["errors"][0]["reason"], "directory discovery: PermissionError")
        self.assertTrue(clone.exists())
        self.clock.sleep(900)
        second = manager.run()
        self.assertFalse(second["remaining"])
        self.assertIn("owner/repo", {item["name"] for item in second["preserved"] + second["errors"]})

    def test_expiry_recovers_missing_report_and_refuses_changed_post_commit_files(self):
        from autopilot import archive as archive_module
        from autopilot.archive import EXPIRY_REPORT, LOCATOR

        task, packed = self.old_archive(self.clock(), report_html=False)
        app = self.app()
        archive = app.archive
        manager = app.maintenance
        summarize = lambda files: app.retro.facts(
            task.id, {REPORT: files.get(REPORT)}, snapshot=files.get)
        with mock.patch.object(archive, "_finish_expiry", side_effect=OSError("interrupt after receipt")):
            with self.assertRaises(OSError):
                archive.expire(task.id, 180 * DAY, summarize)
        staged = task.dir / EXPIRY_REPORT
        report = task.dir / REPORT
        preserved = staged.read_bytes()
        self.assertIn(b"Outcome: achieved", preserved)
        staged.write_bytes(b"changed")
        with self.assertRaisesRegex(Preserve, "historical report differs"):
            manager._archive(task.id, Policy(), False)
        staged.write_bytes(preserved)
        actual = packed.read_bytes()
        packed.write_bytes(b"changed compressed archive")
        with self.assertRaisesRegex(Preserve, "archive at expiry path has changed"):
            manager._archive(task.id, Policy(), False)
        self.assertTrue(staged.is_file())
        packed.write_bytes(actual)
        (task.dir / LOCATOR).unlink()
        self.assertGreater(manager._archive(task.id, Policy(), True).net_bytes, 0)
        self.assertFalse(report.exists())
        self.assertGreater(manager._archive(task.id, Policy(), False).net_bytes, 0)
        self.assertTrue(report.exists())
        self.assertEqual(manager._archive(task.id, Policy(), False).net_bytes, 0)
        self.assertIn("Raw records expired", (task.dir / LOCATOR).read_text())
        self.assertFalse(packed.exists())
        with self.assertRaisesRegex(archive_module.ArchiveError, "reserved"):
            archive.restore("archive")

    def test_expiry_keeps_an_existing_rendered_report_and_preserves_unbounded_task(self):
        from autopilot import archive as archive_module

        task, packed = self.old_archive(self.clock())
        manager = self.app().maintenance
        report = task.dir / REPORT
        report.parent.mkdir()
        report.write_text("A separately retained verified historical report")
        original = archive_module.tree_files

        def over_budget(path, inventory):
            for item in original(path, inventory):
                inventory.paths = archive_module.MAX_EXPIRY_MEMBERS + 1
                yield item

        with mock.patch.object(archive_module, "tree_files", side_effect=over_budget):
            with self.assertRaisesRegex(Preserve, "raw task inspection budget"):
                manager._archive(task.id, Policy(), False)
        self.assertTrue(packed.exists())
        self.assertGreater(manager._archive(task.id, Policy(), False).net_bytes, 0)
        self.assertEqual(report.read_text(), "A separately retained verified historical report")

    def test_old_archive_recovery_ignores_invalid_or_reserved_orphans_and_retains_locator(self):
        from autopilot.archive import ArchiveCorrupt

        task, _ = self.old_archive(self.clock())
        archive = self.app().archive
        locator = task.dir / "records.html"
        before = locator.read_text()
        entry = archive.entry(task.id)
        for label in ("archive", "bad_task"):
            (archive.root / (label + ".111111111111.tar.gz")).write_bytes(b"unknown historical artifact")
        self.assertEqual(archive.recover(), [])
        self.assertEqual(len(list(archive.root.glob("*.tar.gz"))), 3)
        with self.assertRaises(ArchiveCorrupt):
            archive._load(task.id, dict(entry, archive="unknown"))
        archive.index.unlink()
        archive.locate(task.id)
        self.assertEqual(locator.read_text(), before)

    def test_retro_rollover_survives_catalog_failure_and_concurrent_manual_restore(self):
        task, _ = self.old_archive(self.clock())
        app = self.app()
        archive = app.archive
        archive.restore(task.id)
        with mock.patch("autopilot.cli.register", side_effect=OSError("catalog unavailable")):
            result = app._refresh(app.retro, True)
        self.assertEqual(result["archived"], [task.id + ": archived"])
        self.assertTrue(archive.entry(task.id))
        archive.restore(task.id)
        retro = app.retro
        with mock.patch.object(retro.archive, "entry", return_value=None):
            result = app._refresh(retro, True)
        self.assertEqual(result["archived"], [task.id + ": archived"])
        self.assertTrue(archive.entry(task.id))

    def test_legacy_enrollment_skips_unknown_and_does_not_read_unsafe_metadata(self):
        manager = self.app().maintenance
        parent = self.home.repository("owner", "ignored").parent
        parent.mkdir(parents=True)
        (parent / ".retired-existing").mkdir()
        (parent / "foreign-file").write_bytes(b"unrecognized artifact")
        unknown = parent / "unrecognized"
        unknown.mkdir()
        (parent / "alias").symlink_to(unknown)
        data = parent / "ordinary"
        (data / ".git").mkdir(parents=True)
        (data / ".git" / "HEAD").symlink_to(self.root / "private")
        with catalog(self.home) as db, db:
            for name in ("../outside", "missing", ".retired-existing", "foreign-file",
                         "unrecognized", "alias", "ordinary"):
                manager._enroll(db, "clone", "owner", parent, name)
            rows = db.execute("SELECT kind,name,used FROM candidates").fetchall()
        self.assertEqual(rows, [("clone", "owner/ordinary", self.clock())])
        self.assertTrue((data / ".git" / "HEAD").is_symlink())

    def test_worktree_requires_owned_identity_and_honors_its_retention_boundary(self):
        task = Task.create(self.home, "Old", self.clock(), "closed")
        task.close("achieved", self.clock())
        task.save()
        path = self.home.worktree(task.id, "repo")
        path.mkdir(parents=True)
        manager = self.app().maintenance
        with self.assertRaisesRegex(Preserve, "younger"):
            manager._worktree("closed/repo", Policy(), False)
        with self.assertRaisesRegex(Preserve, "ownership"):
            manager._worktree("closed/repo", Policy(), False, immediate=True)
        self.clock.sleep(30 * DAY)
        task.data["repos"] = [{"path": str(path), "slug": "owner/not-repo", "branch": "main"}]
        task.save()
        with self.assertRaisesRegex(Preserve, "ownership"):
            manager._worktree("closed/repo", Policy(), False)
        task.data["repos"][0]["slug"] = "owner/repo"
        task.save()
        with self.assertRaisesRegex(Preserve, "worktree identity changed"):
            manager._worktree("closed/repo", Policy(), False, identity=(0, 0))

    def test_cache_pressure_ignores_unknown_data_changed_identity_and_oversized_inventory(self):
        self.policy(cache_bytes=0)
        store = ManagedCache(self.home, self.clock)
        for name in ("a", "b", "c"):
            with store.writer(name) as path:
                path.write_text("disposable payload")
        with store.writer("a") as path:
            path.write_text("replacement from registered owner")
        store.path("b").unlink()
        store.path("b").symlink_to(store.path("a"))
        store.path("c").write_text("unrecognized replacement")
        manager = self.app().maintenance
        with catalog(self.home) as db:
            self.assertEqual(len(manager._cache_pressure(db, Policy(cache_bytes=0))[1]), 1)
            with mock.patch.object(maintenance, "CACHE_PRESSURE_LIMIT", 0):
                self.assertEqual(manager._cache_pressure(db, Policy(cache_bytes=0)), (0, []))
        result = manager.run()
        self.assertEqual(result["kinds"]["cache"]["count"], 1)
        self.assertTrue(store.path("b").is_symlink())
        self.assertEqual(store.path("c").read_text(), "unrecognized replacement")

    def test_archive_membership_preserves_unknown_scopes_large_scan_and_keep_set(self):
        task, packed = self.old_archive(self.clock())
        manager = self.app().maintenance
        retro = self.app().retro
        state_path = retro.state_path
        actual = state_path.read_bytes()
        state_path.unlink()
        with self.assertRaisesRegex(Preserve, "keep set"):
            manager._protect_archive(task.id)
        state_path.write_bytes(actual)
        original = json.loads(actual)
        for state, reason in (
                (dict(original, version=3), "membership cannot"),
                (dict(original, scopes=[]), "membership cannot"),
                (dict(original, scopes={}), "membership cannot"),
                (dict(original, keep=0), "membership cannot"),
                (dict(original, scopes={"all": {"window": 0}}), "scope window"),
                (dict(original, synthesis={"needed": True}), "pending evidence")):
            state_path.write_text(json.dumps(state))
            with self.assertRaisesRegex(Preserve, reason):
                manager._protect_archive(task.id)
        state_path.write_bytes(actual)
        self.home.supervision("unknown-task-directory").mkdir()
        Task.create(self.home, "Open", self.clock(), "open-fixture")
        with mock.patch.object(maintenance, "DISCOVERY_LIMIT", 1):
            with self.assertRaisesRegex(Preserve, "scope membership inspection"):
                manager._protect_archive(task.id)
        manager._protect_archive(task.id)
        self.assertTrue(packed.exists())

    def test_recovery_of_old_staged_clone_preserves_a_new_registered_replacement(self):
        manager, clone, identity = self.stage_clone()
        manager.executing_skill = clone / "skills" / "autopilot"
        with self.assertRaisesRegex(Preserve, "executing skill"):
            manager._clone("local/source", 0, identity, Policy(), False)
        manager.executing_skill = self.root / "installed"
        with self.assertRaisesRegex(Preserve, "identity changed"):
            manager._clone("local/source", 0, (0, 0), Policy(), True)
        self.assertGreater(manager._clone("local/source", 0, identity, Policy(), True), 0)
        with mock.patch.object(manager, "_finish_clone", side_effect=OSError("interruption")):
            with self.assertRaises(OSError):
                manager._clone("local/source", 0, identity, Policy(), False)
        self.git("clone", "--no-hardlinks", self.root / "source", clone)
        with catalog(self.home) as db, db:
            register(db, "clone", "local/source", clone, self.clock(), touch=True)
        result = manager.run()
        self.assertEqual(result["kinds"]["clone"]["count"], 1, result)
        self.assertTrue(clone.exists())
        self.assertFalse(list(clone.parent.glob(".retired-*")))
        with catalog(self.home) as db:
            row = db.execute("SELECT used FROM candidates WHERE kind='clone'").fetchone()
        self.assertEqual(row, (self.clock(),))

    def test_time_budget_and_unknown_candidate_still_advance_cursor(self):
        with catalog(self.home) as db, db:
            for name in ("first", "later"):
                db.execute("INSERT INTO candidates(kind,name,used) VALUES('foreign',?,0)", (name,))
        manager = self.app().maintenance
        with mock.patch.object(manager, "_discover", return_value=False), \
                mock.patch.object(maintenance.time, "monotonic", side_effect=[10, 50]):
            initial = manager.run()
        self.assertTrue(initial["remaining"])
        self.assertEqual(initial["preserved"][0]["name"], "first")
        following = manager.run()
        self.assertEqual(following["preserved"][0]["name"], "later")
        self.assertFalse(following["remaining"])

    def test_clone_snapshot_fails_before_or_after_read_identity_changes(self):
        from types import SimpleNamespace

        root = self.root / "snapshot"
        root.mkdir()
        source = root / "payload"
        source.write_bytes(b"safe")
        info = source.lstat()
        fields = ("st_dev", "st_ino", "st_mode", "st_size", "st_ctime_ns", "st_mtime_ns")
        changed = {name: getattr(info, name) for name in fields}
        changed["st_mtime_ns"] += 1
        modified = SimpleNamespace(**changed)
        manager = self.app().maintenance
        for stats, reason in (([modified], "retirement inspection"),
                              ([info, modified], "retirement hashing")):
            with mock.patch.object(maintenance.os, "fstat", side_effect=stats):
                with self.assertRaisesRegex(Preserve, reason):
                    manager._clone_snapshot(root)
        with mock.patch.object(maintenance.time, "monotonic", side_effect=[0, 0, 0, 10]):
            with self.assertRaisesRegex(Preserve, "hashing exceeded its budget"):
                manager._clone_snapshot(root)
        self.assertEqual(source.read_bytes(), b"safe")

    def test_staged_recovery_rechecks_root_and_child_file_identities(self):
        from autopilot.storage import durable_json, open_directory

        manager = self.app().maintenance
        staging = self.root / "verified-stage"
        staging.mkdir()
        nested = staging / "nested"
        nested.mkdir()
        source = nested / "file"
        source.write_bytes(b"keep")
        intent = self.root / "retire.json"
        observed, amount = manager._clone_snapshot(staging)
        identity = staging.stat()
        manifest = {"name": "owner/repo", "device": identity.st_dev,
                    "inode": identity.st_ino, "files": observed}
        durable_json(intent, dict(manifest, inode=0))
        with self.assertRaisesRegex(Preserve, "does not match its retirement intent"):
            manager._finish_clone(intent, staging, "owner/repo", False)
        durable_json(intent, manifest)
        self.assertEqual(manager._finish_clone(intent, staging, "owner/repo", True), amount)

        with open_directory(staging) as root:
            directory_identity = observed["nested"]
            observed["nested"] = [0, 0, directory_identity[2]]
            with self.assertRaisesRegex(Preserve, "parent changed"):
                manager._unlink_staged(root, "nested/file", observed["nested/file"], observed)
            observed["nested"] = directory_identity
            source.write_bytes(b"different bytes")
            with self.assertRaisesRegex(Preserve, "changed during removal"):
                manager._unlink_staged(root, "nested/file", observed["nested/file"], observed)
        self.assertEqual(source.read_bytes(), b"different bytes")
        revised, _ = manager._clone_snapshot(staging)
        durable_json(intent, dict(manifest, files=revised))

        outside = self.root / "outside-stage"
        def swap(*_args):
            if not outside.exists():
                staging.rename(outside)
                staging.mkdir()

        with mock.patch.object(maintenance, "require_unused", side_effect=swap):
            with self.assertRaisesRegex(Preserve, "changed before removal"):
                manager._finish_clone(intent, staging, "owner/repo", False)
        self.assertTrue((outside / "nested/file").exists())
        staging.rmdir()
        outside.rename(staging)
        with mock.patch.object(manager, "_unlink_staged", side_effect=swap):
            with self.assertRaisesRegex(Preserve, "path changed before removal"):
                manager._finish_clone(intent, staging, "owner/repo", False)
        self.assertEqual((outside / "nested/file").read_bytes(), b"different bytes")

    def test_clone_rename_rechecks_candidate_after_persisting_intent(self):
        manager, clone, identity = self.stage_clone()
        actual = maintenance.durable_json
        saved = self.root / "before-replacement"

        def swap(*args):
            actual(*args)
            clone.rename(saved)
            clone.mkdir()
            (clone / "external").write_text("new content")

        with mock.patch.object(maintenance, "durable_json", side_effect=swap):
            with self.assertRaisesRegex(Preserve, "changed before retirement"):
                manager._clone("local/source", 0, identity, Policy(), False)
        self.assertTrue((saved / "tracked.txt").exists())
        self.assertEqual((clone / "external").read_text(), "new content")

    def test_heartbeat_can_kick_off_discovery_for_a_legacy_home_without_a_catalog(self):
        app = self.app()
        app._worker_enabled = True
        owner = self.home.repository("owner", "candidate").parent
        owner.mkdir(parents=True)
        with mock.patch("autopilot.cli.subprocess.Popen") as popen:
            app._maintenance_tick()
        popen.assert_called_once()
        self.assertEqual(popen.call_args.args[0][-2:], ["maintenance", "--automatic"])

    def test_discovery_error_details_are_bounded_and_direct_call_can_raise(self):
        app = self.app()
        manager = app.maintenance
        self.home.archive.mkdir(parents=True)
        with catalog(self.home) as db, db:
            with mock.patch.object(manager, "_discover_folder", side_effect=OSError("injected")):
                with self.assertRaises(OSError):
                    manager._discover(db)
                errors = [{}] * 32
                self.assertTrue(manager._discover(db, errors))
                self.assertEqual(len(errors), 32)

    def test_repeated_archive_candidate_does_not_count_a_completed_expiry(self):
        task, packed = self.old_archive(self.clock())
        manager = self.app().maintenance
        with catalog(self.home) as db, db:
            register(db, "archive", task.id, packed, 0)
        self.assertGreater(manager._archive(task.id, Policy(), False).net_bytes, 0)
        report = manager.run()
        self.assertFalse(packed.exists())
        self.assertEqual(report["kinds"]["archive"]["count"], 0)
        self.assertEqual(report["kinds"]["archive"]["logical_bytes"], 0)

    def test_archive_maintenance_defers_a_live_writer_and_lazy_reader(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from autopilot.archive import Archive
        from autopilot.lock import task_lock

        task, packed = self.old_archive(self.clock())
        manager = self.app().maintenance
        with task_lock(task.dir):
            with self.assertRaisesRegex(Preserve, "active lease"):
                manager._archive(task.id, Policy(), False)
        self.assertTrue(packed.exists())
        reader_started, release_reader = Event(), Event()
        original = Archive._load

        def held(archive, *args):
            reader_started.set()
            if not release_reader.wait(5):
                raise RuntimeError("test reader was not released")
            return original(archive, *args)

        reader = manager.archive.cold(task.id)
        with mock.patch.object(Archive, "_load", held), ThreadPoolExecutor(1) as workers:
            future = workers.submit(reader, REPORT)
            try:
                self.assertTrue(reader_started.wait(5))
                with self.assertRaisesRegex(Preserve, "active lease"):
                    manager._archive(task.id, Policy(), False)
            finally:
                release_reader.set()
            self.assertIsNotNone(future.result(5))
        self.assertGreater(manager._archive(task.id, Policy(), False).net_bytes, 0)

    def test_cache_replacement_writer_holds_a_lease_until_publication(self):
        store = ManagedCache(self.home, lambda: self.clock() - 8 * DAY)
        with store.writer("reserved") as output:
            output.write_bytes(b"old bytes")
        with store.writer("reserved") as output:
            output.write_bytes(b"new bytes")
            result = self.app().maintenance.run()
            self.assertEqual(result["preserved"][0]["reason"], "managed resource has an active lease")
            self.assertEqual(store.path("reserved").read_bytes(), b"old bytes")
        self.assertEqual(store.path("reserved").read_bytes(), b"new bytes")

    def test_stop_reports_the_preservation_reason_for_a_missing_worktree(self):
        task = Task.create(self.home, "Missing checkout", self.clock(), "missing-tree")
        missing = self.home.worktree(task.id, "repo")
        task.data["repos"] = [{"slug": "owner/repo", "branch": "main", "path": str(missing)}]
        task.save()
        code, output = self.run_cli("--json", "stop", task.id, "--outcome", "achieved", "--quality-review", self.quality_review(task.id),
                                    "--remove-worktrees")
        self.assertEqual(code, 0, output)
        worktree, = json.loads(output)["worktrees"]
        self.assertEqual(worktree["result"], "preserved")
        self.assertIn("No such file", worktree["reason"])
        self.assertFalse(missing.exists())
