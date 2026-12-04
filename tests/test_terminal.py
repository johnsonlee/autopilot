import struct
import unittest
from unittest import mock

from . import support  # configure the repository package path
from autopilot import terminal


def masked(opcode, data=b"", final=True):
    return bytes([opcode | (128 if final else 0), len(data) | 128]) + bytes(4) + data


class ProtocolTest(unittest.TestCase):
    def test_masking_fragmentation_and_control_frames(self):
        parser = terminal.Controls()
        output, sizes = [], []
        def receive(chunk):
            return parser.receive(chunk, lambda x, y: sizes.append((x, y)), output.append)
        data = masked(1, b"resize ", False) + masked(9, b"hi") + masked(0, b"84 42")
        for value in data:
            self.assertTrue(receive(bytes([value])))
        self.assertEqual(sizes, [(84, 42)])
        self.assertEqual(output, [b"\x8a\x02hi"])
        self.assertTrue(receive(masked(10)))
        for close in (b"", struct.pack("!H", 1000) + b"done"):
            self.assertFalse(receive(masked(8, close)))
            self.assertEqual(output[-1], terminal.frame(8, close))
        self.assertEqual(terminal.frame(2, bytes(126))[:4], b"\x82\x7e\x00\x7e")
        for invalid in (b"\x81\x00", b"\xc1\x80", b"\x81\xfe", masked(9, final=False),
                        masked(0), masked(2, b"keys"), masked(3), masked(1, b"print"), masked(1, b"resize 800 10"),
                        masked(1, b"x"*33), masked(8, b"a"), masked(8, b"\x03\xed"),
                        masked(8, b"\x03\xe8\xff"), masked(1, b"x", False) + masked(1)):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                terminal.Controls().receive(invalid, None, output.append)
        for dims in ((0, 20), (80, 0), (4097, 24), (4096, 2048)):
            with self.assertRaises(ValueError):
                terminal.dimensions(*dims)

    def test_relay_termination_and_timers(self):
        sock, process = mock.Mock(), mock.Mock()
        def relay(ready, reads, times, running, chunks=(), mode="application"):
            process.poll.side_effect = running
            sock.recv.side_effect = chunks
            sock.sendall.reset_mock()
            with mock.patch("select.select", side_effect=[(r, [], []) for r in ready]), \
                    mock.patch("os.read", side_effect=reads), mock.patch("time.monotonic", side_effect=times), mock.patch.object(terminal, "resize"):

                terminal.relay(sock, 3, process, lambda: True, lambda direction: mode)
        relay([], [], [1], [1])
        self.assertEqual(sock.sendall.call_args.args[0][:1], b"\x88")
        relay([[sock]], [], [1,2], [None], chunks=[b""])
        relay([[sock]], [], [1,2], [None], chunks=[masked(8)])
        self.assertEqual(sock.sendall.call_args.args[0], b"\x88\x00")
        relay([[sock]], [], [1,2], [None,1], chunks=[masked(1,b"page-up")], mode="")
        self.assertEqual(sock.sendall.call_count,1)  # Only the closing frame.
        relay([[3]], [b""], [1,2], [None])
        relay([[]], [], [1,18,48], [None,None])
        self.assertIn(mock.call(b"\x89\x00"), sock.sendall.call_args_list)
        relay([[sock]], [], [1,2,8], [None,None], chunks=[b"\x81"])
        self.assertEqual(sock.sendall.call_args.args[0][:1], b"\x88")
