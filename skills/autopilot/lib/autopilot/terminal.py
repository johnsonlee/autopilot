"""A local WebSocket viewer. The PTY master is only read or resized."""
import base64
import contextlib
import fcntl
import hashlib
import os
import re
import select
import signal
import struct
import subprocess
import termios
import time


class ProtocolError(ValueError):
    pass


def accept_key(headers, host):
    def single(name):
        values = headers.get_all(name, [])
        return values[0] if len(values) == 1 else ""

    if (single("Origin") != "http://" + host or single("Upgrade").lower() != "websocket"
            or "upgrade" not in [v.strip().lower() for v in single("Connection").split(",")]
            or single("Sec-WebSocket-Version") != "13"):
        raise ProtocolError("invalid upgrade")
    key = single("Sec-WebSocket-Key")
    if len(base64.b64decode(key, validate=True)) != 16:
        raise ProtocolError("invalid key")
    return base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11")
                                          .encode("ascii")).digest()).decode("ascii")


def dimensions(cols, rows):
    if not (2 <= cols <= 512 and 1 <= rows <= 256):
        raise ProtocolError("invalid dimensions")
    return cols, rows


def resize(fd, cols, rows):
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


@contextlib.contextmanager
def client(argv, env, **streams):
    with subprocess.Popen(argv, start_new_session=True, env=env, **streams) as process:
        try:
            yield process
        finally:
            process.kill()
            process.wait()


@contextlib.contextmanager
def viewer(target, size):
    socket_path, session_id = target
    env = dict(os.environ, TERM="xterm-256color")
    env.pop("TMUX", None)
    env.pop("TMUX_PANE", None)
    master, slave = os.openpty()
    try:
        resize(master, *size)
        # read-only alone lets tmux apply the session's normal sizing policy.
        argv = ["tmux", "-N", "-S", socket_path, "attach-session", "-f", "read-only", "-E", "-t", session_id]
        with client(argv, env, stdin=slave, stdout=slave, stderr=slave) as process:
            yield master, process
    finally:
        os.close(slave)
        os.close(master)


def frame(opcode, data):
    # Outgoing PTY reads are capped at 16 KiB.
    length = bytes([len(data)]) if len(data) < 126 else b"\x7e" + struct.pack("!H", len(data))
    return bytes([128 | opcode]) + length + data


class Controls:
    """Only bounded dimensions and the two fixed page controls are accepted."""
    def __init__(self, navigate=None):
        self.navigate = navigate
        self.buffer = bytearray()
        self.fragment = None

    def receive(self, chunk, adjust, send):
        self.buffer.extend(chunk)
        while len(self.buffer) >= 2:
            first, size = self.buffer[:2]
            final, opcode = first & 128, first & 15
            length = size & 127
            if first & 112 or not size & 128 or length > 125 or (opcode >= 8 and not final):
                raise ProtocolError("invalid or oversized frame")
            if len(self.buffer) < 6 + length:
                break
            mask = self.buffer[2:6]
            data = bytes(value ^ mask[i % 4] for i, value in enumerate(self.buffer[6:6 + length]))
            del self.buffer[:6 + length]
            if opcode == 8:
                if data:
                    code = int.from_bytes(data[:2], "big")
                    if code not in (*range(1000, 1004), *range(1007, 1015)) and not 3000 <= code <= 4999:
                        raise ProtocolError("invalid close code")
                    data[2:].decode("utf-8")
                send(frame(8, data))
                return False
            if opcode == 9:
                send(frame(10, data))
            elif opcode != 10:
                self.message(opcode, final, data, adjust)
        return True

    def message(self, opcode, final, data, adjust):
        if opcode == 1 and self.fragment is None:
            self.fragment = b""
        elif opcode != 0 or self.fragment is None:
            raise ProtocolError("expected resize")
        self.fragment += data
        if len(self.fragment) > 32:
            raise ProtocolError("oversized message")
        if final:
            if self.fragment in (b"page-up", b"page-down"):
                self.navigate(self.fragment.decode("ascii"))
                self.fragment = None
                return
            match = re.fullmatch(rb"resize ([0-9]{1,3}) ([0-9]{1,3})", self.fragment)
            if not match:
                raise ProtocolError("expected resize")
            adjust(*dimensions(int(match[1]), int(match[2])))
            self.fragment = None


def relay(sock, fd, process, authorized, navigate):
    def adjust(cols, rows):
        resize(fd, cols, rows)
        process.send_signal(signal.SIGWINCH)

    def page(direction):
        mode = navigate(direction)
        if mode:
            sock.sendall(frame(1, mode.encode("ascii")))

    controls = Controls(page)
    check_at = partial_since = 0
    last_peer = last_ping = time.monotonic()
    sock.settimeout(3)
    while process.poll() is None:
        now = time.monotonic()
        if now >= check_at:
            if not authorized():
                break
            check_at = now + 1
        if now - last_peer > 45 or (partial_since and now - partial_since > 5):
            break
        if now - last_ping >= 15:
            sock.sendall(frame(9, b""))
            last_ping = now
        ready, _, _ = select.select([sock, fd], [], [], 0.5)
        if sock in ready:
            chunk = sock.recv(4096)
            if not chunk:
                return
            last_peer = now
            try:
                if not controls.receive(chunk, adjust, sock.sendall):
                    return
            except ValueError:
                sock.sendall(frame(8, struct.pack("!H", 1002)))
                return
            partial_since = (partial_since or now) if controls.buffer or controls.fragment is not None else 0
        if fd in ready:
            data = os.read(fd, 16384)
            if not data:
                break
            sock.sendall(frame(2, data))
    sock.sendall(frame(8, struct.pack("!H", 1000)))
