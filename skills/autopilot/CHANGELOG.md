# Changelog

Every version of the skill, newest first. Changes are described under `[Unreleased]`; the
release workflow turns that section into a version when it is merged, and sets
`metadata.version` in SKILL.md to match. Nothing else changes a version.

## [Unreleased]

### Added

- Enable two-way replies per Telegram channel in Console Settings. Comments
  from the paired account on new task posts reach the original task's Supervisor
  inbox. A threaded answer stays in that discussion, including permitted files.
- Manage reply switches on a trusted network with `autopilot telegram mobile
  --address <private-ip>`. Each change requires a one-time confirmation in
  the paired Telegram account's private bot chat.

### Fixed

- Safari and other WebKit browsers can load Telegram settings and submit
  Console actions while the server continues to check the exact request origin.

## [0.29.0] - 2027-01-02

### Added

- Start one global deputy and one independent improvement reviewer with
  the supervisor. Delegate checks across tasks, add deputies on demand or
  retain a live Codex worker or assistant thread as a deputy when a task
  passes verification. The watchdog restores interrupted sessions.

## [0.28.0] - 2027-01-02

### Added

- Route a project's Supervisor updates to its Telegram channel without
  sending private copies. Move a default channel to a project while keeping
  its photo and file settings.
- Copy a Console link or reload to return to the selected task, report,
  detail panel, team conversation or settings page.

### Changed

- Settings now opens one section at a time, with left navigation on desktop
  and full pages with Back navigation on phones.
- Show complete messages, including repeated replies, in conversations and
  Activity without requiring a click to expand them.
- Keep readable text in assistant briefs, replies, todos and acceptance
  reports when masking sensitive values. Long notes and ordinary references
  to tokens or private repositories remain visible.

## [0.27.0] - 2027-01-02

### Added

- Configure a Telegram channel in Console Settings to share new Supervisor
  task updates. Check the channel and posting permission before enabling
  delivery. Photos and files require a separate opt-in.

## [0.26.0] - 2027-01-02

### Added

- Keep measurements that change no decision out of the models' input, in any
  field, unit or language. Whoever measures judges the impact against the
  task's criteria (`none`, `material`, `limit`, `failure`, `unknown`,
  `recovery` or `user`) and states the decision. No number is compared.
  `autopilot observe <log> -- <command>` keeps every line a measuring command
  prints and shows only those that need attention. A worker's `send` takes the
  same `event`: a report with impact `none` and decision `unchanged`, or a
  repeated `material` one with the same decision, is filed without waking the
  supervisor or entering its inbox. `history` returns filed reports and their
  events with `filed=true`. An impact that is not declared, malformed input
  and high or urgent reports are always delivered.

## [0.25.0] - 2027-01-01

### Added

- Pair a Telegram bot in **Settings → Telegram** to message Supervisor and
  receive new replies, task updates and RSI proposals in one private chat.
  Approve the account in the console. Use a task topic or reply to a task
  update to keep follow-ups in the right conversation. Send photos, voice
  notes and files with optional captions. Supervisor can return screenshots
  and documents. Download a copy from the same conversation in the console.

## [0.24.1] - 2027-01-01

### Changed

- Workers and supervisors now receive the same instructions to give the criterion and
  evidence for each decision, close gaps within scope and distinguish readiness from
  permission. Resuming a saved supervisor also picks up this guidance.

## [0.24.0] - 2027-01-01

### Added

- Press Enter to send a message in a task, the Supervisor chat or a shared
  project conversation. Shift+Enter inserts a new line. Command+Enter and
  Ctrl+Enter also send.

- **Supervisor** accepts questions and assignments in one private conversation.
  Describe the work to start it, or ask to record a task for later. Follow-ups
  stay with the existing task. The supervisor replies with the task ID and
  confirmed status. **Draft only** indicates that direct messaging is unavailable
  or unverified.
- Confirm an inactive task's exact ID once to delete it and the listed worktrees.
  The dialog shows local edits, untracked files and ignored files that will be
  lost permanently. Registered or running assistants and changes since review
  block deletion. Local branches and otherwise unreachable fetched commits remain
  in the shared clone. Empty task directories are removed after worktree cleanup.

- One sidebar replaces the separate team view. It lists tasks by project,
  with workers and assistants at the same level under each task. On phones,
  use the navigation drawer. Select a project name to expand it and open the
  first available worker conversation. The arrow only toggles the list, as does
  the name when no worker channel is available. Select a task name for a
  private conversation with the supervisor.
- Task and worker conversations share one toolbar layout, message format and
  composer. Select a worker to read or join its conversation with the supervisor.
  Messages, Activity and copied text mask credentials in place so the surrounding
  progress remains readable. Private reasoning and terminal logs stay protected.
- Select an assistant to see who assigned the work, the latest assignment and
  the result. Long or sensitive assignment details stay hidden. The supervisor
  acknowledges receipt and verifies the result separately.
- For tasks without a repository, Projects can identify a standalone skill
  when the current acceptance check and the task’s own skill manifest agree
  on its name.
- Briefing shows every pending decision with its full question and reply action,
  tracked PR status and acceptance criteria met with evidence. All open tasks
  appear in one column, with running tasks first. Rows indicate when a worker
  has yet to start or has exited. Expand a task for the plan and
  blockers without marking messages read. Reply opens the relevant conversation
  and preserves an unsent draft.
- **Initial prompt** lets you view and copy the worker’s redacted first-round
  instructions from an expanded Briefing row, **Details → Overview** or a shared
  project conversation. The console shows the full brief for file-based prompts
  and flags missing records. It renders Markdown and lists acceptance requirements.
  The code icon reveals the source. Copy preserves the redacted original.
- The task header shows progress once. Details lists open steps and every
  acceptance criterion, including verified results, gaps and pending checks.
  Expand a criterion for supporting evidence. The panel also includes optional issue
  and PR snapshots and read-only evidence from both channels. The supervisor
  uses a control tower icon. All four README headers use the Autopilot logo.
  Reloading restores the inspector and draft in the same tab.
  All sidebar rows highlight edge to edge. Both the light and graphite themes
  use teal accents. Project and task names stay on one line. The logo stays
  visible when the sidebar collapses. The toggle sits at the top right of the
  sidebar, next to the divider.
  Dark settings have a stronger backdrop.
- Conversation renders Markdown headings, lists, code, links, quotes and tables.
  Short messages stay visible at the current reading width. Questions, priority
  alerts and marked decisions, blockers, results and assessments stay visible
  even in long messages. Copy the original message from its header. HTML and
  embedded images stay text.

- The transcript and composer stay in place while you inspect a task
  or trace a topic beside it. Expand system metrics in the left sidebar.
  Settings saves theme and layout choices in this browser.

- The console shows task-local todo counts, agent sessions, recent sends and measured
  phase durations. Choose a topic to trace both conversation and agent activity together.
  Use `[topic:slug]` to keep replies associated even when they mention other work.

- Expand Agent Activity in a console conversation to follow that task's supervisor and
  worker messages and recent todo states without changing anyone's read receipts.

### Changed

