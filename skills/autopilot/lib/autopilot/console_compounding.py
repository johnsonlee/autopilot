"""Measured lesson exposure and evidence from a task and the last cross-task report."""
from .playbook import BUILT_IN, CANDIDATE, KINDS, Entry
from .task import ACHIEVED, AVOIDED, HITS


def _time(value):
    # Seconds representable by the browser's Date, excluding booleans and non-finite values.
    if type(value) not in (int, float) or not 0 <= value <= 8_640_000_000_000:
        raise ValueError("invalid event time")
    return value


def compounding(task):
    """An unreadable history is unknown. Never return lesson text, keys or evidence."""
    try:
        return _facts(task.data)
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def _facts(data):
    if not isinstance(data["rounds"], list) or not isinstance(data["obstacles"], list):
        return None
    rows, eligible = {}, {}
    candidates = builtin = hits = pending = 0
    last = None
    for number, record in enumerate(data["rounds"], 1):
        if record["started"] is None:
            continue
        if type(record["n"]) is not int or record["n"] != number:
            return None
        started = _time(record["started"])
        # A prepared prompt for a future round must not appear as an exposure.
        lessons = data["applied"].get(str(number), {})
        row = rows[number] = dict(round=number, entries=len(lessons), scripts=0, hits=0, avoided=0)
        if lessons:
            last = max(last or 0, started)
        applicable = set(data.get("applicable", {}).get(str(number), []))
        for key, snapshot in lessons.items():
            entry = Entry.parse(snapshot["entry"])
            if entry.id != key or entry.kind not in KINDS:
                return None
            source = snapshot.get("source", "").partition(" ")[0]
            candidates += source == CANDIDATE
            builtin += source == BUILT_IN
            row["scripts"] += entry.kind == "script"
            revision = snapshot.get("revision")
            if record.get("outcome") == ACHIEVED and isinstance(revision, str) and revision.strip():
                # A script always needs a supervisor's evidence, even with an old detector sighting.
                eligible[number, key, revision] = entry.kind != "script" and key in applicable

    for item in data["obstacles"]:
        sightings = item["sightings"]
        hit_rounds = {s["round"] for s in sightings if s["status"] in HITS}
        if hit_rounds:
            if item["resolved_at"] is None:
                pending += 1
            else:
                last = max(last or 0, _time(item["resolved_at"]))
        for sighting in sightings:
            number = sighting["round"]
            if type(number) is not int:
                return None
            if sighting["status"] in HITS:
                # A supervisor can record an obstacle even before the first dispatch.
                hits += 1
                last = max(last or 0, _time(sighting["at"]))
                if number in rows:
                    rows[number]["hits"] += 1
            elif sighting["status"] == AVOIDED and number not in hit_rounds:
                automatic = eligible.get((number, item["key"], sighting.get("revision")))
                manual = sighting.get("by") == "supervisor" and sighting.get("note", "").strip()
                if automatic is not None and (manual or automatic and sighting.get("by") == "detector"):
                    rows[number]["avoided"] += 1
                    last = max(last or 0, _time(sighting["at"]))

    history = list(rows.values())
    return dict(started=len(history), applied=sum(bool(r["entries"]) for r in history),
                entries=sum(r["entries"] for r in history), scripts=sum(r["scripts"] for r in history),
                candidates=candidates, builtin=builtin, avoided=sum(r["avoided"] for r in history),
                hits=hits, pending=pending, last=last, recent=history[-12:])


def retro_summary(state, facts, at):
    """Only counts and flags from the published all-task window and the refresh queue."""
    synthesis, published = state["synthesis"], facts["synthesis"]
    pending = state["pending"]
    counts = dict(sample=facts["sample"], closed=facts["closed"],
                  hits=facts["totals"]["hits"], avoided=facts["totals"]["avoided"])
    if (facts["scope"]["name"] != "all" or facts["scope"]["repo"] != ""
            or not all(type(value) is int and 0 <= value < 2**53 for value in counts.values())
            or counts["sample"] > counts["closed"]
            or not all(isinstance(facts[key], list) for key in ("repeated", "unknown", "failed", "warnings"))
            or not all(type(s["needed"]) is bool and isinstance(s["id"], str) for s in (synthesis, published))
            or type(facts["analysis_current"]) is not bool
            or pending is not None and not isinstance(pending, dict)):
        return None

    # A refresh publishes the report before saving state. Never credit analysis
    # across two evidence sets, or when both IDs are empty (no synthesis requested).
    matches = synthesis["id"] == published["id"] and synthesis["needed"] == published["needed"]
    current = matches and bool(synthesis["id"]) and not synthesis["needed"] and facts["analysis_current"]
    incomplete = not matches or any(facts[key] for key in ("unknown", "failed", "warnings"))
    return dict(counts, at=_time(at), repeated=len(facts["repeated"]), needed=synthesis["needed"],
                current=current, pending=pending is not None, incomplete=incomplete)
