"""Small, resumable directory pages on Linux and macOS."""
from __future__ import annotations

import ctypes
import os
import struct
import sys
from pathlib import Path

from .storage import Preserve, open_directory

PAGE = 4096


def directory_page(path: Path, offset: int, identity: tuple) -> tuple:
    """Return a bounded page and its opaque filesystem offset for the next open."""
    with open_directory(path) as fd:
        info = os.fstat(fd)
        if (info.st_dev, info.st_ino, info.st_mtime_ns) != identity:
            raise Preserve("directory changed during discovery")
        os.lseek(fd, offset, os.SEEK_SET)
        libc = ctypes.CDLL(None, use_errno=True)
        buffer = ctypes.create_string_buffer(PAGE)
        if sys.platform == "darwin":
            call = getattr(libc, "__getdirentries64", None)
            if call is None:
                raise Preserve("resumable directory listing is unavailable")
            call.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t,
                             ctypes.POINTER(ctypes.c_longlong)]
            call.restype = ctypes.c_ssize_t
            length = call(fd, buffer, PAGE, ctypes.byref(ctypes.c_longlong()))
            name_at = 21
        elif sys.platform.startswith("linux") and hasattr(libc, "getdents64"):
            call = libc.getdents64
            call.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t]
            call.restype = ctypes.c_ssize_t
            length = call(fd, buffer, PAGE)
            name_at = 19
        else:
            raise Preserve("resumable directory listing is unavailable")
        if length < 0:
            raise OSError(ctypes.get_errno(), "could not read directory page")
        after = os.fstat(fd)
        if (after.st_dev, after.st_ino, after.st_mtime_ns) != identity:
            raise Preserve("directory changed during discovery")
        result = []
        view = buffer.raw[:length]
        at = 0
        while at < length:
            size, = struct.unpack_from("=H", view, at + 16)
            if size <= name_at or at + size > length:
                raise Preserve("invalid directory page")
            name = os.fsdecode(view[at + name_at:at + size].split(b"\0", 1)[0])
            if name not in (".", ".."):
                result.append(name)
            at += size
        return result, os.lseek(fd, 0, os.SEEK_CUR), length == 0