- Redesigned the Console with consistent headers, project markers and
  high-contrast chat and inspector views. New installations
  use dark mode. Saved light, dark and system preferences still apply.
  Phone headers keep the Autopilot logo on the left and navigation on the
  right. Briefing and task details use dividers to separate rows and sections.
  Press `/` outside an editor to search the sidebar.
- Briefing shows the project and finite step count with each task. A ring of
  squares shows progress, excluding ongoing and cancelled steps. Tasks without
  a finite plan have no percentage. Acceptance remains a separate assessment.
- Briefing puts pending decisions first.
  Expanded rows separate blockers and their causes from
  the execution plan. Keyboard focus follows a task across refreshes.
  Status prioritizes decisions, blockers, waits and progress alerts over worker
  liveness. Expand a task for the evidence. The console omits internal learning
  metrics and retrospective summaries. The supervisor still receives
  compounding alerts. **System resources** shows only CPU, memory, disk and
  network usage, with upload (↑) and download (↓) rates on one line. Briefing
  shows resource waits on the affected tasks.
- The supervisor reuses the console at `http://localhost:8765/` across launches.
  Temporary ports remain available on explicit request.
- Progress separates open tasks from completed and cancelled history. A tracked
  PR keeps its own status. Topic labels stay out of the message body.
- Conversations separate dates and long pauses, group consecutive updates by
  topic or event, and let you expand long messages. Task and project
  conversations fold adjacent identical messages from the same sender at the same
  priority. Expand a run to inspect each timestamp and
  receipt. Consecutive withheld entries have a separate count.
- The supervisor groups related updates and skips unchanged status unless the user
  requests a reporting interval. Decisions and blockers still get prompt updates.

- Conversation and Activity show supervisor assessments as verdicts with
  evidence. Adjacent assessments in a conversation share a round heading.
- Overview shows open steps and acceptance without waiting for message history.
  Long local plans put decisions, blockers, CI waits, recent work and explicit next
  steps first. Expand the list for all tasks. Issue snapshots stay separate.

- Closed tasks and ended sessions stay under their projects in the sidebar.
  **Show older tasks** loads the next page.

### Fixed

- Keep task conversations live while viewing details without marking replies
  read. Catch up on bursts in shared and private conversations without moving
  readers who have scrolled up.
- Check direct messaging support on the current Supervisor session or watchdog.
  Report unavailable or unverified support without guessing the release.
- List closed tasks with registered worktrees in the sidebar even when they have
  no user messages.
- Check linked worktrees independently of project directories in the shared
  clone. Verify published history against remote pull request heads when a
  branch has gone away. Whole-clone checks remain strict.
- Recognize ordinary Git fetch records in managed worktrees. The console
  previews local changes and blocks removal of busy worktrees, nested Git
  repositories and unpublished history. Automatic maintenance still requires
  clean worktrees.

## [0.23.0] - 2026-12-31

### Added

- The shared supervisor sends private limits for heavy jobs under local resource
  pressure, tracks missing or blocked replies and staggers recovery. Running
  workers keep their sessions and can continue light work.
- Workers can register results and bounded waits through the progress tool or
  `AP progress`. The watchdog checks actual file changes, output counts and
  distinct verified IDs, then resumes stall detection when a wait ends.

## [0.22.0] - 2026-12-31

### Added

- Supervisors can take ownership of a health alert or assign a running assistant.
  The inbox follows up until a fresh healthy sample and independent verification
  support closure. Acknowledging an event alone cannot close a health alert.
- Supervisors can correct an individual false detector hit with evidence. The
  original ledger stays intact and reports recalculate missed benefits and relapses.

### Fixed

- Successful frozen installs, file listings and unrelated updates no longer trigger
  the legacy dependency drift detector. Missing ledgers for tasks that never started
  remain visible without invalidating verified outcomes from started tasks.

## [0.21.0] - 2026-12-31

### Added

- The shared supervisor and console show system health, evidence of task progress and
  recent compounding outcomes. The inbox reports changes and recoveries. Slow PR
  checks run in the watchdog so they cannot hold up new messages.
- Each dispatched task under shared supervision has two read-only assistants available
  on demand. Workers can delegate independent checks and request a larger team from
  the supervisor. The supervisor receives results by slot and can also delegate to
  native subagents.

## [0.20.0] - 2026-12-20

### Added

- Search closed tasks for goals, acceptance criteria, failure conditions and reviewed examples
  with `eval search`. Record measured costs and usage with `eval record`.
- Set `task new --cohort FAMILY DIFFICULTY RUBRIC` to compare first delivery checks, time,
  USD and tokens in `eval compare` and the cross-task report. Rejections survive retries.

## [0.19.0] - 2026-12-20

### Added

- Find scripts with `playbook search` and select an entry with `prompt --lesson`.
  The new `lesson-audit` script counts prompt entries and recorded avoidances across tasks.
- `lesson add` infers a script from `--script` and `--test` and checks both before
  replacing a candidate. Different lessons cannot claim the same script filename.

### Changed

- Workers search a task catalog for tools and general candidate tips. Matching policies,
  built-in tips and scoped tips still appear up front. Script avoidances require evidence
  from the supervisor. Screen patterns alone cannot establish use.

## [0.18.1] - 2026-12-17

### Fixed

- The local console now accepts `localhost` as well as `127.0.0.1` on the printed port.
  Conversation requests still have to match the origin of the page.

## [0.18.0] - 2026-12-16

### Removed

- Removed `launch --manual-supervisor`. Omit the flag in launch scripts. Every new launch
  registers the task with the shared supervisor so its inbox can receive user messages.
  The configured supervisor CLI must be on PATH.

## [0.17.12] - 2026-12-16

### Fixed

- The shared supervisor is now instructed to report progress, blockers, plan changes,
  verification and a final result to the user before closure, including on resume. Long active tasks
  get periodic updates without a message on every inbox poll.

## [0.17.11] - 2026-12-13

### Fixed

- A shared clone is only reused for the source it was made from: another local directory
  of the same name, or the same `owner/name` on another host, is refused before any fetch
  or worktree. `task new --repo` keeps the user and host of an SSH remote and takes the
  branch after it (`git@host:owner/repo.git@branch`). Two repositories of one name in a
  task get worktrees and catalog entries of their own (`<owner>--<name>` for the second),
  and a worktree is reused only when it belongs to that clone and is on that branch.
- Saving a task keeps what another command saved meanwhile: a late `watch` no longer
  reopens a task that `stop` closed, what two commands add is all kept, and changes that
  cannot both be kept are refused for a retry. A `task.json` that is not a readable record
  of the task is never written over.
- `stop` closes the task only when tmux confirms that the session is gone; a failed kill or
  an unreachable server leaves it open and retryable. Stopping a closed task again with
  the same outcome changes nothing, and with another outcome is refused. `launch` refuses a
  closed task, and concurrent launches of one task start a single worker.
- A tmux query that fails is reported as `unknown` by `peek` and `watch`, not as an exit,
  and leaves the last observation as it was.
