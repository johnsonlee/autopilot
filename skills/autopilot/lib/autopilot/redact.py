"""Keeping credentials and PII out of everything autopilot persists.

``Redactor`` cleans text (pane captures, ledger payloads, report content).
It masks what identifies a person or grants access.  Opaque system
identifiers (UUID, ADID, IDFA, member, account, device, session and record ids) are
deliberately left intact: they mean nothing outside their system and tasks
such as test automation cannot proceed without the complete value.  Redaction
applies only to what autopilot stores, never to what flows to the inner agent.
``PngImage`` blacks out regions of a screenshot and drops its metadata.
Both are stdlib only so they work wherever the skill is installed.
"""
from __future__ import annotations

import re
import struct
import zlib
from typing import Any, Dict, List, Sequence, Tuple

_SECRET_KEY = r"(?:password|passwd|secret|token(?!s)|api[_-]?key|access[_-]?key|credential)"
_SECRET_NAME = re.compile(r"(?i)^[\w.-]*%s[\w.-]*$" % _SECRET_KEY)
MASK = "[REDACTED]"

_RULES: Sequence[Tuple[str, "re.Pattern[str]", str]] = (
    ("private-key", re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S),
     "[REDACTED:private-key]"),
    ("github-token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})"),
     "[REDACTED:github-token]"),
    ("api-key", re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"), "[REDACTED:api-key]"),
    ("aws-key", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"), "[REDACTED:aws-key]"),
    ("telegram-token", re.compile(r"[1-9]\d{0,15}:[A-Za-z0-9_-]{30,128}"), "[REDACTED:telegram-token]"),
    ("slack-token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"), "[REDACTED:slack-token]"),
    ("google-key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"), "[REDACTED:google-key]"),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
     "[REDACTED:jwt]"),
    ("authorization", re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{12,}"),
     r"\1 [REDACTED:authorization]"),
    ("url-credentials", re.compile(r"://(?!\[REDACTED:)[^/\s:@]+:[^/\s@]+@"), "://[REDACTED:credentials]@"),
    # NAME=value, name: "value" and the JSON form "name": "value" (quotes around the name).
    # A value that is already the mask is left alone, so redacting twice changes nothing.
    ("assignment", re.compile(
        r"(?i)([\"']?)\b([A-Z0-9_.-]*%s[A-Z0-9_.-]*)\1(\s*[=:]\s*)(?!\[REDACTED\])"
        r"(\"(?:[^\"\\]|\\.)*\"|'[^']*'|[^\s,;}\]]+)" % _SECRET_KEY),
     r"\1\2\1\3" + MASK),
    ("email", re.compile(r"\b(?!git@|noreply@)[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
     "[REDACTED:email]"),
    ("phone", re.compile(r"(?<![\w.])\+\d{1,3}[ -]?\(?\d{2,4}\)?[ -]?\d{3,4}[ -]?\d{3,4}\b"),
     "[REDACTED:phone]"),
    ("home-path", re.compile(r"(?:/Users|/home)/[^/\s\"':]+"), "~"),
    ("home-slug", re.compile(r"-(?:Users|home)-[A-Za-z0-9_.]+(?=-)"), "-~"),
)


