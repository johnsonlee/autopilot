"""The cross-task report: ``supervisor/retro/<scope>/index.html``.

One self-contained HTML file in the form of the per-task report (same
template, stylesheet, languages and themes), rendered from what
``Retro.summarize`` computed.  Every section but one states computed facts
and is tagged so; the supervisor's synthesis has a section of its own, and
when there is none the report says so and adds nothing: no narrative, no
claim that anything improved.  A figure nothing could supply is shown as
unknown, never as zero.
"""
from __future__ import annotations

from html import escape
from string import Template
from typing import Any, Callable, Dict, List, Optional, Sequence

from . import charts
from .archive import LOCATOR
from .ledger import iso
from .report import LEVERAGE, Words
from .retro import EXPOSED, UNKNOWN, english
from .task import AVOIDED, CLEAR, OUTCOMES, STATUSES

SECTIONS = 11
ACTION_STATUS = ("proposed", "trial", "validated", "promoted")


class CrossAnalysis:
    """The supervisor's synthesis (``supervisor/retro/analysis.json``), validated."""

    KEYS = ("covers", "summary", "findings", "actions", "supervisor_errors")
    LISTS = ("findings", "actions", "supervisor_errors")

    def __init__(self, data: Dict[str, Any]):
        self.data = data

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
        for name in self.LISTS:
            items = self.data.get(name, [])
            if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
                found.append("%s must be a list of objects" % name)
                continue
            for index, item in enumerate(items):
                where = "%s[%d]" % (name, index)
                text(where + ".title", item.get("title"), required=True)
                text(where + ".detail", item.get("detail"))
                if name == "actions" and item.get("leverage") not in LEVERAGE:
                    found.append("%s.leverage must be one of %s" % (where, ", ".join(LEVERAGE)))
        return found


