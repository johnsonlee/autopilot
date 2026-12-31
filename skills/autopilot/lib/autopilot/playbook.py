"""The compounding system.

``Entry``      one reusable method, policy or script, stored as Markdown with
               a small front matter block.
``Playbook``   a directory of entries with a generated ``INDEX.md``.  The
               skill ships one (validated knowledge); the supervisor keeps
               another for candidates still on trial.
``LessonBook`` decides when a candidate is validated, from the obstacle
               sightings recorded across tasks: an obstacle key is the id of
               the lesson that addresses it.
"""
from __future__ import annotations

import hashlib
import json
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .home import Home
from .redact import Redactor
from .task import ACHIEVED, AVOIDED, HITS, check_task_id

KINDS = ("tip", "policy", "script")
# A lesson is carried into other tasks and may be published, so it names no
# person, machine or task (references/compounding.md, "Writing a lesson").
# What a rule can tell for certain is looked for in two groups of fields:
# prose is masked when a lesson is recorded; a pattern is a regular
# expression, which a mask would turn into another expression, so it is
# reported and stored as written.
PROSE = ("title", "body")
PATTERNS = ("detect", "applies")
TASK_PLACEHOLDER = "<task>"
# The id `task new` generates: a UTC stamp and a slug of the task's title.
_GENERATED_TASK_ID = re.compile(r"(?<![\w-])\d{8}-\d{6}-[a-z0-9]+(?:-[a-z0-9]+)*")
BUILT_IN, CANDIDATE = "built-in", "candidate"  # the two sources of a lesson in force
AUDIENCES = ("inner", "outer")
ALWAYS = "always"
_LISTS = ("tags", "agents", "evidence")
_LAYOUT = re.compile(r"[\s|\u2500-\u257f]+")
_ORDER = ("id", "title", "kind", "audience", "tags", "agents", "since", "evidence", "script",
          "applies", "detect")

# The old candidate also matches successful frozen installs, package listings
# and unrelated updates. Require a change report or a rejected locked install.
_LEGACY_DRIFT = r"Updating .*|resolving dependencies|lockfile.*changed|Package\.resolved"
DEPENDENCY_DRIFT = (
    r"(?im)^[ \t│]*(?:error: )?(?:"
    r"(?:lock ?file|Cargo\.lock|Package\.resolved) (?:has |was )?(?:changed|modified)(?:[.!]|$| (?:from|during)\b)"
    r"|lockfile had changes, but lockfile is frozen"
    r"|(?:the lock file .+|Cargo\.lock) needs to be updated but --locked"
    r"|cannot update the lock file .+ because --locked"
    r"|ERR_PNPM_OUTDATED_LOCKFILE\b)"
)


def desensitized(text: str) -> Tuple[str, Dict[str, int]]:
    """The text with what identifies a person, a machine or a task masked, and
    how many matches each rule found: the redactor's rules (credentials, email
    addresses, phone numbers, home directories) and generated task ids.

    Opaque system identifiers pass, as they do through the redactor: no rule
    can tell one from a figure that belongs to the lesson, so keeping them out
    is the writer's part.  Masking what is already masked finds nothing.
    """
    redactor = Redactor()
    found = redactor.findings(text)
    text, tasks = _GENERATED_TASK_ID.subn(TASK_PLACEHOLDER, redactor.redact(text))
    if tasks:
        found["task-id"] = tasks
    return text, found


def exposure_line(found: Mapping[str, Mapping[str, int]]) -> str:
    """``{"body": {"email": 2}}`` as ``body: email 2``: rule names and counts, never the matches."""
    return "; ".join("%s: %s" % (name, ", ".join("%s %d" % (rule, rules[rule]) for rule in sorted(rules)))
                     for name, rules in found.items())


