# Checking the delivery

The supervisor owns the check. Use an existing project check where possible. For a
file deliverable, add the check and its target to the ordinary prompt. For example,
to verify that a generated manifest contains the exact required release entry:

```sh
AP prompt TASK --goal-file goal.md --accept-file criteria.txt \
  --artifact manifest.txt --check 'grep -Fx "release=2027.1"'
AP dispatch TASK
AP round TASK achieved
AP stop TASK --outcome achieved
```

Choose a check that exercises the actual claim, including the difference from the
user's minimum. Record the rationale, direct user evidence or benchmark in the brief.
A grep check can verify an exact manifest entry; it cannot establish usability.
For richer behavior, reuse a task-specific test such as
`--check 'python3 tests/check_export.py {artifact}'`. Quote the whole command.
The executable and an interpreter's script (the argument right after `python3`, `node`,
`sh` and the like) resolve when composing the prompt. Every other argument is passed as
written, so `grep -Fx README.md` looks for that line even where a file of that name
exists; write `{file:PATH}` for any other file the check reads. The CLI records the arguments,
hashes of referenced executables and files, the target, and the acceptance criteria.
It invokes the command without a shell. Trusted checks read artifact bytes from
stdin or use the separate argument `{artifact}` for a temporary copy of the file.

At each achieved transition the same command runs on a blank control (expected exit
1) and on the exact delivery (expected exit 0). The CLI records its output and the
delivery digest. A changed delivery after round acceptance needs a new reviewed
round. For PR tasks GitHub must confirm the merge and the CLI reads the registered
artifact from its local Git repository at the actual merge commit. Fetch that commit
before closure. For multiple files use a reproducible deliverable bundle or an
existing artifact that the test can exercise in full.

Plain prompts can be dispatched immediately. The supervisor supplies the check before
dispatch for rounds it intends to mark achieved. A prose-only round can finish as
partial and use a checked follow-up. Legacy protected reviews continue to work for
rounds dispatched under the old mechanism. Current rounds require no service, system
configuration or review JSON. The check's coverage determines the strength of the
claim; local records and the CLI remain writable by the local account.

## Decision evidence

For every decision, including a request for authority, show the following in the same
message. Keep routine decisions brief.

- Name the criterion, its source and the scope it governs.
- Compare the observed result with that criterion. Cite a checkable source such as a
  revision, test log or measured baseline and candidate. Include contrary evidence.
- State what passes, fails or remains unknown, the impact, your recommendation and the
  next action. Obtain missing evidence and fix in-scope failures without waiting for
  the user. Keep working on independent steps while a real dependency is outstanding.

Distinguish readiness for review, technical readiness to merge and authority to merge.
For example, if CI verifies correctness but the brief also requires latency at or below
the baseline, report both results. A passing suite and missing latency data call for
running the comparison. A result of 120 ms against a 100 ms limit calls for investigation
and revalidation. Neither warrants asking the user to certify readiness. Once the
requirements hold, show the evidence and request only any outstanding authorization.
For an earlier choice only the user can make, explain the feasible options, tradeoffs,
recommendation and what the decision would unblock. Surface it promptly.
