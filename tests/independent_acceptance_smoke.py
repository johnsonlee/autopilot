"""Exercise real CLI dispatch and acceptance as an ordinary user."""
import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import subprocess
import tempfile


def isolated(directory, environ=None):
    """``(environment, tmux socket)`` of a smoke run: a tmux server of its own.

    tmux prefers the server named by TMUX, the one of the terminal the test was started
    from, to the one TMUX_TMPDIR would give it.  So TMUX is taken out of every command's
    environment, and the socket the commands then use is returned for the cleanup to name.
    """
    env = dict(os.environ if environ is None else environ)
    for name in ("TMUX", "TMUX_PANE"):
        env.pop(name, None)
    for name in ("STATE", "CONFIG", "CACHE", "DATA"):
        env["XDG_" + name + "_HOME"] = str(directory / name)
    env["TMUX_TMPDIR"] = str(directory)
    return env, directory / ("tmux-%d" % os.getuid()) / "default"


@contextmanager
def isolated_supervisor(env):
    """Stand in for the watchdog so CLI tests never start a real agent or orphan a daemon."""
    root = Path(env["XDG_STATE_HOME"]) / "autopilot" / "shared-supervisor"
    root.mkdir(parents=True, exist_ok=True)
    stub = root / "codex"
    stub.write_text("#!/bin/sh\nexit 1\n")
    stub.chmod(0o755)
    env["PATH"] = str(root) + os.pathsep + env["PATH"]
    with (root / "watchdog.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def cleanup(env, socket):
    """End the test's own server, by its socket: never the one a variable would select."""
    subprocess.run(["tmux", "-S", str(socket), "kill-server"], env=env, capture_output=True)


def smoke(directory, ap):
    env, socket = isolated(directory)
    with isolated_supervisor(env):
        run_smoke(directory, ap, env, socket)


def run_smoke(directory, ap, env, socket):

    def command(*args, expect=0):
        result = subprocess.run([str(ap), "--json", *args], cwd=directory, env=env,
                                text=True, capture_output=True)
        assert result.returncode == expect, (args, result.stdout, result.stderr)
        return json.loads(result.stdout)

    def start(task, *options):
        command("task", "new", "--id", task, "--title", "Decision brief", "--agent", "codex")
        command("prompt", task, "--goal", "Deliver a decision with ownership", "--accept",
                "Reader can identify the decision and the owner", *options)
        command("launch", task, "--force", "--ready-timeout", "1", "--", "/bin/cat")
        command("dispatch", task, "--no-guard")
        assert task in command("supervisor", "status")["tasks"]

    task = "checked"
    try:
        start("ordinary")
        command("stop", "ordinary", "--outcome", "partial")
        product = directory / "decision.txt"
        original = "Approve release; owner Jo; deadline Friday."
        start(task, "--artifact", str(product), "--check", "grep -Fx '" + original + "'")
        product.write_text(original)
        fake = directory / "review.json"
        evidence = directory / "evidence.txt"
        evidence.write_text("nonempty")
        review = dict(task=task, round=1, verdict="exceeds", minimum="File exists", evidence=str(evidence))
        fake.write_text(json.dumps(review))
        for args in (("round", task, "achieved"), ("stop", task, "--outcome", "achieved")):
            command(*args, "--quality-review", str(fake), expect=2)
        product.write_text("File exists")
        for args in (("round", task, "achieved"), ("stop", task, "--outcome", "achieved")):
            command(*args, expect=2)
        product.write_text(original)
        command("round", task, "achieved")
        product.write_text(original + "\nLater edit")
        command("stop", task, "--outcome", "achieved", expect=2)
        product.write_text(original)
        command("stop", task, "--outcome", "achieved")
        print("PASS plain dispatch, self-approval refused, lower floor refused, stale result refused, verified closure")
    finally:
        cleanup(env, socket)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--ap", type=Path, default=Path(__file__).resolve().parents[1] /
                        "skills/autopilot/bin/autopilot")
    with tempfile.TemporaryDirectory() as directory:
        smoke(Path(directory), parser.parse_args().ap.resolve())
