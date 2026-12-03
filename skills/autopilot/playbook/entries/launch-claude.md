---
id: launch-claude
title: Launch recipe for Claude Code
kind: tip
audience: outer
tags: [launch]
agents: [claude]
since: 0.1.0
evidence: [va-textstats, vb-slugify, vc-roman]
---
Launch Claude Code with `AP launch <task> --goal-command /goal --goal-limit 4000 --attention "Do you want to proceed\?|Yes, I trust this folder" --unset CLAUDECODE --unset CLAUDE_CODE_CHILD_SESSION --unset CLAUDE_CODE_CHILD_NOTES_DIR --unset CLAUDE_CODE_SESSION_ID --unset CLAUDE_CODE_SESSION_ATTENDED --unset CLAUDE_CODE_MESSAGING_SOCKET --unset CLAUDE_CODE_MESSAGING_TOKEN --unset CLAUDE_CODE_ENTRYPOINT --unset CLAUDE_CODE_EXECPATH --unset CLAUDE_PID --unset CLAUDE_EFFORT --unset AI_AGENT -- claude --model <model> --effort <effort> --dangerously-skip-permissions --disallowedTools "Agent,Skill(autopilot)"`. When the task has worktrees, add `--add-dir <work_dir>` (printed by `task new` and `status`): the session then runs in a worktree, and without it the goal file and the journal in the task directory cannot be read.

- `--dangerously-skip-permissions` is the default for inner agents; `--permission-mode auto` is the conservative alternative (automatic review).
- `--disallowedTools` is what enforces no subagents (`Agent`) and no nesting (`Skill(autopilot)`); drop `Agent` only when the user allowed subagents.
- The `--unset` list matters: with those variables inherited, the inner Claude behaves as a child of your session and its dialogs ignore every key.
- A new folder shows a trust dialog first: `AP choose <task> "Yes, I trust this folder"` when the folder is the user's own.
- Approval prompts read `Do you want to proceed?` (answer with `AP choose <task> "1\. Yes"`); they still appear in bypass mode when the user's settings block reads outside the working directory and a command cannot be analysed.
- While it works the footer shows `esc to interrupt`; a finished goal prints `Goal achieved`. Keep that line out of `--attention`: it stays on screen into the next round, where it would wake you for nothing. `watch` reports the finished goal as `quiet` a few seconds later.
