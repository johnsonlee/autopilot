"""Bounded, opt-in observations below the worker's task directory."""
from __future__ import annotations

import hashlib
import os
import re
import stat

from .storage import MAX_METADATA, Preserve, component, open_directory, read_regular

PROBE_KINDS = ("file", "directory", "verified")
WAIT_REASONS = {"resources": "system resources", "build": "build",
                "external": "external service", "dependency": "dependency"}


def validate_probes(outputs):
    """Paths may be registered before creation. Check every access separately."""
    if not isinstance(outputs, list) or len(outputs) > 8:
        raise ValueError("supply a list of at most eight outputs")
    seen = set()
    for output in outputs:
        if (not isinstance(output, dict) or set(output) != {"path", "kind"}
                or output["kind"] not in PROBE_KINDS):
            raise ValueError("each output needs a path and kind file, directory or verified")
        path = output["path"]
        if (not isinstance(path, str) or len(path.encode()) > 1024
                or path.count("/") >= 16 or path in seen):
            raise ValueError("use unique task-relative paths of at most 1024 bytes and 16 components")
        if path.casefold() == "journal.md":
            raise ValueError("the task journal cannot be registered as output")
        try:
            for part in path.split("/"):
                component(part)
        except Preserve:
            raise ValueError("use a relative path below the task directory") from None
        seen.add(path)


def _regular(info):
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size > 0


def revision(path):
    with open_directory(path.parent) as parent:
        info = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
    if not _regular(info):
        raise Preserve("unavailable output")
    # Large deliverables get a size signal. A touch is never progress.
    if info.st_size > MAX_METADATA:
        return str(info.st_size)
    return hashlib.sha256(read_regular(path)).hexdigest()


def _files(path):
    count = 0
    with open_directory(path) as directory, os.scandir(directory) as entries:
        for index, entry in enumerate(entries):
            if index >= 1024:
                raise Preserve("output directory exceeds the scan budget")
            if _regular(entry.stat(follow_symlinks=False)):
                count += 1
    return count


def _verified(path):
    # One complete record per unique ID. Retries may append new timings or
    # other details for the same ID. Ignore partial writes until the newline.
    data = read_regular(path)
    complete = data[:data.rfind(b"\n") + 1]
    return len(set(re.findall(rb"(?m)^verified[ \t]+(\S+)", complete)))


def observations(task, outputs, previous):
    """Return high-water marks and public counts. Never publish paths or IDs."""
    validate_probes(outputs)
    history, current = dict(previous), {}
    counts = dict(verified=0, files=0, unavailable=0)
    advanced = False
    for output in outputs:
        kind, path = output["kind"], output["path"]
        key = hashlib.sha256((kind + "/" + path).encode()).hexdigest()
        # The first observation is a baseline, even when registering an
        # existing output. Changing paths cannot keep a stalled worker green.
        prior = history.pop(key, None)
        baseline = [] if kind == "file" else 0
        current[key] = prior if prior is not None else baseline
        try:
            probe = {"verified": _verified, "directory": _files, "file": revision}[kind]
            value = probe(task.work_dir / path)
        except (OSError, Preserve):
            counts["unavailable"] += 1
            continue
        if kind == "file":
            counts["files"] += 1
            recent = current[key]
            current[key] = recent if value in recent else recent[-7:] + [value]
        else:
            counts["verified" if kind == "verified" else "files"] += value
            current[key] = max(value, current[key])
        if prior is not None and current[key] != prior:
            advanced = True

    # Retain a bounded history across removals and re-registration.
    retained = dict(list(history.items())[-(32 - len(current)):])
    return {**retained, **current}, counts, advanced