@dataclass
class Entry:
    id: str
    title: str
    kind: str = "tip"
    audience: str = "inner"
    tags: List[str] = field(default_factory=list)
    agents: List[str] = field(default_factory=list)
    since: str = ""
    evidence: List[str] = field(default_factory=list)
    script: str = ""
    applies: str = ""
    detect: str = ""
    body: str = ""

    @classmethod
    def parse(cls, text: str) -> "Entry":
        found = re.match(r"\A---\n(.*?)\n---\n?(.*)\Z", text, re.S)
        if not found:
            raise ValueError("entry has no front matter")
        values: Dict[str, Any] = {}
        for line in found.group(1).splitlines():
            key, separator, value = line.partition(":")
            key, value = key.strip(), value.strip()
            if not separator or key not in _ORDER:
                raise ValueError("unexpected front matter line: %r" % line)
            if key in _LISTS:
                values[key] = [item.strip() for item in value.strip("[]").split(",") if item.strip()]
            else:
                values[key] = value
        if "id" not in values or "title" not in values:
            raise ValueError("entry needs an id and a title")
        return cls(body=found.group(2).strip(), **values)

    def dump(self) -> str:
        lines = ["---"]
        for key in _ORDER:
            value = getattr(self, key)
            if key in _LISTS:
                if value:
                    lines.append("%s: [%s]" % (key, ", ".join(value)))
            elif value:
                lines.append("%s: %s" % (key, value))
        return "\n".join(lines + ["---", self.body.strip(), ""])

    @property
    def summary(self) -> str:
        first = self.body.strip().split("\n\n")[0]
        return " ".join(first.split())

    def matches(self, tags: Sequence[str], agent: str) -> bool:
        return self.applies_to(agent) and self.tagged(tags)

    def tagged(self, tags: Sequence[str]) -> bool:
        return ALWAYS in self.tags or bool(set(self.tags) & set(tags))

    def applies_to(self, agent: str) -> bool:
        return not self.agents or agent in self.agents

    @staticmethod
    def _shows(pattern: str, screen: str) -> bool:
        """The pattern against the screen as it is, so anchors, line boundaries
        and literal symbols mean what the author wrote; then, only if that
        fails, against the screen with wrapping and box borders undone, so a
        phrase the terminal broke across lines still matches whole."""
        if not pattern:
            return False
        if re.search(pattern, screen):
            return True
        return re.search(pattern, _LAYOUT.sub(" ", screen)) is not None

    def detects(self, screen: str) -> bool:
        """Whether this entry's obstacle is visible on an inner-agent screen."""
        # Keep frozen snapshots intact. Match these diagnostics on one line
        # so independent messages cannot combine into a report of drift.
        if self.id == "acceptance-dependency-drift" and self.detect in (_LEGACY_DRIFT, DEPENDENCY_DRIFT):
            return re.search(DEPENDENCY_DRIFT, screen) is not None
        return self._shows(self.detect, screen)

    def applicable(self, screen: str) -> bool:
        """Whether the situation in which the obstacle can occur is on screen.

        ``detect`` and ``applies`` together make a lesson self-verifying: a
        hit needs the obstacle seen, an avoidance needs the situation seen
        and the obstacle absent.  Neither rests on anyone's judgement.
        """
        return self._shows(self.applies, screen)

    def revision(self, root: Path) -> str:
        """Digest of everything that decides whether the lesson works.

        Evidence is bound to it: change the wording, a pattern or the script
        and the lesson has to earn its validation again.
        """
        digest = hashlib.sha256()
        for part in (self.kind, self.body.strip(), self.applies, self.detect, self.script):
            digest.update(part.encode("utf-8") + b"\0")
        script = root / self.script if self.script else None
        if script is not None and script.exists():
            digest.update(script.read_bytes())
        return digest.hexdigest()[:16]

    def alike(self, root: Path, other: "Entry", other_root: Path) -> bool:
        """Whether two entries are one lesson to the letter: what it says and does (the
        revision) and where it applies (audience, tags, agents).

        The revision alone does not say that, on purpose.  Evidence is counted
        against it, and where a lesson is applied does not change whether it
        works, so narrowing a lesson to one CLI leaves its revision and its
        avoidances as they are.  But it does change which prompts carry it,
        so an entry that applies elsewhere is a different entry.  ``title``,
        ``since`` and ``evidence`` describe a lesson and decide nothing.
        """
        def scope(entry: "Entry") -> Any:
            return entry.audience, sorted(entry.tags), sorted(entry.agents)
        return self.revision(root) == other.revision(other_root) and scope(self) == scope(other)

    def exposure(self, fields: Sequence[str] = PROSE + PATTERNS) -> Dict[str, Dict[str, int]]:
        """Per field, the rules that find something a lesson must not carry; changes nothing."""
        found = {name: desensitized(getattr(self, name))[1] for name in fields}
        return {name: rules for name, rules in found.items() if rules}

    def desensitize(self) -> Dict[str, Dict[str, int]]:
        """Mask the title and the body in place, and say per field what was masked.

        The patterns are left as written: see ``exposure``.
        """
        masked = self.exposure(PROSE)
        for name in masked:
            setattr(self, name, desensitized(getattr(self, name))[0])
        return masked

    def line(self, root: Path) -> str:
        """The one-liner injected into a prompt."""
        if self.kind == "script":
            return "`python3 %s`: %s" % (shlex.quote(str(root / self.script)), self.summary)
        return self.summary

    def problems(self) -> List[str]:
        found: List[str] = []
        try:
            check_task_id(self.id)
        except ValueError as error:
            found.append(str(error))
        if self.kind not in KINDS:
            found.append("%s: kind must be one of %s" % (self.id, ", ".join(KINDS)))
        if self.audience not in AUDIENCES:
            found.append("%s: audience must be one of %s" % (self.id, ", ".join(AUDIENCES)))
        if not self.tags:
            found.append("%s: needs at least one tag (use `always` to apply everywhere)" % self.id)
        if not self.summary:
            found.append("%s: body is empty" % self.id)
        if (self.kind == "script") != bool(self.script):
            found.append("%s: `script` is required for kind script and only for it" % self.id)
        for name in ("detect", "applies"):
            try:
                re.compile(getattr(self, name))
            except re.error as error:
                found.append("%s: %s is not a valid pattern (%s)" % (self.id, name, error))
        if self.applies and not self.detect:
            found.append("%s: `applies` needs a `detect` pattern to be checked against" % self.id)
        if self.script and not re.match(r"^scripts/[a-z0-9_]+\.py$", self.script):
            found.append("%s: scripts are Python modules at scripts/<name>.py" % self.id)
        return found


