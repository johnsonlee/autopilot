"""Task deletion runs against isolated state and fake worker sessions."""
import json
import os
import sqlite3
from unittest import mock

from .support import Case, Result, Task
from autopilot.archive import ArchiveCorrupt
from autopilot.assistants import Assistants, PREFIX
from autopilot.lock import task_lock
from autopilot.messaging import INNER, SUPERVISOR, USER, Principal
from autopilot.storage import Busy, Preserve, lease
from autopilot.task_deletion import TaskDeletion


class TaskDeletionTest(Case):
    def setUp(self):
        super().setUp()
        self.task = Task.create(self.home, "Build", self.clock(), "first")
        self.service = TaskDeletion(self.home, self.runner, self.clock)
        self.messages = self.service.messages
        self.user = Principal(USER)
        self.boss = Principal(SUPERVISOR)
        self.archive = self.service.archive
        self.record = self.task.dir / "task.json"

    def test_deleting_a_requested_task_preserves_the_direct_conversation_and_prevents_replay(self):
        from autopilot.messaging import DIRECT
        asked = self.messages.send(self.user, DIRECT, SUPERVISOR, "Create a task")
        args = ("--json", "task", "new", "--title", "Direct", "--agent", "claude",
                "--direct-request", str(asked["id"]))
        code, output = self.run_cli(*args, "--id", "requested")
        self.assertEqual((code, json.loads(output)["task"]), (0, "requested"))
        self.messages.send(self.boss, DIRECT, USER, "Created requested")
        self.messages.send(self.boss, "requested", USER, "Task notes")
        self.runner.on(["tmux"], Result(0, "0 autopilot-first $2\t/path\n"))
        self.service.confirm("requested", "requested")
        self.assertEqual(self.messages.unread(USER), {DIRECT: (1, 2)})
        for task_id in ("other", "another"):
            code, output = self.run_cli(*args, "--id", task_id)
            self.assertEqual(code, 2)
            self.assertIn("permanently deleted", json.loads(output)["error"])
        self.assertEqual(self.home.task_ids(), ["first"])
        self.assertEqual([m["content"] for m in self.messages.history(self.user, DIRECT)],
                         ["Created requested", "Create a task"])

    def test_inspection_and_confirmation_do_not_touch_any_existing_receipt(self):
        self.messages.send(self.boss, "first", USER, "pending")
        before = self.messages.unread(USER)
        inventory = set(self.root.rglob("*"))
        self.assertEqual(self.service.preview("first"), dict(task="first", status="open", title="Build",
                         worker_dir=str(self.task.work_dir), worktrees=[]))
        self.assertEqual(set(self.root.rglob("*")), inventory)
        for task, confirmation, option in (("first", "FIRST", False), ("first", "first", 1),
                                            ("first", "first", "false"), ("first", None, True)):
            with self.assertRaisesRegex(ValueError, "exact task ID"):
                self.service.confirm(task, confirmation, option)
        for invalid in ("archive", "retro", "playbook", "first\n", "../first", None):
            with self.assertRaises(ValueError):
                self.service.preview(invalid)
        self.assertEqual(self.messages.unread(USER), before)
        self.assertTrue(self.record.exists())
        self.task.work_dir.rmdir()
        self.assertEqual(self.service.preview("first")["worker_dir"], "")
        self.assertTrue(self.service.confirm("first", "first")["deleted"])

    def test_deleting_a_closed_task_preserves_other_conversations_and_history(self):
        second = Task.create(self.home, "Another", self.clock(), "first-2")
        second.data["shared_supervisor"] = True
        second.save()
        boss = self.messages.issue(SUPERVISOR)
        token = self.messages.issue(INNER, "first")
        other = self.messages.issue(INNER, second.id)
        shared = self.home.root / "shared-supervisor"
        for name in ("pending", "ack", "tracked-prs", "pr-events", "pr-ack"):
            (shared / name).mkdir(parents=True)
            for task in (self.task, second):
                (shared / name / task.id).write_text("event")
        for task in (self.task, second):
            self.messages.todo(self.boss, task.id, "work")
            self.messages.share(self.user, task.id, "shared")
            self.messages.send(self.boss, task.id, USER, "result")
            self.messages.send(self.boss, task.id, INNER, "notes")
            task.journal.write_text("evidence")
            (task.dir / "analysis.json").write_text("{}")
        self.task.close("achieved", self.clock())
        self.task.save()
        self.archive.store("first", {"title": "Build", "outcome": "achieved"})
        current = self.archive.root / self.archive.entry("first")["archive"]
        previous = self.archive.root / "first.aabbccddeeff.tar.gz"
        untouched = self.archive.root / "first-2.aabbccddeeff.tar.gz"
        for path in (previous, untouched):
            path.touch()
        self.home.retro.mkdir()
        index = self.home.retro / "index.json"
        state = self.home.retro / "state.json"
        history = self.home.retro / "history.jsonl"
        history.write_text("both")
        index.write_text(json.dumps({k: {"first": {}, "first-2": {}} for k in ("cursors", "facts")}))
        state.write_text(json.dumps(dict(fixtures=["first", "first-2"], pending=dict(task="first", rollover=True))))
        self.runner.on(["tmux"], Result(0, "0 autopilot-first-2 $2\t/path\n"))
        result = self.service.confirm("first", "first")
        self.assertEqual(result, {"task": "first", "deleted": True, "worktrees": []})
        self.assertEqual(self.home.task_ids(), ["first-2"])
        self.assertFalse(self.task.work_dir.exists())
        self.assertEqual(second.journal.read_text(), "evidence")
        self.assertIsNone(self.archive.entry("first"))
        self.assertFalse(current.exists() or previous.exists())
        self.assertTrue(untouched.exists())
        self.assertEqual(json.loads(index.read_text()), {k: {"first-2": {}} for k in ("cursors", "facts")})
        retained = json.loads(state.read_text())
        self.assertEqual(retained["fixtures"], ["first-2"])
        self.assertTrue(retained["pending"]["rollover"])
        self.assertEqual(retained["pending"]["task"], "")
        self.assertEqual(history.read_text(), "both")
        self.assertEqual({p.name for p in shared.glob("*/*")}, {"first-2"})
        self.assertEqual(self.messages.principal(boss), self.boss)
        self.assertEqual(self.messages.principal(other), Principal(INNER, "first-2"))
        with self.assertRaises(PermissionError):
            self.messages.principal(token)
        with self.messages.connect() as db:
            for table in ("messages", "todos", "channel_posts"):
                rows = db.execute("SELECT DISTINCT task_id FROM " + table).fetchall()
                self.assertEqual([row[0] for row in rows], ["first-2"])
            self.assertEqual(list(db.execute("PRAGMA foreign_key_check")), [])
        self.assertEqual(len(self.messages.scheduled()), 1)
        self.assertEqual(set(self.messages.unread(USER)), {"first-2"})
        self.assertFalse(self.runner.argvs("tmux", "kill-session"))

    def test_rejects_stale_writers_without_breaking_legacy_imports(self):
        self.task.data["shared_supervisor"] = True
        self.task.save()
        self.service.confirm("first", "first")
        self.messages.save_task(self.task.data, import_only=True)
        with self.assertRaisesRegex(ValueError, "permanently deleted"):
            self.task.save()
        with self.assertRaisesRegex(ValueError, "permanently deleted"):
            Task.create(self.home, "Collision", self.clock(), "first")
        with self.assertRaisesRegex(ValueError, "permanently deleted"):
            Task.create(self.home, "New worktree", self.clock(), "first", persist=False)
        self.assertFalse(self.task.dir.exists())
        self.assertFalse(self.task.work_dir.exists())
        self.assertEqual(list(self.messages.scheduled()), [])
        with self.assertRaises(sqlite3.IntegrityError):
            self.messages.save_task(dict(self.task.data, id="other", status=None))

    def test_unknown_running_and_retained_sessions_are_never_killed(self):
        self.task.data["session"] = "autopilot-first-2"
        self.task.close("failed", self.clock())
        self.task.save()
        for response in (Result(1, "", "unavailable"), Result(0, "0 autopilot-first-2 $1\t/path\n"),
                         Result(0, "1 autopilot-first-2 $1\t/path\n")):
            self.runner.on(["tmux"], response)
            with self.assertRaisesRegex(ValueError, "status is unknown"):
                self.service.confirm("first", "first")
        answers = iter([Result(1, "", "no server running"), Result(0, "0 autopilot-first-2 $1\t/path\n")])
        self.runner.on(["tmux"], lambda *_: next(answers))
        with self.assertRaisesRegex(ValueError, "status is unknown"):
            self.service.confirm("first", "first")
        self.assertTrue(self.record.exists())
        self.assertFalse(self.runner.argvs("tmux", "kill-session"))

    def test_registered_assistants_block_deletion_even_after_exit(self):
        helpers = Assistants(self.app().shared_supervisor)
        helpers.root.mkdir(parents=True)
        self.task.close("partial", self.clock())
        self.task.save()
        for slot in (1, 2, 13):
            path = helpers.path("first", slot)
            path.write_text("unreadable assistant state")
            hint = "supervisor assistant stop first --slot " + str(slot)
            with self.assertRaisesRegex(ValueError, hint):
                self.service.preview("first")
            with self.assertRaisesRegex(ValueError, hint):
                self.service.confirm("first", "first", True)
            self.assertEqual(path.read_text(), "unreadable assistant state")
            path.unlink()
        self.assertTrue(self.record.exists())
        self.assertFalse(self.runner.argvs("tmux", "kill-session"))

    def test_helper_sessions_without_records_are_protected_by_exact_task_id(self):
        stem = PREFIX + "first-" + "a" * 32
        for state, suffix in ((0, ""), (0, "-2"), (1, "-13")):
            self.runner.on(["tmux"], Result(0, f"{state} {stem}{suffix} $1\t/path\n"))
            with self.assertRaisesRegex(ValueError, "Assistant session"):
                self.service.confirm("first", "first", True)
        helpers = Assistants(self.app().shared_supervisor)
        helpers.root.mkdir(parents=True)
        other = helpers.path("first-2", 2)
        other.touch()
        helpers.path("first", 2).with_suffix(".lock").touch()
        self.runner.on(["tmux"], Result(0, "0 " + PREFIX + "first-2-" + "a" * 32 + "-2 $1\t/path\n"))
        self.assertTrue(self.service.confirm("first", "first")["deleted"])
        self.assertTrue(other.exists())
        self.assertFalse(self.runner.argvs("tmux", "kill-session"))

    def test_helper_admitted_just_before_launch_lease_blocks_worktree_removal(self):
        helpers = Assistants(self.app().shared_supervisor)
        helpers.root.mkdir(parents=True)
        path = helpers.path("first", 2)
        answers = iter((False, True))
        def inspect(*_):
            if next(answers):
                with self.assertRaises(Busy), lease(self.home, "launch:first", blocking=False):
                    self.fail("launch lease missing")
                path.touch()
            return Result(1, "", "no server running")
        self.runner.on(["tmux"], inspect)
        with mock.patch("autopilot.task_deletion.task_worktrees") as clean:
            with self.assertRaisesRegex(ValueError, "supervisor assistant stop first --slot 2"):
                self.service.confirm("first", "first", True)
            clean.assert_not_called()
        self.assertTrue(self.record.exists() and path.exists() and self.task.work_dir.exists())
        self.assertFalse(self.runner.argvs("tmux", "kill-session"))

    def test_busy_and_changed_tasks_are_preserved(self):
        for lock in (lease(self.home, "task-creation:first", exclusive=True),
                     lease(self.home, "launch:first", exclusive=True),
                     lease(self.home, "retro-membership", exclusive=True), task_lock(self.task.dir)):
            with lock, self.assertRaises((Busy, BlockingIOError)):
                self.service.confirm("first", "first")
        with mock.patch.object(self.service, "_inactive", side_effect=[
                self.task, Task(self.home, dict(self.task.data, title="Updated"))]):
            with self.assertRaisesRegex(ValueError, "changed"):
                self.service.confirm("first", "first")
        self.messages.save_task(dict(self.task.data, title="Changed in scheduler"))
        with mock.patch("autopilot.task_deletion.task_worktrees") as clean:
            with self.assertRaisesRegex(ValueError, "changed"):
                self.service.confirm("first", "first", True)
            clean.assert_not_called()
        self.assertTrue(self.record.exists())

    def test_deletion_rejects_malformed_records_and_unsafe_paths(self):
        for override in (dict(session="autopilot-second"), dict(id="second"), dict(status="invalid")):
            self.record.write_text(json.dumps(dict(self.task.data, **override)))
            with self.assertRaises(ValueError):
                self.service.confirm("first", "first")
        self.record.write_text(json.dumps(self.task.data))
        self.task.work_dir.rmdir()
        self.task.work_dir.touch()
        with self.assertRaisesRegex(Preserve, "worker directory"):
            self.service.confirm("first", "first")
        self.task.work_dir.unlink()
        self.task.work_dir.symlink_to(self.root)
        with self.assertRaisesRegex(Preserve, "symbolic link"):
            self.service.confirm("first", "first")
        self.task.work_dir.unlink()
        pending = self.home.root / "shared-supervisor" / "pending" / "first"
        pending.mkdir(parents=True)
        with self.assertRaisesRegex(Preserve, "task metadata"):
            self.service.confirm("first", "first")
        self.assertTrue(self.record.exists())

    def test_discarding_local_changes_is_opt_in_and_requires_removal(self):
        with mock.patch("autopilot.task_deletion.task_worktrees", return_value=[]) as clean:
            for remove, discard in ((False, True), (True, "false"), (True, 0), (True, None)):
                with self.subTest(remove=remove, discard=discard), self.assertRaises(ValueError):
                    self.service.confirm("first", "first", remove, discard_local=discard)
            clean.assert_not_called()
            self.assertTrue(self.record.exists())
            self.service.confirm("first", "first", True)
            clean.assert_called_once_with(self.home, mock.ANY, remove=True, discard_local=None)

    def test_worktree_cleanup_is_opt_in_and_a_refusal_keeps_the_task(self):
        outside = self.root / "source"
        outside.mkdir()
        self.task.data["repos"].append(dict(slug="test/project", branch="dev", path=str(outside)))
        self.task.data["cwd"] = str(outside)
        self.task.save()
        (self.task.work_dir / "link").symlink_to(outside)
        self.assertEqual(self.service.preview("first")["worktrees"][0]["state"], "blocked")
        with self.assertRaisesRegex(ValueError, "cleanup blocked"):
            self.service.confirm("first", "first", True)
        self.assertTrue(self.record.exists())
        self.assertEqual(self.service.confirm("first", "first")["worktrees"][0]["state"], "blocked")
        self.assertTrue(outside.is_dir())
        second = Task.create(self.home, "Already gone", self.clock(), "other")
        second.data["repos"].append(dict(slug="test/project", branch="dev",
                                         path=str(self.home.worktree("other", "project"))))
        second.save()
        self.assertEqual(self.service.confirm("other", "other", True)["worktrees"][0]["state"], "missing")

    def test_rollback_restores_records_events_notes_and_shared_metadata(self):
        self.messages.send(self.boss, "first", USER, "progress")
        self.home.retro.mkdir()
        state = self.home.retro / "state.json"
        for pending in (None, dict(task="second", rollover=False)):
            raw = json.dumps(dict(fixtures=[], pending=pending))
            state.write_text(raw)
            real_rename = os.rename

            def interrupt(path, destination, **options):
                if path == self.task.id and not self.task.work_dir.exists():
                    raise OSError("cannot rename")
                return real_rename(path, destination, **options)

            with mock.patch("autopilot.task_deletion.os.rename", interrupt), self.assertRaises(OSError):
                self.service.confirm("first", "first")
            self.assertTrue(self.record.exists())
            self.assertTrue(self.task.work_dir.is_dir())
            self.assertEqual(state.read_text(), raw)
            self.assertIn("first", self.messages.unread(USER))
            self.assertFalse(list(self.home.root.glob(".delete-*")))

    def test_cross_task_manifest_paths_are_never_accepted(self):
        self.archive.root.mkdir()
        self.archive.index.write_text(json.dumps({"tasks": {"first": {
            "archive": "other.123456abcdef.tar.gz", "archive_sha256": "0" * 64}}}))
        with self.assertRaises(ArchiveCorrupt):
            self.service.confirm("first", "first")
        self.assertTrue(self.record.exists())


    def test_never_removes_a_worker_directory_replaced_after_preflight(self):
        previous = self.root / "saved"

        def replace(home, task, *, remove, discard_local):
            task.work_dir.rename(previous)
            task.work_dir.mkdir()
            return []

        with mock.patch("autopilot.task_deletion.task_worktrees", replace), self.assertRaisesRegex(Preserve, "changed"):
            self.service.confirm("first", "first")
        self.assertTrue(self.task.work_dir.exists())
        self.assertTrue(previous.exists())
        self.assertTrue(self.record.exists())

    def test_cleanup_failure_reports_the_local_copy_after_commit(self):
        with mock.patch("autopilot.task_deletion.shutil.rmtree", side_effect=OSError):
            result = self.service.confirm("first", "first")
        self.assertTrue(result["deleted"])
        stage, = self.home.root.glob(".delete-*")
        self.assertIn(str(stage), result["warning"])
        self.assertFalse(self.record.exists())
