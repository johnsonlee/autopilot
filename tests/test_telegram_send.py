"""Both current MCP clients and an already-running supervisor can reply with a file."""
import io
import json
from unittest import mock

from .support import Case, Task
from autopilot.agent_messaging import TOKEN
from autopilot.message_mcp import serve_messaging
from autopilot.messaging import DIRECT, INNER, SUPERVISOR, USER, Principal
from autopilot.storage import durable_json
from autopilot.telegram_files import read_attachment
from autopilot.telegram_store import TelegramStore


class TelegramSendTest(Case):
    def setUp(self):
        super().setUp()
        self.shared = self.app().shared_supervisor
        self.messages = self.shared.messages
        self.task = Task.create(self.home, "Docs", self.clock(), "docs")
        self.task.data["shared_supervisor"] = True
        self.task.save()
        self.session = self.shared.telegram
        self.store = TelegramStore(self.shared, "a" * 32)
        self.store.initialize(3)
        self.stage = self.session.root / "outgoing"
        for scope in (DIRECT, self.task.id):
            directory = self.stage / scope
            directory.mkdir(parents=True)
            (directory / "report.pdf").write_bytes(b"Report")
        durable_json(self.session.config, dict(binding=self.store.binding))
        durable_json(self.session.enabled, dict(key="b" * 32))

    def rpc(self, token, method, **params):
        line = json.dumps(dict(jsonrpc="2.0", id=1, method=method, params=params))
        out = io.StringIO()
        serve_messaging(self.messages, token, [line], out, app=self.app())
        return json.loads(out.getvalue())["result"]

    def test_mcp_supervisor_file_is_an_explicit_copy_in_the_requested_conversation(self):
        token = self.messages.issue(SUPERVISOR)
        schema = self.rpc(token, "tools/list")["tools"][0]["inputSchema"]
        self.assertIn("attachment", schema["properties"])
        self.assertNotIn("attachment", schema["required"])
        args = dict(task=self.task.id, receiver=USER, content="Your report", attachment="report.pdf")
        for change in (dict(receiver=INNER), dict(attachment="../report.pdf")):
            error = self.rpc(token, "tools/call", name="send", arguments=dict(args, **change))
            self.assertTrue(error["isError"])
        self.assertIsNone(self.store.next_message())
        result = self.rpc(token, "tools/call", name="send", arguments=args)
        self.assertNotIn("isError", result)
        (self.stage / self.task.id / "report.pdf").unlink()
        queued = self.store.next_message()
        self.assertEqual(queued["scope"], self.task.id)
        self.assertTrue(queued["text"].startswith("Your report"))
        self.assertEqual(read_attachment(self.home, self.task.id, queued["attachment"]), b"Report")

    def test_worker_cannot_publish_files_through_mcp_or_cli(self):
        token = self.messages.issue(INNER, self.task.id)
        schema = self.rpc(token, "tools/list")["tools"][0]["inputSchema"]
        self.assertNotIn("attachment", schema["properties"])
        args = dict(task=self.task.id, receiver=USER, content="", attachment="report.pdf")
        self.assertTrue(self.rpc(token, "tools/call", name="send", arguments=args)["isError"])
        code, _ = self.run_cli("telegram", "send", self.task.id, "report.pdf", env={**self.env, TOKEN: token})
        self.assertNotEqual(code, 0)
        self.assertIsNone(self.store.next_message())

    def test_inbox_advertises_file_reply_only_for_messages_with_a_pairing(self):
        with mock.patch("autopilot.shared_supervisor.SharedSupervisor.ensure"):
            def inbox():
                code, reply = self.run_cli("--json", "supervisor", "inbox", "--timeout", "0")
                self.assertEqual(code, 0, reply)
                return json.loads(reply)

            self.assertNotIn("telegram", inbox())
            self.messages.send(Principal(USER), DIRECT, SUPERVISOR, "Please send the report")
            hint = inbox()["telegram"]
            self.assertIn("telegram send", hint)
            self.assertIn(str(self.home.supervisor / "telegram" / "outgoing"), hint)
            self.session.enabled.unlink()
            self.assertNotIn("telegram", inbox())

    def test_send_command_queues_a_file_with_an_optional_caption(self):
        code, result = self.run_cli("--json", "telegram", "send", DIRECT, "report.pdf", "--caption", "Here")
        self.assertEqual(code, 0, result)
        self.assertNotIn(str(self.stage), result)
        queued = self.store.next_message()
        self.assertEqual(queued["scope"], DIRECT)
        self.assertTrue(queued["text"].startswith("Here"))
        self.assertEqual(queued["attachment"]["name"], "report.pdf")
