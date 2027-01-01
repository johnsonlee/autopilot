"""Exercise Telegram wire behavior without making network requests."""
import http.client
import json
import traceback
import unittest
from email.parser import BytesParser
from email.policy import default
from unittest.mock import Mock, patch

from tests import support  # noqa: F401  Add the skill library to sys.path.
from autopilot.telegram_api import MAX_DOWNLOAD, MAX_PHOTO, MAX_UPLOAD, Bot, TelegramError, chunks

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

    def test_transfer_limits(self):
        self.assertEqual((MAX_DOWNLOAD, MAX_UPLOAD, MAX_PHOTO), (20 << 20, 50 << 20, 10 << 20))

    def test_utf8_multipart_photos_and_documents_round_trip(self):
        content = b"\xff\xd8\x00\r\n--not-the-boundary\r\n\xff\xd9"
        for method, field in (("sendPhoto", "photo"), ("sendDocument", "document")):
            with self.subTest(method=method):
                self.https.reset_mock()
                self.response.read.return_value = b'{"ok":true,"result":{"message_id":8}}'
                result = self.bot.upload(method, "项目 📷.jpg", content, chat_id=42, message_thread_id=15,
                                         caption="测试\r\n第二行", protect_content=True)
                self.assertEqual(result, {"message_id": 8})
                self.https.assert_called_once()
                self.assertEqual(self.https.call_args.args, ("api.telegram.org",))
                self.conn.request.assert_called_once()
                args, kwargs = self.conn.request.call_args
                self.assertEqual(args, ("POST", f"/bot{TOKEN}/{method}"))
                mime = kwargs["headers"]["Content-Type"]
                self.assertRegex(mime, r"^multipart/form-data; boundary=[a-f0-9]{48}$")
                parts = BytesParser(policy=default).parsebytes(
                    f"Content-Type: {mime}\r\n\r\n".encode() + kwargs["body"])
                fields = {part.get_param("name", header="content-disposition"): part for part in parts.iter_parts()}
                file = fields.pop(field)
                self.assertEqual(file.get_filename(), "项目 📷.jpg")
                self.assertEqual(file.get_payload(decode=True), content)
                self.assertEqual({k: v.get_payload(decode=True).decode() for k, v in fields.items()},
                                 dict(chat_id="42", message_thread_id="15", caption="测试\r\n第二行",
                                      protect_content="true"))
                self.assertNotIn(TOKEN.encode(), kwargs["body"])
                self.conn.close.assert_called_once()

    def test_reject_unsafe_form_names_and_files_before_network_access(self):
        with self.assertRaises(ValueError):
            self.bot.upload("sendMessage", "a", b"a")
        for bad in (None, "", ".", "..", "../file", "\\path", "a\x00", "a\r\nX: header", 'a"; name="b'):
            with self.subTest(filename=bad), self.assertRaises(TelegramError) as raised:
                self.bot.upload("sendPhoto", bad, b"photo")
            self.assertEqual(raised.exception.code, 400)
        for data, params in ((b"", {}), ("string", {}), (b"x", {"name\r\n": "x"}), (b"x", {"photo": "x"}),
                             (b"x", {"document": "x"}), (b"x", {"caption": ["list"]})):
            with self.subTest(params=params), self.assertRaises(TelegramError) as raised:
                self.bot.upload("sendDocument", "file", data, **params)
            self.assertEqual(raised.exception.code, 400)
        self.https.assert_not_called()

    @patch("autopilot.telegram_api.MAX_PHOTO", 3)
    @patch("autopilot.telegram_api.MAX_UPLOAD", 5)
    def test_upload_limits_apply_to_file_bytes(self):
        self.response.read.return_value = b'{"ok":true,"result":{"message_id":7}}'
        for method, size in (("sendPhoto", 3), ("sendDocument", 5)):
            self.assertEqual(self.bot.upload(method, "file", b"x" * size), {"message_id": 7})
            with self.assertRaises(TelegramError) as raised:
                self.bot.upload(method, "file", b"x" * (size + 1))
            self.assertEqual(raised.exception.code, 413)
        self.assertEqual(self.https.call_count, 2)

    def test_upload_errors_do_not_expose_body_or_token(self):
        self.response.status = 429
        self.response.read.return_value = b'{"ok":false,"description":"private","parameters":{"retry_after":11}}'
        with self.assertRaises(TelegramError) as raised:
            self.bot.upload("sendDocument", "private", b"private")
        self.assertEqual((raised.exception.code, raised.exception.retry_after), (429, 11))
        self.assertNotIn("private", str(raised.exception))
        self.conn.request.side_effect = OSError(TOKEN + " private")
        with self.assertRaises(TelegramError) as raised:
            self.bot.upload("sendPhoto", "private", b"private")
        self.assertEqual(raised.exception.code, 0)
        self.assertIsNone(raised.exception.__context__)
        self.assertNotIn("private", str(raised.exception))
        self.assertNotIn(TOKEN, str(raised.exception))

    def file_response(self, info, content=b"data", length=None):
        self.https.reset_mock()
        self.response.read.return_value = json.dumps({"ok": True, "result": info}).encode()
        stream = Mock(status=200)
        stream.getheader.return_value = length
        stream.read.return_value = content
        self.conn.getresponse.side_effect = [self.response, stream]
        return stream

    @patch("autopilot.telegram_api.MAX_DOWNLOAD", 4)
    def test_download_get_file_then_bounded_read(self):
        for size, length in ((None, None), (4, None), (None, "4"), (4, "4")):
            info = {"file_path": "documents/sub_1/file-1.bin"}
            if size is not None:
                info["file_size"] = size
            stream = self.file_response(info, b"\x00\xffab", length)
            self.assertEqual(self.bot.download("file-id"), b"\x00\xffab")
            self.assertEqual([call.args for call in self.https.call_args_list], [("api.telegram.org",)] * 2)
            post, get = self.conn.request.call_args_list
            self.assertEqual(post.args, ("POST", f"/bot{TOKEN}/getFile"))
            self.assertEqual(json.loads(post.kwargs["body"]), {"file_id": "file-id"})
            self.assertEqual(get.args, ("GET", f"/file/bot{TOKEN}/documents/sub_1/file-1.bin"))
            stream.getheader.assert_called_once_with("Content-Length")
            stream.read.assert_called_once_with(5)
            self.assertEqual(self.conn.close.call_count, 2)

    def test_download_rejects_invalid_relative_paths_and_size_metadata(self):
        for file_id in ("", None):
            with self.assertRaises(TelegramError) as raised:
                self.bot.download(file_id)
            self.assertEqual(raised.exception.code, 400)
        self.https.assert_not_called()
        for path in (None, "", "x" * 1025, "/file", "//host/file", "https://host/file", "docs\\file", "a//b",
                     "a/../file", "a/./file", "a/%2e%2e/file", "file?other", "a#b", "file\r\nX: text"):
            with self.subTest(path=path):
                self.file_response({"file_path": path})
                with self.assertRaises(TelegramError) as raised:
                    self.bot.download("file-id")
                self.assertEqual(raised.exception.code, 0)
                self.conn.request.assert_called_once()
        for size, code in ((MAX_DOWNLOAD + 1, 413), (-1, 0), ("5", 0), (True, 0)):
            self.file_response({"file_path": "document.bin", "file_size": size})
            with self.assertRaises(TelegramError) as raised:
                self.bot.download("file-id")
            self.assertEqual(raised.exception.code, code)
            self.conn.request.assert_called_once()

    @patch("autopilot.telegram_api.MAX_DOWNLOAD", 4)
    def test_download_rejects_oversize_or_truncated_content_even_without_lengths(self):
        for size, length, content, code, read in (
            (None, "5", b"", 413, False),
            (None, "not a length", b"", 0, False),
            (None, None, b"12345", 413, True),
            (3, "3", b"12345", 413, True),
            (4, None, b"123", 0, True),
            (None, "4", b"123", 0, True),
        ):
            with self.subTest(size=size, length=length):
                stream = self.file_response({"file_path": "photos/a.jpg", "file_size": size}, content, length)
                with self.assertRaises(TelegramError) as raised:
                    self.bot.download("file-id")
                self.assertEqual(raised.exception.code, code)
                self.assertIsNone(raised.exception.__context__)
                self.assertEqual(stream.read.called, read)
                self.assertEqual(self.conn.close.call_count, 2)

    def test_download_ignores_redirects_and_sanitizes_transport_errors(self):
        for status, failure, code in ((302, None, 302), (200, OSError(TOKEN), 0)):
            stream = self.file_response({"file_path": "photos/a.jpg"}, b'{"ok":true,"result":{}}')
            stream.status = status
            stream.read.side_effect = failure
            with self.assertRaises(TelegramError) as raised:
                self.bot.download("file-id")
            self.assertEqual(raised.exception.code, code)
            self.assertIsNone(raised.exception.__context__)
            self.assertNotIn(TOKEN, str(raised.exception))
            self.assertEqual(self.conn.request.call_count, 2)
            self.assertEqual(self.conn.close.call_count, 2)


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
