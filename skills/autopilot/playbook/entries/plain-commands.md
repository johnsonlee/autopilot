---
id: plain-commands
title: Run only commands the permission checker can analyse
kind: tip
audience: inner
tags: [always]
agents: [claude]
since: 0.1.0
evidence: [g1-temperature, g2-palindrome]
applies: (Ran|Running) [0-9]+ shell commands?
detect: cannot analyze asks the person|manual approval required|requires approval
---
Run one plain command per call from the working directory: one program, the one that does the work itself, followed by arguments written as plain words of letters, digits and `/ . _ - : , @ + % =`, where quotes only keep spaces inside one such argument and `=` neither starts a word nor stands in the program's name. Whatever does not fit that goes one way: write a script file with the file tools, holding the code, the environment, the sequence of commands and any text a program needs (a message, a filter, a pattern), and run it as `python3 <script> <plain arguments>`; reuse a script Tips lists before writing one. Why: the permission checker lets a command through only when it can tell what will run without a shell interpreting it, and what it cannot tell stops for manual approval, in auto mode and even with permissions bypassed when the user's settings block reads outside the working directory; a form nobody has warned you about stops all the same. The plain words are deliberately fewer than the checker accepts, so when a command inside the rule still stops, or you had to move a form into a script, write one journal line naming the form and the checker's reason. Examples of what the rule leaves out, given as examples and not as the rule: `cd <dir> && <cmd>`, `NAME=value <cmd>` and `env NAME=value <cmd>`, `$(...)` and `$?`, backticks inside double quotes, `gh ... --jq "<filter>"`, `tmux ... -t =<name>`, redirection, a heredoc.
