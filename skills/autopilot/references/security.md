# Security

## What is protected

- **Credentials**: tokens, API keys, passwords, private keys, JWTs, URLs with embedded logins.
- **PII**: what identifies a person: email addresses, phone numbers, names, home directories.

Everything autopilot stores passes through the redactor first: the ledger, evidence captures,
the report and the cross-task report, and the title and body of a lesson when it is recorded
([what that covers](compounding.md#writing-a-lesson)). `AP redact text < file` applies the
same rules to anything else. An archive (`supervisor/archive/`) holds exactly the bytes that were stored,
so what was redacted stays redacted; `analysis.json` files are yours and are archived as you
wrote them. Archiving deletes a raw file only after its archived copy was verified, and only
of closed tasks; what protects a write from a rollover, and what does not, is in
[report.md](report.md#the-archive).

A rendered report is one file that loads nothing: no external asset, no network request. Its
one inline script stores the reader's language and theme, two words, in the browser's
`localStorage` under `autopilot.report.prefs`, and sends nothing anywhere; nothing from the
task is stored there. On a `file:` origin a browser may share that key with every local page
(Chrome 158 was observed to):
[report.md](report.md#remembered-language-and-theme).

## What is not PII here

Opaque system identifiers: UUIDs, ADID, IDFA, member, account, user, device, session, order
and record ids. They mean nothing outside their system, and work such as test automation
cannot proceed without the complete value. They are never redacted and never truncated.

That is about doing a task: the ids go, complete, to the systems that need them. A lesson is
not such a system. It is carried into other tasks and may be published, and an id belongs to
one incident, so ids are still not written into a lesson, although no rule masks them there:
[Writing a lesson](compounding.md#writing-a-lesson).

Redaction applies to what autopilot stores, never to what flows to the inner agent: prompts,
`AP send` text, a checkpoint review (a file in the task directory, kept as you wrote it) and
the commands the inner agent runs are passed through unmodified.

## Secrets

- Never read a secret into your own context, and never put one in a prompt, `AP send`,
  a checkpoint review, a command line or a file.
- Prefer tools that are already signed in (`gh`, cloud CLIs, the keychain).
- To type a secret into the inner session: `AP secret <task> --keychain <service>`
  (`--env <VAR>` or `--file <path>` also work). The value goes from its source to the session
  through a private tmux buffer on stdin; only the source name is logged.
- For an interactive login the user must do themselves: ask them to run
  `tmux attach -t <session>`, complete it, and detach.

## Screenshots

Prefer text: `AP peek --record` stores a redacted capture. For an image, mask every region
that shows PII before saving or sharing it:

```
AP redact image in.png out.png --rect x,y,w,h [--rect ...]
```

This blacks out the rectangles and strips metadata (EXIF, text chunks, colour profiles).

## Boundaries

- The inner agent runs with permissions bypassed by default: an unattended agent that stops
  to ask is not being supervised, it is waiting. What contains it is the rest of the setup:
  its own task directory and worktrees, the native subagent policy, the policy in its prompt,
  resource admission at `launch` (which counts the sessions of nested supervisors too), and
  a supervisor that watches and records everything. Use the CLI's
  automatic-review mode instead when the user asks for a conservative run or the task
  touches production systems.
- [Task assistants](assistants.md) handle read-only checks. Workers can delegate within
  their own task and request more assistants. Only the supervisor or local operator can
  raise the limit. The helpers run under the same OS account. Keep secrets, personal data
  and unrelated task context out of briefs and requests.
- The inner agent can read its CLI's global instructions and global skills from the start:
  the supervisor gives it the user's configuration directory for that CLI, whole. That covers
  everything the CLI keeps there (instructions, skills, settings, session history and, where
  the CLI stores them there, its sign-in files), for reading and, with permissions bypassed,
  for writing; the credential rules above apply to it.
- Answer a CLI's trust-this-folder dialog with yes only when the folder is the user's own or the user named it.
- Merging, force-pushing and deleting are the user's decisions unless the goal says otherwise.
