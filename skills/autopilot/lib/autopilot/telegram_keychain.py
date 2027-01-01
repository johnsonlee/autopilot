"""Store one bot token per pairing in the local operator's credential store."""
import platform
import re

from .telegram_api import Bot

_SERVICE = "io.github.johnsonlee.autopilot.telegram"
_SECURITY = "/usr/bin/security"


class Keychain:
    def __init__(self, runner):
        self.runner = runner
        self.system = platform.system()

    def _item(self, binding):
        if not isinstance(binding, str) or not re.fullmatch(r"[0-9a-f]{32}", binding):
            raise ValueError("Invalid Telegram pairing.")
        if self.system == "Darwin":
            return ["-s", _SERVICE, "-a", binding]
        if self.system == "Linux":
            return ["service", _SERVICE, "account", binding]
        raise RuntimeError("Telegram requires macOS Keychain or Linux Secret Service.")

    def _run(self, command, data=None):
        # Even a command failure, including invalid text, may contain the token.
        try:
            result = self.runner.run(command, input=data, timeout=30)
            if result.ok:
                return result.out
        except (OSError, RuntimeError, ValueError):
            pass
        if self.system == "Darwin":
            raise RuntimeError("Cannot access the Telegram token. Check that your macOS Keychain is unlocked.")
        raise RuntimeError("Cannot access the Telegram token. Check secret-tool and unlock Linux Secret Service.")

    def save(self, binding, token):
        item = self._item(binding)
        Bot(token)
        if self.system == "Darwin":
            # Both interpolated values have a strict alphabet without quotes or whitespace.
            line = " ".join(["add-generic-password", "-U", *item, "-w", token])
            self._run([_SECURITY, "-i"], line + "\n")
        else:
            # secret-tool stores every byte up to EOF, including a trailing newline.
            self._run(["secret-tool", "store", "--label=Autopilot Telegram", *item], token)
        # In interactive mode security can exit successfully after a command failed.
        if self.read(binding) != token:
            raise RuntimeError("Cannot verify the saved Telegram token.")

    def read(self, binding):
        item = self._item(binding)
        if self.system == "Darwin":
            token = self._run([_SECURITY, "find-generic-password", *item, "-w"]).removesuffix("\n")
        else:
            token = self._run(["secret-tool", "lookup", *item])
        Bot(token)
        return token

    def remove(self, binding):
        item = self._item(binding)
        if self.system == "Darwin":
            self._run([_SECURITY, "delete-generic-password", *item])
        else:
            self._run(["secret-tool", "clear", *item])
