---
id: exit-status
title: Report an exit status from the tool result
kind: tip
audience: inner
tags: [always]
agents: [claude]
since: 0.2.0
evidence: [h1-fizzbuzz, h2-gcd]
applies: [Ee]xit(s|ed)? (code |status )?0|[Ee]xit (code|status)
detect: didn.t capture|did not capture|doesn.t show the exit|does not show the exit|treating that as exit|assum(e|ed|ing) (it |that |an? )?exit
---
When an acceptance criterion names an exit status, report it as a fact. The shell tool reports a failing command as an error together with its exit code, so a result without an error is exit status 0. Write the status in one line next to the command it belongs to, for example "`python3 -m unittest` exited 0 (the tool reported no error)". Do not append `; echo $?` to find out: that is a shell variable and stops for approval.
