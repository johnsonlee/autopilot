"""Exercise real CLI dispatch and acceptance as an ordinary user."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile


def smoke(directory, ap):
    env = dict(os.environ)
    for name in ("STATE", "CONFIG", "CACHE", "DATA"):
        env["XDG_" + name + "_HOME"] = str(directory / name)
    env["TMUX_TMPDIR"] = str(directory)

    def command(*args, expect=0):
        result = subprocess.run([str(ap), "--json", *args], cwd=directory, env=env,
                                text=True, capture_output=True)
        assert result.returncode == expect, (args, result.stdout, result.stderr)
        return json.loads(result.stdout)

    def start(task, *options):
        command("task", "new", "--id", task, "--title", "Decision brief", "--agent", "codex")
        command("prompt", task, "--goal", "Deliver a decision with ownership", "--accept",
                "Reader can identify the decision and the owner", *options)
        command("launch", task, "--manual-supervisor", "--force", "--ready-timeout", "1", "--", "/bin/cat")
        command("dispatch", task, "--no-guard")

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
        subprocess.run(["tmux", "kill-server"], env=env, capture_output=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--ap", type=Path, default=Path(__file__).resolve().parents[1] /
                        "skills/autopilot/bin/autopilot")
    with tempfile.TemporaryDirectory() as directory:
        smoke(Path(directory), parser.parse_args().ap.resolve())