- Starting a round keeps the time the previous one ended. The obstacle chart keeps every
  resolution of an obstacle that recurs. The ledger reads records that hold U+2028, U+2029
  or U+0085. Cross-task lesson statistics keep the revision each round carried.
- The shared inbox reports an attention prompt again when it returns after work, even
  when its earlier occurrence was acknowledged.
- `--check` arguments are passed as written: only the executable, an interpreter's script
  and files declared as `{file:PATH}` are resolved and hashed, so a literal that names an
  existing file stays a literal.
- `pr body` reads headings as Markdown does: not inside fenced code or HTML comments.
  `pr watch` never sleeps past its timeout. `doctor` fails a tool whose version command
  fails, and bounds that probe.
- Release recovery tags the commit that released the version (the merge on the base
  branch, found on its first-parent history) instead of `HEAD`, and publishes the release
  only once the remote tag points at it.
- The console lists every closed conversation with an unread reply and offers older
  conversations a page at a time.
- Devin messaging keeps its lock in Autopilot's own state, so a clone it was configured
  in can still be retired; the empty lock file earlier versions left is recognised.
- The acceptance smoke test uses a tmux server of its own and ends only that one, also
  when it is started from inside tmux.

## [0.17.10] - 2026-12-13

### Changed

- Normal dispatch and quality verification run locally. The supervisor prepares a
  replayable check, validates its baseline, and repairs in-scope blockers directly.

## [0.17.9] - 2026-12-13

### Changed

- Both agents use SBI for immediate feedback and brief After Action Reviews to
  connect material findings to the next verification opportunity.

- Dispatch freezes a sourced quality bar. When user evidence is insufficient the
  supervisor benchmarks widely adopted comparable deliverables. An achieved outcome
  requires an independent receipt matching the bar, observations and current revision.
  Configure the operator-controlled verifier before upgrading active supervisors.

## [0.17.8] - 2026-12-13

### Changed

- Achieved round and task outcomes require an independent quality review and a
  supporting evidence file. The ledger retains both for later inspection.

- The Console shows the Autopilot name beside its logo on desktop and tablet.
- Switching between Conversation and Report changes only the center content. Both views share the task list
  and system sidebar. The task list highlights the selection, and the phone
  toolbar opens it directly.

## [0.17.7] - 2026-12-13

### Changed

- The desktop Conversation tab opens directly onto message history. The selected
  task title shares the workspace header with its Conversation and Report tabs.

## [0.17.6] - 2026-12-13

### Changed

- The console gives the conversation the available space at every width. Desktop
  sidebars have matching collapse controls and preserve manually adjusted widths.
- The desktop conversation keeps message history separate from the bottom composer
  across the available workspace, with sender and receipt information alongside
  each borderless bubble.
- System utilization uses htop-style segmented bars with percentages immediately
  to their right and consistently aligned CPU, memory, and disk headings.

## [0.17.5] - 2026-12-13

### Changed

- The desktop console puts the theme switcher in the upper-right corner above
  the system sidebar.
- Conversation bubbles use background color without borders. The connection
  indicator and reconnect action sit next to the sending controls.
- The console uses a continuous desktop header, consistent sidebars and a
  shared reading width for the conversation and composer. Connection notices
  appear when a conversation disconnects.
- System status uses aligned CPU, memory, and disk summaries with individual
  CPU core readings available on demand and separate upload and download rates.

## [0.17.4] - 2026-12-13

### Changed

- Narrow console screens give the workspace the full width. The toolbar opens a
  full-screen System status view that returns to the same task and workspace tab.
- On phones, the task title opens the conversation list and an options menu
  collects the system and theme controls, keeping the workspace header to one row.
- The desktop conversation and system sidebars use matching frames and header heights.
- CPU, memory, and disk use the same progress-bar columns in both system views.

## [0.17.3] - 2026-12-13

### Changed

- The console uses a compact segmented control for the Conversation and Report
  tabs in the task header.

## [0.17.2] - 2026-12-13

### Changed

- The console centers the Conversation and Report tabs in the task header and
  shows a status icon on each message. Opening a report leaves new conversation
  messages unread until the conversation is opened.

## [0.17.1] - 2026-12-13

### Changed

- The console groups conversations and task reports in the center workspace and
  shows system status in the right sidebar. On narrow screens, system status
  opens from the right edge.

## [0.17.0] - 2026-12-13

### Added

- The shared supervisor and its workers can use a built-in messaging MCP with
  task-scoped inboxes, priorities, read receipts and SQLite task and todo records.
- The console opens a live conversation with the supervisor, alongside task
  reports and system metrics.

## [0.16.0] - 2026-12-13

### Added

- Tasks in the same state root share a Codex supervisor that starts with the first
  launch. A detached watchdog queues worker events and restores the saved supervisor
  session and goal after its tmux session ends. Codex, Claude Code and Devin for Terminal
  can each be selected as the shared supervisor.
- Track delivery PRs through the shared inbox. Recording an achieved PR round or task
  requires fresh GitHub evidence that the PR merged.

## [0.15.5] - 2026-12-09

### Changed

- SKILL.md states in full four rules that had moved into references or shrunk to a link:
  merging, force-pushing and deleting are the user's decisions; automatic review when a task
  touches production systems; which model an inner CLI gets; a replacement worker only when
  the user authorized or chose it. It says when to pass `--checkpoint`, names `--goal-limit`
  on the launch line, and says when to read the references on security, the session and
  self-verifying lessons. Nothing was removed from it.
- Skill lint limits SKILL.md to 4,000 tokens instead of 12 KiB, still within 200 lines. It
  has no tokenizer and estimates a token at 3.5 bytes, which allows 14,000 bytes: at 12 KiB
  a rule could be added only by removing another.
- `references/supervision.md` is split so that one read of a file returns each part whole:
  reading and typing into the session is now `references/session.md`, review checkpoints
  `references/checkpoints.md`. Its last four sections lay beyond the 20,000 characters one
  agent CLI's file tool returns.
- `references/agents.md` is renamed `references/agent-clis.md`: on a file system that
  ignores case an agent CLI loaded it as an `AGENTS.md` instruction file, cut short.
- References longer than 100 lines open with their contents.
- Skill lint checks that every relative link in SKILL.md and the references leads to an
  existing file and heading, that a reference is at most 20,000 bytes, that one longer than
  100 lines links to its sections up front, and that none is named like an instruction file.

## [0.15.4] - 2026-12-08

### Added

- `autopilot agents --current <cli>` chooses the inner agent's CLI for a request without
  `--agent`: among the installed CLIs that have a launch recipe, other than the supervisor's
  own, the only one is chosen, several are put to the user, and with none the supervisor's
  own CLI is used. The procedure runs it at preflight.
- A hard rule: a change to autopilot itself (procedure, CLI, references, playbook, assets) is
  contributed to its repository as a pull request, never left as a local edit of the
  installed copy or of a clone. `references/compounding.md` says how.

### Changed

- Recommend a comparable available worker promptly when an agent, model or effort preference cannot be used, and preserve task state when handing off.

## [0.15.3] - 2026-12-08

### Fixed

