"""Storage policy, path validation and leases shared by managed producers."""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import stat
import uuid
import time
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any, Iterator, Optional

from .home import Home

DAY = 86400
MAX_METADATA = 1024 * 1024
MAX_FILES = 16384
MAX_CHECKOUT_PATHS = 262144
MAX_BYTES = 512 * 1024 * 1024


class Preserve(RuntimeError):
    """A safety check could not establish that the data can be removed."""


class Busy(Preserve):
    """A potentially eligible candidate is in use and can be retried."""


def component(name: str) -> str:
    if (name in ("", ".", "..") or "/" in name or len(os.fsencode(name)) > 255
            or any(ord(char) < 32 or ord(char) == 127 for char in name)):
        raise Preserve("invalid managed path component")
    return name


def checked(path: Path, *, missing: bool = False) -> None:
    """Reject symlinks or traversal at any level, including above the application root."""
    if not path.is_absolute() or ".." in path.parts:
        raise Preserve("unsafe managed path")
    for parent in reversed((path, *path.parents)):
        try:
            info = parent.lstat()
        except FileNotFoundError:
            if missing:
                return
            raise
        if stat.S_ISLNK(info.st_mode):
            raise Preserve("symbolic link in managed path")
        if parent != path and not stat.S_ISDIR(info.st_mode):
            raise Preserve("non-directory managed parent")


def validate_roots(home: Home) -> None:
    roots = [path for _, path in home.roots()]
    for index, path in enumerate(roots):
        checked(path, missing=True)
        if any(path == other or path in other.parents or other in path.parents
               for other in roots[:index]):
            raise Preserve("overlapping XDG application roots")


def read_regular(path: Path, maximum: int = MAX_METADATA, *, anchors: bool = True) -> bytes:
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    if anchors:
        with open_directory(path.parent) as parent:
            fd = os.open(path.name, flags, dir_fd=parent)
    else:
        fd = os.open(path, flags)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > maximum:
            raise Preserve("unexpected or oversized managed file")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = stream.read(maximum + 1)
        if len(data) > maximum:
            raise Preserve("managed file exceeds the read budget")
    finally:
        os.close(fd)
    return data


def json_record(value: Any) -> bytes:
    return (json.dumps(value, sort_keys=True, allow_nan=False) + "\n").encode()


def durable_json(path: Path, value: Any) -> None:
    data = json_record(value)
    if len(data) > MAX_METADATA:
        raise Preserve("managed metadata exceeds the write budget")
    durable_write(path, data)


