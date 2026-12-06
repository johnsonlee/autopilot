import json
import os
import struct
import socket
import sys
import shlex
from contextlib import nullcontext
import subprocess
import threading
import time
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from unittest import mock

from .support import Case, Result, SKILL
from autopilot.console import Console, handler
from autopilot.task import Task


class ConsoleTest(Case):
    def setUp(self):
        super().setUp()
        self.console = Console(self.home, self.runner, SKILL / "assets" / "console")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler(self.console))
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def request(self, path, code=200, method="GET", headers=None):
        conn = HTTPConnection("127.0.0.1", self.server.server_port)
        try:
            conn.request(method, path, headers=headers or {})
            response = conn.getresponse()
            body = response.read()
            self.assertEqual(response.status, code)
            return body, response.headers
        finally:
            conn.close()

    def snapshot(self):
        return json.loads(self.request("/api/tasks")[0])

    def test_queue_and_exact_owner(self):
        self.assertEqual(self.snapshot()["tasks"], [])
        task = Task.create(self.home, "<img> token=example", 10, "live")
        task.data["session"] = "autopilot-live-2"
        task.save()
        self.runner.on(["tmux"], Result(127))
        self.assertFalse(self.snapshot()["tasks"][0]["session"])
        self.runner.on(["tmux"], Result(0, "0 autopilot-live-2 $7\t/server\n0 autopilot-other $8\t/server"))
        self.assertEqual(self.console.resolve("live"), ("/server", "$7"))
        self.assertEqual(self.snapshot()["tasks"][0]["title"], "<img> token=[REDACTED]")
        task.data["session"] = "autopilot-other"
        task.save()
        self.assertIsNone(self.console.resolve("live"))
        task.close("partial", 30)
        task.save()
        self.assertEqual(self.snapshot()["tasks"], [])
        self.assertIsNone(self.console.resolve("live"))

    def test_open_tasks_are_listed_by_what_their_session_is_now(self):
        now = time.time()
        for name, session, state, at in (("live", "autopilot-live", "quiet", now - 60), ("gone", "autopilot-gone", "active", now - 7200),
                                         ("fresh", "", "", None), ("old", "autopilot-old", "active", None)):
            task = Task.create(self.home, name.title(), 10, name)
            task.data.update(session=session, state=state, reported="a prompt")
            if at:
                task.data["state_at"] = at
            task.save()
        done = Task.create(self.home, "Done", 10, "done")
        done.close("achieved", 20)
        done.save()
        self.runner.on(["tmux"], Result(0, "0 autopilot-live $1\t/server\n1 autopilot-old $2\t/server"))
        rows = self.snapshot()["tasks"]
        self.assertEqual([(r["id"], r["liveness"], r["session"], r["attention"]) for r in rows], [
            ("live", "running", "autopilot-live", True), ("fresh", "not launched", "", False),
            ("gone", "ended", "", False), ("old", "ended", "", False)])
        gone, old = rows[2], rows[3]
        self.assertEqual((gone["standing"], gone["detail"], gone["last_seen"]["state"], gone["last_seen"]["at"]),
                         ("session ended, not closed", "session gone", "active", now - 7200))
        self.assertGreaterEqual(gone["last_seen"]["age_seconds"], 7200)
        self.assertIn("autopilot stop gone --outcome achieved|partial|failed", gone["next"])
        self.assertEqual((old["detail"], old["last_seen"]), ("command exited, last screen kept",
                                                             {"state": "active", "at": None, "age_seconds": None}))
        self.assertIsNone(rows[1]["last_seen"])
        # tmux cannot say: nothing is called alive or ended, and no terminal is offered
        self.runner.on(["tmux"], Result(1, "", "error connecting to /server (Permission denied)"))
        rows = self.snapshot()["tasks"]
        self.assertEqual([(r["id"], r["liveness"], r["session"], r["attention"]) for r in rows], [
            ("gone", "unknown", "", False), ("live", "unknown", "", False), ("old", "unknown", "", False),
            ("fresh", "not launched", "", False)])
        self.assertEqual(rows[0]["detail"], "error connecting to /server (Permission denied)")
        detail = json.loads(self.request("/api/tasks/gone")[0])
        self.assertEqual((detail["liveness"], detail["next"]), ("unknown", ""))
        closed = json.loads(self.request("/api/tasks/done")[0])
        self.assertEqual((closed["liveness"], closed["outcome"], closed["observed"]), ("closed", "achieved", None))
        # a time that is no time makes the record unreadable, as a bad creation time does
        task.data["state_at"] = float("nan")
        task.save()
        self.assertEqual((len(self.snapshot()["tasks"]), self.snapshot()["skipped"]), (3, 1))

    def test_a_report_is_rendered_again_once_when_it_no_longer_says_what_the_session_is(self):
        task = Task.create(self.home, "Left", 10, "left")
        task.data.update(session="autopilot-left", state="active")
        task.save()
        report = self.home.report(task.id)
        report.parent.mkdir()
        calls = []
        console = Console(self.home, self.runner, SKILL / "assets" / "console", calls.append)
        self.runner.on(["tmux"], Result(0, "0 autopilot-left $1\t/server"))
        console.overview()  # no report to read: one attempt, and no more while nothing changes
        console.overview()
        self.assertEqual(calls, ["left"])
        report.write_text('<div class="live" data-session="running">')
        console.overview()
        self.assertEqual(calls, ["left"])  # the report agrees
        self.runner.on(["tmux"], Result(1, "", "no server running on /server"))
        console.overview()
        console.detail(console.task("left"), {})
        self.assertEqual(calls, ["left", "left"])  # the session ended: once
        report.write_text('<div class="live" data-session="ended">')
        console.overview()
        self.assertEqual(calls, ["left", "left"])
        self.console.overview()  # a console without the means renders nothing
        self.assertEqual(report.read_text(), '<div class="live" data-session="ended">')

    def test_inline_report_version_and_embedding_policy(self):
        task = Task.create(self.home, "Inline", 10, "inline")
        report = self.home.report(task.id)
        report.parent.mkdir()
        report.write_text("one")
        version = self.snapshot()["tasks"][0]["report_version"]
        self.assertEqual(self.snapshot()["tasks"][0]["report_version"], version)
        report.write_text("another version")
        self.assertNotEqual(self.snapshot()["tasks"][0]["report_version"], version)
        policy = self.request("/")[1]["Content-Security-Policy"].split("; ")
        self.assertIn("frame-src 'self'", policy)
        self.assertIn("frame-ancestors 'none'", policy)
        body, headers = self.request("/reports/inline")
        empty, head = self.request("/reports/inline", method="HEAD")
        self.assertEqual(empty, b"")
        self.assertEqual(int(head["Content-Length"]), len(body))
        self.assertEqual(headers["Content-Security-Policy"], head["Content-Security-Policy"])
        self.assertEqual(set(head["Content-Security-Policy"].split("; ")), {
            "sandbox", "default-src 'none'", "style-src 'unsafe-inline'", "img-src data:",
            "base-uri 'none'", "form-action 'none'", f"frame-ancestors http://127.0.0.1:{self.server.server_port}"})
        self.request("/reports/inline", 403, "HEAD", {"Host": "untrusted"})
        report.write_bytes(b"")
        self.assertEqual(self.request("/reports/inline", method="HEAD")[1]["Content-Length"], "0")
        report.unlink()
        self.request("/reports/inline", 404, "HEAD")
        self.request("/terminal/inline", 405, "HEAD")

    def test_isolation_and_partial_records(self):
        task = Task.create(self.home, "Sample", 10, "sample")
        self.assertEqual(json.loads(self.request("/api/tasks/sample")[0])["events"], [])
        (task.dir / "ledger.jsonl").write_text(json.dumps(dict(kind="observation", at=5, data={"event": "quiet"})))
        task.journal.write_text("Checking")
        self.assertEqual(json.loads(self.request("/api/tasks/sample")[0])["journal"], ["Checking"])
        task.journal.unlink()
        for path in ["/api/tasks/../archive", "/api/tasks/%2e%2e", "/reports/sample/../task.json",
                     "/api/tasks/missing", "/reports/sample", "/api/tasks/retro", "/task.json"]:
            self.request(path, 404)
        self.request("/", 403, headers={"Host": "elsewhere.invalid"})
        self.request("/api/tasks", 501, method="POST")
        for path in ["/", "/console.js", "/console.css"]:
            self.assertTrue(self.request(path)[0])
        report = self.home.report(task.id)
        report.parent.mkdir()
        report.write_text("<script>alert(1)</script><p>token=example</p>")
        self.assertTrue(self.snapshot()["tasks"][0]["report"])
        body, headers = self.request("/reports/sample")
        self.assertNotIn(b"example", body)
        policy = headers["Content-Security-Policy"]
        self.assertIn("sandbox;", policy)
        self.assertIn("default-src 'none'", policy)
        self.assertNotIn("allow-scripts", policy)
        report.unlink()
        report.symlink_to(self.root / "external")
        (self.root / "external").write_text("outside")
        self.request("/reports/sample", 404)
        self.assertFalse(self.snapshot()["tasks"][0]["report"])
        task.journal.symlink_to(self.root / "external")
        (task.dir / "ledger.jsonl").write_text("broken")
        detail = json.loads(self.request("/api/tasks/sample")[0])
        self.assertEqual(len(detail["warnings"]), 2)
        self.assertEqual(detail["journal"], [])
        (self.home.supervisor / "alias").symlink_to(task.dir)
        bad = Task.create(self.home, "Bad", 12, "bad")
        (bad.dir / "task.json").write_text(json.dumps(dict(bad.data, id="different")))
        (self.home.supervisor / "corrupt").mkdir()
        (self.home.supervisor / "corrupt/task.json").write_text("[")
        self.request("/api/tasks/alias", 404)
        self.assertGreaterEqual(self.snapshot()["skipped"], 2)
        bad.data.update(id="bad", created="yesterday")
        bad.save()
        self.assertEqual(len(self.snapshot()["tasks"]), 1)
        (task.dir / "task.json").unlink()
        self.request("/api/tasks/sample", 404)

    def test_archived_history_without_restore(self):
        task = Task.create(self.home, "Archived", 10, "history")
        task.close("partial", 20)
        task.save()
        report = self.home.report(task.id)
        report.parent.mkdir()
        report.write_text("<p>Saved report</p>")
        ledger = task.dir / "ledger.jsonl"
        ledger.write_text(json.dumps(dict(at=12, kind="note", data={"text": "Progress"})))
        archive = self.console.archive
        archive.store(task.id, {})
        self.assertEqual(self.snapshot()["tasks"], [])
        self.assertIn(b"Saved report", self.request("/reports/history")[0])
        self.assertIn(b"Progress", self.request("/api/tasks/history")[0])
        self.assertFalse(ledger.exists())
        self.assertFalse(report.exists())
        archive.index.write_text("{")
        self.assertTrue(self.snapshot()["warning"])
        self.request("/reports/history", 404)

    def upgrade_headers(self):
        return {"Connection": "keep-alive, Upgrade", "Upgrade": "websocket",
                "Origin": "http://127.0.0.1:%d" % self.server.server_port,
                "Sec-WebSocket-Version": "13", "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ=="}

    def test_upgrade_errors(self):
        path = "/terminal/fixture"
        headers = self.upgrade_headers()
        self.request(path, 404, headers=headers)
        for key, value in [("Origin", "null"), ("Sec-WebSocket-Key", "YQ=="),
                           ("Sec-WebSocket-Key", "!"), ("Sec-WebSocket-Version", "12"),
                           ("Connection", "close"), ("Upgrade", "")]:
            self.request(path, 400, headers=dict(headers, **{key: value}))
        self.request(path, 403, headers=dict(headers, Host="localhost"))
        self.request(path + "/extra", 404, headers=headers)
        task = Task.create(self.home, "Pending", 0, "fixture")
        self.request(path, 404, headers=headers)
        with mock.patch.object(self.console, "resolve", return_value=("socket", "$0")), \
                mock.patch("autopilot.terminal.viewer", side_effect=OSError):
            self.request(path, 503, headers=headers)
        with mock.patch.object(self.console, "resolve", return_value=("/sock", "$0", 80, 24)), \
                mock.patch("autopilot.terminal.viewer", return_value=nullcontext((3, None))), \
                mock.patch("autopilot.terminal.relay", side_effect=BrokenPipeError):
            self.request(path, 101, headers=headers)
        conn = HTTPConnection("127.0.0.1", self.server.server_port)
        conn._http_vsn = 10
        conn._http_vsn_str = "HTTP/1.0"
        conn.request("GET", path, headers=dict(headers, Host="127.0.0.1:%d" % self.server.server_port))
        self.assertEqual(conn.getresponse().status, 400)
        conn.close()
        task.close("partial", 10)
        task.save()
        self.request(path, 404, headers=headers)
        page, headers = self.request("/")
        self.assertIn(b"/vendor/xterm.js", page)
        self.assertIn("ws://127.0.0.1:%d" % self.server.server_port, headers["Content-Security-Policy"])
        self.assertIn("style-src 'self' 'unsafe-inline'", headers["Content-Security-Policy"])
        for path in ("/vendor/xterm.js", "/vendor/addon-fit.js", "/vendor/xterm.css"):
            self.assertGreater(len(self.request(path)[0]), 1000)
        self.request("/vendor/../console.py", 404)

    def test_pane_capture_bounds_and_navigation_guards(self):
        console = self.console
        target = ("/private/fixture", "$3")
        pane = ("%17", "5000", "100", "40", "1", "0")
        with mock.patch.object(console, "resolve", return_value=None):
            self.request("/api/history/fixture", 404)
            with self.assertRaises(ValueError):
                console.navigate("fixture", target, "page-up")
        console.page_deadlines.clear()
        self.runner.on(["tmux"], Result(1))
        with self.assertRaises(ValueError):
            console.active_pane(target)
        with mock.patch.object(console, "resolve", return_value=target), mock.patch.object(console, "active_pane", return_value=pane) as info:
            with self.assertRaises(KeyError):
                console.navigate("fixture", target, "send-keys")
            with self.assertRaises(ValueError):
                console.navigate("fixture", target, "page-up")
            console.page_deadlines.clear()
            self.runner.on(["tmux"], Result(0, "history"))
            self.assertEqual(console.navigate("fixture", target, "page-down"), "history")
            self.assertEqual(console.navigate("fixture", target, "page-down"), "")
            self.runner.on(["tmux"], Result(0, "A" * 1048577 + "\nTAIL"))
            capture = console.history("fixture")
            self.assertEqual((capture["text"], capture["retained"]), ("TAIL", 2000))
            info.return_value = ("%17", "10", "5000", "40", "0", "0")
            with self.assertRaises(ValueError):
                console.history("fixture")
            info.return_value = pane
            self.runner.on(["tmux"], Result(1))
            with self.assertRaises(ValueError):
                console.history("fixture")

    def test_native_clients(self):
        # A named socket confines every tmux operation to this temporary server.
        cmd = ["tmux", "-S", str(self.root / "socket")]
        def tmux(*args):
            return subprocess.check_output(cmd + list(args), text=True).strip()
        task = Task.create(self.home, "Fixture", 0, "fixture")
        task.data["session"] = "autopilot-fixture"
        task.save()
        fixture = self.root / "worker.py"
        fixture.write_text("import os, signal, sys, tty, select\n"
                           "for i in range(180): print(f'\\x1b[32mHISTORY-{i}\\x1b[0m')\n"
                           "tty.setraw(0)\n"
                           "def draw(*args):\n"
                           "    cols = os.get_terminal_size(1).columns\n"
                           "    with open(sys.argv[2], 'w') as f: f.write(str(cols))\n"
                           "    print(f'\\x1b[2J\\x1b[H\\x1b[31mNATIVE_FIXTURE {cols}\\x1b[0m', end='', flush=True)\n"
                           "signal.signal(signal.SIGWINCH, draw)\ndraw()\n"
                           "with open(sys.argv[1], 'wb', buffering=0) as f:\n"
                           "    alt=False\n"
                           "    while True:\n"
                           "        if not alt and os.path.exists(sys.argv[3]):\n"
                           "            print('\\x1b[?1049h', end='', flush=True); alt=True; draw()\n"
                           "        if select.select([0],[],[],.02)[0]: f.write(os.read(0, 100))\n")
        tmux("-f", "/dev/null", "new-session", "-d", "-x", "318", "-y", "60", "-s", task.data["session"],
             "exec " + shlex.join([sys.executable, str(fixture), str(self.root / "input"), str(self.root / "width"), str(self.root / "alt")]))
        self.addCleanup(tmux, "kill-server")
        self.runner.on(["tmux"], lambda argv, _: Result(0, tmux(*argv[1:])))
        def clients():
            return tmux("list-clients", "-F", "#{client_flags} #{client_width}x#{client_height}")
        def size():
            return tmux("list-panes", "-F", "#{pane_width}x#{pane_height}")
        def until(check):
            end = time.monotonic() + 5
            while not check():
                self.assertLess(time.monotonic(), end)
                time.sleep(0.02)
        def connect(cols=65, rows=19):
            conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
            conn.request("GET", "/terminal/fixture?cols=%d&rows=%d" % (cols, rows), headers=self.upgrade_headers())
            response = conn.getresponse()
            self.assertEqual(response.status, 101)
            self.assertEqual(response.getheader("Sec-WebSocket-Accept"), "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=")
            self.addCleanup(conn.close)
            self.addCleanup(response.close)
            return conn.sock, response.fp
        def packet(fp):
            code, size = fp.read(2)
            length = struct.unpack("!H", fp.read(2))[0] if size == 126 else size
            return code & 15, fp.read(length)
        def send(sock, opcode, payload):
            mask = os.urandom(4)
            sock.sendall(bytes([128 | opcode, 128 | len(payload)]) + mask +
                         bytes(v ^ mask[i % 4] for i, v in enumerate(payload)))
        self.assertEqual(size(), "318x60")
        pane_pid = tmux("list-panes", "-F", "#{pane_pid}")
        one, fp = connect()
        screen = b""
        while b"NATIVE_FIXTURE" not in screen:
            code, data = packet(fp)
            self.assertEqual(code, 2)
            screen += data
        self.assertIn(b"\x1b[", screen)
        until(lambda: size() == "65x18" and (self.root / "width").read_text() == "65")
        send(one, 1, b"resize 102 32")
        until(lambda: size() == "102x31" and (self.root / "width").read_text() == "102")
        self.assertNotIn("ignore-size", clients())
        send(one, 1, b"page-up")
        while packet(fp) != (1, b"history"):
            pass
        capture = json.loads(self.request("/api/history/fixture")[0])
        self.assertIn("HISTORY-0", capture["text"])
        self.assertNotIn("HISTORY-0", tmux("capture-pane", "-p", "-t", "autopilot-fixture:"))
        self.assertIn("\x1b[", capture["text"])
        self.assertGreater(capture["retained"], 0)
        self.assertFalse(capture["alternate"])
        (self.root/"alt").touch()
        until(lambda: tmux("display-message", "-p", "-t", "autopilot-fixture:", "#{alternate_on}") == "1")
        time.sleep(.16)
        send(one, 1, b"page-up")
        until(lambda: (self.root / "input").read_bytes() == b"\x1b[5~")
        time.sleep(.16)
        send(one, 1, b"page-down")
        expected = b"\x1b[5~\x1b[6~"
        until(lambda: (self.root / "input").read_bytes() == expected)
        two, other = connect(95, 24)
        until(lambda: len(clients().splitlines()) == 2)
        self.assertEqual(clients().count("read-only"), 2)
        send(one, 9, b"hello")
        while packet(fp) != (10, b"hello"):
            pass
        send(one, 2, b"input refused\n")
        while True:
            code, data = packet(fp)
            if code == 8:
                self.assertEqual(data, struct.pack("!H", 1002))
                break
        until(lambda: len(clients().splitlines()) == 1)
        self.assertEqual((self.root / "input").read_bytes(), expected)
        third, _ = connect()
        until(lambda: len(clients().splitlines()) == 2)
        third.shutdown(socket.SHUT_RDWR)
        until(lambda: len(clients().splitlines()) == 1)
        task.close("achieved", time.time())
        task.save()
        while packet(other)[0] != 8:
            pass
        until(lambda: not clients())
        self.assertEqual(tmux("list-panes", "-F", "#{pane_pid}"), pane_pid)
        self.assertEqual(self.snapshot()["tasks"], [])

    def test_serve_lifecycle(self):
        self.assertEqual(self.run_cli("serve", "--port", "-1")[0], 2)
        code, message = self.run_cli("serve", "--port", str(self.server.server_port))
        self.assertEqual(code, 2)
        self.assertIn("in use", message.lower())
        for interrupt, options in [(None, []), (KeyboardInterrupt, ["--open"])]:
            with mock.patch.object(ThreadingHTTPServer, "serve_forever", side_effect=interrupt), \
                    mock.patch("webbrowser.open") as launch:
                code, output = self.run_cli("serve", "--port", "0", *options)
                self.assertEqual(code, 0)
                self.assertRegex(output, r"^http://127\.0\.0\.1:\d+/\n$")
                self.assertEqual(launch.called, bool(options))