class Playbook:
    def __init__(self, root: Path):
        self.root = Path(root)

    @property
    def index_path(self) -> Path:
        return self.root / "INDEX.md"

    def _path(self, entry_id: str) -> Path:
        return self.root / "entries" / (entry_id + ".md")

    def entries(self) -> List[Entry]:
        files = sorted((self.root / "entries").glob("*.md"))
        return [Entry.parse(path.read_text(encoding="utf-8")) for path in files]

    def get(self, entry_id: str) -> Optional[Entry]:
        path = self._path(entry_id)
        return Entry.parse(path.read_text(encoding="utf-8")) if path.exists() else None

    def put(self, entry: Entry) -> Path:
        problems = entry.problems()
        if problems:
            raise ValueError("; ".join(problems))
        path = self._path(entry.id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(entry.dump(), encoding="utf-8")
        self.write_index()
        return path

    def remove(self, entry_id: str) -> None:
        path = self._path(entry_id)
        if path.exists():
            path.unlink()
            self.write_index()

    def select(self, audience: str, tags: Sequence[str], agent: str) -> List[Entry]:
        return [entry for entry in self.entries()
                if entry.audience == audience and entry.matches(tags, agent)]

    def index(self) -> str:
        lines = ["# Playbook index", "",
                 "Generated by `autopilot playbook index`; do not edit by hand.", ""]
        entries = self.entries()
        for audience in AUDIENCES:
            for kind in KINDS:
                rows = [e for e in entries if e.audience == audience and e.kind == kind]
                if not rows:
                    continue
                lines += ["## %s agent: %s" % (audience.capitalize(), kind), "",
                          "| id | what | tags | agents | since |", "|---|---|---|---|---|"]
                for entry in rows:
                    lines.append("| [%s](entries/%s.md) | %s | %s | %s | %s |" % (
                        entry.id, entry.id, entry.title, ", ".join(entry.tags),
                        ", ".join(entry.agents) or "any", entry.since or "unreleased"))
                lines.append("")
        if not entries:
            lines += ["No entries yet.", ""]
        return "\n".join(lines)

    def write_index(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.index_path.write_text(self.index(), encoding="utf-8")

    def lint(self) -> List[str]:
        problems: List[str] = []
        for path in sorted((self.root / "entries").glob("*.md")):
            try:
                entry = Entry.parse(path.read_text(encoding="utf-8"))
            except (ValueError, TypeError) as error:
                problems.append("%s: %s" % (path.name, error))
                continue
            problems.extend(entry.problems())
            if entry.id != path.stem:
                problems.append("%s: file name does not match id %s" % (path.name, entry.id))
            if entry.script and not (self.root / entry.script).exists():
                problems.append("%s: %s is missing" % (entry.id, entry.script))
        current = self.index_path.read_text(encoding="utf-8") if self.index_path.exists() else ""
        if not problems and current != self.index():
            problems.append("INDEX.md is stale: run `autopilot playbook index`")
        return problems


@dataclass(frozen=True)
class Verdict:
    key: str
    validated: bool
    avoided_in: Tuple[str, ...]
    hit_in: Tuple[str, ...]
    reason: str


@dataclass(frozen=True)
class Case:
    """The argument for adopting a lesson, made from its recorded sightings.

    It is written the way the skill's pull request template asks: the
    problem, the evidence, how to verify it, how general it is, the leverage
    in numbers, and what produced it.
    """

    entry: Entry
    revision: str
    sightings: Tuple[Dict[str, Any], ...]

    @property
    def evidence(self) -> List[Dict[str, Any]]:
        """Sightings of this revision of the lesson: what counts for or against it."""
        return [s for s in self.sightings if s.get("revision") == self.revision]

    @property
    def history(self) -> List[Dict[str, Any]]:
        """Everything else on record under the key: earlier revisions, and the
        obstacle met without the lesson.  It describes the problem; it is not
        evidence that this revision works."""
        return [s for s in self.sightings if s.get("revision") != self.revision]

    @staticmethod
    def _tasks(sightings: Sequence[Dict[str, Any]], statuses: Sequence[str]) -> str:
        tasks = sorted({s["task"] for s in sightings if s["status"] in statuses})
        return ", ".join("`%s`" % task for task in tasks)

    def pull_request_body(self, authors: Mapping[str, str], forced: str, version: str) -> str:
        entry = self.entry
        mine, earlier = self.evidence, self.history
        hits = [s for s in self.sightings if s["status"] in HITS]
        relapses = [s for s in mine if s["status"] in HITS]
        avoided = sorted({s["task"] for s in mine if s["status"] == AVOIDED})
        cost = int(sum(s["cost"] for s in hits))
        each = cost // max(1, len(hits))
        problem = "%s (`%s`). %s" % (entry.title, entry.id, entry.summary)
        context = [s for s in earlier if s["status"] in HITS]
        if context:
            problem += (" Before this revision of the lesson the obstacle was hit %d time(s), in %s: "
                        "that is the problem it addresses, not evidence that it works."
                        % (len(context), self._tasks(context, HITS)))
        evidence = ["Counted for revision `%s` of the lesson only." % self.revision, ""]
        evidence.append("- Hit with this revision applied: %d time(s)%s." % (
            len(relapses), ", in " + self._tasks(relapses, HITS) if relapses else ""))
        evidence.append("- Avoided with this revision applied: %d task(s)%s." % (
            len(avoided), ": " + ", ".join("`%s`" % task for task in avoided) if avoided else ""))
        if forced:
            evidence.append("- Promoted without cross-task validation: %s" % forced)
        leverage = ["- Measured: %d hit(s) on record cost %d seconds in total, about %d seconds each."
                    % (len(hits), cost, each) if hits else "- Measured: 0 hits with a cost are on record.",
                    "- Recorded: %d task(s) avoided it with this revision applied." % len(avoided)]
        if hits:
            leverage.append("- Estimate: a later task saves about %d seconds for each hit it avoids, if "
                            "it meets the same situation and the lesson holds there." % each)
        leverage.append("- Not measured: net savings across tasks, and how often later tasks meet "
                        "the situation at all.")
        if entry.kind == "script":
            verification = ("Run the script's test and inspect the supervisor's evidence of use in each "
                            "achieved round. Search matches and screen patterns alone earn no avoidance.")
        elif entry.detect:
            verification = ("The lesson verifies itself on screen: the obstacle is recognised by `%s`%s. "
                            "`autopilot lesson list` reports the verdict those sightings add up to."
                            % (entry.detect, " and its situation by `%s`" % entry.applies if entry.applies else ""))
        else:
            verification = ("It has no screen pattern, so its sightings were reported by supervisors; "
                            "`autopilot lesson list` reports the verdict they add up to.")
        scope = "every task" if ALWAYS in entry.tags else "tasks tagged %s" % ", ".join(entry.tags)
        exercised = sorted({s["task"] for s in mine})
        produced = ["- `%s` by %s" % (task, authors[task]) for task in exercised]
        return "\n".join([
            "## Problem", "", problem, "",
            "## Evidence", ""] + evidence + ["",
            "## Verification", "", verification, "",
            "## Generality", "",
            "Applies to %s, for the %s agent, in %s." % (
                ", ".join(entry.agents) or "any agent CLI", entry.audience, scope), "",
            "## Compounding leverage", ""] + leverage + ["",
            "## Produced by", ""] + (produced or ["- No task has exercised this revision yet."]) + [
            "- Contributed by autopilot %s." % version, ""])


def script_avoidance(rounds: Sequence[Dict[str, Any]], sightings: Sequence[Dict[str, Any]],
                     number: int) -> bool:
    """Only a verified round without a hit can support a claim about a tool."""
    return (any(r["n"] == number and r["outcome"] == ACHIEVED for r in rounds)
            and not any(s["round"] == number and s["status"] in HITS for s in sightings))


class LessonBook:
    """Candidate lessons and the cross-task evidence for or against them."""

    MIN_TASKS = 2

    def __init__(self, home: Home):
        self.home = home
        self.candidates = Playbook(home.lessons)

    def in_force(self, built_in: "Playbook") -> Dict[str, Tuple[Entry, Path, str]]:
        """Every lesson in force: ``id -> (entry, the playbook it is read from, its source)``.

        The built-in playbook is what the running version ships.  The
        candidates are the one overlay on it: a candidate applies beside the
        built-in entries, and one with the id of a built-in entry stands in
        for it.  It was written here on purpose and stays in force until it
        is removed here (``lesson remove``), whatever a later version ships
        under its id.  The exception is a candidate that is the built-in
        entry to the letter (``Entry.alike``: the same revision, applied in
        the same places): it changes nothing, so the entry in force is the
        built-in one and is called that.
        """
        known = {entry.id: (entry, built_in.root, BUILT_IN) for entry in built_in.entries()}
        for entry in self.candidates.entries():
            shipped = known.get(entry.id)
            if shipped is None or not entry.alike(self.candidates.root, shipped[0], built_in.root):
                known[entry.id] = (entry, self.candidates.root, CANDIDATE)
        return known

    def case(self, entry: Entry) -> Case:
        """The case for a candidate, with its evidence scoped the way ``verdict`` scopes it."""
        return Case(entry, entry.revision(self.candidates.root), tuple(self.sightings(entry.id)))

    def sightings(self, key: str) -> List[Dict[str, Any]]:
        found: List[Dict[str, Any]] = []
        candidate = self.candidates.get(key)
        for task_id in self.home.task_ids():
            data = json.loads((self.home.supervision(task_id) / "task.json")
                              .read_text(encoding="utf-8"))
            for obstacle in data.get("obstacles", []):
                if obstacle["key"] != key:
                    continue
                for sighting in obstacle["sightings"]:
                    # Old detectors could award a script an avoidance without any evidence of use.
                    if candidate and candidate.kind == "script" and sighting["status"] == AVOIDED:
                        number = sighting["round"]
                        snapshot = data["applied"].get(str(number), {}).get(key, {})
                        if (sighting.get("by") != "supervisor" or not sighting.get("note", "").strip()
                                or snapshot.get("revision") != sighting.get("revision")
                                or not script_avoidance(data["rounds"], obstacle["sightings"], number)):
                            continue
                    found.append(dict(sighting, task=task_id))
        return sorted(found, key=lambda sighting: sighting["at"])

    def revision(self, key: str) -> str:
        """The current revision of the candidate lesson, empty when there is none."""
        entry = self.candidates.get(key)
        return entry.revision(self.candidates.root) if entry else ""

    def verdict(self, key: str) -> Verdict:
        """Validated: the candidate's obstacle was avoided in at least two tasks
        with its current revision applied, and never hit again after the first
        avoidance.  Evidence
        gathered for an earlier revision does not count."""
        revision = self.revision(key)
        if not revision:
            return Verdict(key, False, (), (), "no candidate lesson")
        sightings = [s for s in self.sightings(key) if s.get("revision") == revision]
        avoided = [s for s in sightings if s["status"] == AVOIDED]
        hits = [s for s in sightings if s["status"] in HITS]
        avoided_in = tuple(sorted({s["task"] for s in avoided}))
        hit_in = tuple(sorted({s["task"] for s in hits}))
        if len(avoided_in) < self.MIN_TASKS:
            reason = "revision %s avoided in %d task(s); needs %d" % (
                revision, len(avoided_in), self.MIN_TASKS)
            return Verdict(key, False, avoided_in, hit_in, reason)
        relapses = [s for s in hits if s["at"] > avoided[0]["at"]]
        if relapses:
            reason = "hit again in %s after it was first avoided" % relapses[-1]["task"]
            return Verdict(key, False, avoided_in, hit_in, reason)
        return Verdict(key, True, avoided_in, hit_in,
                       "avoided in %d tasks with no relapse" % len(avoided_in))