- Keep failed task setup and exited tmux sessions out of the console lists while preserving task records.

## [0.15.2] - 2026-12-08

### Changed

- Dispatch to a goal command verifies the objective and all three template headings before typing. Tips can be empty.
- Oversized goals keep every template heading and the full Policy and Acceptance criteria inline, with the full brief saved in the task directory. Dispatch refuses if those sections cannot fit.
- Dispatch reads the current round’s assembled prompt. Supporting file paths go in the prompt itself.

## [0.15.1] - 2026-12-07

### Fixed

- The launch procedure starts or reuses the live console and verifies task visibility before sharing its URL.

## [0.15.0] - 2026-12-06

### Added

- `autopilot doctor` names the open tasks whose session has ended and that nobody closed
  (`UNCLOSED open tasks: ...`, with when each was last seen and the command that closes it), so
  a supervisor sees at the next preflight what was left open. It is a note and never fails the
  preflight.
- `autopilot status --json` carries where each task stands as data under `facts`: `liveness`
  (`running`, `ended`, `unknown`, `not launched`, `closed`), `last_seen` with `state`, `at` and
  `age_seconds`, and `next`.

### Fixed

- A task whose session is gone is no longer shown as active or running. Whether a session is
  alive is asked of tmux each time `status`, the console or a report is produced (one
  `tmux list-panes -a` for all tasks) and is told apart from what the session was last seen
  doing, which is now history: `last seen: active, 2d 3h ago (<time>)`. An open task whose
  session has ended reads `session ended, not closed`, with the command that closes it; when
  tmux is missing or answers with an error it reads `session state unknown`, never alive or
  ended; a closed task shows its outcome and no execution state. `status`, the console's list
  and task data, and the report's header say the same.
- `autopilot status` no longer prints a `state` column or key. The list gives each task's
  standing, a count of each and, under `ended:`, the command that closes each unclosed task;
  `status <task>` gives `standing`, `last_seen`, `next` and, for a closed task, `outcome`.
- The console lists running sessions first and the other open tasks under their own heading; a
  task whose session ended shows when it was last seen and how to close it where its terminal
  would be, and "Needs attention" is no longer said of a session that is gone.
- A report no longer says "This task is still running" of a task whose session has ended: its
  header states where the task stood at the refresh, and `status`, `doctor` and the console
  render an open task's report again when that is no longer what tmux reports. Such a refresh
  writes the report only: no ledger entry, no change to the task.

### Changed

- SKILL.md's closing step says to close the task with `autopilot stop` before telling the user
  it is delivered, and what an open task looks like afterwards if that is skipped.

## [0.14.0] - 2026-12-05

### Added

- A rule for writing lessons: a lesson must not be overfitted to the task it came from. Before
  `autopilot lesson add`, a revision or `autopilot playbook promote`, it is generalized (the class
  of situation and its remedy, for any repository, CLI and user) and desensitized (no names,
  private paths, hosts, task or ticket ids, private URLs, credentials or PII; placeholders
  instead), in its title, body and both patterns; the incident stays in the obstacle record.
  SKILL.md states it in step 4 and `references/compounding.md` ("Writing a lesson") holds the
  whole rule, a test to apply, an example, and how it fits with the rule that opaque system
  identifiers are not PII: they are passed to systems, and still not written into a lesson.
- `lesson add` masks what a rule can tell in a lesson's title and body before storing it (the
  redactor's rules, and a generated task id, which becomes `<task>`) and says so in a `masked:`
  line with the field, the rule and the count; it refuses nothing. A pattern is never rewritten:
  a rule that matches one is reported in a `check:` line. `playbook promote` refuses a candidate
  whose title or body still carries such text, writes nothing and names the fields and rules.

### Changed

- The built-in entries follow the rule: the launch recipes for Devin and Claude Code and the
  entries `autopilot-sandbox` and `gh-fields` no longer name the tasks, the pull request, the
  dates or the file names of the runs they came from; what each recipe says about how far it
  was run stays.

### Fixed

- Redacting text that is already redacted changes nothing and finds nothing: a masked
  `NAME=value` gained a bracket on a second pass, and a masked login in a URL was counted again.

## [0.13.0] - 2026-12-05

### Added

- A task's report exists from `autopilot task new` on and is kept current while the task runs: it is
  rendered again after every command that changed the task's records (`task.json`, the ledger or
  `analysis.json`), with no one running `autopilot report`. `task new` prints its path as `report:`.
  A running task's report says that the task is running and when it was last refreshed; without an
  `analysis.json` the supervisor's sections say "not written yet" in place of a finding, and an
  interim analysis (verdict `running`) is shown marked as interim. SKILL.md has the supervisor give
  the user the path at the start and update `analysis.json` at each round outcome.

### Changed

- A refresh never fails or records anything for the command that triggered it: it appends no ledger
  entry, and a report that cannot be rendered is one `report: NOT refreshed (<why>)` line in that
  command's result. Reports and prompts are now put in place by one rename, so a reader never sees
  part of a file. An `analysis.json` that is not a JSON object is refused by name.

## [0.12.1] - 2026-12-04

### Fixed

- Keep old terminal columns hidden after shrinking a sidebar or window while preserving the final glyph edge.

## [0.12.0] - 2026-12-04

### Added

- The console keeps sessions selectable in a collapsed icon rail. Task reports open in a resizable sandboxed panel and keep their reading position across task polls. Icon controls select the console theme.
- `autopilot serve --open` opens a loopback xterm viewer with scroll navigation for active tmux sessions.
  It displays raw terminal output and fits the agent TUI to the browser using normal tmux client sizing.
  Scroll through frozen tmux history or page an alternate-screen application. Typed input is rejected.
  The resizable session rail includes per-core CPU, memory, disk and network readings. System, Light and Dark modes apply in place.

## [0.11.3] - 2026-12-04

### Changed

- Skill lint now limits the complete SKILL.md to 12 KiB as well as 200 lines. The entrypoint links to launch and storage details when needed.

## [0.11.2] - 2026-12-04

### Changed

- Make the supervisor responsible for user intent and the acceptance tolerance bar throughout
  task definition, dispatch, correction and independent delivery review. Treat criteria as a
  floor and pursue evidenced improvements within scope, without feature expansion or endless polishing.

## [0.11.1] - 2026-12-04

### Changed

- Update Devin for Terminal documentation with evidence from a real repository
  handoff through PR readiness and identify who verified the merged release.

## [0.11.0] - 2026-12-04

### Added

- Periodic maintenance for managed XDG cache entries, closed task worktrees, idle
  shared clones and raw task archives. The supervisor runs bounded batches in
  the background, and `autopilot --json maintenance --dry-run` shows what a
  manual sweep can reclaim. Archive expiry retains historical facts, the
  verified ledger tip and a report at the original URL. Results report net
  archive savings separately from removed payload bytes.

### Changed

- `stop --remove-worktrees` uses the same safety checks as scheduled maintenance
  and reports whether the worktree was reclaimed or preserved.

## [0.10.0] - 2026-12-03

### Changed