def durable_write(path: Path, data: bytes) -> None:
    """Publish a file durably without following a replacement parent directory."""
    with open_directory(path.parent) as parent:
        scratch = ".storage-" + uuid.uuid4().hex
        fd = os.open(scratch, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(scratch, path.name, src_dir_fd=parent, dst_dir_fd=parent)
            os.fsync(parent)
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(scratch, dir_fd=parent)


@dataclass(frozen=True)
class Policy:
    cache_days: int = 7
    worktree_days: int = 30
    clone_days: int = 60
    archive_days: int = 180
    cache_bytes: Optional[int] = None
    automatic: bool = True

    @classmethod
    def load(cls, home: Home) -> "Policy":
        validate_roots(home)
        path = home.config / "maintenance.json"
        try:
            raw = json.loads(read_regular(path))
        except FileNotFoundError:
            return cls()
        if not isinstance(raw, dict) or set(raw) - {item.name for item in fields(cls)}:
            raise Preserve("invalid maintenance configuration keys")
        policy = cls(**raw)
        for name in ("cache_days", "worktree_days", "clone_days", "archive_days"):
            value = getattr(policy, name)
            if type(value) is not int or not 1 <= value <= 36500:
                raise Preserve("maintenance %s must be an integer from 1 to 36500" % name)
        if policy.archive_days <= policy.cache_days:
            raise Preserve("archive_days must be greater than cache_days")
        if policy.cache_bytes is not None and (type(policy.cache_bytes) is not int
                                               or policy.cache_bytes < 0):
            raise Preserve("cache_bytes must be a nonnegative integer or null")
        if type(policy.automatic) is not bool:
            raise Preserve("automatic must be true or false")
        return policy


def storage_state(home: Home) -> Path:
    return home.root / "maintenance"


@contextlib.contextmanager
def lease(home: Home, resource: str, *, exclusive: bool = False,
          blocking: bool = True) -> Iterator[None]:
    """Lock an identity outside the managed payload, including across replacement."""
    root = home.root.resolve() / storage_state(home).name / "leases"
    checked(root, missing=True)
    root.mkdir(parents=True, exist_ok=True)
    checked(root)
    path = root / hashlib.sha256(os.fsencode(resource)).hexdigest()
    fd = os.open(path, os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise Preserve("invalid storage lease")
        operation = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        try:
            fcntl.flock(fd, operation if blocking else operation | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise Busy("managed resource has an active lease") from error
        yield
    finally:
        os.close(fd)


def bounded_command(argv: list, *, timeout: float = 5, limit: int = 2 * 1024 * 1024,
                    env: Optional[dict] = None) -> tuple:
    """Capture bounded output and terminate the subprocess group on timeout or overflow."""
    import selectors
    import signal
    import subprocess
    import time

    finish = time.monotonic() + timeout
    with subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          stdin=subprocess.DEVNULL, env=env, start_new_session=True) as process:
        with selectors.DefaultSelector() as selector:
            output = {process.stdout: bytearray(), process.stderr: bytearray()}
            for stream in output:
                selector.register(stream, selectors.EVENT_READ)
            try:
                while selector.get_map():
                    remaining = finish - time.monotonic()
                    if remaining <= 0:
                        raise Preserve("storage probe timed out")
                    for key, _ in selector.select(remaining):
                        data = os.read(key.fd, 65536)
                        if not data:
                            selector.unregister(key.fileobj)
                            continue
                        output[key.fileobj].extend(data)
                        if sum(map(len, output.values())) > limit:
                            raise Preserve("storage probe output exceeded its budget")
                code = process.wait(timeout=max(0, finish - time.monotonic()))
                return code, bytes(output[process.stdout]), bytes(output[process.stderr])
            except (Preserve, subprocess.TimeoutExpired):
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                raise Preserve("storage probe exceeded its time or output budget")


def require_unused(path: Path) -> None:
    """Inspect observable local open paths. Unavailable or uncertain probes preserve."""
    import shutil

    binary = shutil.which("lsof")
    if binary:
        args = [binary, "-nP", "-Fp"]
        args += ["+D", str(path)] if path.is_dir() else ["--", str(path)]
        code, out, err = bounded_command(args, limit=65536)
        if any(line.startswith(b"p") and line[1:].isdigit() for line in out.splitlines()):
            raise Busy("managed path is open in a process")
        if code != 1 or out or err:
            raise Preserve("process-use probe did not establish that the path is idle")
    elif Path("/proc/self/fd").is_dir():
        _require_unused_proc(path)
    else:
        raise Preserve("process-use probe is unavailable")


def _require_unused_proc(path: Path, proc_root: Path = Path("/proc")) -> None:
    """Check same-user Linux processes when lsof is unavailable."""
    import time

    deadline = time.monotonic() + 3
    budget = 32768
    target = str(path)

    def consume() -> None:
        nonlocal budget
        budget -= 1
        if budget <= 0 or time.monotonic() >= deadline:
            raise Preserve("process inspection exceeded its budget")

    def check(name: str) -> None:
        name = name.removesuffix(" (deleted)")
        if name == target or name.startswith(target + "/"):
            raise Busy("managed path is open in a process")

    with os.scandir(proc_root) as processes:
        for process in processes:
            consume()
            if not process.name.isdecimal():
                continue
            proc = Path(process.path)
            try:
                if proc.stat().st_uid != os.geteuid():
                    continue
                for name in ("cwd", "root", "exe"):
                    check(os.readlink(proc / name))
                with os.scandir(proc / "fd") as descriptors:
                    for descriptor in descriptors:
                        consume()
                        with contextlib.suppress(FileNotFoundError):
                            check(os.readlink(descriptor.path))
                with (proc / "maps").open() as mappings:
                    for line in mappings:
                        consume()
                        parts = line.split(maxsplit=5)
                        if len(parts) == 6:
                            check(parts[5].rstrip("\n"))
            except FileNotFoundError:
                # Processes disappear during a probe. A still-existing process
                # with an inaccessible path does not establish idleness.
                if proc.exists() and proc.stat().st_uid == os.geteuid():
                    status = (proc / "stat").read_text()
                    if status.rsplit(")", 1)[-1].split()[0] not in ("Z", "X"):
                        raise Preserve("process-use probe lost a live process path")


@contextlib.contextmanager
def open_directory(path: Path) -> Iterator[int]:
    """Open an absolute directory one component at a time without following links."""
    if not path.is_absolute() or ".." in path.parts:
        raise Preserve("unsafe managed directory")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(path.anchor, flags)
    try:
        for part in path.parts[1:]:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def remove_empty_worktree_dir(home: Home, task_id: str) -> None:
    """Retire only the empty task directory. Sibling checkouts and files stay."""
    with contextlib.suppress(OSError, Preserve), open_directory(home.data / "worktrees") as parent:
        os.rmdir(component(task_id), dir_fd=parent)


def unlink_regular(path: Path, expected: os.stat_result) -> None:
    """Unlink from a validated directory descriptor after checking file identity."""
    with open_directory(path.parent) as parent:
        current = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        fields = ("st_dev", "st_ino", "st_mode", "st_nlink", "st_size", "st_mtime_ns", "st_ctime_ns")
        if any(getattr(current, field) != getattr(expected, field) for field in fields):
            raise Preserve("managed file changed before removal")
        os.unlink(path.name, dir_fd=parent)
        os.fsync(parent)


@dataclass
class Inventory:
    paths: int = 0
    bytes: int = 0
    allocated: int = 0
    fingerprint: bytes = b""


def tree_files(root: Path, inventory: Inventory, *, directories: bool = False,
               discard_checkout: bool = False) -> Iterator[Path]:
    """Walk without following links or crossing devices, with a bounded stack and count."""
    checked(root)
    device = root.lstat().st_dev
    if root.is_mount() or device != root.parent.lstat().st_dev:
        raise Preserve("candidate crosses a filesystem")
    # A user-confirmed checkout discard only unlinks entries. Build trees can
    # include large outputs, hard links and virtualenv symlinks. Keep the
    # original limits for automatic maintenance and private Git metadata.
    fingerprint = hashlib.sha256()
    limit = MAX_CHECKOUT_PATHS if discard_checkout else MAX_FILES
    deadline = time.monotonic() + 2

    def walk(path: Path, depth: int) -> Iterator[Path]:
        if depth > 32:
            raise Preserve("candidate nesting exceeds inspection budget")
        with os.scandir(path) as entries:
            for entry in entries:
                inventory.paths += 1
                if inventory.paths > limit or time.monotonic() >= deadline:
                    raise Preserve("candidate traversal exceeds inspection budget")
                if discard_checkout and depth and entry.name.lower() == ".git":
                    raise Preserve("checkout contains a nested Git repository")
                info = entry.stat(follow_symlinks=False)
                child = Path(entry.path)
                if info.st_dev != device:
                    raise Preserve("candidate crosses a filesystem")
                if discard_checkout:
                    # Git status collapses ignored directories. Detect even a
                    # same-size replacement inside them during the remote check.
                    fingerprint.update(repr((entry.path, info.st_ino, info.st_mode, info.st_size,
                                             info.st_mtime_ns, info.st_ctime_ns)).encode())
                if stat.S_ISDIR(info.st_mode):
                    if directories:
                        yield child
                    yield from walk(child, depth + 1)
                elif discard_checkout and stat.S_ISLNK(info.st_mode):
                    yield child
                elif stat.S_ISREG(info.st_mode) and (info.st_nlink == 1 or discard_checkout):
                    inventory.bytes += info.st_size
                    inventory.allocated += info.st_blocks * 512
                    if inventory.bytes > MAX_BYTES and not discard_checkout:
                        raise Preserve("candidate byte size exceeds inspection budget")
                    yield child
                else:
                    raise Preserve("candidate contains a link or special file")
    if not root.is_dir():
        raise Preserve("candidate is not a directory")
    yield from walk(root, 0)
    if discard_checkout:
        inventory.fingerprint = fingerprint.digest()
