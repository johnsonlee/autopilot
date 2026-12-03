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
Run one plain command per call from the working directory: no `cd <dir> &&` chains, no inline interpreter code (`python3 -c`, `node -e`, heredocs), no shell variables or substitutions (`$?`, `$(...)`), no redirection, no in-place editors (`sed -i`, `perl -i`). Put code in a script file and run the file; use the file tools to write and edit files; read the exit status from the tool result. Anything the shell parser cannot analyse stops for manual approval, in auto mode and even with permissions bypassed when the user's settings block reads outside the working directory.
