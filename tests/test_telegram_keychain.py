"""Capture credential commands with a fake runner, never touching the OS keychain."""
import unittest
from unittest.mock import patch

from .support import FakeRunner, Result
from autopilot.telegram_keychain import Keychain

BINDING = "a013" * 8
TOKEN = "12345:" + "Z_4-" * 9
SECURITY = "/usr/bin/security"
SERVICE = "io.github.johnsonlee.autopilot.telegram"


class TelegramKeychainTest(unittest.TestCase):
    def setUp(self):
        self.runner = FakeRunner()

    def keychain(self, system):
        with patch("autopilot.telegram_keychain.platform.system", return_value=system):
            return Keychain(self.runner)

    def test_macos_uses_interactive_stdin_then_confirms_by_account(self):
        keys = self.keychain("Darwin")
        item = ["-s", SERVICE, "-a", BINDING]
        self.runner.on([SECURITY, "find-generic-password"], Result(0, TOKEN + "\n"))
        keys.save(BINDING, TOKEN)
        keys.remove(BINDING)
        self.assertEqual(self.runner.calls, [
            ([SECURITY, "-i"], f"add-generic-password -U -s {SERVICE} -a {BINDING} -w {TOKEN}\n"),
            ([SECURITY, "find-generic-password", *item, "-w"], None),
            ([SECURITY, "delete-generic-password", *item], None)])
        self.assertNotIn(TOKEN, repr(self.runner.argvs()))

    def test_linux_uses_exact_stdin_and_the_same_attributes(self):
        keys = self.keychain("Linux")
        item = ["service", SERVICE, "account", BINDING]
        self.runner.on(["secret-tool", "lookup"], Result(0, TOKEN))
        keys.save(BINDING, TOKEN)
        keys.remove(BINDING)
        self.assertEqual(self.runner.calls, [
            (["secret-tool", "store", "--label=Autopilot Telegram", *item], TOKEN),
            (["secret-tool", "lookup", *item], None),
            (["secret-tool", "clear", *item], None)])
        self.assertNotIn(TOKEN, repr(self.runner.argvs()))

    def test_untrusted_values_never_reach_command_input(self):
        keys = self.keychain("Darwin")
        for binding in (None, "", "A" * 32, BINDING + "\n", "a" * 31 + " ", BINDING + " -A"):
            with self.assertRaises(ValueError):
                keys.save(binding, TOKEN)
        for token in ("", None, TOKEN + "\nhelp", TOKEN + " -A"):
            with self.assertRaises(ValueError):
                keys.save(BINDING, token)
        with self.assertRaises(RuntimeError):
            self.keychain("unknown").read(BINDING)
        self.assertFalse(self.runner.calls)

    def test_save_must_read_back_the_same_valid_token(self):
        keys = self.keychain("Darwin")
        self.runner.on([SECURITY, "find-generic-password"], Result(0, TOKEN + "abc\n"))
        with self.assertRaisesRegex(RuntimeError, "Cannot verify") as failure:
            keys.save(BINDING, TOKEN)
        self.assertNotIn(TOKEN, str(failure.exception))
        self.runner.on([SECURITY, "find-generic-password"], Result(0, TOKEN + "\nhelp"))
        with self.assertRaises(ValueError) as failure:
            keys.read(BINDING)
        self.assertNotIn(TOKEN, str(failure.exception))

    def test_errors_and_decode_failures_cannot_echo_the_secret(self):
        self.runner.on([SECURITY], Result(1, TOKEN, TOKEN))
        with self.assertRaisesRegex(RuntimeError, "Keychain") as failure:
            self.keychain("Darwin").save(BINDING, TOKEN)
        self.assertNotIn(TOKEN, str(failure.exception))

        def invalid_output(*_):
            raise ValueError(TOKEN)

        self.runner.on(["secret-tool"], invalid_output)
        with self.assertRaisesRegex(RuntimeError, "Secret Service") as failure:
            self.keychain("Linux").read(BINDING)
        self.assertNotIn(TOKEN, str(failure.exception))
        self.assertIsNone(failure.exception.__context__)
