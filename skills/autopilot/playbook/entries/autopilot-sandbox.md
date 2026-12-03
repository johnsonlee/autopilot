---
id: autopilot-sandbox
title: Run a checkout's own autopilot against a throwaway home
kind: script
audience: inner
tags: [changes-autopilot]
since: 0.7.0
evidence: [n12-cross-task-report, n13-devin-cli, n16-send-guard]
script: scripts/autopilot_sandbox.py
---
runs a checkout's own `autopilot` in a throwaway user home, for a task that changes autopilot and has to try what it changed: `--checkout <dir> --home <dir> -- <autopilot arguments>`, with `--set NAME=VALUE`, `--cwd <dir>` and `--save <file>` when needed. The script sets HOME and the four XDG variables to that directory, so the CLI runs its one layout there; the arguments reach the CLI as they are and the exit status is the CLI's. It refuses every root of the real home (autopilot's directory below each XDG base) and whatever holds one, and a home holding any symbolic link that leads out of it; that is a check made once, not a sandbox of the operating system: run it without arguments to read what it refuses and what it does not.

Its tag is `changes-autopilot`: a supervisor passes `prompt --tag changes-autopilot` for a task that changes autopilot's own code, and no other prompt carries the line.

It replaces the wrapper three tasks each wrote for themselves (`live_ap.py`, `ap_sandbox.py`, `run_ap.py`) after a command line that began with a variable assignment stopped for approval.
