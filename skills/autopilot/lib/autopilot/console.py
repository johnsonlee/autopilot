"""A loopback-only, read-only view of supervisor records.

Whether a task's session is alive is asked of tmux for every frame, and a task
whose session has ended is listed as that, apart from the ones that run.  The
one thing it writes is a rendering: an open task's report is rendered again
when its header no longer says what the session is now (``Console.agree``).
"""
from __future__ import annotations

import json
import math
import os
import re
import stat
import tarfile
import time
import threading
import zlib
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import terminal
from .console_stats import SystemStatus
from .archive import Archive, LEDGER, REPORT
from .liveness import ORDER, Standing
from .redact import Redactor
from .report import Report
from .storage import Preserve, open_directory, read_regular
from .task import Task, check_task_id
from .tmux import RUNNING, census

INVALID = (OSError, Preserve, ValueError, KeyError, TypeError, AttributeError, RecursionError, OverflowError, EOFError, tarfile.TarError, zlib.error)
LIMIT = 64 * 1024 * 1024
ASSETS = {"/": ("index.html", "text/html"), "/console.css": ("console.css", "text/css"),
          "/console.js": ("console.js", "text/javascript")}
for asset in ("xterm.js", "addon-fit.js", "xterm.css"):
    ASSETS["/vendor/" + asset] = ("vendor/" + asset, "text/css" if asset.endswith(".css") else "text/javascript")
POLICY = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; "
          "frame-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
REPORT_POLICY = "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors {origin}"


def timestamp(value):
    if type(value) not in (float, int) or not math.isfinite(value):
        raise ValueError("invalid timestamp")
    return value


def report_version(path):
    try:
        with open_directory(path.parent) as directory:
            info = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
        if stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= LIMIT:
            return f"{info.st_ino}:{info.st_mtime_ns}:{info.st_ctime_ns}:{info.st_size}"
    except (OSError, Preserve):
        pass
    return None


