"""The evolution report: ``supervisor/<task-id>/reports/index.html``.

One self-contained HTML file.  Every language is rendered into the page and
CSS shows the selected one; themes (auto, light, dark) switch the same way.
The template's one inline script only remembers the two choices across a
reload (``localStorage`` key ``autopilot.report.prefs``); nothing leaves the
page, and without scripting the switches work as before.

``Words``    chrome strings and content in every report language.
``Analysis`` the supervisor's own narrative (``analysis.json``), validated.
``Report``   assembles the six sections from task state and the ledger.
"""
from __future__ import annotations

import json
import re
from html import escape
from pathlib import Path
from string import Template
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from . import charts
from .ledger import display_data, iso
from .liveness import NOT_LAUNCHED, Standing, age
from .playbook import BUILT_IN, LessonBook, Playbook
from .runner import Runner
from .task import AVOIDED, BLOCKED, CLEAR, HITS, INEFFICIENT, SCOPES, STATUSES, Task, Timeline
from .tmux import ENDED, KEPT, RUNNING, UNKNOWN, Census

Text = Any  # a string shown in every language, or {language: string}
# What the header says of an open task, by where it stands at the refresh.
LIVE = {RUNNING: "live.running", ENDED: "live.ended", UNKNOWN: "live.unknown", NOT_LAUNCHED: "live.idle"}
LEVERAGE = ("high", "medium", "low")
PLAN_STATUS = ("proposed", "trial", "validated", "promoted")
VERDICTS = ("achieved", "partial", "failed", "running")
INTERVENTIONS = ("send", "keys", "choose", "secret")
IDLE_PHASE = Timeline.QUIET_PHASE
PHASE_ORDER = ("setup", "explore", "working", "implement", "verify", "deliver")


def local_language(env: Mapping[str, str], runner: Runner) -> str:
    """The user's language as a base code (``zh``, ``ja`` ...), ``en`` when unknown."""
    for variable in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = env.get(variable, "")
        if value and value.split(".")[0] not in ("C", "POSIX"):
            return re.split(r"[_.@-]", value)[0].lower()
    preferred = runner.run(["defaults", "read", "-g", "AppleLanguages"])
    found = re.search(r"[A-Za-z]{2,3}", preferred.out) if preferred.ok else None
    return found.group(0).lower() if found else "en"


class Locales:
    """Chrome dictionaries: the bundled ones of the running skill first, then a user's
    own, which add a language or override strings of a bundled one."""

    def __init__(self, *directories: Path):
        self.directories = directories

    def source(self, code: str) -> str:
        """Which dictionary the strings of a loaded language come from, for a command to say."""
        name = code + ".json"
        extra = [directory / name for directory in self.directories[1:] if (directory / name).exists()]
        if not extra:
            return "built-in"
        if not (self.directories[0] / name).exists():
            return "user: %s" % extra[0]
        return "built-in with %d string(s) from %s" % (
            len(json.loads(extra[0].read_text(encoding="utf-8"))), extra[0])

    def available(self) -> List[str]:
        return sorted({path.stem for directory in self.directories
                       for path in directory.glob("*.json")})

    def load(self, code: str) -> Optional[Dict[str, str]]:
        strings: Dict[str, str] = {}
        for directory in self.directories:
            path = directory / (code + ".json")
            if path.exists():
                strings.update(json.loads(path.read_text(encoding="utf-8")))
        return strings or None


