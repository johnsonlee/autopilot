"""A short-lived, channel-only phone page. Only Telegram can commit a change."""
import ipaddress
import json
import secrets
import sqlite3
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .storage import Preserve
from .telegram_api import TelegramError
from .telegram_approval import Approvals
from .telegram_discussion import SetupError
from .tmux import RUNNING

NETWORKS = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
POLICY = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
          "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


def handler(approvals, assets, prefix, address, deadline):
    network = ipaddress.IPv4Network(address + "/24", strict=False)
    pages = {prefix + endpoint: (mime, (assets / file).read_bytes())
             for endpoint, file, mime in (("", "index.html", "text/html"), ("phone.css", "phone.css", "text/css"),
                                          ("phone.js", "phone.js", "text/javascript"))}

    class Handler(BaseHTTPRequestHandler):
        timeout = 6

        def log_message(self, *args):
            pass  # Never log the temporary link.

        def respond(self, code, mime, data):
            self.send_response(code)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", POLICY)
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.end_headers()
            self.wfile.write(data)

        def allowed(self):
            host = f"{address}:{self.server.server_port}"
            return (time.time() < deadline and ipaddress.ip_address(self.client_address[0]) in network
                    and self.headers.get_all("Host") == [host])

        def do_GET(self):
            if self.allowed() and self.path in pages:
                return self.respond(200, *pages[self.path])
            self.send_error(404)

        def do_POST(self):
            origin = f"http://{address}:{self.server.server_port}"
            if not (self.allowed() and self.path == prefix + "replies"
                    and self.headers.get_all("Origin") == [origin]
                    and self.headers.get_all("X-Autopilot-Console") == ["1"]
                    and self.headers.get_all("Content-Type") == ["application/json"]
                    and not self.headers.get_all("Transfer-Encoding")):
                return self.send_error(403)
            try:
                length, = self.headers.get_all("Content-Length", [])
                if not 0 < int(length) <= 256:
                    return self.send_error(400)
                data = json.loads(self.rfile.read(int(length)))
                if data != {"action": "status"}:
                    if (not isinstance(data, dict) or set(data) != {"version", "epoch"}
                            or not all(isinstance(field, str) for field in data.values())):
                        return self.send_error(400)
                    approvals.request(data["version"], data["epoch"], deadline)
                code, body = 200, approvals.status()
            except (SetupError, TelegramError) as error:
                code, body = 409, dict(error=str(error))
            except (OSError, RuntimeError, ValueError, KeyError, Preserve, sqlite3.Error):
                code, body = 409, dict(error="Check the Telegram connection and try again.")
            self.respond(code, "application/json", json.dumps(body).encode())

    return Handler


def serve(shared, assets, out, address, port):
    if not any(ipaddress.IPv4Address(address) in network for network in NETWORKS):
        raise ValueError("Use the computer's private IPv4 address on a trusted network.")
    if shared.telegram.status()["state"] != RUNNING:
        raise ValueError("Connect your Telegram account in Console Settings first.")
    prefix = "/" + secrets.token_urlsafe(24) + "/"
    deadline = time.time() + 7200
    page = handler(Approvals(shared), assets, prefix, address, deadline)
    with ThreadingHTTPServer((address, port), page) as server:
        server.timeout = 1
        print(f"http://{address}:{server.server_port}{prefix}", file=out, flush=True)
        while time.time() < deadline:
            server.handle_request()
