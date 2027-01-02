"""Pairing is an explicit two-sided consent, never a first-sender wins race."""
import json
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from unittest import mock

from .support import Case, SKILL
from .test_telegram_bridge import TOKEN, update
from autopilot.console import Console, handler
from autopilot.storage import durable_json
from autopilot.telegram import Telegram
from autopilot.telegram_api import TelegramError
from autopilot.telegram_store import TelegramStore


class TelegramTest(Case):
    def setUp(self):
        super().setUp()
        self.shared = self.app().shared_supervisor
        self.session = self.shared.telegram
        self.session.start = mock.Mock()
        self.session.status = mock.Mock(return_value={"state": "running"})
        self.console = Console(self.home, self.runner, SKILL / "assets" / "console", supervisor=self.shared)
        self.app_tg = self.console.telegram
        self.webhook = {"url": ""}
        self.user = {"username": "TestAutopilotBot", "is_bot": True, "id": 123456789}
        self.updates = []
        for name in ("Bot.call", "Keychain", "threading.Timer"):
            patch = mock.patch("autopilot.telegram." + name)
            setattr(self, name.split(".")[-1], patch.start())
            self.addCleanup(patch.stop)
        self.call.side_effect = self.api

    def api(self, method, **kwargs):
        return {"getMe": self.user, "getWebhookInfo": self.webhook, "getUpdates": self.updates}[method]

    def action(self, action, status=200, **kwargs):
        code, data = self.app_tg.request(dict(action=action, **kwargs))
        self.assertNotIn(TOKEN, repr(data))
        self.assertEqual(code, status, data)
        return data

    def pair(self):
        data = self.action("pair", token=TOKEN)
        nonce = data["link"].split("start=")[1]
        self.assertNotEqual(nonce, data["ticket"])
        self.assertEqual(data["state"], "pairing")
        self.updates = [update(3, "/start " + nonce), update(4, "/start " + nonce, owner=43)]
        return data["ticket"]

    def test_pair_confirm_stop_and_revoke(self):
        self.user["has_topics_enabled"] = True
        self.assertEqual(self.action("status"), {"state": "disconnected"})
        ticket = self.pair()
        self.action("confirm", 409, ticket=ticket)
        self.assertFalse(self.session.config.exists())
        good = self.updates
        self.updates = [update(0, "/start other"), update(1, "/start other", forward_origin={})]
        self.assertEqual(self.action("poll", ticket=ticket)["state"], "pairing")
        self.updates = good
        good[0]["message"]["from"]["username"] = "alice"
        owner = self.action("poll", ticket=ticket)
        self.assertEqual(owner["account"], "@alice")
        self.assertEqual(self.action("poll", ticket=ticket), owner)
        self.Keychain.return_value.save.assert_not_called()
        self.action("confirm", 409, ticket="other")
        self.assertEqual(self.action("confirm", ticket=ticket), dict(
            state="connected", username=self.user["username"], topics=True, owner=42))
        self.assertIsNone(self.app_tg.pending)
        self.session.start.assert_called_once()
        self.assertNotIn(TOKEN, self.session.config.read_text())
        binding = json.loads(self.session.config.read_text())["binding"]
        self.Keychain.return_value.save.assert_called_once_with(binding, TOKEN)
        self.assertEqual(TelegramStore(self.shared, binding).offset(), 5)
        self.action("confirm", 409, ticket=ticket)
        self.session.status.return_value = {"state": "disabled"}
        self.assertEqual(self.action("status")["state"], "stopped")
        self.action("start")
        self.assertEqual(self.session.start.call_count, 2)
        self.session.status.return_value = {"state": "running"}
        durable_json(self.session.root / "health.json", {"binding": binding, "code": 401})
        self.assertEqual(self.action("status")["state"], "error")
        self.assertEqual(self.action("disconnect"), {"state": "disconnected"})
        self.Keychain.return_value.remove.assert_called_once_with(binding)
        self.assertFalse(self.session.config.exists())
        with self.assertRaises(ValueError):
            TelegramStore(self.shared, binding).offset()
        TelegramStore(self.shared, binding).disconnect()

    def test_expiry_replacement_and_cancellation(self):
        first, other = self.pair(), self.pair()
        self.app_tg.expire(first)
        self.action("cancel", 409, ticket=first)
        self.assertEqual(self.action("cancel", ticket=other)["state"], "disconnected")
        self.app_tg.expire(other)
        ticket = self.pair()
        self.app_tg.expire(ticket)
        self.action("poll", 409, ticket=ticket)
        ticket = self.pair()
        self.action("poll", ticket=ticket)
        self.app_tg.pending["until"] = 0
        self.action("confirm", 409, ticket=ticket)
        self.assertFalse(self.session.config.exists())

    def test_setup_failure_discards_saved_key_and_hides_errors(self):
        ticket = self.pair()
        self.action("poll", ticket=ticket)
        self.updates = []
        with mock.patch("autopilot.telegram.durable_json", side_effect=OSError(TOKEN)):
            self.action("confirm", 409, ticket=ticket)
        self.Keychain.return_value.remove.assert_called_once()
        self.session.start.assert_not_called()

    def test_fail_closed_without_serializing_api_response(self):
        self.assertEqual(Telegram(None).request({})[0], 409)
        self.action("invalid", 409)
        self.action("status", 409, token=TOKEN)
        self.action("pair", 409, token="not a bot")
        self.user.update(username="attacker/?")
        self.action("pair", 409, token=TOKEN)
        self.user.update(username="ARealBot")
        self.webhook.update(url="private")
        self.action("pair", 409, token=TOKEN)
        self.call.side_effect = TelegramError(401)
        self.assertIn("rejected", self.action("pair", 409, token=TOKEN)["error"])

    def test_only_loopback_json_post_from_console(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), handler(self.console)) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                origin = "http://127.0.0.1:" + str(server.server_port)
                for method, source, status in [("GET", origin, 404), ("POST", "https://bad.test", 403),
                                               ("POST", origin, 200)]:
                    conn = HTTPConnection("127.0.0.1", server.server_port, timeout=4)
                    conn.request(method, "/api/telegram", body=json.dumps({"action": "pair", "token": TOKEN}),
                                 headers={"Origin": source, "X-Autopilot-Console": "1", "Content-Type": "application/json"})
                    response = conn.getresponse()
                    self.assertEqual(response.status, status)
                    self.assertNotIn(TOKEN, response.read().decode())
                    conn.close()
                self.assertEqual(self.call.call_count, 2)
            finally:
                server.shutdown()
                thread.join()