class Words:
    def __init__(self, locales: Sequence[Tuple[str, Dict[str, str]]]):
        self.locales = list(locales)
        self.codes = [code for code, _ in self.locales]
        self.english = self.locales[0][1]

    def _wrap(self, rendered: List[str], tag: str) -> str:
        if len(set(rendered)) == 1:
            return rendered[0]
        return "".join('<%s data-l="%s">%s</%s>' % (tag, code, html, tag)
                       for code, html in zip(self.codes, rendered))

    def t(self, key: str, **values: Any) -> str:
        """A chrome string, in every language."""
        return self._wrap([escape(strings.get(key, self.english.get(key, key)).format(**values))
                           for _, strings in self.locales], "span")

    def code(self, key: str, **values: Any) -> str:
        """A chrome string that names a command between backticks, in every language."""
        return self._wrap([self._inline(strings.get(key, self.english.get(key, key)).format(**values))
                           for _, strings in self.locales], "span")

    def phase(self, name: str) -> str:
        key = "phase." + name
        return self.t(key) if key in self.english else escape(name)

    def _pick(self, value: Text, code: str) -> str:
        if isinstance(value, dict):
            return str(value.get(code) or value.get("en") or next(iter(value.values()), ""))
        return str(value or "")

    @staticmethod
    def _inline(text: str) -> str:
        return re.sub(r"`([^`]+)`", r"<code>\1</code>", escape(text))

    def say(self, value: Text) -> str:
        """Supervisor-written content, inline."""
        return self._wrap([self._inline(self._pick(value, code)) for code in self.codes], "span")

    def prose(self, value: Text) -> str:
        """Supervisor-written content as paragraphs."""
        rendered = []
        for code in self.codes:
            paragraphs = [p.strip() for p in self._pick(value, code).split("\n\n") if p.strip()]
            rendered.append("".join("<p>%s</p>" % self._inline(p) for p in paragraphs))
        return self._wrap(rendered, "div")

    def language_css(self) -> str:
        if len(self.codes) < 2:
            return ""
        return "\n".join(':root:has(#lang-%s:checked) [data-l]:not([data-l="%s"]) { display: none; }'
                         % (code, code) for code in self.codes)

    def language_switch(self) -> str:
        if len(self.codes) < 2:
            return ""
        options = "".join(
            '<label><input type="radio" name="lang" value="%s" id="lang-%s"%s>%s</label>'
            % (code, code, " checked" if index == 0 else "", escape(strings.get("_name", code)))
            for index, (code, strings) in enumerate(self.locales))
        return '<div class="switch" role="radiogroup" aria-label="Language">%s</div>' % options


class Analysis:
    """What only the supervisor can say: the summary, the attribution, the plans."""

    KEYS = ("summary", "verdict", "attribution", "obstacles", "plans", "compounded")

    def __init__(self, data: Dict[str, Any]):
        self.data = data

    @classmethod
    def load(cls, path: Path) -> "Analysis":
        """The analysis at ``path``; none written yet is an empty one.  A file that is
        not a JSON object is refused by name, so the supervisor reads what to fix."""
        if not path.exists():
            return cls({})
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as error:
            raise ValueError("%s is not valid JSON (%s)" % (path, error))
        if not isinstance(data, dict):
            raise ValueError("%s must hold a JSON object" % path)
        return cls(data)

    def obstacle(self, item: Dict[str, Any], field: str) -> Text:
        """An obstacle's title or cause, localized here when the supervisor translated it."""
        override = self.data.get("obstacles", {}).get(item["key"], {})
        return override.get(field) or item[field]

    @property
    def plans(self) -> List[Dict[str, Any]]:
        plans = [plan for plan in self.data.get("plans", []) if isinstance(plan, dict)]
        return sorted(plans, key=lambda plan: LEVERAGE.index(plan["leverage"])
                      if plan.get("leverage") in LEVERAGE else len(LEVERAGE))

    def problems(self, languages: Sequence[str]) -> List[str]:
        found = ["unknown key %r" % key for key in self.data if key not in self.KEYS]

        def text(where: str, value: Any, required: bool = False) -> None:
            if value in (None, ""):
                if required:
                    found.append("%s is required" % where)
            elif isinstance(value, dict):
                found.extend("%s has no %r text" % (where, code)
                             for code in languages if not value.get(code))
            elif not isinstance(value, str):
                found.append("%s must be text or {language: text}" % where)

        text("summary", self.data.get("summary"))
        text("attribution", self.data.get("attribution"))
        overrides = self.data.get("obstacles", {})
        if not isinstance(overrides, dict) or not all(isinstance(o, dict) for o in overrides.values()):
            found.append("obstacles must map an obstacle key to {title, cause}")
            overrides = {}
        for key, override in overrides.items():
            text("obstacles.%s.title" % key, override.get("title"))
            text("obstacles.%s.cause" % key, override.get("cause"))
        verdict = self.data.get("verdict")
        if verdict is not None and verdict not in VERDICTS:
            found.append("verdict must be one of %s" % ", ".join(VERDICTS))
        for name in ("plans", "compounded"):
            items = self.data.get(name, [])
            if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
                found.append("%s must be a list of objects" % name)
                continue
            for index, item in enumerate(items):
                where = "%s[%d]" % (name, index)
                text(where + ".title", item.get("title"), required=True)
                text(where + ".detail", item.get("detail"))
                if name == "plans":
                    if item.get("leverage") not in LEVERAGE:
                        found.append("%s.leverage must be one of %s" % (where, ", ".join(LEVERAGE)))
                    if item.get("status", "proposed") not in PLAN_STATUS:
                        found.append("%s.status must be one of %s" % (where, ", ".join(PLAN_STATUS)))
        return found


