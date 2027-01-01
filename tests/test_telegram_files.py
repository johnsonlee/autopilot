"""Private file staging, publication, and lookup in an isolated console home."""
import os
import stat
from unittest import mock

from .support import Case, Task
from autopilot import telegram_files as files
from autopilot.messaging import DIRECT, INNER, SUPERVISOR, USER, Principal
from autopilot.storage import Preserve, durable_json
from autopilot.telegram_api import TelegramError
from autopilot.telegram_store import TelegramStore

PNG = b"\x89PNG\r\n\x1a\n" + b"fixture"


class TelegramFilesTest(Case):
    def setUp(self):
        super().setUp()
        self.shared = self.app().shared_supervisor
        self.session = self.shared.telegram
        self.session.root.mkdir(parents=True)
        self.messages = self.shared.messages
        self.boss = Principal(SUPERVISOR)
        self.task = Task.create(self.home, "Review", self.clock(), "review")
        self.task.data["shared_supervisor"] = True
        self.task.save()
        self.store = TelegramStore(self.shared, "a" * 32)
        self.store.initialize(3)
        durable_json(self.session.config, dict(binding=self.store.binding))
        durable_json(self.session.enabled, dict(key="b" * 32))
        self.stage = self.session.root / "outgoing"
        for scope in (DIRECT, self.task.id):
            (self.stage / scope).mkdir(parents=True)

    def send(self, name, scope=DIRECT, text="See attached"):
        return files.send_file(self.shared, self.boss, scope, USER, text, name, "high")

    def test_media_uses_one_largest_image_or_named_document_or_typed_fallback(self):
        photo = dict(width=30, height=20, file_id="large")
        thumb = dict(width=100, height=2, file_id="small")
        document = dict(file_id="doc", file_name="会议纪要.pdf")
        self.assertEqual(files.media(dict(photo=[photo, thumb], document=document)), (photo, "photo.jpg", True))
        self.assertEqual(files.media(dict(document=document)), (document, "会议纪要.pdf", False))
        for kind, expected in (("document", "file"), ("voice", "voice.ogg"), ("audio", "audio.mp3"),
                               ("video", "video.mp4"), ("video_note", "video.mp4"), ("animation", "animation.mp4")):
            self.assertEqual(files.media({kind: thumb}), (thumb, expected, False))
        self.assertIsNone(files.media(dict(text="plain")))

    def test_malformed_media_never_starts_a_transfer(self):
        bot = mock.Mock()
        for message in ({"photo": "bad"}, {"photo": [None]}, {"photo": [{"width": 1}]},
                        {"photo": [{"width": True, "height": 10}]}, {"document": None},
                        {"voice": {"file_name": 42}}, {"document": {}},
                        {"audio": {"file_id": "song", "file_size": True}},
                        {"video": {"file_id": "clip", "file_size": -1}}):
            with self.subTest(message=message), self.assertRaises(TelegramError) as caught:
                files.download(bot, files.media(message))
            self.assertEqual(caught.exception.code, 400)
        bot.download.assert_not_called()

    def test_download_rejects_over_limit_empty_and_truncated_files(self):
        bot = mock.Mock()
        item = dict(file_id="handle", file_size=files.MAX_DOWNLOAD + 1)
        with self.assertRaises(TelegramError) as caught:
            files.download(bot, (item, "report.pdf", False))
        self.assertEqual(caught.exception.code, 413)
        bot.download.assert_not_called()
        item["file_size"] = len(PNG)
        for data in (b"", b"truncated"):
            bot.download.return_value = data
            with self.assertRaises(TelegramError) as caught:
                files.download(bot, (item, "image.jpg", True))
            self.assertEqual(caught.exception.code, 400)
        bot.download.return_value = PNG
        for size in ({"file_size": len(PNG)}, {}):
            self.assertEqual(files.download(bot, (dict(file_id="handle", **size), "image.png", True)),
                             ("image.png", PNG, True))
            bot.download.assert_called_with("handle")

    def test_display_names_are_separate_from_storage_and_cannot_select_a_path(self):
        self.assertEqual(files.display_name(r"../nested\file (1).pdf"), "file (1).pdf")
        self.assertEqual(files.display_name("../../.."), "file")
        self.assertEqual(files.display_name("line\n\0.png"), "line__.png")
        self.assertEqual(files.display_name("长" * 100 + ".pdf"), "长" * 56 + ".pdf")
        token = "123456789:" + "Q" * 36
        self.assertNotIn(token, files.display_name(token + ".png"))
        key = "f" * 32
        for name, suffix in (("doc.tar.gz", ".gz"), ("noext", ""), ("file.中文", ""), ("doc.1234567890AB", ".1234567890AB"),
                             ("doc.1234567890ABC", "")):
            meta = dict(key=key, name=name)
            self.assertEqual(files.file_path(self.home, DIRECT, meta),
                             self.home.supervisor / "telegram" / "files" / (key + suffix))
            self.assertEqual(files.file_path(self.home, "review", meta), self.task.dir / "telegram" / (key + suffix))
        for bad in ("../secret", "0" * 31, "A" * 32):
            with self.assertRaises(ValueError):
                files.file_path(self.home, DIRECT, dict(key=bad, name="file"))
        with self.assertRaises(ValueError):
            files.file_path(self.home, "../review", dict(key=key, name="file"))

    def test_only_unscoped_supervisor_can_publish_to_user_while_paired(self):
        for actor, receiver in ((Principal(USER), USER), (Principal(INNER, "review"), USER),
                                (Principal(SUPERVISOR, "review"), USER), (self.boss, INNER)):
            with self.assertRaises(PermissionError):
                files.send_file(self.shared, actor, "review", receiver, "", "report")
        self.session.config.unlink()
        with self.assertRaisesRegex(ValueError, "Connect Telegram"):
            self.send("report")
        durable_json(self.session.config, dict(binding=self.store.binding))
        self.session.enabled.unlink()
        with self.assertRaisesRegex(ValueError, "Connect Telegram"):
            self.send("report")
        self.assertIsNone(self.store.next_message())

    def test_no_paths_links_directories_or_empty_or_oversized_sources(self):
        directory = self.stage / DIRECT
        (directory / "empty").touch()
        (directory / "folder").mkdir()
        (directory / "large").write_bytes(b"12345")
        private = self.root / "private"
        private.write_bytes(b"abc")
        (directory / "symlink").symlink_to(private)
        os.link(private, directory / "hardlink")
        with mock.patch.object(files, "MAX_UPLOAD", 4):
            for name in (None, " ", "missing", ".hidden", "empty", "folder", "large", "symlink", "hardlink",
                         "nested/path", r"nested\path", "../private", str(private), "a\0b", "a" * 256):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    self.send(name)
        with self.assertRaises(ValueError):
            self.send("large", text=None)
        for scope in (None, "archive", "../other"):
            with self.assertRaises(ValueError):
                self.send("large", scope)
        work = self.stage / "review"
        work.rmdir()
        work.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.send("private", "review")
        self.assertFalse((self.session.root / "files").exists())
        self.assertIsNone(self.store.next_message())

    def test_scoped_staging_retains_snapshot_and_console_removes_only_the_generated_note(self):
        source = self.stage / "review" / "diagram.png"
        source.write_bytes(PNG)
        with self.assertRaises(ValueError):
            self.send(source.name, DIRECT)
        result = self.send(source.name, "review", "Read this\nLocal file: my own text")
        meta = result["attachment"]
        self.assertEqual((result["priority"], result["task_id"], meta["photo"]), (2, "review", True))
        path = files.file_path(self.home, "review", meta)
        self.assertIn(str(path), result["content"])
        self.assertIn("untrusted", result["content"])
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        self.assertEqual(source.read_bytes(), PNG)
        source.write_bytes(b"new version")
        self.assertEqual(files.download_by_key(self.messages, meta["key"]), PNG)
        self.messages.send(self.boss, "review", USER, "Plain text")
        rows = self.messages.conversation(Principal(USER), "review", acknowledge=False)["messages"]
        files.conversation_files(self.messages, "review", rows)
        self.assertEqual(rows[0]["content"], "Read this\nLocal file: my own text")
        self.assertEqual(rows[0]["attachment"], meta)
        self.assertEqual(rows[1]["content"], "Plain text")
        self.assertNotIn("attachment", rows[1])
        self.assertEqual(self.messages.unread(USER)["review"][0], 2)
        self.assertEqual(self.store.next_message()["attachment"], meta)

    def test_photo_limit_and_file_type_come_from_bytes(self):
        for data, name, expected in ((b"\xff\xd8\xffjpeg", "one.bin", True), (b"plain", "two.jpg", False),
                                     (PNG, "large.png", False)):
            with mock.patch.object(files, "MAX_PHOTO", 8):
                (self.stage / DIRECT / name).write_bytes(data)
                result = self.send(name, text="")
            meta = result["attachment"]
            self.assertIs(meta["photo"], expected)
            self.assertEqual(files.caption(meta, result["content"]), "")
            self.assertEqual(files.read_attachment(self.home, DIRECT, meta), data)

    def test_moved_private_attachment_preserves_caption_without_an_absolute_path(self):
        alias = self.root / "state-alias"
        alias.symlink_to(self.home.root, target_is_directory=True)
        with mock.patch.object(self.home, "root", alias):
            with files.snapshot(self.home, DIRECT, "file.txt", b"data", False) as meta:
                text = files.body(self.home, DIRECT, meta, "Report\nLocal file: my own text")
                self.assertIn(str(alias.resolve() / "supervisor/telegram/files"), text)
                old = text.replace("/supervisor/telegram/", "/shared-supervisor/telegram/")
                self.assertEqual(files.caption(meta, old), "Report\nLocal file: my own text")
                self.assertEqual(files.read_attachment(self.home, DIRECT, meta), b"data")

    def test_failed_publication_rolls_back_snapshot_and_keeps_staged_source(self):
        source = self.stage / "review" / "draft.pdf"
        source.write_bytes(b"draft")
        self.task.close("achieved", self.clock())
        self.task.save()
        with self.assertRaises(ValueError):
            self.send(source.name, "review")
        self.assertEqual(list((self.task.dir / "telegram").iterdir()), [])
        self.assertEqual(source.read_bytes(), b"draft")
        self.assertIsNone(self.store.next_message())
        with self.assertRaises(KeyboardInterrupt):
            with files.snapshot(self.home, DIRECT, "message", b"data", False) as meta:
                path = files.file_path(self.home, DIRECT, meta)
                self.assertTrue(path.is_file())
                raise KeyboardInterrupt
        self.assertFalse(path.exists())

    def test_disk_lookup_checks_mapping_length_and_link_safety(self):
        with self.assertRaisesRegex(ValueError, "No such"):
            files.download_by_key(self.messages, "f" * 32)
        with files.snapshot(self.home, DIRECT, "file.txt", b"first", False) as meta:
            text = files.body(self.home, DIRECT, meta, "Caption")
            self.store.accept(3, DIRECT, text, attachment=meta)
        path = files.file_path(self.home, DIRECT, meta)
        self.store.disconnect()
        self.assertEqual(files.download_by_key(self.messages, meta["key"]), b"first")
        path.write_bytes(b"second")
        with self.assertRaisesRegex(ValueError, "size"):
            files.download_by_key(self.messages, meta["key"])
        path.write_bytes(b"first")
        os.link(path, self.root / "other")
        with self.assertRaises(Preserve):
            files.download_by_key(self.messages, meta["key"])
        path.unlink()
        path.symlink_to(self.root / "other")
        with self.assertRaises(OSError):
            files.download_by_key(self.messages, meta["key"])
