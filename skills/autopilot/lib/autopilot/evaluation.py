"""Closed-task evidence. Only a scored delivery can supply a first verdict."""
from __future__ import annotations

import json
from typing import Any, Callable, Dict, Iterator, List, Sequence

from .evaluation_input import validate
from .home import Home
from .ledger import RECOVERY, Ledger
from .prompt import validate_goal_brief
from .redact import Redactor
from .task import HITS, Task

Record = Dict[str, Any]


def evidence(entries: Sequence[Record]) -> Record:
    """Project an intact ledger. Old successes may have unrecorded rejections."""
    result: Record = {}
    decisions = []
    dispatches = {}
    supplement = {}
    for entry in entries:
        kind, data = entry["kind"], entry["data"]
        if kind == "task":
            result.update(data.get("cohort", {}))
        if kind == "dispatch" and "evidence" in entry:
            dispatches[str(data["round"])] = [entry["seq"], entry["evidence"]["sha256"]]
        if kind == "evaluation":
            supplement = validate(data)
        if kind == "quality_review" and "accepted" in data:
            decisions.append({"entry": entry["seq"], "round": data["round"],
                              "accepted": data["accepted"], "revision": data["revision"]})
    result.update(supplement)
    tracked = entries[0]["kind"] == "task" and entries[0]["data"].get("track_checks")
    complete = tracked and all(entry["kind"] != RECOVERY for entry in entries)
    result.update(checks=decisions, dispatches=dispatches,
                  first_pass=decisions[0]["accepted"] if complete and decisions else None)
    return result


def case(task: Task, facts: Record, ledger: Callable[[Task], Ledger]) -> Record:
    """Read brief and obstacle details on demand. Never copy raw prompts into the index."""
    data = task.data
    evaluation = facts.get("evaluation", {})
    chain = (facts.get("ledger") or {}).get("chain")
    dispatches = evaluation.get("dispatches", {})
    source = None
    briefs = []
    plans = data.get("local_quality_plans", {})
    for row in data["rounds"]:
        plan = plans.get(str(row["n"]))
        if plan:
            briefs.append({"round": row["n"], "goal": plan["sources"][0]["observation"],
                           "criteria": plan.get("criteria", [plan["minimum"]])})
        elif chain == "intact" and str(row["n"]) in dispatches:
            # Pre-contract tasks can still have the brief that actually reached the worker.
            source = source or ledger(task)
            try:
                goal, sections = validate_goal_brief(source.dispatch_text(*dispatches[str(row["n"])]))
            except ValueError:
                continue
            briefs.append({"round": row["n"], "goal": goal, "criteria": [sections[-1]]})
    hits = [{"key": item["key"], "title": item["title"], "cause": hit.get("cause"),
             "latest_cause": item.get("cause", ""),
             "round": hit["round"], "status": hit["status"], "note": hit.get("note", "")}
            for item in data["obstacles"] for hit in item["sightings"] if hit["status"] in HITS]
    elapsed = facts["closed"] - facts["created"]
    return Redactor().scrub({
        "task": facts["id"], "chain": chain,
        "what": {"title": facts["title"], "briefs": briefs, "last_goal": data.get("goal"),
                 "requires_merge": bool(data.get("requires_merge"))},
        "why": {"obstacles": hits, "failures": evaluation.get("failures", [])},
        "how_well": {**{key: facts[key] for key in ("agent", "model", "effort", "outcome")},
                     "seconds": round(elapsed, 3) if elapsed >= 0 else None,
                     **{key: evaluation.get(key) for key in (
                         "family", "difficulty", "rubric", "approach", "tools", "checks",
                         "first_pass", "tokens", "cost_usd", "usage_source")}},
        "goldens": evaluation.get("goldens", [])})


def _values(value: Any) -> Iterator[str]:
    """Index text, excluding field names and missing values."""
    if isinstance(value, str):
        yield value.casefold()
    elif isinstance(value, (list, dict)):
        for part in value.values() if isinstance(value, dict) else value:
            yield from _values(part)


def search(home: Home, ledger: Callable[[Task], Ledger], tasks: Sequence[Record],
           query: List[str], golden: bool, limit: int) -> List[Record]:
    """Most recent matches. Reviewed pairs are opt-in and stay out of worker prompts."""
    if limit < 1:
        raise ValueError("limit must be positive")
    matches = []
    for facts in reversed(tasks):
        item = case(Task.load(home, facts["id"]), facts, ledger)
        if golden:
            if not item["goldens"]:
                continue
        else:
            del item["goldens"]
        text = "\n".join(_values(item))
        if all(word.casefold() in text for word in query):
            matches.append(item)
            if len(matches) == limit:
                break
    return matches


def preview(item: Record) -> str:
    """Short, single-line search hits. Keep full briefs in structured output."""
    what, why, result = item["what"], item["why"], item["how_well"]
    line = "%s  %s  %s" % (item["task"], result["outcome"], " ".join(what["title"].split())[:100])
    if "goldens" in item:
        return line + "  " + json.dumps(item["goldens"], ensure_ascii=False)
    reasons = [case["reason"] for case in why["failures"]] + [
        hit["cause"] or hit["title"] for hit in why["obstacles"]]
    if reasons:
        line += "  — " + " ".join(reasons[0].split())[:120]
    return line
