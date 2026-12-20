"""Run the ordinary check selected before dispatch on the actual delivery."""
from __future__ import annotations

import re
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path

from .acceptance import digest, frozen_bar
from .runner import Runner


FILE = re.compile(r"\{file:(.+)\}\Z", re.S)
# Commands whose first argument, when it is a file, is the program they run.
INTERPRETER = re.compile(r"(?:python|pypy)[\d.]*|node|nodejs|deno|bun|ruby|perl|php|sh|bash|zsh|dash|ksh")


class RejectedArtifact(ValueError):
    """Exit 1 on the specimen after the control passed. Other failures are unscored."""

    def __init__(self, revision):
        super().__init__("delivered artifact failed its pre-dispatch check")
        self.revision = revision


def prepare(command, artifact):
    """Freeze the check: its arguments, and the hash of every file it is made of.

    Whether a word is a path cannot be told from a file of that name existing:
    ``grep -Fx README.md`` looks for a line.  So an argument is passed to the
    check exactly as written, except where its role is not in doubt:

    - the executable, found as the shell would find it;
    - the script of an interpreter, the argument right after it unless that
      is an option (``python3 tests/check_export.py {artifact}``);
    - a file declared as one, anywhere: ``{file:tests/expected.json}``.

    These are resolved from the directory the prompt is prepared in and
    hashed, a missing declared file is an error, and an argument that is the
    absolute path of a file is hashed and left as written.
    """
    if not command or not artifact:
        raise ValueError("--check and --artifact must be supplied together")
    argv = shlex.split(command)
    executable = shutil.which(argv[0]) if argv else None
    if not executable:
        raise ValueError("quality check executable not found")
    script = 1 if INTERPRETER.fullmatch(Path(argv[0]).name) else 0
    # absolute, since the check runs in another directory; not resolved, since the link
    # of a virtual environment is what makes its interpreter that environment's
    argv[0] = executable = str(Path(executable).absolute())
    files = {executable: digest(Path(executable).read_bytes())}
    for i, arg in enumerate(argv[1:], start=1):
        declared = FILE.match(arg)
        path = Path(declared.group(1) if declared else arg)
        if declared and not path.is_file():
            raise ValueError("quality check file not found: " + declared.group(1))
        if declared or (i == script and not arg.startswith("-") and path.is_file()):
            argv[i] = str(path.resolve())
        if Path(argv[i]).is_absolute() and path.is_file():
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
                if result.returncode == 1:
                    raise RejectedArtifact(revision)
                raise ValueError("quality check failed to score the artifact (exit %d)" % result.returncode)
    return revision, result.stdout.decode("utf-8", errors="replace")
