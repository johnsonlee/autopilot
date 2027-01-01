"""Small, synchronous Telegram Bot API client. Never put the request URL in errors."""
import http.client
import json
import re
from contextlib import closing

_RESULTS = {"getMe": dict, "getWebhookInfo": dict, "getUpdates": list,
            "sendMessage": dict, "createForumTopic": dict}
_MAX_RESPONSE = 8 * 1024 * 1024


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
            429: "Telegram rate limit reached. Try again later.",
        }.get(code, f"Telegram request failed ({code})."))


class Bot:
    def __init__(self, token: str):
        if not isinstance(token, str) or not re.fullmatch(r"[1-9][0-9]{0,15}:[A-Za-z0-9_-]{30,128}", token):
            raise ValueError("Invalid Telegram bot token format.")
        self._token = token

    def call(self, method: str, **params):
        if method not in _RESULTS:
            raise ValueError("Unsupported Telegram bot method.")
        wait = params.get("timeout", 0) if method == "getUpdates" else 0
        if type(wait) is not int or not 0 <= wait <= 300:
            raise ValueError("Invalid Telegram polling timeout.")

        code = 0
        try:
            body = json.dumps(params, allow_nan=False).encode("utf-8")
            with closing(http.client.HTTPSConnection("api.telegram.org", timeout=wait + 15)) as conn:
                conn.request("POST", f"/bot{self._token}/{method}", body=body,
                             headers={"Content-Type": "application/json"})
                response = conn.getresponse()
                code = 0 if response.status == 200 else response.status
                raw = response.read(_MAX_RESPONSE + 1)
            data = json.loads(raw) if len(raw) <= _MAX_RESPONSE else None
        except (OSError, http.client.HTTPException, ValueError, TypeError, OverflowError, RecursionError):
            # Raise outside the handler so even __context__ cannot expose a token or payload.
            data = None

        if not isinstance(data, dict):
            raise TelegramError(code)
        if not code and data.get("ok") is True and isinstance(data.get("result"), _RESULTS[method]):
            return data["result"]
        error = data.get("error_code")
        if type(error) is int and 400 <= error <= 599:
            code = error
        info = data.get("parameters")
        delay = info.get("retry_after") if isinstance(info, dict) else None
        raise TelegramError(code, delay if type(delay) is int and 0 <= delay <= 86400 else 0)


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