class Console:
    def __init__(self, home, runner, assets, refresh=None):
        self.home = home
        self.runner = runner
        self.assets = assets
        self.refresh = refresh  # renders a task's report again; None serves reports as they are
        self.stated = {}  # task id: (report version, the session state that report states)
        self.archive = Archive(home.supervisor, time.time)
        self.clean = Redactor().redact
        self.stats = SystemStatus(home.data, runner)
        self.page_lock = threading.Lock()
        self.page_deadlines = {}

    def task(self, name):
        check_task_id(name)
        if name in self.home.RESERVED:
            raise ValueError("reserved directory")
        data = json.loads(read_regular(self.home.supervision(name) / "task.json", LIMIT))
        if data["id"] != name or data["status"] not in ("open", "closed"):
            raise ValueError("invalid task record")
        return Task(self.home, data)

    def archives(self):
        try:
            return dict(json.loads(read_regular(self.archive.index, LIMIT))["tasks"]), ""
        except FileNotFoundError:
            return {}, ""
        except INVALID:
            return {}, "Archive index unavailable."

    def record(self, task, name, archive):
        try:
            return read_regular(task.dir / name, LIMIT)
        except FileNotFoundError:
            if name not in archive.get("files", {}):
                raise
            return self.archive.verified_members(task.id, archive)[name]

    def target(self, task, live):
        session = task.data.get("session") or ""
        if task.data["status"] == "open" and re.fullmatch(
                "autopilot-" + re.escape(task.id) + r"(?:-(?:[2-9]|[1-9][0-9]))?", session):
            return live.panes.get(session)
        return None

    def resolve(self, name):
        return self.target(self.task(name), census(self.runner))

    def standing(self, task, live):
        """Where the task stands at this request, as `status` says it, redacted for a
        browser: liveness from tmux now, the last observed state as history with its time."""
        facts = Standing.of(task, live, time.time()).to_dict()
        seen = facts.get("last_seen")
        if seen:
            seen["state"] = self.clean(str(seen["state"]))
            if seen["at"] is not None:
                timestamp(seen["at"])
        return {key: self.clean(value) if isinstance(value, str) else value for key, value in facts.items()}

    def agree(self, name, liveness):
        """Keep the task's report saying what its session is now (see ``App.agree``).

        The report is read again only when the file changed, and a refresh is tried
        once per file and state, so a frame costs one ``stat`` per open task and a
        report that cannot be rendered is not rendered again every frame.
        """
        if not self.refresh:
            return
        path = self.home.report(name)
        version = report_version(path)
        with self.page_lock:
            known = self.stated.get(name)
        if not known or known[0] != version:
            try:
                known = (version, Report.stated(read_regular(path, LIMIT).decode()))
            except INVALID:
                known = (version, "")
        if known[1] != liveness:
            self.refresh(name)
            known = (version, liveness)
        with self.page_lock:
            self.stated[name] = known

    def overview(self):
        live = census(self.runner)
        archives, warning = self.archives()
        rows, skipped = [], 0
        for name in self.home.task_ids():
            try:
                task = self.task(name)
                if task.data["status"] == "open":
                    d = task.data
                    standing = self.standing(task, live)
                    running = standing["liveness"] == RUNNING
                    self.agree(name, standing["liveness"])
                    version = report_version(self.home.report(name)) or archives.get(name, {}).get("files", {}).get(REPORT, {}).get("sha256")
                    # A prompt reported while the session ran says nothing once it is gone.
                    rows.append(dict(standing, id=name, title=self.clean(d["title"]), created=timestamp(d["created"]),
                                     session=d["session"] if running and self.target(task, live) else "",
                                     attention=running and bool(d.get("reported")), report=bool(version), report_version=version))
            except INVALID:
                skipped += 1
        rows.sort(key=lambda r: (not r["attention"], ORDER.index(r["liveness"]), -r["created"], r["id"]))
        return {"tasks": rows, "skipped": skipped, "warning": warning, "system": self.stats.snapshot()}

    def ledger(self, task, archive):
        events, warnings = deque(maxlen=40), []
        saved = task.data.get("last_observation")
        observed = dict(at=timestamp(saved["at"]), event=self.clean(saved["event"])) if saved else None
        try:
            ledger = self.record(task, LEDGER, archive)
            for line in ledger.splitlines():
                entry = json.loads(line)
                at, kind = timestamp(entry["at"]), self.clean(entry["kind"])
                data = entry["data"]
                if kind == "observation" and (observed is None or at >= observed["at"]):
                    observed = dict(at=at, event=self.clean(data["event"]))
                message = data.get("text", "") if kind == "note" else data.get("note", "")
                events.append(dict(at=at, kind=kind, message=self.clean(message)[:1200]))
        except FileNotFoundError:
            pass
        except INVALID:
            warnings.append("Some ledger events could not be read.")
        return list(reversed(events)), observed, warnings

    def detail(self, task, archive):
        events, observed, warnings = self.ledger(task, archive)
        try:
            lines = self.clean(read_regular(task.journal, LIMIT).decode()).splitlines()
            journal = [line[:1200] for line in lines[-40:]]
        except FileNotFoundError:
            journal = []
        except INVALID:
            warnings.append("Journal unavailable.")
            journal = []
        standing = self.standing(task, census(self.runner))
        if standing["status"] == "open":
            self.agree(task.id, standing["liveness"])
        else:
            observed = None  # a closed task shows its outcome and no execution state
        return dict(standing, journal_offset=len(lines) - len(journal) if journal else 0, events=events, observed=observed, journal=journal, warnings=warnings)

    def active_pane(self, target):
        cmd = ["tmux", "-N", "-S", target[0]]
        info = self.runner.run(cmd + ["display-message", "-p", "-t", target[1] + ":",
                                     "#{pane_id} #{history_size} #{pane_width} #{pane_height} #{alternate_on} #{pane_in_mode}"],
                               timeout=2)
        match = re.fullmatch(r"(%[0-9]+) ([0-9]+) ([0-9]+) ([0-9]+) ([01]) ([01])", info.out.strip())
        if not info.ok or not match:
            raise ValueError("unavailable pane")
        return match.groups()

    def navigate(self, name, target, direction):
        key = {"page-up": "PageUp", "page-down": "PageDown"}[direction]
        with self.page_lock:
            now = time.monotonic()
            self.page_deadlines = {k: v for k, v in self.page_deadlines.items() if v > now}
            if target in self.page_deadlines:
                return ""
            self.page_deadlines[target] = now + 0.15
        if self.resolve(name) != target:
            raise ValueError("session changed")
        pane, _, _, _, alternate, in_mode = self.active_pane(target)
        if alternate != "1" or in_mode != "0":
            return "history"
        # Test again inside tmux at delivery. -F evaluates a tmux format.
        # The only constructed command contains a validated pane ID and one
        # of two literal keys. No browser text is evaluated or typed.
        # An empty client target keeps send-keys independent of any attached
        # read-only viewer (tmux 3.8 otherwise selects one implicitly).
        condition = "#{&&:#{==:#{pane_id},%s},#{&&:#{alternate_on},#{==:#{pane_in_mode},0}}}" % pane
        sent = self.runner.run(["tmux", "-N", "-S", target[0], "if-shell", "-F", "-t", target[1] + ":",
                                condition, "send-keys -c '' -t %s %s" % (pane, key), "display-message -p history"], timeout=2)
        if not sent.ok:
            raise ValueError("navigation unavailable")
        return "history" if sent.out.strip() else "application"

    def history(self, name):
        target = self.resolve(name)
        if not target:
            raise ValueError("unavailable session")
        cmd = ["tmux", "-N", "-S", target[0]]
        pane, retained, width, height, alternate, _ = self.active_pane(target)
        # Limit both command output geometry and the bytes returned. Capture
        # attributes only; tmux never receives input or enters copy mode.
        width, height = int(width), int(height)
        if not (1 <= width <= 4096 and 1 <= height <= 2048):
            raise ValueError("unavailable geometry")
        lines = min(int(retained), 2000, 200000 // width)
        result = self.runner.run(cmd + ["capture-pane", "-p", "-e", "-t", target[1] + ":", "-S", str(-lines),
                                       "-E", str(min(height - 1, 200000 // width))], timeout=3)
        if not result.ok or self.resolve(name) != target or self.active_pane(target)[0] != pane:
            raise ValueError("unavailable history")
        # Trim whole older rows, retaining complete UTF-8 and SGR sequences.
        data = result.out.encode()
        if len(data) > 2**20:
            data = data[-2**20:].partition(b"\n")[2]
        return dict(text=data.decode(), retained=lines, alternate=alternate == "1")

    def route(self, path):
        if path in ASSETS:
            filename, mime = ASSETS[path]
            return mime, (self.assets / filename).read_bytes(), POLICY
        if path == "/api/tasks":
            value = self.overview()
        else:
            match = re.fullmatch(r"/(api/tasks|api/history|reports)/([a-z0-9][a-z0-9-]{0,63})", path)
            if not match:
                raise KeyError(path)
            if match[1] == "api/history":
                value = self.history(match[2])
                return "application/json", json.dumps(value).encode(), POLICY
            task = self.task(match[2])
            archives, _ = self.archives()
            entry = archives.get(task.id, {})
            if match[1] == "reports":
                report = self.record(task, REPORT, entry).decode()
                return "text/html", self.clean(report).encode(), REPORT_POLICY
            value = self.detail(task, entry)
        return "application/json", json.dumps(value, allow_nan=False).encode(), POLICY


def handler(console):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # URLs can contain private text.

        rbufsize = 0  # Keep early WebSocket frames on the socket for select().

        def terminal(self, match, host):
            try:
                size = terminal.dimensions(int(match[2] or 80), int(match[3] or 24))
                key = terminal.accept_key(self.headers, host)
                if self.request_version != "HTTP/1.1":
                    raise ValueError("HTTP/1.1 required")
            except ValueError:
                self.send_error(400)
                return
            try:
                target = console.resolve(match[1])
                if not target:
                    raise ValueError("unavailable")
            except INVALID:
                self.send_error(404)
                return
            try:
                with terminal.viewer(target, size) as (fd, process):
                    self.protocol_version = "HTTP/1.1"
                    self.close_connection = True
                    self.send_response(101)
                    self.send_header("Upgrade", "websocket")
                    self.send_header("Connection", "Upgrade")
                    self.send_header("Sec-WebSocket-Accept", key)
                    self.end_headers()
                    terminal.relay(self.connection, fd, process, lambda: console.resolve(match[1]) == target,
                                   lambda direction: console.navigate(match[1], target, direction))
            except INVALID:
                if self.protocol_version != "HTTP/1.1":
                    self.send_error(503)

        def do_HEAD(self):
            if self.path.startswith("/reports/"):
                self.do_GET()
            else:
                self.send_error(405)

        def do_GET(self):
            host = "127.0.0.1:%d" % self.server.server_port
            if self.headers.get_all("Host") != [host]:
                self.send_error(403)
                return
            match = re.fullmatch(r"/terminal/([a-z0-9][a-z0-9-]{0,63})(?:\?cols=(\d{1,3})&rows=(\d{1,3}))?", self.path)
            if match:
                self.terminal(match, host)
                return
            try:
                mime, body, policy = console.route(self.path)
            except INVALID:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            # Some browsers distinguish ws: from http: when matching CSP self.
            policy = policy.replace("connect-src 'self'", "connect-src 'self' ws://" + host)
            self.send_header("Content-Security-Policy", policy.replace("{origin}", "http://" + host))
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

    return Handler


def serve(console, port, launch_browser, out):
    if not 0 <= port <= 65535:
        raise ValueError("port must be between 0 and 65535")
    with ThreadingHTTPServer(("127.0.0.1", port), handler(console)) as server:
        url = "http://127.0.0.1:%d/" % server.server_port
        print(url, file=out, flush=True)
        if launch_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
