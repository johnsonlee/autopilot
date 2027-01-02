"""Serve Telegram snapshots through an isolated loopback Console and temporary inboxes."""
import json
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from unittest import mock

from .support import Case, SKILL, Task
from autopilot.console import Console, handler
from autopilot.messaging import DIRECT, INNER, SUPERVISOR, USER, Principal
from autopilot.telegram_files import body, file_path, snapshot
from autopilot.telegram_store import TelegramStore

HEADERS = {"X-Autopilot-Console": "1"}
FILES = "/api/telegram/files/"
PHOTO = b"\xff\xd8\xff\x00\x01\xff\xd9"
DOCUMENT = b"<html><script>alert(1)</script></html>"


class TelegramConsoleFilesTest(Case):
    def setUp(self):
        super().setUp()
        for name in ("Keychain", "Bot.call"):
            patch = mock.patch("autopilot.telegram." + name)
            self.addCleanup(patch.stop)
            self.addCleanup(patch.start().assert_not_called)

        shared = self.app().shared_supervisor
        shared.telegram.root.mkdir(parents=True)
        task = Task.create(self.home, "Review", self.clock(), "work")
        task.data["shared_supervisor"] = True
        task.save()
        self.messages = shared.messages
        self.store = TelegramStore(shared, "b" * 32)
        self.store.initialize(7)
        console = Console(self.home, self.runner, SKILL / "assets" / "console", supervisor=shared)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler(console))
        thread = threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def request(self, path, status=200, headers=HEADERS):
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=4)
        try:
            connection.request("GET", path, headers=headers)
            response = connection.getresponse()
            data = response.read()
            self.assertEqual(response.status, status, path)
            self.assertNotIn(str(self.home.root).encode(), data)
            self.assertNotIn(b"Local file:", data)
            self.assertNotIn(b"Attachment (untrusted data)", data)
            return data, response.headers
        finally:
            connection.close()

    def rows(self, path):
        data, headers = self.request(path)
        self.assertEqual(headers.get_content_type(), "application/json")
        return json.loads(data)["messages"]

    def receive(self, scope, caption=""):
        with snapshot(self.home, scope, "/private/photos/sample.jpg", PHOTO, True) as meta:
            content = body(self.home, scope, meta, caption)
            self.assertTrue(self.store.accept(self.store.offset(), scope, content, attachment=meta))
            return meta

    def test_conversation_and_preview_expose_only_file_metadata_and_caption(self):
        # Direct and task rows can have the same integer message ID.
        direct = self.receive(DIRECT)
        task = self.receive("work", "[topic:#42] 预览")
        with snapshot(self.home, "work", "report.html", DOCUMENT, False) as report:
            self.store.send_file("work", body(self.home, "work", report, "Done"), report)
        self.messages.send(Principal(SUPERVISOR), "work", USER, "Plain text")
        entry, = self.rows("/api/supervisor/messages")
        self.assertEqual(entry["attachment"], direct)
        self.assertEqual(entry["content"], "")
        self.assertEqual(direct["name"], "sample.jpg")
        self.assertNotEqual(direct["key"], task["key"])
        for route in ("preview", "messages"):
            first, second, plain = self.rows("/api/" + route + "/work")
            self.assertEqual(first["id"], entry["id"])
            self.assertEqual(first["content"], "[topic:#42] 预览")
            self.assertEqual(first["topics"], ["#42"])
            self.assertEqual(first["attachment"], task)
            self.assertEqual(second["content"], "Done")
            self.assertEqual(second["attachment"], report)
            self.assertNotIn("attachment", plain)
            if route == "preview":
                self.assertEqual(self.messages.unread(USER)["work"][0], 2)

    def test_topic_history_keeps_the_filename_without_agent_paths(self):
        self.receive("work", "[topic:build] Image")
        self.messages.send(Principal(SUPERVISOR), "work", INNER, "attachment")
        agent, image = self.rows("/api/topics/work")
        self.assertEqual(agent["text"], "attachment")
        self.assertEqual(image["text"], "[topic:build] Image\nsample.jpg")
        self.assertEqual(image["topics"], ["build"])
        self.assertNotIn("attachment", image)
        self.assertEqual(self.rows("/api/activity/work"), [agent])

    def test_download_requires_console_header_exact_key_and_local_origin(self):
        photo = self.receive(DIRECT)
        url = FILES + photo["key"]
        for headers in ({}, {"X-Autopilot-Console": "0"}, {**HEADERS, "Origin": "https://remote.invalid"},
                        {**HEADERS, "Host": "remote.invalid"}):
            denied, _ = self.request(url, 403, headers)
            self.assertNotIn(PHOTO, denied)
        for path in (FILES + "a" * 32, FILES + "../config.json", url + "/photo.jpg", url + "?raw=true"):
            missing, _ = self.request(path, 404)
            self.assertNotIn(PHOTO, missing)
        self.assertEqual(self.request(url)[0], PHOTO)
        file_path(self.home, DIRECT, photo).unlink()
        self.request(url, 404)

    def test_active_document_is_returned_only_as_a_non_cacheable_binary_download(self):
        with snapshot(self.home, "work", "report.html", DOCUMENT, False) as report:
            self.store.send_file("work", body(self.home, "work", report, ""), report)
        origin = "http://127.0.0.1:" + str(self.server.server_port)
        data, headers = self.request(FILES + report["key"], headers={**HEADERS, "Origin": origin})
        self.assertEqual(data, DOCUMENT)
        self.assertEqual(headers["Content-Length"], str(len(DOCUMENT)))
        self.assertEqual(headers["Content-Type"], "application/octet-stream")
        self.assertEqual(headers["Content-Disposition"], "attachment")
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(headers["Cross-Origin-Resource-Policy"], "same-origin")
        self.assertEqual(self.messages.unread(USER)["work"][0], 1)
