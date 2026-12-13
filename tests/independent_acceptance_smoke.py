"""Run only on a disposable Linux CI runner, with root publishing and nobody supervising."""
import hashlib
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import tempfile


def sha(data):
    return hashlib.sha256(data).hexdigest()


def smoke(directory, operator):
    skill = directory / "skill"
    shutil.copytree(Path(__file__).resolve().parents[1] / "skills/autopilot", skill)
    directory.chmod(0o755)
    client = directory / "client"
    client.mkdir()
    nobody = pwd.getpwnam("nobody")
    os.chown(client, nobody.pw_uid, nobody.pw_gid)

    def command(*args, expect=0):
        result = subprocess.run(["runuser", "-u", "nobody", "--", "env", "HOME=" + str(client),
                                 str(skill / "bin/autopilot"), "--json", *args],
                                cwd=client, text=True, capture_output=True)
        assert result.returncode == expect, (args, result.stdout, result.stderr)
        return json.loads(result.stdout)

    shutil.copy(skill / "assets/acceptance/acceptance-verifier", operator)
    command("task", "new", "--id", "brief", "--agent", "codex", "--title", "Decision brief")
    command("prompt", "brief", "--goal", "Deliver the decision brief", "--accept", "Name the decision")
    state = client / ".local/state/autopilot"
    task_path = state / "supervisor/brief/task.json"
    identity = dict(task="brief", workspace=str(state), created=json.loads(task_path.read_text())["created"], round=1)
    records = operator / "decisions" / sha(json.dumps(identity, sort_keys=True).encode())
    records.mkdir(parents=True)
    product = directory / "decision.txt"
    decision = "Approve the release. Owner Jo. Deadline Friday."
    product.write_text(decision)
    floor = dict(minimum="Name the decision", comparison="Read the brief and identify the next action",
                 deliverable=str(product), sources=[dict(kind="user", reference="Original request",
                                                         observation="Name the decision")])
    frozen = records / "contract.json"
    frozen.write_text(json.dumps(dict(identity=identity, contract=floor)))
    command("launch", "brief", "--manual-supervisor", "--force", "--", "/bin/cat")
    command("dispatch", "brief", "--no-guard")
    assert subprocess.run(["runuser", "-u", "nobody", "--", "test", "-w", str(frozen)]).returncode == 1
    evidence = directory / "observation.txt"
    evidence.write_text("nonempty")
    review = dict(task="brief", round=1, minimum=floor["minimum"], verdict="exceeds",
                  observed="Decision, owner and deadline are explicit", exceeds_because="Reader can act immediately",
                  evidence=str(evidence))
    path = directory / "review.json"
    path.write_text(json.dumps(review))
    commands = [("round", "brief", "achieved"), ("stop", "brief", "--outcome", "achieved")]

    def reject_both(reason):
        for cmd in commands:
            assert reason in command(*cmd, "--quality-review", str(path), expect=2)["error"]
        assert json.loads(task_path.read_text())["status"] == "open"

    reject_both("refused")
    # The independent reviewer inspects the actual bytes against the registered comparison.
    inspected = product.read_bytes()
    assert all(term in inspected for term in (b"Approve the release", b"Owner Jo", b"Deadline Friday"))
    evidence.write_text(inspected.decode())
    receipt = dict(contract_sha256=sha(json.dumps(floor, sort_keys=True, separators=(",", ":")).encode()),
                   deliverable_sha256=sha(inspected), evidence_sha256=sha(evidence.read_bytes()),
                   **{field: review[field] for field in ("observed", "exceeds_because", "verdict")})
    (records / "receipt.json").write_text(json.dumps(receipt))
    product.write_text("Decision pending.")
    reject_both("different deliverable revision")
    product.write_bytes(inspected)
    path.write_text(json.dumps({**review, "minimum": "A file exists"}))
    reject_both("pre-dispatch quality bar")
    path.write_text(json.dumps(review))
    for cmd in commands:
        command(*cmd, "--quality-review", str(path))
    print("Rejected self-approval, stale revision and lowered floor at both gates; genuine delivery accepted.")


if __name__ == "__main__":
    if os.getenv("GITHUB_ACTIONS") != "true" or os.geteuid() != 0:
        raise SystemExit("Run on a disposable CI runner")
    operator = Path("/etc/autopilot")
    operator.mkdir()  # Never overwrite an existing operator configuration.
    try:
        with tempfile.TemporaryDirectory() as directory:
            smoke(Path(directory), operator)
    finally:
        shutil.rmtree(operator)