class CrossReport:
    def __init__(self, summary: Dict[str, Any], analysis: Dict[str, Any], words: Words,
                 version: str, at: str):
        self.s = summary
        self.a = analysis
        self.w = words
        self.version = version
        self.at = at
        self.tasks = summary["tasks"]
        self.totals = summary["totals"]

    # -- helpers ---------------------------------------------------------

    def _t(self, key: str, **values: Any) -> str:
        return self.w.t("x." + key, **values)

    def _chip(self, status: str, label: str) -> str:
        return '<span class="chip st-%s"><i></i>%s</span>' % (status, label)

    def _status(self, status: str) -> str:
        return self._chip(status, self.w.t("status." + status) if status in STATUSES + (CLEAR,)
                          else self._t("status." + status))

    def _known(self, value: Optional[float], show: Callable[[Any], str] = str) -> str:
        """A figure, or the word for one that nothing could supply."""
        return self._status(UNKNOWN) if value is None else escape(show(value))

    def _cost(self, costed: int, cost: float) -> Optional[float]:
        return cost if costed else None

    def _section(self, number: int, anchor: str, *blocks: str, analysis: bool = False) -> str:
        kind = "analysis" if analysis else "computed"
        return ('<section id="%s"><div class="head"><span class="no">%02d</span><h2>%s</h2>'
                '<span class="tag by-%s">%s</span></div><div class="content">%s</div></section>'
                % (anchor, number, self._t("s%d" % number), kind, self._t("by." + kind),
                   "".join(blocks)))

    def _note(self, key: str, **values: Any) -> str:
        return '<p class="note">%s</p>' % self._t(key, **values)

    def _empty(self, key: str, **values: Any) -> str:
        return '<p class="empty">%s</p>' % self._t(key, **values)

    @staticmethod
    def _table(head: Sequence[str], rows: Sequence[Sequence[str]], style: str = "") -> str:
        body = "".join("<tr><th>%s</th>%s</tr>" % (row[0], "".join("<td>%s</td>" % cell
                                                                    for cell in row[1:]))
                       for row in rows)
        return ('<div class="scroll"><table%s><thead><tr>%s</tr></thead><tbody>%s</tbody></table>'
                '</div>' % (' class="%s"' % style if style else "",
                            "".join("<th>%s</th>" % cell for cell in head), body))

    @staticmethod
    def _ids(task_ids: Sequence[str]) -> str:
        return ", ".join("<code>%s</code>" % escape(task_id) for task_id in task_ids)

    def _rows(self, items: Sequence[str], ranked: bool = False) -> str:
        return '<%s class="rows %s">%s</%s>' % ("ol" if ranked else "ul",
                                                "ranked" if ranked else "plain", "".join(items),
                                                "ol" if ranked else "ul")

    @staticmethod
    def _row(title: str, detail: str = "", meta: str = "", side: Sequence[str] = ()) -> str:
        return '<li><div><div class="t">%s</div>%s%s</div>%s</li>' % (
            title, '<div class="s">%s</div>' % detail if detail else "",
            '<div class="m">%s</div>' % meta if meta else "",
            '<div class="side">%s</div>' % "".join(side) if side else "")

    def _tag(self, label: str) -> str:
        return '<span class="tag">%s</span>' % label

    # -- masthead --------------------------------------------------------

    def _synthesis_state(self) -> str:
        if self.s["synthesis"]["needed"]:
            return self._chip("inefficient", self._t("synthesis.needed"))
        if self.a:
            return self._chip("avoided", self._t("synthesis.current"))
        return self._chip("clear", self._t("synthesis.none"))

    def _masthead(self) -> str:
        totals, scope = self.totals, self.s["scope"]
        outcomes = " · ".join(str(totals["outcomes"][outcome]) for outcome in OUTCOMES)
        figures = [
            ("fig.sample", str(self.s["sample"]), self._t("fig.sample.detail", window=scope["window"])),
            ("fig.outcomes", outcomes, self._t("fig.outcomes.detail")),
            ("fig.hits", str(totals["hits"]), self._t("fig.hits.detail", obstacles=totals["obstacles_hit"])),
            ("fig.cost", self._known(self._cost(totals["costed_hits"], totals["cost"]), charts.duration),
             self._t("cover.hits", known=totals["costed_hits"], total=totals["hits"])),
            ("fig.interventions", self._known(totals["interventions"]),
             self._t("cover.ledgers", known=totals["ledgers"], total=totals["tasks"])),
            ("fig.evidence", self._known(totals["entries"]),
             self._t("fig.evidence.detail", broken=totals["broken_chains"])),
        ]
        return (
            '<div class="mast"><div class="mast-top"><div><div class="eyebrow">%s</div><h1>%s</h1>'
            '</div><div class="verdict"><span class="label">%s</span><span class="state">%s</span>'
            '</div></div><div class="figures">%s</div></div>' % (
                self._t("title"), self._t("h1", sample=self.s["sample"]),
                self._t("synthesis.label"), self._synthesis_state(),
                "".join('<div class="figure"><span class="label">%s</span><span class="v">%s</span>'
                        '<span class="d">%s</span></div>' % (self._t(key), value, detail)
                        for key, value, detail in figures)))

    # -- sections --------------------------------------------------------

    def _window(self) -> str:
        scope, cutoff = self.s["scope"], self.s["cutoff"]
        facts = [
            ("window.scope", "<code>%s</code>" % escape(scope["name"])),
            ("window.repo", "<code>%s</code>" % escape(scope["repo"]) if scope["repo"]
             else self._t("window.repo.all")),
            ("window.size", self._t("window.size.value", window=scope["window"],
                                    sample=self.s["sample"], closed=self.s["closed"])),
            ("window.cutoff", self._t("window.cutoff.value", start=iso(cutoff["from"]),
                                      end=iso(cutoff["to"]), last=cutoff["last"]) if cutoff
             else self._t("window.cutoff.none")),
            ("window.fixtures", self._t("window.fixtures.value", count=self.s["fixtures"])),
            ("window.running", self._t("window.running.value", count=len(self.s["running"]))
             + " " + self._ids([task_id for task_id, _title in self.s["running"]])),
            ("window.unknown", self._t("window.unknown.value", count=len(self.s["unknown"]))
             + " " + self._ids(self.s["unknown"])),
            ("window.generated", escape(self.at)),
        ]
        table = self._table([self._t("col.fact"), self._t("col.value")],
                            [[self._t(key), value] for key, value in facts])
        notes = "".join(self._note(key) for key in (
            "note.order", "note.sources", "note.governs", "note.timing", "note.overlap"))
        return self._section(1, "window", table, notes)

    def _report_link(self, task: Dict[str, Any]) -> str:
        """A task's records by their one stable address: its locator page.

        Never a raw file and never an archive: either can be gone tomorrow
        (archived, restored, archived again under another name), and this
        report is kept as a dated snapshot.  The locator is rewritten whenever
        the records move and says where they are and how to read them.
        """
        link = '<a href="../../%s/%s">%s</a>' % (escape(task["id"]), LOCATOR, self._t(
            "link.report" if task["report"] else "link.none"))
        return link + (" " + self._tag(self._t("link.archived")) if task["archive"] else "")

    def _tasks(self) -> str:
        if not self.tasks:
            return self._section(2, "tasks", self._empty("tasks.none"))
        rows = [[
            "%s<small>%s</small>" % (escape(task["title"]), escape(task["id"])),
            self._chip(task["outcome"], self.w.t("verdict." + task["outcome"])),
            escape(iso(task["closed"])), str(task["rounds"]), charts.duration(task["duration"]),
            str(task["hits"]), self._known(task["cost"] or None, charts.duration) if task["hits"]
            else "-", self._report_link(task)] for task in self.tasks]
        head = [self._t(key) for key in ("col.task", "col.outcome", "col.closed", "col.rounds",
                                         "col.duration", "col.hits", "col.cost", "col.report")]
        return self._section(2, "tasks", self._table(head, rows))

    def _matrix(self) -> str:
        if not self.s["matrix"]:
            return self._section(3, "matrix", self._empty("matrix.none"))
        legend = '<div class="legend">%s</div>' % "".join(
            self._status(status) for status in STATUSES + (CLEAR,))
        head = [self.w.t("obstacles.obstacle")] + ["<code>%s</code>" % escape(task["id"])
                                                   for task in self.tasks]
        rows = [["%s<small>%s</small>" % (escape(row["title"]), escape(row["key"]))]
                + [self._status(cell) for cell in row["cells"]] for row in self.s["matrix"]]
        return self._section(3, "matrix", legend, self._table(head, rows, "matrix"),
                             self._note("matrix.note"))

    def _figures(self, totals: Dict[str, Any]) -> List[List[str]]:
        """The descriptive figures of a set of tasks, each with what it rests on."""
        tasks = totals["tasks"]
        return [
            [self._t("cost.recorded"),
             self._known(self._cost(totals["costed_hits"], totals["cost"]), charts.duration),
             self._t("cover.hits", known=totals["costed_hits"], total=totals["hits"])],
            [self._t("cost.interventions"), self._known(totals["interventions"]),
             self._t("cover.ledgers", known=totals["ledgers"], total=tasks)],
            [self._t("cost.entries"), self._known(totals["entries"]),
             self._t("cover.ledgers", known=totals["ledgers"], total=tasks)],
            [self._t("cost.chains"), str(totals["broken_chains"]),
             self._t("cover.ledgers", known=totals["ledgers"], total=tasks)],
            [self._t("cost.duration"), charts.duration(totals["duration"]), self._t("cover.descriptive")],
            [self._t("cost.analyses"), str(totals["analyses"]),
             self._t("cover.tasks", known=totals["analyses"], total=tasks)],
            [self._t("cost.reports"), str(totals["reports"]),
             self._t("cover.tasks", known=totals["reports"], total=tasks)],
        ]

    def _costs(self) -> str:
        head = [self._t("col.figure"), self._t("col.value"), self._t("col.coverage")]
        return self._section(4, "costs", self._table(head, self._figures(self.totals)),
                             self._note("cost.note"))

    def _repeated(self) -> str:
        repeated = [self._row(
            escape(item["title"]),
            self._t("repeated.detail", tasks=len(item["tasks"]), sample=self.s["sample"],
                    history=item["history"]) + " " + self._ids(item["tasks"]),
            escape(item["key"]),
            [self._known(self._cost(item["costed"], item["cost"]), charts.duration),
             self._tag(self._t("cover.hits", known=item["costed"], total=item["hits"]))])
            for item in self.s["repeated"]]
        relapses = [self._row(
            "<code>%s</code>" % escape(item["key"]),
            self._t("relapse.detail", task=item["task"], time=iso(item["at"])),
            escape(item["revision"] or "-"),
            [self._tag(self._t("in.window" if item["in_window"] else "out.window"))])
            for item in self.s["relapses"]]
        return self._section(
            5, "repeated",
            "<h3>%s</h3>" % self._t("repeated.title"),
            self._rows(repeated) if repeated else self._empty("repeated.none"),
            "<h3>%s</h3>" % self._t("relapse.title"),
            self._rows(relapses) if relapses else self._empty("relapse.none"),
            self._note("relapse.note"))

    def _revisions(self) -> str:
        if not self.s["revisions"]:
            return self._section(6, "revisions", self._empty("revisions.none"),
                                 self._note("revisions.unattributed", count=self.s["unattributed"]))
        unknown = self.s["unknown"]

        def cell(tasks: Sequence[str]) -> str:
            return "%d %s" % (len(tasks), self._ids(tasks))

        rows = [["<code>%s</code><small>%s</small>" % (escape(row["key"]), escape(row["revision"])),
                 cell(row[EXPOSED]) + " " + self._t("revisions.hit", count=len(row["hit"])),
                 cell(row[AVOIDED]), cell(row[CLEAR]), cell(unknown)] for row in self.s["revisions"]]
        head = [self._t("col.revision")] + [self._status(status)
                                            for status in (EXPOSED, AVOIDED, CLEAR, UNKNOWN)]
        return self._section(6, "revisions", self._table(head, rows), self._note("revisions.note"),
                             self._note("revisions.unattributed", count=self.s["unattributed"]))

    def _supervisor(self) -> str:
        origins = self.s["origins"]
        rows = [self._row(escape(item["title"]),
                          self._t("origin.detail", task=item["task"], hits=item["hits"]),
                          escape(item["key"]),
                          [self._known(self._cost(item["costed"], item["cost"]), charts.duration)])
                for item in origins["supervisor"]]
        return self._section(
            7, "supervisor", self._rows(rows) if rows else self._empty("origin.none"),
            self._note("origin.coverage", known=origins["recorded"], total=origins["of"]))

    def _evaluation(self) -> str:
        """Show the same family, difficulty and rubric together, with each denominator."""
        evaluation = self.s.get("evaluation", {})
        if not evaluation.get("groups"):
            return ""
        rows = []
        for group in evaluation["groups"]:
            title = "%s<small>%s · %s</small>" % tuple(
                escape(group[key]) for key in ("family", "difficulty", "rubric"))
            for period, label in (("current", "base.window"), ("baseline", "base.previous")):
                stats = group[period]
                count = stats["tasks"]
                if not count:
                    continue
                first = stats["first_pass"]
                rate = self._known(first["rate"], "{:.1%}".format)
                if first["known"]:
                    rate += "<small>%d/%d</small>" % (first["passed"], first["known"])
                row = [title, "%s<small>n=%d</small>" % (self._t(label), count), rate]
                for key, show in (("seconds", charts.duration), ("cost_usd", "{:.6g}".format),
                                  ("tokens", charts.number)):
                    metric = stats[key]
                    row.append("%s<small>%d/%d</small>" % (
                        self._known(metric["median"], show), metric["known"], count))
                rows.append(row)
        head = [self._t("eval." + key) for key in ("group", "window", "first", "time", "usd", "tokens")]
        return self._table(head, rows) + self._note(
            "eval.note", current=evaluation["unclassified"], previous=evaluation["baseline_unclassified"])

    def _baseline(self) -> str:
        baseline, size = self.s["baseline"], self.s["scope"]["window"]
        if not baseline["totals"]:
            return self._section(8, "baseline", self._evaluation(), self._empty("baseline.none"),
                                 self._note("baseline.note"))
        blocks = []
        if len(baseline["tasks"]) < size or self.s["sample"] < size:
            blocks.append('<p class="warn">%s</p>' % self._t(
                "baseline.insufficient", have=len(baseline["tasks"]), need=size))

        def figures(totals: Dict[str, Any]) -> List[str]:
            return [str(totals["tasks"]),
                    " · ".join(str(totals["outcomes"][outcome]) for outcome in OUTCOMES),
                    str(totals["rounds"]), str(totals["obstacles_hit"]), str(totals["hits"]),
                    str(totals["avoided"])] + [
                        "%s <small>%s</small>" % (row[1], row[2]) for row in self._figures(totals)[:5]]

        labels = [self._t(key) for key in ("base.tasks", "base.outcomes", "base.rounds",
                                           "base.obstacles", "base.hits", "base.avoided",
                                           "cost.recorded", "cost.interventions", "cost.entries",
                                           "cost.chains", "cost.duration")]
        rows = [list(row) for row in zip(labels, figures(self.totals), figures(baseline["totals"]))]
        blocks.append(self._evaluation())
        blocks.append(self._table([self._t("col.figure"), self._t("base.window"),
                                   self._t("base.previous")], rows))
        blocks.append('<p class="note">%s %s</p>' % (self._t("base.previous.tasks"),
                                                     self._ids(baseline["tasks"])))
        return self._section(8, "baseline", *blocks, self._note("baseline.note"))

    def _action(self, action: Dict[str, Any], source: str = "") -> str:
        level, status = action.get("leverage"), action.get("status", "proposed")
        side = [self._tag(self.w.t("plan." + status) if status in ACTION_STATUS
                          else escape(str(status)))]
        if level in LEVERAGE:
            side.append(self.w.t("leverage." + level))
        who = "%s: %s · %s: %s" % (
            self._t("action.owner"),
            self.w.say(action["owner"]) if action.get("owner") else self._t("not.recorded"),
            self._t("action.verify"),
            self.w.say(action["verify"]) if action.get("verify") else self._t("not.recorded"))
        return self._row(self.w.say(action.get("title")),
                         self.w.say(action["detail"]) if action.get("detail") else "",
                         who + source, side)

    def _actions(self) -> str:
        rows = [self._action(action, " · %s %s · %s" % (
            self._t("action.from"), self._ids(action["tasks"]),
            self._t("in.window" if action["in_window"] else "out.window")))
            for action in self.s["actions"]]
        return self._section(9, "actions",
                             self._rows(rows, ranked=True) if rows else self._empty("actions.none"),
                             self._note("actions.note"))

    def _synthesis(self) -> str:
        state = self.s["synthesis"]
        blocks = ['<p class="note">%s %s</p>' % (self._synthesis_state(), self._t(
            "synthesis.evidence", id=state["id"] or "-", since=state["since"] or "-"))]
        if state["reasons"]:
            blocks.append('<ul class="signals">%s</ul>' % "".join(
                "<li><code>%s</code></li>" % escape(reason) for reason in state["reasons"]))
        if not self.a:
            return self._section(10, "synthesis", *blocks, self._empty("synthesis.absent"),
                                 analysis=True)
        if not self.s["analysis_current"]:
            blocks.append('<p class="warn">%s</p>' % self._t(
                "synthesis.stale", covers=str(self.a.get("covers") or "-")))
        if self.a.get("summary"):
            blocks.append('<div class="prose lead">%s</div>' % self.w.prose(self.a["summary"]))
        for name in CrossAnalysis.LISTS:
            items = self.a.get(name, [])
            if name == "actions":
                order = sorted(items, key=lambda item: LEVERAGE.index(item["leverage"]))
                rows = [self._action(item) for item in order]
            else:
                rows = [self._row(self.w.say(item.get("title")),
                                  self.w.say(item["detail"]) if item.get("detail") else "",
                                  escape(english(item.get("evidence") or item.get("tasks") or "")))
                        for item in items]
            if rows:
                blocks += ["<h3>%s</h3>" % self._t("synthesis." + name),
                           self._rows(rows, ranked=name == "actions")]
        return self._section(10, "synthesis", *blocks, analysis=True)

    def _evidence(self) -> str:
        rows = []
        for task in self.tasks:
            ledger = task["ledger"] or {"entries": None, "chain": UNKNOWN, "tip": ""}
            chain = {"intact": self._chip("avoided", self.w.t("kpi.evidence.intact")),
                     "expired": self._chip("clear", self.w.t("kpi.evidence.expired")),
                     "broken": self._chip("blocked", self.w.t("kpi.evidence.broken"))
                     }.get(ledger["chain"], self._status(UNKNOWN))
            where = '<a href="../../%s/%s">%s</a> <code>autopilot ledger %s</code>' % (
                escape(task["id"]), LOCATOR, self._t("link.records"), escape(task["id"]))
            rows.append(["<code>%s</code>" % escape(task["id"]), self._known(ledger["entries"]),
                         chain, "<code>%s</code>" % escape(ledger["tip"] or "-"), where])
        warnings = self.s["warnings"] + self.s["failed"]
        listing = ('<ul class="signals">%s</ul>' % "".join("<li>%s</li>" % escape(warning)
                                                            for warning in warnings)
                   if warnings else self._empty("warnings.none"))
        head = [self._t(key) for key in ("col.task", "cost.entries", "col.chain", "col.tip",
                                         "col.where")]
        return self._section(11, "evidence",
                             self._table(head, rows) if rows else self._empty("tasks.none"),
                             "<h3>%s</h3>" % self._t("warnings.title"), listing,
                             self._note("evidence.note"))

    def render(self, template: str, css: str) -> str:
        sections = "\n".join([
            self._window(), self._tasks(), self._matrix(), self._costs(), self._repeated(),
            self._revisions(), self._supervisor(), self._baseline(), self._actions(),
            self._synthesis(), self._evidence()])
        footer = "<span>%s</span><span>%s</span>" % (
            self.w.t("footer.generated", version=self.version, time=self.at),
            self.w.t("footer.redacted"))
        return Template(template).substitute(
            version=escape(self.version),
            title="%s · %s" % (escape(self.s["scope"]["name"]), escape(self.w.english["x.title"])),
            css=css, language_css=self.w.language_css(),
            language_switch=self.w.language_switch(), task_id=escape(self.s["scope"]["name"]),
            theme_auto=self.w.t("theme.auto"), theme_light=self.w.t("theme.light"),
            theme_dark=self.w.t("theme.dark"), masthead=self._masthead(), body=sections,
            footer=footer)
