---
id: launch-codex
title: Launch recipe for Codex
kind: tip
audience: outer
tags: [launch]
agents: [codex]
since: 0.1.0
evidence: [vd-codex]
---
Launch Codex with `AP launch <task> --goal-command /goal --attention "Update available|Trust this folder\?|Would you like to|Goal stalled" -- codex --model <model> -c model_reasoning_effort=<effort> --dangerously-bypass-approvals-and-sandbox --disable multi_agent`.

- `--dangerously-bypass-approvals-and-sandbox` is the default for inner agents; `--approve-for-me` is the conservative alternative (automatic review inside the workspace-write sandbox).
- `--disable multi_agent` is what enforces no subagents; drop it only when the user allowed them.
- Start-up dialogs: an update notice (`AP choose <task> "Skip\s*$"`) and, in a new folder, a trust prompt (`AP choose <task> "Trust and continue"`).
- Verified up to the ready prompt and the `/goal` hand-off with `--approve-for-me`; a failed goal shows `Goal stalled`.
