"""Redaction for agent messages shared through the local Console."""
import json
import re

from .redact import MASK, Redactor

# These are blocks, not keywords. For example, ordinary reports often discuss
# private repositories, authorization, stderr or token counts.
_PRIVATE = re.compile(
    r"<(think|analysis|reasoning)\b[^>]*>.*?(?:</\1\s*>|\Z)|"
    r"^[ \t]*(?:\x60{3}|~{3}).*?(?:^[ \t]*(?:\x60{3}|~{3})[ \t]*$|\Z)|"
    r"^[ \t]*(?:[$>%#] |[\w.-]+@\S+[$#]|"
    r"(?:\d{4}-\d\d-\d\d[T ]\d\d:\S+[ \t]+)?\[?(?:DEBUG|TRACE|INFO|WARN|ERROR)\b|"
    r"traceback\b|(?:stdout|stderr|analysis|reasoning)[ \t]*[:：])"
    r".*?(?=\n[ \t]*\n|\Z)|"
    r"(?:\b(?:private (?:analysis|reasoning)|internal only|chain.of.thought|terminal (?:output|log))\b|"
    r"推理过程|思维链|终端日志).*?(?=\n[ \t]*\n|\Z)", re.I | re.S | re.M)
_UNSAFE = re.compile(r"\x1b|</?(?:think|analysis|reasoning)\b", re.I)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u2028-\u202e\u2066-\u2069]")

# Process URLs before assignments so adjacent non-sensitive parameters survive.
_QUERY = re.compile(
    r"([?&](?:[\w.-]*[-_])?(?:key|sig|signature|auth|token|credential|password|secret|api_key)=)"
    r"[^\s&#\"'<>)]*", re.I)
_NAME = (r"(?:[a-z0-9_.-]*(?:password|passwd|secret|token|credential|api[ _-]?key|access[ _-]?key|"
         r"private[ _-]key)|密码|密钥|令牌|口令)")
_VALUE = r'''(?:"(?:[^"\\]|\\.)*(?:"|\Z)|'[^']*(?:'|\Z)|\x60[^\x60]*(?:\x60|\Z)|[^\s,;}"'<>，。；]+)'''
_SCHEME = r"(?:bearer|basic|token|api[-_]?key)[ \t]+"
# Standard authorization schemes have a single value. For cookies and
# multi-part or unknown authorization schemes, protect the entire header.
_HEADER = re.compile(
    r'''((?<![?&a-z0-9_])auth(?:orization)?["']?[ \t]*[:=][ \t]*)(?:''' + _SCHEME + _VALUE + r'''|[^\n]+)|'''
    r'''(\b(?:set-)?cookie["']?[ \t]*[:=][ \t]*)[^\n]+''', re.I)
_SECRET = re.compile(
    r'''((?<![a-z0-9_.-])''' + _NAME + r'''["']?[ \t]*(?:[:=：]|is\b|是)[ \t]*|'''
    r'''--''' + _NAME + r'''[ \t]+|\bbearer[ \t]+|\bbasic[ \t]+(?=[a-z0-9+/]+=))'''
    r'''(?!\[REDACTED\])(?:''' + _SCHEME + ')?' + _VALUE, re.I)
_OPAQUE = re.compile(r"[A-Za-z0-9_+-]{40,}={0,2}")
_REDACTOR = Redactor()


def _note(content):
    text = _PRIVATE.sub("[REDACTED:private]", content.replace("\r\n", "\n").replace("\r", "\n"))
    if text.strip() == "[REDACTED:private]" or _UNSAFE.search(text):
        return "Content withheld"
    text = _QUERY.sub(r"\1" + MASK, text)
    text = _HEADER.sub(r"\1\2" + MASK, text)
    text = _SECRET.sub(r"\1" + MASK, text)
    text = _REDACTOR.redact(text)
    return _CONTROL.sub(MASK, _OPAQUE.sub(MASK, text))


def _fields(value):
    if isinstance(value, str):
        return _note(value)
    if isinstance(value, dict):
        return {_note(k): MASK if re.fullmatch(_NAME + r"|auth(?:orization)?|cookie", k, re.I)
                else _fields(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_fields(item) for item in value]
    return value


def agent_message(content):
    """Filter before extracting topics or generating any previews or copies."""
    # An acceptance message can contain escaped quotes and newlines. Work on
    # decoded fields and preserve the original Markdown when nothing changes.
    match = re.match(r"((?:\[topic:[^\]\n]+\]\s*)*\[acceptance:\d+:\d+\]\s*)(\{.*)", content, re.S)
    if not match:
        return _note(content)
    try:
        report = json.loads(match[2])
        safe = _fields(report)
    except (ValueError, RecursionError):
        return "Content withheld"
    return _note(match[1]) + (match[2] if report == safe else json.dumps(safe, ensure_ascii=False))


def activity_text(content):
    # Only short coordination notes. Never fall back to terminal captures,
    # transcripts or journal entries when a note is absent or unsafe.
    if len(content) > 1200 or re.search(
            r"[\x00-\x1f\x7f\u2028-\u202e\u2066-\u2069]|\x60\x60\x60|^\s*[$>%#] |"
            r"^\s*(?:\[?(?:DEBUG|TRACE|INFO|WARN|ERROR)\b|\d{4}-\d\d-\d\d[T ]\d\d:)|"
            r"(?:[\w.-]+@\S+[$#]|[?&](?:key|sig|auth)=|<think|<analysis|<reasoning)|"
            r"\b(?:private|internal only|analysis|chain.of.thought|"
            r"reasoning|terminal (?:output|log)|traceback|stdout|stderr|bearer|password|passwd|"
            r"secret|token|api.key|credential|authorization|cookie|private.key)\b|"
            r"私有|推理过程|思维链|终端日志|密钥|[A-Za-z0-9_/-]{40,}", content, re.I):
        return "Content withheld"
    return Redactor().redact(content)