class Report:
    def __init__(self, task: Task, entries: List[Dict[str, Any]], chain_problems: List[str],
                 analysis: Analysis, words: Words, lessons: LessonBook, playbook: Playbook,
                 version: str, now: float, census: Census):
        self.task = task
        self.standing = Standing.of(task, census, now)
        self.entries = entries
        self.chain_problems = chain_problems
        self.analysis = analysis
        self.w = words
        self.lessons = lessons
        self.playbook = playbook
        self.version = version
        self.now = now
        self.running = task.data["status"] == "open"
        self.rounds = task.data["rounds"]
        self.start = self.rounds[0]["started"] if self.rounds else task.data["created"]
        self.end = task.end(now)
        self.durations = task.timeline.durations(self.end)
        self.series = self._series()

    # -- helpers ---------------------------------------------------------

    def _round_label(self, number: int) -> str:
        return escape(self.rounds[number - 1]["label"]) if 0 < number <= len(self.rounds) else "-"

    def _chip(self, status: str, key: str) -> str:
        return '<span class="chip st-%s"><i></i>%s</span>' % (status, self.w.t(key))

    def _section(self, number: int, anchor: str, *blocks: str) -> str:
        return ('<section id="%s"><div class="head"><span class="no">%02d</span><h2>%s</h2></div>'
                '<div class="content">%s</div></section>'
                % (anchor, number, self.w.t("s%d.title" % number), "".join(blocks)))

    def _empty(self, key: str) -> str:
        return '<p class="empty">%s</p>' % self.w.t(key)

    def _unwritten(self, key: str) -> str:
        """A part only the supervisor writes, and has not: while the task runs it is
        named as not written yet, so that its absence is never read as a finding."""
        return self._empty("analysis.pending" if self.running else key)

    def _interim(self) -> str:
        """The mark on what the supervisor wrote while the task still runs."""
        return '<p class="interim">%s</p>' % self.w.t("analysis.interim") if self.running else ""

    def _live(self) -> str:
        """Said plainly at the top while the task is open: where it stands, and how fresh this is.

        Whether the session is alive was asked of tmux for this refresh and is said
        as of this refresh.  What the session was last seen doing is history: it is
        labelled as last seen, with its time and age.  A session that ended without
        the task being closed is named as that, with the command that closes it.
        The state is also written into the element (``data-session``), so that a
        later look at the task can tell whether this page still agrees (``stated``).
        """
        if not self.running:
            return ""
        standing = self.standing
        lines = ["<b>%s</b>" % self.w.t(LIVE[standing.liveness], reason=standing.detail)]
        if standing.seen_at is not None:
            lines.append(self.w.t("live.seen." + standing.seen, time=iso(standing.seen_at),
                                  age=age(self.now - standing.seen_at)))
        if standing.liveness == ENDED:
            lines.append(self.w.code("live.close", task=self.task.id))
            if standing.detail != KEPT:
                lines.append(self.w.code("live.relaunch", task=self.task.id))
        lines += [self.w.t("live.refreshed", time=iso(self.now)), self.w.t("live.hint")]
        return '<div class="live" data-session="%s">%s%s</div>' % (
            standing.liveness, lines[0], "".join("<span>%s</span>" % line for line in lines[1:]))

    @staticmethod
    def stated(html: str) -> str:
        """The session state a rendered report states in its header; empty when it
        states none: a closed task's report, or one rendered before this was kept."""
        found = re.search(r'<div class="live" data-session="([^"]*)"', html)
        return found.group(1) if found else ""

    def _title(self, item: Dict[str, Any]) -> str:
        return self.w.say(self.analysis.obstacle(item, "title"))

    def _cause(self, item: Dict[str, Any]) -> str:
        cause = self.analysis.obstacle(item, "cause")
        return '<div class="s">%s</div>' % self.w.say(cause) if cause else ""

    def _rounds_seen(self, item: Dict[str, Any], statuses: Sequence[str]) -> str:
        numbers = sorted({s["round"] for s in item["sightings"] if s["status"] in statuses})
        return ", ".join(self._round_label(number) for number in numbers)

    def _series(self) -> List[Tuple[int, str, List[str]]]:
        """``(slot, name, phases)`` in a stable order.  Idle time takes the
        neutral slot; past eight working phases the tail folds into ``other``."""
        seen = {phase for totals in self.durations.values() for phase in totals}
        ordered = [phase for phase in PHASE_ORDER if phase in seen] + sorted(seen - set(PHASE_ORDER))
        active = [phase for phase in ordered if phase != IDLE_PHASE]
        groups = [(phase, [phase]) for phase in active]
        if len(active) > charts.MAX_SERIES:
            keep = charts.MAX_SERIES - 1
            groups = groups[:keep] + [("other", active[keep:])]
        series = [(slot, name, members) for slot, (name, members) in enumerate(groups, start=1)]
        if IDLE_PHASE in seen:
            series.append((charts.NEUTRAL, IDLE_PHASE, [IDLE_PHASE]))
        return series

    def _legend(self) -> str:
        return '<div class="legend">%s</div>' % "".join(
            '<span><i class="sw s%d"></i>%s</span>' % (slot, self.w.phase(name))
            for slot, name, _ in self.series)

    # -- masthead --------------------------------------------------------

    def _verdict(self) -> str:
        verdict = self.analysis.data.get("verdict")
        if verdict not in VERDICTS:
            verdict = "running" if self.task.data["status"] == "open" else "partial"
        # "In progress" is not said of an open task whose session has ended
        return "ended" if verdict == "running" and self.standing.liveness == ENDED else verdict

    def _track(self) -> str:
        marks = self.task.timeline.marks
        if not marks:
            return ""
        slots = {phase: slot for slot, _, members in self.series for phase in members}
        names = {slot: name for slot, name, _ in self.series}
        segments = []
        for index, mark in enumerate(marks):
            until = marks[index + 1]["at"] if index + 1 < len(marks) else self.end
            slot = slots[mark["phase"]]
            segments.append((mark["at"] - self.start, until - self.start, slot, names[slot]))
        rounds = [(item["started"] - self.start, item["label"]) for item in self.rounds]
        markers = [(sighting["at"] - self.start, sighting["status"], item["title"])
                   for item in self.task.obstacles.items for sighting in item["sightings"]]
        return ('<div class="track"><div class="track-head"><span class="label">%s</span>%s</div>'
                '%s</div>' % (self.w.t("track.title"), self._legend(),
                              charts.flight_track(segments, rounds, markers, self.end - self.start)))

    def _figures(self) -> str:
        obstacles = self.task.obstacles
        hit = [item for item in obstacles.items
               if any(s["status"] in HITS for s in item["sightings"])]
        blocked = sum(1 for item in hit if any(s["status"] == BLOCKED for s in item["sightings"]))
        avoided = sum(1 for item in obstacles.items
                      if any(s["status"] == AVOIDED for s in item["sightings"]))
        interventions = sum(1 for entry in self.entries if entry["kind"] in INTERVENTIONS)
        chain = "kpi.evidence.broken" if self.chain_problems else "kpi.evidence.intact"
        figures = [
            ("kpi.duration", charts.duration(self.end - self.start),
             self.w.t("kpi.duration.detail", rounds=len(self.rounds))),
            ("kpi.obstacles", str(len(hit)),
             self.w.t("kpi.obstacles.detail", blocked=blocked, inefficient=len(hit) - blocked)),
            ("kpi.avoided", str(avoided), self.w.t("kpi.avoided.detail")),
            ("kpi.lost", charts.duration(obstacles.cost()), self.w.t("kpi.lost.detail")),
            ("kpi.interventions", str(interventions), self.w.t("kpi.interventions.detail")),
            ("kpi.evidence", str(len(self.entries)), self.w.t(chain)),
        ]
        return '<div class="figures">%s</div>' % "".join(
            '<div class="figure"><span class="label">%s</span><span class="v">%s</span>'
            '<span class="d">%s</span></div>' % (self.w.t(key), value, detail)
            for key, value, detail in figures)

    def _masthead(self) -> str:
        data = self.task.data
        facts = [("meta.agent", escape(data["agent"] or "-")),
                 ("meta.model", escape(data["model"]) if data["model"] else self.w.t("meta.default")),
                 ("meta.effort", escape(data.get("effort") or "-")),
                 ("meta.session", escape(data["session"] or "-")),
                 ("meta.started", iso(self.start))]
        if data["closed"]:
            facts.append(("meta.ended", iso(data["closed"])))
        meta = "".join('<div><dt class="label">%s</dt><dd>%s</dd></div>' % (self.w.t(key), value)
                       for key, value in facts)
        verdict = self._verdict()
        return (
            '<div class="mast"><div class="mast-top"><div><div class="eyebrow">%s</div><h1>%s</h1></div>'
            '<div class="verdict"><span class="label">%s</span>'
            '<span class="state chip st-%s"><i></i>%s</span></div></div>'
            '%s<dl class="facts">%s</dl>%s%s</div>' % (
                self.w.t("title"), escape(data["title"]), self.w.t("verdict.label"), verdict,
                self.w.t("verdict." + verdict), self._live(), meta, self._track(), self._figures()))

    # -- sections --------------------------------------------------------

    def _summary(self) -> str:
        summary = self.analysis.data.get("summary")
        body = (self._interim() + '<div class="prose lead">%s</div>' % self.w.prose(summary) if summary
                else self._unwritten("summary.pending"))
        return self._section(1, "summary", body)

    def _obstacles(self) -> str:
        obstacles = self.task.obstacles
        if not obstacles.items:
            return self._section(2, "obstacles", self._empty("obstacles.none"))
        legend = '<div class="legend">%s</div>' % "".join(
            self._chip(status, "status." + status) for status in STATUSES + (CLEAR,))
        if len(self.rounds) > 1:
            numbers = [r["n"] for r in self.rounds]
            head = "".join("<th>%s</th>" % self._round_label(n) for n in numbers)
            rows = "".join(
                "<tr><th>%s<small>%s · %s</small></th>%s</tr>" % (
                    self._title(item), escape(item["key"]), self.w.t("scope." + item["scope"]),
                    "".join("<td>%s</td>" % self._chip(cell, "status." + cell) for cell in cells))
                for item, cells in obstacles.matrix(numbers))
            body = ('<div class="scroll"><table class="matrix"><thead><tr><th>%s</th>%s</tr>'
                    '</thead><tbody>%s</tbody></table></div>'
                    % (self.w.t("obstacles.obstacle"), head, rows))
        else:
            body = '<ul class="rows">%s</ul>' % "".join(
                self._obstacle_item(item, obstacles.cell(item, 1)) for item in obstacles.items)
        return self._section(2, "obstacles", legend, body)

    def _obstacle_item(self, item: Dict[str, Any], status: str) -> str:
        cost = sum(s["cost"] for s in item["sightings"])
        lost = "<span>%s</span>" % self.w.t("obstacles.lost", time=charts.duration(cost)) if cost else ""
        return ('<li>%s<div><div class="t">%s</div>%s<div class="m">%s</div></div>'
                '<div class="side">%s<span class="tag">%s</span></div></li>'
                % (self._chip(status, "status." + status), self._title(item), self._cause(item),
                   escape(item["key"]), lost, self.w.t("scope." + item["scope"])))

    def _scopes(self) -> str:
        groups = []
        for scope in SCOPES:
            items = [item for item in self.task.obstacles.items if item["scope"] == scope]
            rows = "".join(
                '<li><div><div class="t">%s</div>%s<div class="m">%s</div></div></li>' % (
                    self._title(item), self._cause(item),
                    self.w.t("scope.seen", rounds=self._rounds_seen(item, STATUSES)))
                for item in items)
            groups.append(
                '<div class="group"><h3>%s<span class="n">%d</span></h3><p class="hint">%s</p>%s</div>' % (
                    self.w.t("scope." + scope), len(items), self.w.t("scope.%s.hint" % scope),
                    '<ul class="rows plain">%s</ul>' % rows if rows else self._empty("scope.none")))
        attribution = self.analysis.data.get("attribution")
        prose = (self._interim() + '<div class="prose">%s</div>' % self.w.prose(attribution) if attribution
                 else self._unwritten("summary.pending"))
        return self._section(3, "scope", prose, '<div class="split">%s</div>' % "".join(groups))

    def _plans(self) -> str:
        plans = self.analysis.plans
        if not plans:  # with an analysis, "none proposed" is its statement; without one, nothing is said
            return self._section(4, "plans", self._empty("plans.none") if self.analysis.data
                                 else self._unwritten("plans.none"))
        rows = []
        for plan in plans:
            level = plan.get("leverage", "low")
            filled = len(LEVERAGE) - LEVERAGE.index(level) if level in LEVERAGE else 0
            cells = "".join('<b class="%s"></b>' % ("on" if index < filled else "")
                            for index in range(len(LEVERAGE)))
            status = plan.get("status", "proposed")
            keys = plan.get("obstacles") or []
            addresses = ('<div class="m">%s: %s</div>' % (
                self.w.t("plan.addresses"), escape(", ".join(keys))) if keys else "")
            detail = '<div class="s">%s</div>' % self.w.say(plan["detail"]) if plan.get("detail") else ""
            rows.append(
                '<li><div><div class="t">%s</div>%s%s</div><div class="side">'
                '<span class="meter"><span class="cells">%s</span>%s</span>'
                '<span class="tag">%s</span></div></li>' % (
                    self.w.say(plan.get("title")), detail, addresses, cells,
                    self.w.t("leverage." + level) if level in LEVERAGE else "",
                    self.w.t("plan." + status) if status in PLAN_STATUS else escape(str(status))))
        return self._section(4, "plans", self._interim(), '<ol class="rows ranked">%s</ol>' % "".join(rows))

    def _compounded(self) -> str:
        rows = []
        in_force = self.lessons.in_force(self.playbook)  # each lesson with its source: built-in or candidate
        for item in self.task.obstacles.items:
            rounds = self._rounds_seen(item, (AVOIDED,))
            if not rounds:
                continue
            lesson, _root, source = in_force.get(item["key"], (None, None, ""))
            verdict = self.lessons.verdict(item["key"])
            state = "promoted" if source == BUILT_IN else ("validated" if verdict.validated else "trial")
            rows.append(self._gain(escape(lesson.title) if lesson else self._title(item),
                                   self.w.t("compound.avoided", rounds=rounds),
                                   escape(item["key"]) + (" · " + self.w.t("source." + source) if source else ""),
                                   self.w.t("plan." + state)))
        for entry in self.entries:
            data = entry["data"]
            what = {"lesson": self.w.t("compound.lesson"),
                    "promotion": self.w.t("compound.promoted")
                    }.get(entry["kind"])
            if what:
                rows.append(self._gain(escape(str(data.get("title") or data.get("key", ""))), what,
                                       "%s · #%05d" % (escape(str(data.get("key", ""))), entry["seq"])))
        for item in self.analysis.data.get("compounded", []):
            rows.append(self._gain(self.w.say(item.get("title")),
                                   self.w.say(item["detail"]) if item.get("detail") else "",
                                   escape(str(item.get("evidence") or ""))))
        body = '<ul class="rows plain">%s</ul>' % "".join(rows) if rows else self._empty("compound.none")
        return self._section(5, "compounded", body)

    @staticmethod
    def _gain(title: str, detail: str, meta: str, tag: str = "") -> str:
        return ('<li><div><div class="t">%s</div>%s%s</div>%s</li>' % (
            title, '<div class="s">%s</div>' % detail if detail else "",
            '<div class="m">%s</div>' % meta if meta else "",
            '<div class="side"><span class="tag">%s</span></div>' % tag if tag else ""))

    def _time_figure(self) -> str:
        rows, table = [], []
        for item in self.rounds:
            totals = self.durations.get(item["n"], {})
            spent = [sum(totals.get(phase, 0.0) for phase in members) for _, _, members in self.series]
            rows.append((item["label"], [(slot, name, seconds) for (slot, name, _), seconds
                                         in zip(self.series, spent)]))
            table.append('<tr><th>%s</th>%s<td class="num">%s</td></tr>' % (
                escape(item["label"]),
                "".join('<td class="num">%s</td>' % charts.duration(seconds) for seconds in spent),
                charts.duration(sum(spent))))
        head = "".join('<th class="num">%s</th>' % self.w.phase(name) for _, name, _ in self.series)
        return (
            '<figure><figcaption><b>%s</b><span>%s</span></figcaption>%s%s'
            '<details><summary>%s</summary><div class="scroll"><table><thead><tr><th>%s</th>%s'
            '<th class="num">%s</th></tr></thead><tbody>%s</tbody></table></div></details></figure>' % (
                self.w.t("appendix.time"), self.w.t("appendix.time.hint"), self._legend(),
                charts.stacked_bars(rows), self.w.t("appendix.table"), self.w.t("col.round"),
                head, self.w.t("col.total"), "".join(table)))

    def _burn_figure(self) -> str:
        obstacles = self.task.obstacles
        if len(self.rounds) > 1:
            points = [(float(item["n"]), obstacles.count(item["n"], HITS)) for item in self.rounds]
            ticks = [(float(item["n"]), item["label"]) for item in self.rounds]
            hint, step, column = "appendix.burndown.rounds", False, "col.round"
            table = [(escape(item["label"]), count) for item, (_, count) in zip(self.rounds, points)]
        else:
            series = obstacles.open_over_time(self.start, max(self.end, self.start + 60))
            points = [((at - self.start) / 60.0, count) for at, count in series]
            last = points[-1][0]
            ticks = [(value, charts.number(value)) for value in charts.nice_ticks(last) if value <= last]
            hint, step, column = "appendix.burndown.time", True, "col.minute"
            table = [(charts.number(round(x, 1)), count) for x, count in points]
        rows = "".join('<tr><th>%s</th><td class="num">%d</td></tr>' % row for row in table)
        return (
            '<figure><figcaption><b>%s</b><span>%s</span></figcaption>%s'
            '<details><summary>%s</summary><div class="scroll"><table><thead><tr><th>%s</th>'
            '<th class="num">%s</th></tr></thead><tbody>%s</tbody></table></div></details></figure>' % (
                self.w.t("appendix.burndown"), self.w.t(hint),
                charts.burn_down(points, ticks, step, self.w.english["appendix.burndown.series"]),
                self.w.t("appendix.table"), self.w.t(column), self.w.t("col.open"), rows))

    def _evidence_figure(self) -> str:
        chain = "kpi.evidence.broken" if self.chain_problems else "kpi.evidence.intact"
        status = "blocked" if self.chain_problems else "avoided"
        rows = "".join(
            "<tr><td>%05d</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                entry["seq"], escape(entry["ts"]), escape(entry["kind"]),
                escape(_brief(display_data(entry))), escape(entry["hash"][:12]))
            for entry in self.entries)
        problems = "".join("<p>%s</p>" % escape(problem) for problem in self.chain_problems)
        if self.entries:  # the anchor: kept outside the ledger's directory, it exposes truncation
            problems += '<p class="anchor">%s</p>' % self.w.t(
                "appendix.evidence.tip", hash=self.entries[-1]["hash"][:16])
        return (
            '<figure><figcaption><b>%s</b><span>%s</span></figcaption>'
            '<span class="chip st-%s"><i></i>%s</span>%s<details><summary>%s</summary>'
            '<div class="scroll"><table class="ledger"><thead><tr><th>%s</th><th>%s</th><th>%s</th>'
            '<th>%s</th><th>%s</th></tr></thead><tbody>%s</tbody></table></div></details></figure>' % (
                self.w.t("appendix.evidence"),
                self.w.t("appendix.evidence.hint", count=len(self.entries)),
                status, self.w.t(chain), problems, self.w.t("appendix.ledger"),
                self.w.t("col.seq"), self.w.t("col.time"), self.w.t("col.kind"),
                self.w.t("col.detail"), self.w.t("col.hash"), rows))

    def _appendix(self) -> str:
        figures = [self._time_figure()] if len(self.rounds) > 1 else []
        figures += [self._burn_figure(), self._evidence_figure()]
        return self._section(6, "appendix", *figures)

    def render(self, template: str, css: str) -> str:
        sections = "\n".join([self._summary(), self._obstacles(), self._scopes(), self._plans(),
                              self._compounded(), self._appendix()])
        footer = "<span>%s</span><span>%s</span>" % (
            self.w.t("footer.generated", version=self.version, time=iso(self.now)),
            self.w.t("footer.redacted"))
        return Template(template).substitute(
            version=escape(self.version),
            title="%s · %s" % (escape(self.task.data["title"]), escape(self.w.english["title"])),
            css=css, language_css=self.w.language_css(),
            language_switch=self.w.language_switch(), task_id=escape(self.task.id),
            theme_auto=self.w.t("theme.auto"), theme_light=self.w.t("theme.light"),
            theme_dark=self.w.t("theme.dark"), masthead=self._masthead(), body=sections,
            footer=footer)


def _brief(data: Dict[str, Any], limit: int = 160) -> str:
    text = "; ".join("%s=%s" % (key, value if isinstance(value, (str, int, float)) else
                                 json.dumps(value, ensure_ascii=False))
                     for key, value in data.items())
    return text if len(text) <= limit else text[:limit - 1] + "…"
