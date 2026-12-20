# The evolution report

Contents: [Kept current while the task runs](#kept-current-while-the-task-runs) · [Languages](#languages) · [Remembered language and theme](#remembered-language-and-theme) · [analysis.json](#analysisjson) · [The cross-task report](#the-cross-task-report) · [The archive](#the-archive)

Every task has a report at `supervisor/<task>/reports/index.html` from `AP task new` on, kept
current while the task runs ([below](#kept-current-while-the-task-runs)); `AP report <task>`
renders it on request. It is one self-contained file, themes Auto/Light/Dark, every report
language switchable in the page. The page loads no external asset; its one inline script only
remembers the reader's language and theme ([below](#remembered-language-and-theme)).

| Section | Source |
|---|---|
| 1 Executive summary | `analysis.json` + figures computed from the task and ledger |
| 2 Obstacles | sightings; a matrix (obstacle by round) for multi-round tasks, a list otherwise |
| 3 Common and transient | obstacle scope and cause + your attribution |
| 4 Compounding plan | your plans, ranked by leverage |
| 5 Compounding realized | avoided obstacles, lessons recorded, write-backs |
| 6 Appendix | time per round (multi-round), obstacle burn-down, evidence chain |

## Kept current while the task runs

You do not run a command for it. `AP task new` renders the first report and prints its path
as `report:`; give that path to the user at the start, so they can open the file at any moment
and see where the task stands (`AP status <task>` prints it again, and `AP serve` shows it in
its report panel).

**When.** After a command has run, the report is rendered again if the command changed what
the report is made from: `task.json`, the ledger, or `analysis.json`. No list of commands is
kept in the code; the files are compared before and after. In practice that is:

| Group | Commands |
|---|---|
| The round | `task new`, `prompt`, `launch`, `dispatch`, `round`, `stop` |
| Recording | `phase`, `obstacle`, `resolve`, `note`, `lesson add --task`, `ledger --recover` |
| Acting on the session | `send`, `keys`, `choose`, `secret`, and each of them when it is refused (a refusal is an entry) |
| Observing | `watch`, `peek`, `checkpoint watch`, `checkpoint deliver` |
| Compounding | `playbook promote`, for every task that is its evidence |

A command that changed nothing (`status`, `ledger`, `pr status`, an error before anything was
written) renders nothing, with one exception: the session. A report is a file, and the one
rendered while the session was alive would go on saying so after the session is gone. So
`status`, `doctor` and the console (`AP serve`) render an open task's report again when the
session state in its header is not the one tmux reports now, and only then. The inner agent's `checkpoint enter`, `wait` and `review` write
only to its own directory, which the report does not read; the supervisor's side of a
checkpoint is in the ledger and shows. An edit of `analysis.json` shows after the next of
these commands, so update it just before `AP round`.

**What an open task's report says.** Under the title, where the task stood at the refresh
([the standings](supervision.md#where-a-task-stands)): that its session was alive; that its
session has ended and the task was never closed, with the command that closes it (the outcome
then reads "Session ended, not closed" where it would read "In progress"); that tmux could
not say; or that no session was launched yet. What the session was last seen doing follows as
"Last seen ... at <time>, <age> before this refresh", then when the report was last refreshed
(UTC). Nothing in it is said as a present fact beyond that refresh. Without an `analysis.json`, sections 1, 3 and 4 say
"not written yet" and state nothing; everything else is computed from the task and the ledger
and is complete. With one, what you wrote is shown marked as interim. Write it at each round
outcome with `"verdict": "running"`, and with the final verdict after the last round.

**What a refresh is not.** It is not an event of the task: it appends nothing to the ledger
(only `AP report` records a `report` entry), so the chain is exactly what the commands left.
It never fails the command that triggered it and does not change its exit status: when it
cannot render (an `analysis.json` that is not valid, a directory that cannot be written), the
command's result carries one more line, `report: NOT refreshed (<why>)`, and the file keeps
the last state that rendered until the cause is fixed. A refresh that went well prints
nothing. The file is written beside its place and put there by one rename, so a reader never
sees part of a report. Measured on a ledger of 320 entries: about 25 ms per command.

**Languages.** English, the user's locale language, and the languages of the last
`AP report --lang`, each where a dictionary exists; a language without one is left out of a
refresh, where `AP report` refuses.

## Languages

English always. The user's locale language is added automatically (`LANG`, or the macOS
preferred language); add more with `--lang <code>`, for example the language the user writes
in. Bundled chrome dictionaries are in `assets/locales/`. For another language, translate
`assets/locales/en.json` into `$XDG_CONFIG_HOME/autopilot/locales/<code>.json` (by default
`~/.config/autopilot/locales/<code>.json`): a file a person maintains is configuration
([layout.md](layout.md)). It adds a language, or overrides strings of a bundled one, and
`AP report` prints which dictionary each language used.

## Remembered language and theme

Both kinds of page (this report and the cross-task report) keep the language and the theme a
reader chose across a reload. The switches are CSS only, as before: every language is in the
page and the checked radio button decides what shows. One inline script, the only script in
the page, adds the memory:

- **What it stores**: one `localStorage` key, `autopilot.report.prefs`, holding
  `{"lang": "<code>", "theme": "auto | light | dark"}`. Nothing else is stored, no cookie is
  set, and nothing leaves the page: the script makes no request and reads nothing but that key.
- **When**: it reads when the page loads, right after the switches and before any content is
  parsed, so the saved choice applies before the first paint. When the reader picks a language
  or a theme it reads the key again and then writes it, so the other preference is kept.
- **Fallbacks**: without scripting, or with storage that is absent, blocked or throws (private
  modes, some `file:` pages), the page shows the defaults (the first language, Auto) and the
  switches still work until the page is closed. A stored value that is not such an object, or
  names a theme or language the page does not have, is ignored the same way, each half by
  itself: a saved language this report does not offer leaves it in its first language, and
  the saved value is kept for the reports that do offer it.
- **Auto** is a choice like the other two: it is CSS following the system setting, also after
  a reload and when the setting changes while the page is open.
- **Scope**: `localStorage` belongs to an origin, and what a browser makes of a `file:` page
  is its own decision. Observed in Chrome 158.0.8127.89, the one engine this was tried in:
  pages opened from disk shared the key, so a choice made on one task's report showed on
  another task's and on the cross-task report. Where that holds, every local report follows
  the one choice, and any other local page could read or overwrite those two words. A browser
  that gives each local file its own storage would remember per file; none was tried. Served
  over HTTP, the scope is that site.

## analysis.json

Write `supervisor/<task>/analysis.json`, and keep it current: at each round outcome with
verdict `running`, after the last round with the final one. Text is a string (shown in every language) or an
object with one string per report language. Backticks mark code; blank lines split paragraphs.

```json
{
  "verdict": "achieved | partial | failed | running",
  "summary": {"en": "What happened, in three or four sentences.", "zh": "..."},
  "attribution": {"en": "Why the obstacles occurred; which are common and why.", "zh": "..."},
  "obstacles": {
    "<key>": {"title": {"en": "...", "zh": "..."}, "cause": {"en": "...", "zh": "..."}}
  },
  "plans": [
    {"title": {"en": "...", "zh": "..."}, "detail": {"en": "...", "zh": "..."},
     "leverage": "high | medium | low",
     "status": "proposed | trial | validated | promoted",
     "obstacles": ["<key>"]}
  ],
  "compounded": [
    {"title": "...", "detail": "...", "evidence": "ledger #00012"}
  ]
}
```

`obstacles` only translates titles and causes recorded with `AP obstacle`. `AP report`
refuses an analysis with unknown keys, invalid values or a missing translation, and says
which. Rank plans by leverage: what removes the most recurring cost for the least effort.
A plan may also name an `owner` and a `verify` (the next verification); the cross-task report
shows both, and "not recorded" where they are absent.

## The cross-task report

`supervisor/retro/all/index.html` is one more self-contained file in the same form: a
sliding window over the latest 10 closed tasks, ordered by closure time and then by task id.
You do not run a command for it. Three lifecycle commands keep it current:

| Command | What it triggers |
|---|---|
| `AP stop <task>` | queues the update in `retro/state.json` (`pending`), then reconciles, archives what left every window, and renders; prints `retro: ...` |
| `AP report <task>` | reconciles and renders, so an analysis or report written after the task closed is picked up; archives nothing |
| `AP doctor` | the preflight: carries out an update that was queued and cut short, and repairs whatever the cursors show as missed |

A failure in the update never fails the command that triggered it: the result says
`QUEUED`, the update stays in `pending`, and the next trigger carries it out.

**Cursors.** `retro/index.json` keeps, per task, one hash per source (`task.json`,
`ledger.jsonl`, `ledger.head`, `analysis.json`, `reports/index.html`, the content of every
evidence file, and the archive file when the task is archived) beside the facts read from
them. A task is read again exactly when one of its cursors moved, so a missed update is
repaired by comparison and unchanged input writes nothing: no new snapshot, no new history
row. `AP retro status` lists sources that are not reconciled yet; `AP retro refresh --rebuild`
reads every task again.

**What it shows**, each section tagged "Computed" except the synthesis:

| Section | Content |
|---|---|
| 1 Window, scope and provenance | scope, requested and actual sample, cutoff, excluded fixtures and the rule, running and unreadable tasks (in no figure) |
| 2 Tasks and outcomes | achieved, partial and failed alike, each linked to its records |
| 3 Obstacles by task | the most severe sighting per task; no sighting is "not encountered" |
| 4 Recorded costs and data coverage | each figure with what it rests on; a hit without a cost is unknown, not zero |
| 5 Repeated and relapsed obstacles | repeated in the window; relapses over the whole history |
| 6 Remedy revisions | per lesson revision: exposed, avoided, not encountered, unknown |
| 7 Errors that originated with the supervisor | obstacles recorded with `AP obstacle --origin supervisor`, and how many carry no origin |
| 8 Comparison baseline | preceding disjoint window and [matched evaluations](evaluation.md) by family, difficulty and rubric, with first decisions and median time, USD and tokens |
| 9 Ranked actions | unresolved plans of the tasks' analyses over the whole history, with status, owner, next verification |
| 10 Synthesis | yours, and only yours: absent, it says so and adds no narrative and no claim of improvement |
| 11 Evidence and integrity | entries, chain state and tip per task, and every warning |

The window governs presentation only. Relapses and unresolved actions are collected over the
whole history of the scope, lesson validation still reads every `task.json`
([compounding.md](compounding.md)), and timing across tasks is descriptive, not a benchmark.

**Scopes and fixtures.** `AP retro refresh --scope <name> [--window N] [--repo <owner/repo>]
[--lang <code>]` defines or changes a named scope with its own report under
`retro/<name>/`; `--drop` forgets one. `AP retro fixture <task>...` names disposable test
fixtures: no window counts them, and the report states how many were excluded and that
nothing is guessed from a name.

**History.** `index.html` is the latest entry. Every state it has shown is kept beside it as
`<UTC time>-<digest>.html.gz`, with a row in `history.jsonl`; `facts.json` holds the computed
figures. The order of the states is the order of the rows, not of the file names: two states
of the same second sort by digest. To open a snapshot, run `gunzip -k <file>` in that directory: it leaves
`<UTC time>-<digest>.html` next to `index.html`, the page byte for byte, never over the latest
one, and its links hold because it lies where it was rendered for. Delete the `.html` when
you are done; the `.gz` stays. The history row is written first and fixes the snapshot's name
and time, so a refresh cut short at any point is finished by the next one from the same
content and never adds a duplicate.

**Links.** A report links a task only through `supervisor/<task>/records.html`, a small page
that is never archived and is rewritten whenever the task's records are archived or restored.
It says where the records are now and lists them with their hashes, so a link in a snapshot
of any age still leads to them.

**The synthesis.** A repeated obstacle (hit in more than one closed task), a relapse (hit
after it was avoided) and a candidate lesson that newly validates each set `synthesis NEEDED`,
with the reasons and an evidence id. Write `supervisor/retro/analysis.json` with that id in
`covers`; the state returns to "not needed" until new evidence appears, and an analysis that
covers earlier evidence is shown marked as such. Text follows the rules of the per-task file.

```json
{
  "covers": "<evidence id printed by AP stop, AP retro status and the report>",
  "summary": {"en": "What the window shows, and what it does not.", "zh": "..."},
  "findings": [{"title": "...", "detail": "...", "evidence": "n8 ledger #00012"}],
  "actions": [{"title": "...", "detail": "...", "leverage": "high | medium | low",
               "status": "proposed", "owner": "...", "verify": "..."}],
  "supervisor_errors": [{"title": "...", "detail": "...", "tasks": "n9, n11"}]
}
```

## The archive

A closure also rolls over: the raw records of closed tasks that are outside every scope's
window and not among the latest 10 closed tasks (`AP retro archive --keep N` changes that
number) are compressed into `supervisor/archive/<task>.<hash>.tar.gz`, one archive per task.
What may be archived is decided for all scopes together, so narrowing or filtering one report
archives nothing another scope still shows. Running tasks, the inner agent's directory and
worktrees are never touched.

- **Archived**: `ledger.jsonl`, `ledger.head`, `evidence/`, `prompts/`, `analysis.json`,
  `reports/`. **Kept raw**: `task.json`, the small index the task list and lesson validation
  read, and `records.html`.
- **Manifest**: `archive/manifest.json` names each archived task with its title, dates,
  outcome, agent, the archive's name, format, version and hash, and the path, size and
  SHA-256 of every file in it.
- **Order**: the files are read once; the archive is packed, read back and compared byte for
  byte; the manifest is replaced atomically and only then names the new archive (an
  archive's name carries the hash of its content, so the previous one stays valid until that
  moment); only then is each raw file removed, and only if it still holds the archived bytes.
  A failed write or a full disk publishes nothing and removes nothing. A run cut short between
  two steps is repaired by the next one from what is on disk.
- **Locking**: archiving holds the task's lock (`supervisor/<task>/.lock`) from reading the
  files until it has removed them, and every command that writes a task's records holds the
  same lock while it writes and restores the task first if it finds it archived. So `AP note`,
  `AP obstacle`, `AP round` or `AP report` on an archived task continue its chain. A program
  that does not take the lock, a hand edit for example, is not protected against a rollover
  running at that moment; the manifest's hashes and the ledger chain show such a change
  afterwards.
- **A raw file beside an archive** is never dropped, and what happens to it depends on its
  class. *Rewritable* records (`analysis.json`, `reports/`, `prompts/`): the raw file is the
  current one, and the next rollover puts it into the archive in place of the older copy.
  *Append-only* records (`ledger.jsonl`, `ledger.head`, `evidence/`): a raw `ledger.jsonl`
  that begins with exactly the archived bytes is an extension and supersedes it, with its
  head; any other raw file that differs from its archived copy is a conflict. For a task in
  conflict nothing is archived, restored or removed, both versions stay on disk, and
  `AP retro status`, `AP ledger <task>` and the report's warnings name the file until you have
  moved one of them away. A file that changed while it was being archived and could not be
  put back under its name (a newer one had taken it) stays beside it as `.<name>.<id>.apgone`
  and is reported the same way.
- **Reading**: `AP ledger <task>` verifies an archived chain where it is, and the cross-task
  report reads archived tasks the same way: one archive at a time, in memory, nothing
  unpacked to disk. `AP report <task>` restores the task, renders, and leaves it raw until the
  next closure archives it again. `AP retro restore <task>` writes the records back, verified,
  and removes the archive.
- **Honesty**: `AP retro status [--verify]` reports an unknown, missing or corrupt archive,
  and the report lists it among its warnings with the task's figures shown as unknown.
  `AP retro archive` prints the bytes under `supervisor/` before and after, archives and
  indexes included. No ratio is promised: on a small history the indexes and the report
  can take as much as the archive saves.

When an eligible raw archive expires under
[storage maintenance](layout.md#storage-maintenance), the task report keeps
its original URL, `records.html` continues to link to it, and historical facts
remain accessible. If retaining the original rendered HTML would prevent net
storage savings, a compact historical report can replace it at the same URL.
The compact report records the outcome and historically verified ledger, with
a link to the expiry provenance. If neither version saves space after the
receipt and locator are included, maintenance preserves the archive and reports
the reason. The expiry receipt preserves retrospective facts and the verified
ledger tip for a full index rebuild.
`autopilot ledger` identifies an expired chain as currently unverifiable,
`autopilot retro restore` identifies the expiry, and `autopilot report` serves
the retained historical report. A missing or corrupt archive is a different
state and is never recorded as an expiry.
