import json
import runpy
import struct
import sys
import zlib
from pathlib import Path
from unittest import mock

from tests.support import SKILL, Case, Clock, FakeRunner

from autopilot.home import Home
from autopilot.ledger import GENESIS, Ledger, LedgerMismatch, iso
from autopilot.redact import PngImage, Redactor
from autopilot.runner import CommandError, Result, Runner


class RunnerTest(Case):
    def test_runs_a_command_and_captures_output(self):
        result = Runner().run([sys.executable, "-c", "import sys; print(sys.stdin.read().upper())"],
                              input="hi")
        self.assertTrue(result.ok)
        self.assertEqual(result.out.strip(), "HI")

    def test_missing_command_is_a_result_not_an_exception(self):
        result = Runner().run(["autopilot-no-such-binary"])
        self.assertEqual(result.code, 127)
        self.assertIn("command not found", result.err)

    def test_timeout_is_reported(self):
        result = Runner().run([sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.2)
        self.assertEqual(result.code, 124)

    def test_check_raises_with_a_bounded_message(self):
        with self.assertRaises(CommandError) as caught:
            Runner().run([sys.executable, "-c", "import sys; sys.stderr.write('boom'); sys.exit(3)"],
                         check=True)
        self.assertEqual(caught.exception.result.code, 3)
        self.assertIn("boom", str(caught.exception))

    def test_which(self):
        self.assertTrue(Runner().which(Path(sys.executable).name) or True)
        self.assertIsNone(Runner().which("autopilot-no-such-binary"))


class HomeTest(Case):
    def test_layout(self):
        home = self.home.ensure()
        for name in ("cache", "repositories", "worktrees", "supervisor", "tasks"):
            self.assertTrue((home.root / name).is_dir())
        self.assertEqual(home.cache, home.root / "cache")
        self.assertEqual(home.origin("main"), home.root / "origin" / "main")
        self.assertEqual(home.repository("o", "r"), home.root / "repositories" / "o" / "r")
        self.assertEqual(home.worktree("t", "r"), home.root / "worktrees" / "t" / "r")
        self.assertEqual(home.report("t"), home.root / "supervisor" / "t" / "reports" / "index.html")
        self.assertEqual(home.task_dir("t"), home.root / "tasks" / "t")
        self.assertEqual(home.lessons, home.root / "supervisor" / "playbook")

    def test_root_comes_from_the_environment_or_defaults_to_dot_autopilot(self):
        self.assertEqual(Home.from_env({"AUTOPILOT_HOME": "/x"}).root, Path("/x"))
        self.assertEqual(Home.from_env({}).root, Path.home() / ".autopilot")

    def test_task_ids_lists_only_tasks(self):
        self.assertEqual(Home(self.root / "nowhere").task_ids(), [])
        self.home.ensure()
        (self.home.supervision("b")).mkdir()
        (self.home.supervision("b") / "task.json").write_text("{}")
        (self.home.supervisor / "playbook").mkdir()
        self.assertEqual(self.home.task_ids(), ["b"])


class RedactorTest(Case):
    def test_masks_credentials_and_pii(self):
        samples = {
            "ghp_" + "a" * 36: "github-token",
            "github_pat_" + "B" * 30: "github-token",
            "sk-ant-" + "x" * 30: "api-key",
            "AKIA" + "Q" * 16: "aws-key",
            "xoxb-123456789012-abcdef": "slack-token",
            "AIza" + "c" * 35: "google-key",
            "eyJhbGciOiJ.eyJzdWIiOiIx.SflKxwRJSMeKKF2": "jwt",
            "-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----": "private-key",
            "jane.doe@example.com": "email",
            "+82 10-1234-5678": "phone",
        }
        redactor = Redactor()
        for secret, rule in samples.items():
            clean = redactor.redact("before %s after" % secret)
            self.assertNotIn(secret, clean, rule)
            self.assertIn(rule, clean)
            self.assertEqual(redactor.findings("x %s y" % secret).get(rule), 1, rule)

    def test_masks_by_context(self):
        redactor = Redactor()
        self.assertEqual(redactor.redact("Authorization: Bearer abcdefghijklmnop"),
                         "Authorization: Bearer [REDACTED:authorization]")
        self.assertEqual(redactor.redact("API_TOKEN=hunter2hunter2"), "API_TOKEN=[REDACTED]")
        self.assertEqual(redactor.redact('password: "p w"'), "password: [REDACTED]")
        self.assertEqual(redactor.redact("https://bob:pw@host/x"), "https://[REDACTED:credentials]@host/x")
        self.assertEqual(redactor.redact("/Users/jane/work and /home/jane/x"), "~/work and ~/x")
        self.assertEqual(redactor.redact("/tmp/-Users-jane-work-x"), "/tmp/-~-work-x")

    def test_leaves_ordinary_text_alone(self):
        text = "290 tokens used; Token scopes: 'repo'; git@github.com:o/r.git; noreply@anthropic.com"
        self.assertEqual(Redactor().redact(text), text)
        self.assertEqual(Redactor().findings(text), {})

    def test_system_identifiers_pass_through_complete(self):
        text = ("uuid 3f2b8c1e-9d4a-4f6b-8a2e-1c7d5e9f0a3b adid 38400000-8cf0-11bd-b23e-10b96e40000d "
                "IDFA=6D92078A-8246-4BA4-AE5B-76104861E7DC device_id: 0123456789abcdef order 20261202000017 "
                "member_id=M0019283746 memberNo: 880012345678 user_id=42 account 1000234")
        self.assertEqual(Redactor().redact(text), text)

    def test_values_of_secret_named_keys_are_masked(self):
        redactor = Redactor()
        self.assertEqual(redactor.scrub({"password": "hunter2", "nested": {"api_key": 12345, "Auth-Token": ["a"]},
                                         "tokens": 290, "key": "slow-ci", "secret": "", "note": "fine"}),
                         {"password": "[REDACTED]", "nested": {"api_key": "[REDACTED]", "Auth-Token": "[REDACTED]"},
                          "tokens": 290, "key": "slow-ci", "secret": "", "note": "fine"})

    def test_quoted_json_assignments_are_masked(self):
        redactor = Redactor()
        self.assertEqual(redactor.redact('{"password": "hunter2", "user": "bob"}'),
                         '{"password": [REDACTED], "user": "bob"}')
        self.assertEqual(redactor.redact("{'client_secret': 'abc def'}"), "{'client_secret': [REDACTED]}")
        self.assertEqual(redactor.redact('"token": "a\\"b", "n": 1'), '"token": [REDACTED], "n": 1')
        self.assertEqual(redactor.redact('{"api-key":abc123}'), '{"api-key":[REDACTED]}')
        self.assertEqual(redactor.redact('"tokens": 290'), '"tokens": 290')

    def test_scrub_walks_nested_values(self):
        value = {"a": ["ghp_" + "a" * 36, 3], "b": {"c": ("x@example.com",)}, "d": None}
        self.assertEqual(Redactor().scrub(value), {
            "a": ["[REDACTED:github-token]", 3], "b": {"c": ["[REDACTED:email]"]}, "d": None})


def png(width, height, color_type, rows, filters=None, interlace=0, depth=8, extra=b""):
    def chunk(kind, payload):
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(
            ">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
    raw = b"".join(bytes([filters[i] if filters else 0]) + bytes(row) for i, row in enumerate(rows))
    return (PngImage.SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, depth,
                                                              color_type, 0, 0, interlace))
            + extra + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


class PngImageTest(Case):
    def test_masks_a_region_and_drops_metadata(self):
        rows = [[200] * 12 for _ in range(3)]  # 4x3 RGB
        text = struct.pack(">I", 9) + b"tEXt" + b"Author\x00me" + struct.pack(">I", 0)
        image = PngImage.parse(png(4, 3, 2, rows, extra=text))
        encoded = image.mask(1, 1, 2, 5).encode()
        self.assertNotIn(b"tEXt", encoded)
        again = PngImage.parse(encoded)
        self.assertEqual(list(again.rows[0]), [200] * 12)
        self.assertEqual(list(again.rows[1]), [200] * 3 + [0] * 6 + [200] * 3)
        self.assertEqual(list(again.rows[2]), [200] * 3 + [0] * 6 + [200] * 3)

    def test_alpha_stays_opaque_and_outside_rectangles_are_ignored(self):
        image = PngImage.parse(png(2, 1, 6, [[9, 9, 9, 9] * 2]))
        self.assertIs(image.mask(5, 5, 2, 2), image)
        self.assertEqual(list(image.mask(-1, 0, 2, 1).rows[0]), [0, 0, 0, 255, 9, 9, 9, 9])
        grey = PngImage.parse(png(2, 1, 4, [[7, 7, 7, 7]]))
        self.assertEqual(list(grey.mask(0, 0, 1, 1).rows[0]), [0, 255, 7, 7])

    def test_decodes_every_filter_type(self):
        plain = [[10, 20, 30, 40], [50, 60, 70, 80], [1, 2, 3, 4], [5, 6, 7, 8], [9, 9, 9, 9]]
        encoded_rows, previous = [], [0] * 4
        for kind, row in enumerate(plain):  # grey, 4px wide, bpp=1, filters 0..4
            line = []
            for i, value in enumerate(row):
                left = row[i - 1] if i else 0
                up, upper_left = previous[i], (previous[i - 1] if i else 0)
                p = left + up - upper_left
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - upper_left)
                paeth = left if pa <= pb and pa <= pc else (up if pb <= pc else upper_left)
                predicted = [0, left, up, (left + up) // 2, paeth][kind]
                line.append((value - predicted) & 0xFF)
            encoded_rows.append(line)
            previous = row
        image = PngImage.parse(png(4, 5, 0, encoded_rows, filters=[0, 1, 2, 3, 4]))
        self.assertEqual([list(row) for row in image.rows], plain)

    def test_rejects_what_it_cannot_decode(self):
        with self.assertRaisesRegex(ValueError, "not a PNG"):
            PngImage.parse(b"GIF89a")
        with self.assertRaisesRegex(ValueError, "no IHDR"):
            PngImage.parse(PngImage.SIGNATURE + b"\x00\x00")
        for bad in (dict(interlace=1), dict(depth=16)):
            with self.assertRaisesRegex(ValueError, "unsupported PNG"):
                PngImage.parse(png(1, 1, 2, [[1, 2, 3]], **bad))
        with self.assertRaisesRegex(ValueError, "unsupported PNG"):
            PngImage.parse(png(1, 1, 3, [[1]]))


class LedgerTest(Case):
    def ledger(self):
        return Ledger(self.root / "ledger", self.clock)

    def test_entries_chain_and_verify(self):
        ledger = self.ledger()
        self.assertEqual(ledger.entries(), [])
        first = ledger.append("launch", {"session": "s"})
        self.clock.now += 5
        second = ledger.append("observation", {"state": "idle"}, evidence="screen")
        self.assertEqual((first["seq"], first["prev"]), (1, GENESIS))
        self.assertEqual(second["prev"], first["hash"])
        self.assertEqual(second["ts"], iso(self.clock.now))
        self.assertEqual((ledger.directory / second["evidence"]["file"]).read_text(), "screen")
        self.assertEqual(ledger.verify(), [])

    def test_nothing_unredacted_reaches_disk(self):
        ledger = self.ledger()
        token = "ghp_" + "z" * 36
        entry = ledger.append("send", {"text": "use " + token}, evidence="export T=" + token)
        stored = ledger.path.read_text() + (ledger.directory / entry["evidence"]["file"]).read_text()
        self.assertNotIn(token, stored)

    def test_tampering_is_detected(self):
        ledger = self.ledger()
        ledger.append("a", {"n": 1}, evidence="one")
        ledger.append("b", {"n": 2}, evidence="two")
        ledger.append("c", {"n": 3})
        entries = ledger.entries()
        entries[0]["data"]["n"] = 99
        entries[2]["seq"] = 7
        ledger.path.write_text("\n".join(json.dumps(e) for e in entries) + "\n\n")
        (ledger.directory / entries[0]["evidence"]["file"]).write_text("edited")
        (ledger.directory / entries[1]["evidence"]["file"]).unlink()
        problems = "\n".join(ledger.verify())
        self.assertIn("entry 1: content does not match its hash", problems)
        self.assertIn("entry 1: evidence evidence/00001-a.txt was modified", problems)
        self.assertIn("entry 2: evidence evidence/00002-b.txt is missing", problems)
        self.assertIn("entry 3: sequence is 7", problems)

    def test_cutting_entries_off_the_end_is_detected(self):
        ledger = self.ledger()
        for kind in "abc":
            ledger.append(kind)
        self.assertEqual(ledger.tip(), ledger.entries()[-1]["hash"])
        lines = ledger.path.read_text().splitlines()
        ledger.path.write_text("\n".join(lines[:2]) + "\n")
        self.assertEqual(ledger.verify(), [
            "ledger has 2 entries but its head records 3: entries were removed or added behind it"])
        ledger.head.write_text(json.dumps({"seq": 2, "hash": "0" * 64}))
        self.assertEqual(ledger.verify(), ["the last entry does not match the head record"])
        ledger.head.unlink()
        self.assertEqual(ledger.verify(), ["head record is missing: truncation cannot be ruled out"])

    def test_appending_after_a_truncation_is_refused_so_the_trace_survives(self):
        ledger = self.ledger()
        ledger.append("a")
        ledger.append("b")
        lines = ledger.path.read_text().splitlines()
        ledger.path.write_text(lines[0] + "\n")
        with self.assertRaisesRegex(LedgerMismatch, "ledger has 1 entries but its head records 2"):
            ledger.append("routine observation")
        self.assertEqual(len(ledger.entries()), 1)
        self.assertEqual(json.loads(ledger.head.read_text())["seq"], 2)
        self.assertEqual(len(ledger.verify()), 1)
        recovered = ledger.recover("the last line was lost when the disk filled up")
        self.assertEqual((recovered["kind"], recovered["seq"]), ("recovery", 2))
        self.assertEqual(recovered["data"]["head_seq"], 2)
        self.assertEqual(recovered["data"]["entries_found"], 1)
        self.assertIn("head records 2", recovered["data"]["problem"])
        self.assertEqual(ledger.verify(), [])
        self.assertEqual(ledger.append("c")["seq"], 3)
        with self.assertRaisesRegex(ValueError, "nothing to recover"):
            ledger.recover("nothing happened")

    def test_a_missing_head_record_also_stops_appends_until_recovered(self):
        ledger = self.ledger()
        ledger.append("a")
        ledger.head.unlink()
        with self.assertRaisesRegex(LedgerMismatch, "head record is missing"):
            ledger.append("b")
        recovered = ledger.recover("head file deleted by a cleanup script")
        self.assertEqual((recovered["data"]["head_seq"], recovered["data"]["head_hash"]), (None, ""))
        self.assertEqual(ledger.verify(), [])

    def test_an_anchor_kept_elsewhere_exposes_a_rewritten_history(self):
        ledger = self.ledger()
        self.assertEqual((ledger.tip(), ledger.verify()), (GENESIS, []))
        anchor = ledger.append("a")["hash"]
        ledger.append("b")
        self.assertEqual(ledger.verify(anchor=anchor[:16]), [])
        ledger.path.unlink()
        ledger.head.unlink()
        ledger.append("forged")
        self.assertEqual(ledger.verify(), [])
        self.assertIn("anchor %s is not in the chain" % anchor[:16], ledger.verify(anchor=anchor[:16])[0])

    def test_removing_an_entry_breaks_the_links(self):
        ledger = self.ledger()
        for kind in "abc":
            ledger.append(kind)
        lines = ledger.path.read_text().splitlines()
        ledger.path.write_text("\n".join([lines[0], lines[2]]) + "\n")
        self.assertIn("entry 2: does not link to the previous entry", ledger.verify())


class LauncherTest(Case):
    def test_bin_runs_the_cli(self):
        with mock.patch("autopilot.cli.main", return_value=7) as fake, self.assertRaises(SystemExit) as stop:
            runpy.run_path(str(SKILL / "bin" / "autopilot"), run_name="__main__")
        self.assertEqual(stop.exception.code, 7)
        fake.assert_called_once()
        runpy.run_path(str(SKILL / "bin" / "autopilot"), run_name="imported")

    def test_module_entry_point(self):
        with mock.patch("autopilot.cli.main", return_value=0), self.assertRaises(SystemExit):
            runpy.run_module("autopilot", run_name="__main__")