class Redactor:
    """Replaces credentials and PII with typed placeholders."""

    def redact(self, text: str) -> str:
        for _name, pattern, replacement in _RULES:
            text = pattern.sub(replacement, text)
        return text

    def findings(self, text: str) -> Dict[str, int]:
        """How many matches each rule finds, for audit lines such as "3 secrets masked"."""
        counts: Dict[str, int] = {}
        for name, pattern, replacement in _RULES:
            hits = len(pattern.findall(text))
            if hits:
                counts[name] = hits
            text = pattern.sub(replacement, text)
        return counts

    def scrub(self, value: Any) -> Any:
        """Redact a JSON-like value: every string in it, and the whole value
        of any key whose name says it holds a secret."""
        if isinstance(value, str):
            return self.redact(value)
        if isinstance(value, dict):
            return {key: MASK if isinstance(key, str) and _SECRET_NAME.match(key) and item not in (None, "")
                    else self.scrub(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.scrub(item) for item in value]
        return value


class PngImage:
    """An 8-bit, non-interlaced PNG whose regions can be masked.

    Re-encoding keeps only the pixels: text chunks, EXIF and colour profiles
    (which can carry names, locations and device identifiers) are dropped.
    """

    SIGNATURE = b"\x89PNG\r\n\x1a\n"
    CHANNELS = {0: 1, 2: 3, 4: 2, 6: 4}

    def __init__(self, width: int, height: int, color_type: int, rows: List[bytearray]):
        self.width = width
        self.height = height
        self.color_type = color_type
        self.rows = rows

    @property
    def channels(self) -> int:
        return self.CHANNELS[self.color_type]

    @classmethod
    def parse(cls, data: bytes) -> "PngImage":
        if not data.startswith(cls.SIGNATURE):
            raise ValueError("not a PNG file")
        header, body, offset = None, b"", len(cls.SIGNATURE)
        while offset + 8 <= len(data):
            length, kind = struct.unpack(">I4s", data[offset:offset + 8])
            chunk = data[offset + 8:offset + 8 + length]
            offset += 12 + length
            if kind == b"IHDR":
                header = struct.unpack(">IIBBBBB", chunk)
            elif kind == b"IDAT":
                body += chunk
        if header is None:
            raise ValueError("PNG has no IHDR chunk")
        width, height, depth, color_type, _compression, _filter, interlace = header
        if depth != 8 or color_type not in cls.CHANNELS or interlace:
            raise ValueError("unsupported PNG (need 8-bit, non-interlaced grey/RGB/RGBA); "
                             "convert it first, e.g. `sips -s format png in -o out.png`")
        channels = cls.CHANNELS[color_type]
        stride = width * channels
        raw = zlib.decompress(body)
        rows: List[bytearray] = []
        previous = bytearray(stride)
        for y in range(height):
            start = y * (stride + 1)
            line = bytearray(raw[start + 1:start + 1 + stride])
            cls._unfilter(raw[start], line, previous, channels)
            rows.append(line)
            previous = line
        return cls(width, height, color_type, rows)

    @staticmethod
    def _unfilter(kind: int, line: bytearray, previous: bytearray, bpp: int) -> None:
        for i in range(len(line)):
            left = line[i - bpp] if i >= bpp else 0
            up = previous[i]
            upper_left = previous[i - bpp] if i >= bpp else 0
            if kind == 1:
                predicted = left
            elif kind == 2:
                predicted = up
            elif kind == 3:
                predicted = (left + up) // 2
            elif kind == 4:
                p = left + up - upper_left
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - upper_left)
                predicted = left if pa <= pb and pa <= pc else (up if pb <= pc else upper_left)
            else:
                predicted = 0
            line[i] = (line[i] + predicted) & 0xFF

    def mask(self, x: int, y: int, width: int, height: int) -> "PngImage":
        """Paint an opaque black rectangle, clipped to the image."""
        left, top = max(0, x), max(0, y)
        right, bottom = min(self.width, x + width), min(self.height, y + height)
        if right <= left or bottom <= top:
            return self
        channels = self.channels
        pixel = bytes([0] * (channels - 1) + [255]) if channels in (2, 4) else bytes(channels)
        span = pixel * (right - left)
        for row in self.rows[top:bottom]:
            row[left * channels:right * channels] = span
        return self

    def encode(self) -> bytes:
        def chunk(kind: bytes, payload: bytes) -> bytes:
            crc = zlib.crc32(kind + payload) & 0xFFFFFFFF
            return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", crc)

        header = struct.pack(">IIBBBBB", self.width, self.height, 8, self.color_type, 0, 0, 0)
        raw = b"".join(b"\x00" + bytes(row) for row in self.rows)
        return (self.SIGNATURE + chunk(b"IHDR", header)
                + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))
