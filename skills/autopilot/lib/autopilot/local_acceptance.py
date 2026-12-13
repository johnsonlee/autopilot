"""Run the ordinary check selected before dispatch on the actual delivery."""
from __future__ import annotations

import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path

from .acceptance import digest, frozen_bar
from .runner import Runner


def prepare(command, artifact):
    if not command or not artifact:
        raise ValueError("--check and --artifact must be supplied together")
    argv = shlex.split(command)
    executable = shutil.which(argv[0]) if argv else None
    if not executable:
        raise ValueError("quality check executable not found")
    argv[0] = executable
    files = {}
    for i, arg in enumerate(argv):
        path = Path(arg)
        if path.is_file():
            argv[i] = str(path.resolve())
            files[argv[i]] = digest(path.read_bytes())
    return {"argv": argv, "files": files, "artifact": str(Path(artifact).resolve())}


def verify(task, floor, delivery):
    _, fingerprint = frozen_bar({"contract": floor})
    if task.data.get("quality_bars", {}).get(str(task.round)) != fingerprint:
        raise ValueError("quality bar differs from the dispatched brief")
    check = floor["check"]
    for name, expected in check["files"].items():
        if digest(Path(name).read_bytes()) != expected:
            raise ValueError("quality check changed since dispatch")
    path = Path(check["artifact"])
    if delivery:
        if not delivery.merge_commit:
            raise ValueError("GitHub did not return the merged revision")
        repo = Runner().run(["git", "-C", str(path.parent), "rev-parse", "--show-toplevel"], check=True).out.strip()
        spec = delivery.merge_commit + ":" + path.relative_to(repo).as_posix()
        result = subprocess.run(["git", "-C", repo, "show", spec], capture_output=True)
        if result.returncode:
            raise ValueError("artifact unavailable at the merged revision")
        data = result.stdout
    else:
        data = path.read_bytes()
    revision = {"sha256": digest(data)}
    if delivery:
        revision.update(pr=delivery.url, merge_commit=delivery.merge_commit)
    if task.data.get("reviewed_revisions", {}).get(str(task.round), revision) != revision:
        raise ValueError("delivery changed after the achieved round; verify the new revision in a new round")
    with tempfile.TemporaryDirectory() as directory:
        specimen = Path(directory) / path.name
        argv = [str(specimen) if arg == "{artifact}" else arg for arg in check["argv"]]
        # The same check must distinguish the actual delivery from a blank input.
        for content, control in ((b"", True), (data, False)):
            specimen.write_bytes(content)
            try:
                result = subprocess.run(argv, input=content, cwd=directory, capture_output=True, timeout=120)
            except subprocess.TimeoutExpired as error:
                raise ValueError("quality check timed out") from error
            if control and result.returncode != 1:
                raise ValueError("quality check must reject the empty control with exit 1")
            if not control and result.returncode != 0:
                raise ValueError("delivered artifact failed its pre-dispatch check")
    return revision, result.stdout.decode("utf-8", errors="replace")
