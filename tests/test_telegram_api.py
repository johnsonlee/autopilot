"""Exercise Telegram wire behavior without making network requests."""
import http.client
import json
import traceback
import unittest
from unittest.mock import patch

from tests import support  # noqa: F401  Add the skill library to sys.path.
from autopilot.telegram_api import Bot, TelegramError, chunks

TOKEN = "123456789:" + "A-b_" * 8 + "xYz"


class BotTest(unittest.TestCase):
    def setUp(self):
        transport = patch("http.client.HTTPSConnection", autospec=True)
        self.https = transport.start()
        self.addCleanup(transport.stop)
        self.conn = self.https.return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200
        self.bot = Bot(TOKEN)

    def test_invalid_token_method_or_timeout_rejected_locally(self):
        for bad in (None, "", "0:" + "A" * 35, TOKEN + "\n", TOKEN + "?a", TOKEN + "/getMe",
                    TOKEN + "#", TOKEN + "A" * 129, "12:secret", "１２:" + "A" * 35):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "^Invalid Telegram bot token format.$"):
                Bot(bad)
        with self.assertRaisesRegex(ValueError, "^Unsupported Telegram bot method.$"):
            self.bot.call("getMe/" + TOKEN)
        for wait in (-1, True, "1", 500):
            with self.subTest(wait=wait), self.assertRaises(ValueError):
                self.bot.call("getUpdates", timeout=wait)
        self.https.assert_not_called()

    def test_post_json_and_unwrap(self):
        for method, params, result in (
            ("getMe", {}, {"id": 7}),
            ("getWebhookInfo", {}, {"url": ""}),
            ("getUpdates", {"offset": 7, "timeout": 30}, [{"update_id": 8}]),
            ("createForumTopic", {"chat_id": 1, "name": "任务"}, {"message_thread_id": 9}),
            ("sendMessage", {"chat_id": 1, "message_thread_id": 9, "text": "你好🙂"}, {"message_id": 2}),
        ):
            with self.subTest(method=method):
                self.https.reset_mock()
                self.response.read.return_value = json.dumps({"ok": True, "result": result}).encode()
                self.assertEqual(self.bot.call(method, **params), result)
                self.https.assert_called_once_with("api.telegram.org", timeout=params.get("timeout", 0) + 15)
                self.conn.request.assert_called_once()
                args, kwargs = self.conn.request.call_args
                self.assertEqual(args, ("POST", f"/bot{TOKEN}/{method}"))
                self.assertEqual(json.loads(kwargs["body"]), params)
                self.assertEqual(kwargs["headers"], {"Content-Type": "application/json"})
                self.conn.close.assert_called_once()

    def test_never_follow_redirect_even_if_body_claims_success(self):
        self.response.status = 307
        self.response.read.return_value = b'{"ok":true,"result":{"id":3}}'
        with self.assertRaises(TelegramError) as raised:
            self.bot.call("getMe")
        self.assertEqual(raised.exception.code, 307)
        self.https.assert_called_once()
        self.conn.request.assert_called_once()
        self.conn.close.assert_called_once()

    def test_telegram_errors_keep_only_code_and_retry_delay(self):
        for status, error, info, expected in (
            (200, 429, {"retry_after": 13}, (429, 13)),
            (401, None, [], (401, 0)),
            (409, TOKEN, {"retry_after": -3}, (409, 0)),
            (400, 123456789, {"retry_after": True}, (400, 0)),
            (200, 403, {"retry_after": 9999999999}, (403, 0)),
        ):
            with self.subTest(status=status):
                self.response.status = status
                self.response.read.return_value = json.dumps({
                    "ok": False, "error_code": error, "description": TOKEN, "parameters": info,
                }).encode()
                with self.assertRaises(TelegramError) as raised:
                    self.bot.call("getMe")
                exc = raised.exception
                self.assertEqual((exc.code, exc.retry_after), expected)
                self.assertNotIn(TOKEN, str(exc))
                self.assertNotIn("123456789", str(exc))
                self.assertIsNone(exc.__context__)

    def test_malformed_or_excessive_response(self):
        for status, raw, code in (
            (502, b"<html>gateway error</html>", 502),
            (200, TOKEN.encode(), 0),
            (200, b'[]', 0),
            (200, b'{"ok":1,"result":{}}', 0),
            (200, b'{"ok":true,"result":[]}', 0),
            (200, b'{"ok":true,"result":{}}' + b" " * 128, 0),
        ):
            with self.subTest(status=status, raw=raw), patch("autopilot.telegram_api._MAX_RESPONSE", 128):
                self.response.status = status
                self.response.read.return_value = raw
                with self.assertRaises(TelegramError) as raised:
                    self.bot.call("getMe")
                self.assertEqual(raised.exception.code, code)
                self.assertIsNone(raised.exception.__context__)
                self.response.read.assert_called_with(129)

    def test_network_failures_do_not_expose_url_or_content(self):
        secret = "https://api.telegram.org/bot" + TOKEN + "/sendMessage private text"
        for error in (TimeoutError, http.client.BadStatusLine, OSError):
            with self.subTest(error=error):
                self.https.reset_mock()
                self.conn.request.side_effect = error(secret)
                with self.assertRaises(TelegramError) as raised:
                    self.bot.call("sendMessage", text="private text")
                exc = raised.exception
                self.assertEqual((exc.code, exc.retry_after), (0, 0))
                self.assertIsNone(exc.__context__)
                self.assertIsNone(exc.__cause__)
                rendered = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
                for term in ("private text", "api.telegram.org", TOKEN):
                    self.assertNotIn(term, rendered)
                self.conn.close.assert_called_once()

    def test_invalid_json_payload_does_not_start_request(self):
        with self.assertRaises(TelegramError) as raised:
            self.bot.call("sendMessage", text=float("nan"))
        self.assertIsNone(raised.exception.__context__)
        self.https.assert_not_called()


class ChunksTest(unittest.TestCase):
    def test_preserves_all_text_and_prefers_line_breaks(self):
        self.assertEqual(chunks(""), [])
        self.assertEqual(chunks("🙂" * 2001), ["🙂" * 2000, "🙂"])
        self.assertEqual(chunks("a" * 4000), ["a" * 4000])
        self.assertEqual(chunks("a" * 3999 + "🚀"), ["a" * 3999, "🚀"])
        first = "汉" * 3200 + "\r\n"
        rest = "🚀" * 1800 + "\n\n"
        self.assertEqual(chunks(first + rest), [first, rest])
        text = (" \n" + "x" * 3999 + "🙂\n" + "🔬" * 8000) * 3
        parts = chunks(text)
        self.assertEqual("".join(parts), text)
        self.assertTrue(all(0 < len(part.encode("utf-16-le")) <= 8000 for part in parts))