- BREAKING: autopilot keeps its files in the XDG Base Directory layout, and the layout changed
  without a migration: a home made by an earlier version is neither read nor moved. The shared
  clones and the worktrees are the user's own code, unpushed commits included, so they are
  data: `$XDG_DATA_HOME/autopilot/repositories/<owner>/<repository>/` and
  `$XDG_DATA_HOME/autopilot/worktrees/<task-id>/<repository>/` (default
  `~/.local/share/autopilot`). The clone of the skill's own repository is one of those shared
  clones, the one a task that names the repository uses too, whatever the default branch is
  called: there is no second clone of it. The supervisor's records, the cross-task report,
  the archive, candidate lessons and the inner agents' task directories are under
  `$XDG_STATE_HOME/autopilot` (default `~/.local/state/autopilot`) with the names they had,
  except that the cross-task report and the archive are now `supervisor/retro/` and
  `supervisor/archive/`, without the leading underscore; `playbook`, `retro` and `archive`
  are therefore reserved and cannot be the id of a task.
  The shared cache is `$XDG_CACHE_HOME/autopilot`. Report dictionaries a person adds are
  configuration and are read from `$XDG_CONFIG_HOME/autopilot/locales/`. A variable that is
  unset, empty or not an absolute path means its default; nothing is kept under
  `XDG_RUNTIME_DIR`. `doctor` prints the four roots. `references/layout.md` has the mapping.
- BREAKING: what a version ships is read from the skill that is running and from nowhere
  else: the playbook, the report template and CSS, the bundled dictionaries, the index and the
  lint. Before, a clone of the repository, when one existed, silently took the place of the
  installed files, in whatever version it happened to be. The clone is now only the workspace
  write-backs are contributed from, and `origin sync` no longer makes a second clone when the
  default branch is renamed.
- The candidates are the one override of the built-in playbook, and it shows: `playbook list`
  labels each entry `[built-in]` or `[candidate]` and marks the one not in force, `prompt`
  prints and records the source of every entry it carried, and a task report's lesson rows say
  it too. A candidate with the id of a built-in entry stands in for it until `lesson remove`.
- `playbook promote` keeps the candidate, which is what keeps the lesson applying until a
  version that ships it is installed; `lesson list` then shows it as `SHIPPED` (the built-in
  entry is in force), or says that it stands in place of a built-in entry that differs, with
  both revisions. A write-back goes into the clone only, never into the running skill.
- `release` and `playbook index` write the skill's own files and now refuse to run outside a
  development checkout (a git work tree); `playbook lint` only reads, and lints the skill it
  runs from.
- `report` and `retro refresh` print which dictionary each language used: the built-in one, a
  user's, or the built-in one with a user's strings over it.
- A prompt names a playbook script only inside a directory a launch gives the inner session:
  a built-in script in the running skill, a candidate's script in a copy `prompt` makes at
  `<task directory>/playbook/scripts/`.
- `autopilot_sandbox.py --home <dir>` takes a throwaway user home: it sets `HOME` and the four
  XDG variables there and refuses a directory that is, holds or lies inside any of the four
  real roots. The test suite runs the same way, in a temporary `HOME`.

### Removed

- `AUTOPILOT_HOME`. It named a second layout (one root, the clone at `origin/<default-
  branch>/`); the variable is no longer read, and there is one layout.

## [0.9.0] - 2026-12-03

### Added

- A launch recipe for Devin for Terminal (`devin`, the local CLI of Cognition), `launch-devin`
  in the playbook, listed by `playbook list --audience outer --agent devin`. Run live with
  `devin 3000.16.11` in task n13-devin-cli: one smoke task from `task new` to `stop` and one
  review checkpoint cycle, in a throwaway home; no task with a repository yet. It launches
  with `--goal-command /goal --attention "confirm · esc cancel" --working "esc twice to
  interrupt" -- devin --model <model> --permission-mode dangerous --process-model
  in-process`. Each statement names its source (seen live, the installed help, a command's
  output, the documentation) and what no session showed stays marked unverified. Recorded
  among others: `/goal` exists although the documentation does not list it and took a goal of
  12,000 characters; the effort is part of the model's uid; a checkpoint wait of 540 seconds
  ran whole; Devin has no launch option that disables subagents and runs the hooks of the
  user's other agent CLIs. The recorded screens are test fixtures. No library code is specific
  to Devin. `references/agents.md` and the four READMEs say how far the recipe was run, and
  `doctor --agent` and `task new --effort` name `devin` in their help.

### Fixed

- `choose` could not answer a dialog whose selected option is marked with `❭` (U+276D), and
  `peek`, `send` and `dispatch` did not see such a dialog as a prompt: Devin's trust dialog
  was met with "no option matching" (task n13-devin-cli). The mark is among the cursors now.
- A timer that crosses a minute no longer counts as progress. `watch` and `send` judge
  stillness by the words on screen with counters left out, but a counter of two parts
  (`1m 0s`) left a different gap between the words than one of one part (`58s`), so the
  screen's fingerprint changed at every minute and the wait for `quiet` began again. Seen on
  Devin's `Running tools · 10m 27s`; the working lines recorded for the other CLIs are
  checked the same way.

## [0.8.0] - 2026-12-03

### Added

