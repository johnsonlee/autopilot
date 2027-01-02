"""The LAN page only requests changes. Telegram authenticates the paired owner."""
import http.client
import json
import threading
import time
from http.server import ThreadingHTTPServer
from unittest import mock

from .support import SKILL
from .test_telegram_bridge import TOKEN, BINDING
from .test_telegram_channel import CHAT, TelegramChannelCase
from .test_telegram_posts import PUBLISHERS
from autopilot.storage import durable_json
from autopilot.telegram_api import TelegramError
from autopilot.telegram_approval import Approvals
from autopilot.telegram_posts import SetupError
from autopilot.telegram_mobile import handler


class MobileTest(TelegramChannelCase):
    def setUp(self):
        super().setUp()
        self.repos("org/app")
        self.version = self.configure("org/app")["version"]
        self.approvals = Approvals(self.shared)
        self.approvals.keys = mock.Mock(read=lambda _: TOKEN)
        self.bot.call.side_effect = self.telegram
        bot = mock.patch("autopilot.telegram_approval.Bot", return_value=self.bot)
        bot.start()
        self.addCleanup(bot.stop)
        self.alerts = []
        self.prompts = []
        self.expiry = time.time() + 300

    def telegram(self, method, **params):
        if method == "sendMessage":
            self.assertEqual(params["chat_id"], 42)
            self.prompts.append(params)
            return {"message_id": 500 + len(self.prompts)}
        if method == "answerCallbackQuery":
            self.alerts.append(params["text"])
            return True
        self.assertEqual(method, "getChatAdministrators")
        self.assertEqual(params, dict(chat_id=CHAT["id"], return_bots=True))
        return PUBLISHERS

    def query(self, button=0):
        data = self.prompts[-1]["reply_markup"]["inline_keyboard"][0][button]["callback_data"]
        return {"id": "cb", "data": data, "from": dict(id=42, is_bot=False),
                "message": {"message_id": 500 + len(self.prompts), "from": dict(id=self.bot.id),
                            "chat": dict(type="private", id=42)}}

    def deliver(self, query):
        self.bridge.receive(dict(update_id=self.store.offset(), callback_query=query))
        return self.alerts[-1]

    def test_one_owner_one_change(self):
        self.approvals.request(self.version, "", self.expiry)
        self.assertIn("org/app", self.prompts[0]["text"])
        data = self.approvals.status()
        self.assertEqual(data["outcome"], "pending")
        self.assertNotIn(BINDING, str(data))
        self.assertNotIn("nonce", str(data))
        with self.assertRaisesRegex(SetupError, "30 seconds"):
            self.approvals.request(self.version, "", self.expiry)
        with mock.patch("time.time", return_value=time.time() + 31), self.assertRaisesRegex(SetupError, "pending"):
            self.approvals.request(self.version, "", self.expiry)
        query = self.query()
        for field in ({"from": dict(id=1, is_bot=False)}, {"from": dict(id=42, is_bot=True)},
                      {"message": dict(query["message"], chat=dict(id=42, type="group"))},
                      {"message": dict(query["message"], message_id=99)}, {"message": {}},
                      {"data": "apply:other"}, {"data": "other"}):
            self.deliver(dict(query, **field))
        self.assertEqual(self.approvals.status(), data)
        self.assertIn("are on", self.deliver(query))
        self.assertIn("no longer", self.deliver(query))
        epoch = self.approvals.status()["channels"][0]["epoch"]
        self.assertTrue(epoch)
        self.assertEqual(self.approvals.status()["outcome"], "saved")
        with self.assertRaisesRegex(SetupError, "changed"):
            self.approvals.request(self.version, "", self.expiry)
        with mock.patch("time.time", return_value=time.time()+31):
            self.approvals.request(self.version, epoch, self.expiry)
            self.assertIn("are off", self.deliver(self.query()))
        self.assertFalse(self.approvals.status()["channels"][0]["epoch"])

    def test_deadline_also_applies_during_telegram_check(self):
        self.approvals.request(self.version, "", self.expiry)
        with mock.patch("autopilot.telegram_approval.time.time", side_effect=[self.expiry - 200, self.expiry + 1]):
            with self.assertRaisesRegex(SetupError, "changed"):
                self.approvals.approve(self.bot, self.query())
        self.assertFalse(self.approvals.status()["channels"][0]["epoch"])

    def test_cancel_expire_repair_and_change_destination(self):
        self.approvals.request(self.version, "", self.expiry)
        with mock.patch("time.time", return_value=time.time()+200):
            self.assertNotIn("outcome", self.approvals.status())
            self.assertIn("no longer", self.deliver(self.query()))
            self.approvals.request(self.version, "", self.expiry)
            self.assertIn("Cancelled", self.deliver(self.query(1)))
            self.assertIn("no longer", self.deliver(self.query()))
        with mock.patch("time.time", return_value=time.time()+250):
            self.approvals.request(self.version, "", self.expiry)
            with mock.patch("autopilot.telegram_approval.check_publishers", side_effect=SetupError("Permissions changed")):
                self.assertIn("changed", self.deliver(self.query()))
            self.assertEqual(self.approvals.status()["outcome"], "failed")
        self.assertFalse(self.approvals.status()["channels"][0]["epoch"])
        durable_json(self.session.config, dict(self.approvals.config, binding="b"*32))
        with self.assertRaisesRegex(SetupError, "pairing changed"):
            self.approvals.status()
        self.bot.call.side_effect = TelegramError(400)
        self.bridge.receive(dict(update_id=55, callback_query=self.query()))
        self.assertEqual(self.store.offset(), 56)

    def test_cli(self):
        def run(address):
            return self.run_cli("telegram", "mobile", "--address", address)
        self.assertIn("private", run("0.0.0.0")[1])
        self.assertIn("Connect", run("192.168.1.3")[1])
        with mock.patch("autopilot.telegram_session.TelegramSession.status", return_value={"state":"running"}), \
                mock.patch("autopilot.telegram_mobile.ThreadingHTTPServer") as server, \
                mock.patch("autopilot.telegram_mobile.time") as clock:
            clock.time.side_effect = [1, 2, 8000]
            code, output = run("192.168.1.3")
            self.assertEqual(code, 0, output)
            server.return_value.__enter__.return_value.handle_request.assert_called_once()
            self.assertIn("http://192.168.1.3:", output)

    def test_restricted_listener(self):
        page = handler(self.approvals, SKILL / "assets/telegram", "/secret/", "127.0.0.1", self.expiry)
        with ThreadingHTTPServer(("127.0.0.1", 0), page) as server:
            thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
            thread.start()
            def request(path="replies", data=None, **headers):
                conn = http.client.HTTPConnection(*server.server_address, timeout=3)
                fields = {"Content-Type":"application/json", "X-Autopilot-Console":"1",
                          "Origin":"http://127.0.0.1:%d" % server.server_port, **headers}
                body = json.dumps(data) if data is not None else None
                conn.request("GET" if data is None else "POST", "/secret/" + path, body, fields)
                response = conn.getresponse()
                result = response.status, response.read()
                conn.close()
                return result
            try:
                for name in ("", "phone.js", "phone.css"):
                    self.assertEqual(request(name)[0], 200)
                self.assertEqual(request("api/tasks")[0], 404)
                self.assertEqual(request("replies", dict(action="status"), Origin="null")[0], 403)
                self.assertEqual(request(data="x"*300)[0], 400)
                self.assertEqual(request(data=dict(action="disconnect"))[0], 400)
                self.assertEqual(request(data=dict(version=self.version,epoch=None))[0], 400)
                self.assertEqual(request(data=dict(version="stale",epoch=""))[0], 409)
                self.assertFalse(self.prompts)
                self.assertEqual(request(data=dict(action="status"))[0], 200)
                with mock.patch.object(self.approvals, "status", side_effect=OSError()):
                    self.assertEqual(request(data=dict(action="status"))[0], 409)
                self.assertEqual(request(data=dict(version=self.version,epoch=""))[0], 200)
                self.assertEqual(len(self.prompts), 1)
                self.assertFalse(self.approvals.status()["channels"][0]["epoch"])
            finally:
                server.shutdown()
                thread.join()
