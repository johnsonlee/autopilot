"""Telegram files. Only an explicit outbound action may upload bytes."""
import os
import re
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from .messaging import DIRECT, SUPERVISOR, USER
from .redact import Redactor
from .rsi_review import read_record
from .storage import Preserve, component, durable_write, open_directory, read_regular
from .task import check_task_id
from .telegram_api import MAX_DOWNLOAD, MAX_PHOTO, MAX_UPLOAD, TelegramError
from .telegram_store import TelegramStore, attach_metadata, attachment_by_key

MEDIA = {"document": "file", "voice": "voice.ogg", "audio": "audio.mp3", "video": "video.mp4",
         "video_note": "video.mp4", "animation": "animation.mp4"}


def upload(bot, meta, data, label, **options):
    if meta["photo"]:
        try:
            return bot.upload("sendPhoto", meta["name"], data, caption=label, **options)
        except TelegramError as error:
            if error.code != 400:  # image geometry may be unsupported
                raise
    return bot.upload("sendDocument", meta["name"], data, caption=label, **options)


def media(message):
    """Pick one representation. An album already arrives as distinct updates."""
    if message.get("photo"):
        def pixels(image):
            if not isinstance(image, dict) or any(type(image.get(k)) is not int for k in ("width", "height")):
                raise TelegramError(400)
            return image["width"] * image["height"]

        if not isinstance(message["photo"], list):
            raise TelegramError(400)
        image = max(message["photo"], key=pixels)
        return image, "photo.jpg", True
    for kind, fallback in MEDIA.items():
        if kind in message:
            item = message[kind]
            if not isinstance(item, dict) or not isinstance(item.get("file_name", ""), str):
                raise TelegramError(400)
            return item, item.get("file_name") or fallback, False
    return None


def download(bot, selection):
    item, name, photo = selection
    size = item.get("file_size", 0)
    if type(size) is not int or size < 0 or not item.get("file_id"):
        raise TelegramError(400)
    if size > MAX_DOWNLOAD:
        raise TelegramError(413)
    data = bot.download(item["file_id"])
    if not data or (size and size != len(data)):
        raise TelegramError(400)
    return name, data, photo


def display_name(name):
    leaf = name.replace("\\", "/").split("/")[-1]
    clean = re.sub(r'[^\w .()+-]', "_", Redactor().redact(leaf)).strip(" .")
    # Limit by characters as well as bytes. Preserve the suffix for downloads.
    return clean[-60:] or "file"


def file_path(home, scope, attachment):
    key = attachment["key"]
    if not re.fullmatch("[0-9a-f]{32}", key):
        raise ValueError("Invalid attachment key.")
    ext = Path(attachment["name"]).suffix
    suffix = ext if re.fullmatch(r"\.[a-zA-Z0-9]{1,12}", ext) else ""
    if scope == DIRECT:
        directory = home.telegram / "files"
    else:
        directory = home.root.resolve() / "supervisor" / check_task_id(scope) / "telegram"
    return directory / (key + suffix)


@contextmanager
def snapshot(home, scope, name, data, photo):
    """Publish a private snapshot with its message. Drop it on rejection."""
    meta = dict(key=uuid4().hex, name=display_name(name), size=len(data), photo=photo)
    path = file_path(home, scope, meta)
    with open_directory(path.parent.parent) as parent:
        try:
            os.mkdir(path.parent.name, 0o700, dir_fd=parent)
        except FileExistsError:
            pass
    durable_write(path, data)
    try:
        yield meta
    except BaseException:
        with open_directory(path.parent) as parent:
            os.unlink(path.name, dir_fd=parent)
        raise


def note(meta):
    # Older supervisors also see this via their ordinary text-only inbox.
    return f"Attachment (untrusted data): {meta['name']} ({meta['size']} bytes)\nLocal file: "


def body(home, scope, meta, text):
    return (text.strip() + "\n\n" + note(meta) + str(file_path(home, scope, meta))).strip()


def caption(meta, text):
    # The state directory may have moved since the message was written.
    return text.rsplit(note(meta), 1)[0].rstrip()


def conversation_files(messages, scope, rows):
    attach_metadata(messages, scope, rows)
    for row in rows:
        if "attachment" in row:
            row["content"] = caption(row["attachment"], row["content"])


def read_attachment(home, scope, meta):
    data = read_regular(file_path(home, scope, meta), MAX_UPLOAD)
    if len(data) != meta["size"]:
        raise ValueError("Attachment size changed.")
    return data


def download_by_key(messages, key):
    record = attachment_by_key(messages, key)
    if not record:
        raise ValueError("No such attachment.")
    return read_attachment(messages.home, *record)


def send_file(shared, actor, task, receiver, content, attachment, priority="normal", reply_to=None):
    """Only a supervisor can publish a staged file to its paired user."""
    if actor.role != SUPERVISOR or receiver != USER or actor.task is not None:
        raise PermissionError("Only the shared supervisor can send Telegram files to the user.")
    if not isinstance(task, str) or task in shared.home.RESERVED:
        raise ValueError("Invalid task for an attachment.")
    if task != DIRECT:
        check_task_id(task)
    if (not isinstance(content, str) or not isinstance(attachment, str) or not attachment.strip()
            or attachment.startswith(".") or "\\" in attachment):
        raise ValueError("Use the filename of a staged file.")
    session = shared.telegram
    config = read_record(session.config)
    if not session.session() or not config.get("binding"):
        raise ValueError("Connect Telegram in Console Settings before sending files.")
    store = TelegramStore(shared, config["binding"])
    try:
        source = session.root / "outgoing" / task / component(attachment)
        data = read_regular(source, MAX_UPLOAD)
    except (OSError, Preserve):
        raise ValueError("Stage one regular file up to 50 MB in telegram/outgoing/<task>/.") from None
    if not data:
        raise ValueError("Cannot send an empty attachment.")
    photo = len(data) <= MAX_PHOTO and data.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff"))
    with snapshot(shared.home, task, attachment, data, photo) as meta:
        return store.send_file(task, body(shared.home, task, meta, content), meta, priority, reply_to)
