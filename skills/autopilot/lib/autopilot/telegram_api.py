"""Small, synchronous Telegram Bot API client. Never put the request URL in errors."""
import http.client
import json
import re
import secrets
from contextlib import closing

_RESULTS = {"getMe": dict, "getChatAdministrators": list, "getWebhookInfo": dict, "getUpdates": list, "getChat": dict, "getChatMember": dict,
            "sendMessage": dict, "answerCallbackQuery": bool, "createForumTopic": dict, "getFile": dict}
_MAX_RESPONSE = 8 * 1024 * 1024
_TRANSFER_TIMEOUT = 90
_TRANSPORT_ERRORS = (OSError, http.client.HTTPException, ValueError, TypeError, OverflowError, RecursionError)
MAX_DOWNLOAD = 20 * 1024 * 1024
MAX_UPLOAD = 50 * 1024 * 1024
MAX_PHOTO = 10 * 1024 * 1024


class TelegramError(Exception):
    """A safe failure that can be shown to the operator or written to a log."""

    def __init__(self, code: int = 0, retry_after: int = 0):
        self.code = code
        self.retry_after = retry_after
        super().__init__({
            0: "Could not get a valid response from Telegram.",
            401: "Telegram rejected the bot token.",
            403: "Telegram denied access to this chat.",
            404: "Telegram could not find the bot. Check its token.",
            409: "Another poller or webhook is receiving updates for this bot.",
            413: "File exceeds the Telegram size limit.",
            429: "Telegram rate limit reached. Try again later.",
        }.get(code, f"Telegram request failed ({code})."))


def _result(response, expected):
    code = 0 if response.status == 200 else response.status
    try:
        raw = response.read(_MAX_RESPONSE + 1)
        data = json.loads(raw) if len(raw) <= _MAX_RESPONSE else None
    except _TRANSPORT_ERRORS:
        data = None
    if not isinstance(data, dict):
        raise TelegramError(code)
    if not code and data.get("ok") is True and isinstance(data.get("result"), expected):
        return data["result"]
    error = data.get("error_code")
    if type(error) is int and 400 <= error <= 599:
        code = error
    info = data.get("parameters")
    delay = info.get("retry_after") if isinstance(info, dict) else None
    raise TelegramError(code, delay if type(delay) is int and 0 <= delay <= 86400 else 0)


def _multipart(field, filename, data, params):
    # Only the disposition parameters enter headers. Multiline captions stay in the body.
    if (not isinstance(filename, str) or filename in ("", ".", "..")
            or re.search(r'[\x00-\x1f\x7f"/\\]', filename)):
        raise TelegramError(400)
    boundary = secrets.token_hex(24)
    prefix = f'--{boundary}\r\nContent-Disposition: form-data; name="'
    parts = []
    for name, value in params.items():
        if (not re.fullmatch("[a-z][a-z0-9_]*", name) or name in ("photo", "document")
                or type(value) not in (str, int, bool, float)):
            raise TelegramError(400)
        text = value if isinstance(value, str) else json.dumps(value, allow_nan=False)
        parts.append(f'{prefix}{name}"\r\n\r\n{text}\r\n'.encode("utf-8"))
    parts.extend((f'{prefix}{field}"; filename="{filename}"\r\n'
                  'Content-Type: application/octet-stream\r\n\r\n'.encode("utf-8"),
                  data, f"\r\n--{boundary}--\r\n".encode("ascii")))
    return f"multipart/form-data; boundary={boundary}", b"".join(parts)


class Bot:
    def __init__(self, token: str):
        if not isinstance(token, str) or not re.fullmatch(r"[1-9][0-9]{0,15}:[A-Za-z0-9_-]{30,128}", token):
            raise ValueError("Invalid Telegram bot token format.")
        self._token = token
        self.id = int(token.split(":")[0])

    def call(self, method: str, **params):
        if method not in _RESULTS:
            raise ValueError("Unsupported Telegram bot method.")
        wait = params.get("timeout", 0) if method == "getUpdates" else 0
        if type(wait) is not int or not 0 <= wait <= 300:
            raise ValueError("Invalid Telegram polling timeout.")

        return self._post(method, params, wait + 15)

    def upload(self, method: str, filename: str, data: bytes, **params) -> dict:
        if method not in ("sendPhoto", "sendDocument"):
            raise ValueError("Unsupported Telegram upload method.")
        if not isinstance(data, bytes) or not data:
            raise TelegramError(400)
        if len(data) > (MAX_PHOTO if method == "sendPhoto" else MAX_UPLOAD):
            raise TelegramError(413)
        return self._post(method, params, _TRANSFER_TIMEOUT, (filename, data))

    def _post(self, method, params, timeout, upload=None):
        try:
            if upload:
                field = "photo" if method == "sendPhoto" else "document"
                content_type, body = _multipart(field, *upload, params)
            else:
                content_type = "application/json"
                body = json.dumps(params, allow_nan=False).encode("utf-8")
            with closing(http.client.HTTPSConnection("api.telegram.org", timeout=timeout)) as conn:
                conn.request("POST", f"/bot{self._token}/{method}", body=body,
                             headers={"Content-Type": content_type})
                return _result(conn.getresponse(), _RESULTS.get(method, dict))
        except _TRANSPORT_ERRORS:
            # Raise outside the handler so even __context__ cannot expose a token or payload.
            pass
        raise TelegramError()

    def download(self, file_id: str) -> bytes:
        if not isinstance(file_id, str) or not file_id:
            raise TelegramError(400)
        info = self.call("getFile", file_id=file_id)
        path = info.get("file_path")
        if (not isinstance(path, str) or len(path) > 1024 or
                not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*", path)):
            raise TelegramError()
        size = info.get("file_size")
        if size is not None:
            if type(size) is not int or size < 0:
                raise TelegramError()
            if size > MAX_DOWNLOAD:
                raise TelegramError(413)
        try:
            with closing(http.client.HTTPSConnection("api.telegram.org", timeout=_TRANSFER_TIMEOUT)) as conn:
                conn.request("GET", f"/file/bot{self._token}/{path}")
                response = conn.getresponse()
                if response.status != 200:
                    _result(response, dict)
                header = response.getheader("Content-Length")
                length = int(header) if header is not None else None
                if length is not None and length > MAX_DOWNLOAD:
                    raise TelegramError(413)
                data = response.read(MAX_DOWNLOAD + 1)
                if len(data) > MAX_DOWNLOAD:
                    raise TelegramError(413)
                if size not in (None, len(data)) or length not in (None, len(data)):
                    raise TelegramError()
                return data
        except _TRANSPORT_ERRORS:
            pass
        raise TelegramError()


def chunks(text: str) -> list[str]:
    """Split plain text at 4000 UTF-16 units, preferring a nearby line break."""
    parts = []
    start = 0
    while start < len(text):
        end = start
        units = 0
        while end < len(text):
            units += 2 if ord(text[end]) > 0xffff else 1
            if units > 4000:
                break
            end += 1
        if end < len(text):
            newline = text.rfind("\n", (start + end) // 2, end)
            if newline >= 0:
                end = newline + 1
        parts.append(text[start:end])
        start = end
    return parts
