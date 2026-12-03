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
- Global instructions and global skills: with `--dangerously-bypass-approvals-and-sandbox` there is no sandbox, so the session reads them with no extra option. Codex keeps the instructions in its home directory, which `CODEX_HOME` moves, and user skills in a separate directory under the user's home (its documentation names both; look them up at launch). Its `--add-dir` makes a directory writable, which reading does not need. Not verified: whether the `--approve-for-me` sandbox lets the session read them; check on the first task that uses it and record the result here.
- No `--working` pattern yet: what Codex shows while it works is not recorded here. Note it on the next task and add it to the launch line; until then a quoted dialog in the last 8 lines above a status that does not change between two looks can still wake you, and `AP send` types nothing by default: it cannot tell a finished turn from a silent tool call, so pass it `--working "<what you see while Codex works>"`, or `--now` when the guidance must not wait.
- Review checkpoints (`AP prompt --checkpoint`) have not been run under Codex: how long it lets one command run, and what it shows when a goal stalls while the agent waits, are not recorded here. Note both on the first task that uses a checkpoint.
- Verified up to the ready prompt and the `/goal` hand-off with `--approve-for-me`; a failed goal shows `Goal stalled`.
