"""EXPERIMENT, never merged: does the workflow's own token approve held runs?"""
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, "skills/autopilot/lib")
from autopilot.release import Releaser  # noqa: E402
from autopilot.runner import Runner  # noqa: E402
from autopilot.skill import Skill  # noqa: E402

branch = sys.argv[1]
releaser = Releaser(Skill(Path("skills/autopilot")), Runner(), time.time, time.sleep, "main")


def runs():
    listed = subprocess.run(
        ["gh", "api", "repos/{owner}/{repo}/actions/runs?branch=%s" % branch, "--jq",
         '.workflow_runs[] | "\\(.id) \\(.name) \\(.event) \\(.status) \\(.conclusion)"'],
        capture_output=True, text=True)
    return listed.stdout.strip() or listed.stderr.strip() or "(no runs)"


approved = []
for attempt in range(9):
    time.sleep(10)
    print("--- %ds: runs on %s\n%s" % ((attempt + 1) * 10, branch, runs()), flush=True)
    now = releaser.unblock(branch)
    print("unblock approved: %s" % (now or "nothing"), flush=True)
    approved += now
held = [line for line in runs().splitlines() if "action_required" in line]
print("=== approved in total: %s" % (approved or "nothing"))
print("=== still held at the end: %s" % (held or "nothing"))
for run in {line.split()[0] for line in held}:
    refusal = subprocess.run(["gh", "api", "-X", "POST", "repos/{owner}/{repo}/actions/runs/%s/approve" % run],
                             capture_output=True, text=True)
    print("=== direct approve of %s: exit %d %s" % (run, refusal.returncode, refusal.stderr.strip()[:300]))