- Both reports remember the language and theme a reader chose across a reload: one inline
  script keeps them in `localStorage` under `autopilot.report.prefs`; nothing leaves the page,
  and without scripting or storage the CSS-only switches work as before
  ([report.md](references/report.md#remembered-language-and-theme)).

### Changed

- The reports' visible brand reads "Autopilot": the header and the "Generated by" footer line.

## [0.7.0] - 2026-12-03

### Added

- Playbook scripts `autopilot_sandbox.py` (a checkout's own `autopilot` against a throwaway
  home; the real home is refused, and so is a home with a link that leads out of it) and
  `gh_fields.py` (fields from the JSON a `gh` command prints, without `--jq`). Tips names the
  second in every inner prompt and the first with `prompt --tag changes-autopilot`.

### Changed

- The tip `plain-commands` states a rule (one program and plain words; otherwise a script
  file) instead of a list of forbidden forms; the forms on record are kept as cases in
  [compounding.md](references/compounding.md#a-rule-not-a-list-the-command-forms-on-record).

## [0.6.0] - 2026-12-03

### Added

- `send --answer` types a free-text answer into the prompt on screen, the one way `send` types
  into a prompt; `dispatch --no-guard` types a goal past text the guard below reads as a prompt.

### Fixed

- `send` can no longer answer a dialog by accident. `send --now` typed without looking, so at
  an approval dialog its Enter confirmed the selected option, the text was lost and the ledger
  said `send` (task n15-release-wait, 2026-12-03). `send`, with and without `--now` or
  `--no-enter`, and `dispatch` now type nothing when a prompt stands at the bottom of the
  screen (the launch `--attention` pattern, or a selection dialog, which needs no pattern): they
  fail naming the prompt and leave a ledger entry `refused`. `peek` reports the same judgement.
  A prompt that is neither is not seen: [supervision.md](references/supervision.md#nothing-is-typed-into-a-prompt).

## [0.5.1] - 2026-12-03

### Fixed

- A release run no longer waits out its 900 seconds for a release pull request that cannot
  merge as it stands, holding the workflow's one place meanwhile. When the base branch moved
  on after the proposal, the run ends well with `released: False` and a `stopped:` line, and
  the next run supersedes the pull request; when a required check ended in failure, it fails
  at once and names the checks. Pending, held, cancelled and optional checks, and any answer
  it cannot get or read, keep it waiting as before; such an answer is said once in the run's
  output (`note: could not read ...`) with the command's error. The workflow's token gains
  `checks: read` and `statuses: read` for this. Nothing is tagged or published unless the
  pull request merged.

## [0.5.0] - 2026-12-03

### Added

- A cross-task retrospective. `supervisor/_retro/all/index.html` is a self-contained report
  (English plus the locale's language, same form as the per-task report) over a sliding window
  of the latest 10 closed tasks, ordered by closure time and then task id: window, scope and
  provenance; tasks and outcomes; an obstacle-by-task matrix; recorded costs with their data
  coverage; repeated and relapsed obstacles; lesson revisions as exposed, avoided, not
  encountered or unknown; errors recorded with origin supervisor; the preceding
  non-overlapping window as a baseline, named "insufficient sample" when it is smaller;
  unresolved actions with status, owner and next verification; evidence and integrity
  warnings. Computed sections are tagged as such and the supervisor's synthesis
  (`supervisor/_retro/analysis.json`) has a section of its own: without one the report adds no
  narrative and no claim of improvement. Missing or corrupt sources are shown as unknown,
  never as zero. Every state shown is kept as a dated, gzip-compressed snapshot with a row in
  `history.jsonl`.
- The update is part of the lifecycle, not a command to remember: `stop` queues it in
  `_retro/state.json` and carries it out, `report` reconciles (so an analysis or report
  written after a task closed is picked up), and `doctor` resumes an update that was cut
  short. Per-source cursors in `_retro/index.json` (a hash per source, per evidence file and
  per archive) decide what is read again; unchanged input writes nothing. A repeated or
  relapsed obstacle and a lesson that newly validates set `synthesis NEEDED` once per
  evidence, until an analysis names that evidence in `covers`.
- A cold archive. At a closure the raw records (ledger, evidence, prompts, analysis, report)
  of closed tasks outside every scope's window and outside the latest 10 closed tasks are
  compressed into `supervisor/_archive/<task>.<hash>.tar.gz` with a searchable
  `manifest.json` (task, dates, outcome, format, version, per-file SHA-256). An archive is
  read back and compared before the manifest names it, and a raw file is removed only after
  that and only if it still holds the archived bytes; an interruption, a failed write, a full
  disk, a corrupt archive or a source that changes leave every record recoverable. Archiving
  and every command that writes a task's records take one per-task lock, and a writer that
  finds its task archived restores it first, so the evidence chain continues. A raw ledger,
  head or evidence file that contradicts its archived copy never replaces it: only a ledger
  that begins with the archived bytes supersedes it, and anything else is a conflict in which
  nothing is archived, restored or removed and both versions stay, reported by `retro status`,
  `ledger <task>` and the report. `task.json` stays raw, so lesson validation is unchanged. `ledger <task>` verifies an archived chain in
  memory; `report <task>` restores the task first.
- Commands: `retro refresh [--scope --window --repo --lang --drop --rebuild]`, `retro status
  [--verify]`, `retro fixture <task>... [--remove]`, `retro archive [--keep N] [--dry-run]`
  (prints measured bytes before and after) and `retro restore <task>`; `obstacle --origin
  supervisor|inner|environment`. `status <task>` and `ledger <task>` say whether a task's
  records are raw or archived. Described in references/report.md.

### Changed

- The README's quick start shows the message as it is submitted to Claude Code: it begins
  with `/goal`, which the supervisor types before it pastes the composed prompt. The composed
  prompt and `dispatch` are unchanged.
- Reports link a task through `supervisor/<task>/records.html`, a page that is never archived
  and is rewritten whenever the task's records are archived or restored.
- Lines of five paragraphs in SKILL.md were joined, with no change of wording, to keep the
  file at 200 lines.
- Wording: what is avoided is the obstacle, and the lesson is what was applied. SKILL.md,
  references/compounding.md and the plain result of `round` and `stop` say so ("obstacles
  avoided, by the lesson applied"); the key `avoided` in their JSON result, the status
  `avoided` and the validation rules are unchanged.
- Playbook: `plain-commands` also names backticks inside a double-quoted argument and an
  environment assignment in front of a command, with what to do instead.
- The standing pull request criterion of `prompt --pr` says that enabling auto-merge is merging
  and is not the inner agent's step.

### Fixed

- `choose` matches options only in the dialog at the bottom of the screen. Text that quoted an
  option higher up could be taken for it, and Enter then confirmed whatever the dialog had
  selected.
- A `send` that is refused (turn not seen to end, a prompt in the way, session gone) leaves a
  ledger entry `refused` with the text, the reason and the seconds waited; nothing is recorded
  as sent.
- `peek` says in a line `prompt:` whether the launch `--attention` pattern stands at the bottom
  of the screen. It reported a waiting dialog as `state: quiet` with an empty `detected:` and
  never looked for the prompt.
- The release workflow also starts when the Auto-merge workflow completes, so a pull request
  that waited for review as a draft is released when it merges and not by the hourly
  schedule; Auto-merge on the release pull request itself starts nothing.
- A test of the cross-task report picked a snapshot by the order of file names, which the
  version rendered into the page decides for two snapshots of one second: it failed on the
  v0.5.0 release pull request. It reads the history now, and the tests that render run under
  several versions.

## [0.4.0] - 2026-12-03

### Added

- Review checkpoints: an inner agent with an unfinished goal can wait for its supervisor's
  review in one blocking command instead of in turns. Told to wait under an open goal, an
  agent answered its CLI's goal check again and again with the same status line (task
  n9-readme-onboarding, 2026-12-03: 38 such continuations in 15 minutes, `send` refused twice
  because no turn was seen to end, the goal paused by the CLI after 9 blocked endings, and an
  approval prompt left standing while the supervisor waited on a journal line). New commands,
  all on files in the task directory, none typing into the session: `checkpoint enter` and
  `checkpoint wait` for the inner agent (`wait` looks at the directory every 5 seconds, prints
  the review when it is there, and ends with `waiting`, exit 4, after 540 seconds);
  `checkpoint watch`, `checkpoint deliver --revise|--release` and `checkpoint status` for the
  supervisor; `checkpoint review` prints a received review again. A checkpoint takes one
  review, written for it alone: a delivery is refused when no checkpoint is entered or it has
  its review, a second wait is handed nothing, and a file left where a review belongs is
  ignored. `delivered`, `consumed` (a wait wrote its receipt) and `acknowledged` (the agent's
  journal line quoting the review's id) are separate states, and `deliver` succeeds only on
  the last. `checkpoint watch` keeps looking at the screen, so a prompt, a quiet screen, an
  exit and the timeout are reported as themselves. `prompt --checkpoint` adds the protocol to
  the inner agent's policies. Described in references/supervision.md; limits: one model
  request per expired wait, live-tested on Claude Code only.

### Fixed

- A session that no longer exists is reported as `exited`. tmux 3.4 answers
  `display-message` for a missing session with exit status 0 and empty fields, which was read
  as a living pane: after `tmux kill-session`, a watch started with `--quiet 100`
  kept waiting and returned `quiet` after 115 seconds (seen live in task
  n11-review-checkpoint). Empty fields now mean gone.

## [0.3.0] - 2026-12-03

### Added

- Declare the skill's license in the SKILL.md front matter (`license: Apache-2.0`, the
  optional field of the Agent Skills format). The repository now carries the Apache License,
  Version 2.0 in `LICENSE` at its root. Two lines of one paragraph in SKILL.md were joined,
  with no change of wording, to keep the file at 200 lines.

## [0.2.11] - 2026-12-03

### Changed

- Republish the unchanged 0.2.10 implementation from the cleaned repository history.
  Historical Claude attribution trailers and session links were removed; github-actions[bot]
  attribution was retained. Immutable releases v0.2.0 through v0.2.10 and their tags were
  retired during this maintenance and cannot be reused.

## [0.2.10] - 2026-12-03

### Changed

- Every inner agent's prompt now carries one more standing policy: do not add a
  `Co-Authored-By` trailer or a session link to a commit message or a pull request body.
  Agent CLIs add both by themselves (the commits of earlier tasks carry a co-author trailer),
  so the policy also says to read back what was written and remove them. It is part of the
  base policies, for every CLI, with or without `--pr`, and needs no option. The `Produced by`
  section of a pull request, which names the CLI, model and effort, stays required.

## [0.2.9] - 2026-12-03

### Fixed

- `send` no longer costs the inner agent its work in progress. It pasted and pressed Enter at
  once; in Claude Code a message sent while shell commands ran dropped them ("Interrupted ·
  What should Claude do instead?", twice in 1 task on 2026-12-03), while one sent during a
  file edit was queued. `send` now waits until the turn has ended: the session alive, the
  words on screen the same on two looks in a row, and the launch's `--working` text gone from
  the last 8 non-blank lines. It types nothing, and fails saying why, when the turn is not
  seen to end within `--timeout` (540 seconds; the deadline is checked before readiness
  counts), when the session exits, when a prompt stands where the text would land, and when
  the task names no working text at all: quiet alone is never taken as readiness, since a tool
  call can print nothing for minutes. `send --working "<regex>"` names the text for one call;
  `send --now` is the explicit path that types at once and may interrupt.
- Text that names a command can reach `prompt`, `send`, `note`, `obstacle` and `round`
  without passing through a shell. `--accept "<text>"` was the only way in for a criterion,
  and backticks inside double quotes are command substitution: on 2026-12-03 a supervisor
  composed criteria that would have run `make check` and `git grep` and passed their output
  on. New options read the text from a file (`-`: standard input): `prompt --accept-file`,
  `--policy-file`, `--tip-file` (one item per line), `send --file`, `note --file`,
  `obstacle --cause-file` and `--note-file`, `round --note-file`. SKILL.md says to use them
  whenever the text names a command.
- `pr status` and `pr watch` take `--task <id>` and then name the task's repository to `gh`,
  and with no pull request given ask about the branch the task's worktree is on at that
  moment (never the one recorded when the task was created, which is stale once the inner
  agent has switched; a branch that cannot be read is an error). From a supervisor's
  directory inside another git repository, `pr status 24` failed until
  `--repo johnsonlee/autopilot` was added. The pull request may follow the options on every
  Python: before 3.12, argparse answered `pr status --task <id> 24` with "unrecognized
  arguments".
- A session that itself supervises can be watched. Its screen displays its own launch line
  (which spells out the attention phrases) and the dialogs it reads, which returned
  `attention` at once four times in a row in 1 task and six in another. With `--working`
  (0.2.8) those are cleared while it works, now pinned by tests on such a screen;
  `watch --attention "<regex>"` replaces the launch pattern for one call and
  `--attention ""` mutes it; and `references/supervision.md` says to anchor the phrase to the
  dialog's own line (`(?m)^ ?Do you want to proceed\?$`) for the quote that remains after
  such a session's turn has ended. Still open: the Codex recipe names no working text, and a
  prompt taller than 8 lines below its phrase is reported as `quiet`.
- The standing script policy in every prompt says how a kept script is run: through its
  interpreter (`python3 <scripts>/<name>.py`). A file written with an agent's file tools is
  not executable, and `scripts/prompt_names_cli.py` run by its path gave "Permission denied".
- `make check` picks the interpreter itself: `.venv/bin/python` when it exists, else
  `python3`. The prescribed `make check PYTHON=.venv/bin/python` stopped for approval in an
  inner session 10 times in 4 tasks on 2026-12-03. Cause, found by experiment: with the
  user's read block on, Claude Code 2.1.331 judges a command by its arguments before it runs,
  links resolved, the value of `NAME=value` included, and a virtual environment's interpreter
  is a symbolic link to one outside the working directories. `make -n check
  PYTHON=.venv/bin/python`, which executes nothing, asked; the same with `PYTHON=python3`,
  with a regular file of the worktree and with `.venv/bin/pip` did not. The Makefile's
  `AUTOPILOT_HOME=/dev/null` is not involved. `references/agents.md` and the Claude Code
  recipe say so, and CONTRIBUTING.md and README.md prescribe plain `make check`.
- `playbook list --audience outer --agent <cli>` lists the CLI's launch recipe, as step 1 of
  SKILL.md expects. Asking for an agent also asked for a tag, and a recipe is tagged
  `launch`, so nothing was printed.
- The `plain-commands` tip names in-place editors (`sed -i`, `perl -i`) among the commands
  that stop for approval, after an inner agent used one on a file in its worktree.

## [0.2.8] - 2026-12-03

### Fixed

- `watch` no longer wakes the supervisor for dialog text that is only displayed. It returned
  `attention` when the `--attention` pattern matched anywhere on the captured screen, so an
  inner agent editing files that quote a dialog (`Yes, I trust this folder` in a test fixture
  and in the launch recipe) woke the supervisor twice on 2026-12-03 in 1 task, 40 seconds
  of dead time, with the risk of answering a dialog that was not there. The pattern is now
  matched only in the last 8 non-blank lines of the screen (`ATTENTION_LINES` in
  `observe.py`), and `attention` is returned only when the screen from the matched line
  down is identical on two looks in a row: a prompt that blocks stands still, a working CLI
  below a quote animates its status or adds text. A CLI can also work without changing the
  screen, which two looks cannot tell from a prompt, so `launch` takes a new option,
  `--working "<regex>"`: the text the CLI shows only while it works. Where it stands from
  the matched line down there is no prompt. The option is supplied by the launch recipe
  (Claude Code's now passes `esc to interrupt`); the library names no CLI's footer. A real
  prompt is therefore reported one sample (2 seconds by default) after it appears, not at
  once. A prompt's identity is still its whole screen, so two prompts whose last lines are
  the same are still two. Limits, stated in `references/supervision.md`: without
  `--working` (the Codex recipe has none yet), a quote in the last 8 lines that stays
  unchanged for two looks is still reported, and a prompt that is taller than 8 lines
  below its phrase or animates below it is reported as `quiet`.

## [0.2.7] - 2026-12-03

### Changed

- Everything the skill says about what autopilot is now agrees with the README: it turns
  user intent into deliverable outcomes without a human in the loop, is general purpose, is
  designed specifically for repetitive, long-horizon tasks that iterate over many versions,
  and keeps evolving itself across its executions through its own compounding system. The
  `description` in SKILL.md's front matter (what an agent reads to decide when to use the
  skill, and what `npx skills` prints at install) and SKILL.md's opening say so; they
  described one supervised task. `autopilot -h` opens with the same line instead of
  "the command line the outer agent drives". `references/agents.md` says "every agent CLI",
  not "every coding-agent CLI". Step 2 of SKILL.md no longer assumes a task has repositories.

## [0.2.6] - 2026-12-03

### Fixed

- An inner session can read its CLI's global instructions and global skills from the start.
  The launch gave it only its worktree, its task directory and the skill directory, so with
  a user's read block outside the working directories the conventions file the global
  instructions point to was denied in 1 task and stopped for approval in 2 on 2026-12-03.
  SKILL.md makes it a requirement of every launch command, `references/agents.md` says how
  the supervisor finds the location for the CLI at hand at launch time (the CLI's override
  variable, else its documented default) and how to answer the dialog that comes with it,
  and `references/security.md` says what the access covers. No location is written in the
  skill: the Claude Code and Codex launch recipes name the variable and a placeholder.

## [0.2.5] - 2026-12-03

### Changed

- The CLI is run as a command, not as `python3 <path>`: `AP` in SKILL.md is the executable
  `<skill directory>/bin/autopilot`, and the inner agent's prompt names it directly for
  `pr status` and `pr body`. An agent CLI can allow an executable with one rule
  (Claude Code: `Bash(<skill directory>/bin/autopilot *)`) but cannot allow
  `python3 <path>` without allowing every script: 9 approvals in two tasks on 2026-12-03.
  SKILL.md and `references/agents.md` say what that rule trusts and keep the `python3` form
  as a documented fallback only.
- The Claude Code launch recipe adds the skill directory the prompt names (`skill` in
  `AP version`) with `--add-dir`, not the skill clone (`origin`): after an install the two
  differ and the old advice missed.

## [0.2.4] - 2026-12-03

### Changed

- Nesting is allowed: an inner agent may use the autopilot skill and supervise inner agents
  of its own. The CLI no longer refuses commands inside an inner session, the standing
  policy against nested sessions is gone from the goal prompt, and the Claude Code launch
  recipe no longer denies `Skill(autopilot)`. The `AUTOPILOT_INNER` variable is no longer
  set: nothing read it but the guard. Resource admission at `launch` is unchanged and is
  what bounds nesting: it counts every `autopilot-*` session alive on the machine, whoever
  started it. "No subagents by default" stays as it was.

## [0.2.3] - 2026-12-03

### Changed

- The Claude Code launch recipe adds the skill clone with `--add-dir` when the user's settings
  block reads outside the working directory, and answers the dialog that comes with it
  (`Yes, add it`) before `dispatch`: 0 read approvals in p2-actions-node24 and p3-prt-cause,
  against 4 in p1-dev-lint without it.

## [0.2.2] - 2026-12-03

### Fixed

- The Claude Code launch recipe adds `--add-dir <work_dir>` for a task with worktrees: the
  session runs in the worktree and could not read the goal file or the journal in the task
  directory.
- An inner session may run `autopilot playbook lint`: it only reads, and the nesting guard
  refused it, so an inner agent working on this repository could not run `make check`.

## [0.2.1] - 2026-12-02

### Fixed

- `launch --goal-limit <characters>`: a goal longer than the CLI's goal command accepts is
  handed over as a file in the task's directory. Claude Code rejects a `/goal` over 4000
  characters, which every prompt with `--pr` exceeds, so no pull-request task could start;
  the Claude Code launch recipe now passes the limit.

## [0.2.0] - 2026-12-02

### Added

- Playbook: Report an exit status from the tool result (`exit-status`, inner tip), validated in h1-fizzbuzz, h2-gcd.

## [0.1.1] - 2026-12-02

### Fixed

- `autopilot release` approves the workflow runs GitHub holds on the release pull request
  while it waits for the merge, instead of dispatching CI on the branch: the branch rules
  never counted the dispatched checks, so the v0.1.0 release waited for a manual approval.

## [0.1.0] - 2026-12-02

### Added

- Two-tier operation: the outer agent supervises an inner agent that runs in its own tmux
  session (`autopilot-<task-id>`, suffixed when the name is taken) under a `/goal` prompt with
  Policy, Tips and Acceptance criteria.
- `--agent`, `--model` and `--effort` for the inner agent (effort defaults to `medium`). No
  per-CLI adapters: the supervisor composes the launch command from the CLI's `--help`, with
  permissions bypassed by default, and verified commands are kept as launch recipes in the
  playbook (`launch-claude`, `launch-codex`).
- No subagents by default and no nesting ever: the inner session is marked and the CLI refuses
  to supervise from inside it.
- Timely tracking for any CLI: `watch` wakes on an attention pattern or when no new text has
  appeared (timers and spinners are ignored). Resource-aware scheduling (`resources`,
  admission at `launch`) and a hash-chained, redacted evidence ledger.
- The compounding system: obstacles, candidate lessons, and versioned write-back into an
  indexed playbook. Lessons verify themselves: `detect` proves a hit, `applies` proves the
  situation arose, and an avoidance counts only when the situation was observed, the obstacle
  was not, and the round did not fail. Evidence is bound to the lesson's revision, and
  validation needs avoidances in two tasks with no relapse.
- Write-backs travel as pull requests from their own branch, only with push access to the
  repository, and each is recorded as `local`, `pushed`, `open`, `merged` or `closed` so a
  retry resumes where it stopped. Pull requests say which CLI and model produced them.
- A round stays open until the supervisor closes it with a verified outcome (`round`), and
  the lessons a round's prompt carried are snapshotted when the prompt is prepared.
- The ledger keeps a head record so a truncated tail is detected, refuses to append over a
  mismatch until it is recovered on the record, and every report prints the chain tip as an
  anchor to keep elsewhere (`ledger --expect`).
- The evolution report: self-contained HTML, themes (auto, light, dark), languages (English,
  Chinese, Japanese, Korean, plus user-supplied dictionaries).
- The pull-request gate (`pr status`, `pr watch`), shared clones with per-task worktrees,
  secure secret input, and text and image redaction.
- `pr body` checks a pull request description against the repository's pull request
  template, read as a schema: every section is required, and a section can demand a figure.
- Playbook: Run only commands the permission checker can analyse (`plain-commands`, inner tip), validated in g1-temperature, g2-palindrome.
