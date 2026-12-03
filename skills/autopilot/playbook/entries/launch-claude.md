---
id: launch-claude
title: Launch recipe for Claude Code
kind: tip
audience: outer
tags: [launch]
agents: [claude]
since: 0.1.0
evidence: [va-textstats, vb-slugify, vc-roman, p1-dev-lint, p2-actions-node24, p3-prt-cause]
---
Launch Claude Code with `AP launch <task> --goal-command /goal --goal-limit 4000 --attention "Do you want to proceed\?|Yes, I trust this folder|Yes, add it" --working "esc to interrupt" --unset CLAUDECODE --unset CLAUDE_CODE_CHILD_SESSION --unset CLAUDE_CODE_CHILD_NOTES_DIR --unset CLAUDE_CODE_SESSION_ID --unset CLAUDE_CODE_SESSION_ATTENDED --unset CLAUDE_CODE_MESSAGING_SOCKET --unset CLAUDE_CODE_MESSAGING_TOKEN --unset CLAUDE_CODE_ENTRYPOINT --unset CLAUDE_CODE_EXECPATH --unset CLAUDE_PID --unset CLAUDE_EFFORT --unset AI_AGENT -- claude --model <model> --effort <effort> --dangerously-skip-permissions --disallowedTools "Agent"`. When the task has worktrees, add `--add-dir <work_dir>` (printed by `task new` and `status`): the session then runs in a worktree, and without it the goal file and the journal in the task directory cannot be read. When the user's settings block reads outside the working directory, also add `--add-dir <the skill directory>` (the `skill` path printed by `AP version`, not `origin`): the prompt's own commands (`pr status`, `pr body`) name the executable there, `<skill>/bin/autopilot`, whether the skill runs from an installed copy or from a clone, and each run of them otherwise stops for approval. Always add `--add-dir <the user's configuration directory>` as well, whatever the task: it holds the user's global instructions, the files they point to and the personal skills. Find it at launch and never copy it from a note: it is the value of `CLAUDE_CONFIG_DIR` when that variable is set (`env`), otherwise the default Claude Code's documentation gives for that variable, which is also the directory of the user-level instructions file your own Claude Code session loaded. Claude Code loads the instructions file itself, but a session whose reads are confined to its working directories cannot open a file the instructions point to (a conventions file beside them) or a skill's own files without it.

- `--dangerously-skip-permissions` is the default for inner agents; `--permission-mode auto` is the conservative alternative (automatic review).
- `--disallowedTools "Agent"` is what enforces no subagents; drop it only when the user allowed them. The autopilot skill is not denied: the inner agent may supervise inner agents of its own.
- The `--unset` list matters: with those variables inherited, the inner Claude behaves as a child of your session and its dialogs ignore every key.
- A new folder shows a trust dialog first: `AP choose <task> "Yes, I trust this folder"` when the folder is the user's own.
- An unfamiliar `--add-dir` directory shows its own dialog after that, the user's configuration directory included: `AP choose <task> "Yes, add it"` (it is the user's own), once per dialog until the ready prompt shows. Answer every dialog before `AP dispatch`, or the goal is typed into the dialog and `dispatch` reports `submitted: False`.
- Approval prompts read `Do you want to proceed?` (answer with `AP choose <task> "1\. Yes"`); they still appear in bypass mode when the user's settings block reads outside the working directory and a command cannot be analysed.
- While it works the footer shows `esc to interrupt`: that is the `--working` pattern, so dialog text it displays above that footer (a diff or a file that quotes `Yes, I trust this folder`) does not wake you. A finished goal prints `Goal achieved`. Keep that line out of `--attention`: it stays on screen into the next round, where it would wake you for nothing. `watch` reports the finished goal as `quiet` a few seconds later.
