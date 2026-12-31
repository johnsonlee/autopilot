"""Compare closed tasks under the same explicit family, difficulty and acceptance rubric."""
from __future__ import annotations

import sys
from collections import defaultdict
from typing import Any, Dict, List, Sequence

from .task import ACHIEVED

TaskFacts = Dict[str, Any]
COHORT = ("family", "difficulty", "rubric")


def _number(value: Any) -> bool:
    # Exclude JSON booleans and values that cannot be represented as finite numbers.
    return type(value) in (float, int) and abs(value) <= sys.float_info.max


def _median(values: List[float]) -> Dict[str, Any]:
    if not values:
        return {"known": 0, "median": None}
    values.sort()
    low, high = values[(len(values) - 1) // 2], values[len(values) // 2]
    # Nonnegative values. Averaging by difference also works near the float limit.
    return {"known": len(values), "median": low + (high - low) / 2}


def _stats(tasks: Sequence[TaskFacts]) -> Dict[str, Any]:
    first, seconds, costs, tokens = [], [], [], []
    for task in tasks:
        evidence = task["evaluation"]
        decision = evidence.get("first_pass")
        if isinstance(decision, bool):
            first.append(decision)
        created, closed = task.get("created"), task.get("closed")
        if _number(created) and _number(closed) and closed >= created and _number(closed - created):
            seconds.append(closed - created)
        cost = evidence.get("cost_usd")
        if _number(cost) and cost >= 0:
            costs.append(cost)
        count = evidence.get("tokens")
        if type(count) is int and _number(count) and count >= 0:
            tokens.append(count)
    return {"tasks": len(tasks), "achieved": sum(task["outcome"] == ACHIEVED for task in tasks),
            "first_pass": {"passed": sum(first), "known": len(first),
                           "rate": sum(first) / len(first) if first else None},
            "seconds": _median(seconds), "cost_usd": _median(costs), "tokens": _median(tokens)}


def _cohorts(tasks: Sequence[TaskFacts]):
    groups = defaultdict(list)
    unclassified = 0
    for task in tasks:
        evidence = task.get("evaluation") or {}
        key = tuple(evidence.get(field) for field in COHORT)
        if all(isinstance(label, str) and label.strip() for label in key):
            groups[key].append(task)
        else:
            unclassified += 1
    return groups, unclassified


def _variants(tasks: Sequence[TaskFacts]):
    groups = defaultdict(list)
    for task in tasks:
        evidence = task["evaluation"]
        tools = evidence.get("tools")
        key = (task.get("agent") or "", task.get("model") or "", task.get("effort") or "",
               evidence.get("approach") or "", tools is not None, tuple(sorted(set(tools or []))))
        groups[key].append(task)
    return groups


def compare(window: Sequence[TaskFacts], baseline: Sequence[TaskFacts]) -> Dict[str, Any]:
    """Each current cohort has its own baseline, including variants since retired."""
    current, missing = _cohorts(window)
    earlier, prior_missing = _cohorts(baseline)
    groups = []
    for key in sorted(current):
        now, before = _variants(current[key]), _variants(earlier[key])
        variants = []
        for variant in sorted(now.keys() | before.keys()):
            agent, model, effort, approach, known, tools = variant
            variants.append({"agent": agent, "model": model, "effort": effort,
                             "approach": approach, "tools": list(tools) if known else None,
                             "current": _stats(now[variant]), "baseline": _stats(before[variant])})
        groups.append(dict(zip(COHORT, key), current=_stats(current[key]),
                           baseline=_stats(earlier[key]), variants=variants))
    return {"tasks": len(window), "unclassified": missing,
            "baseline_unclassified": prior_missing, "groups": groups}


def summary(report: TaskFacts) -> List[str]:
    """One comparison per line for the terminal. JSON also carries per-variant splits."""
    def row(stats):
        if not stats["tasks"]:
            return "no baseline"
        first = stats["first_pass"]
        values = ["achieved %d/%d" % (stats["achieved"], stats["tasks"]),
                  "first %d/%d" % (first["passed"], first["known"]) if first["known"] else "first ?"]
        for key, unit in (("seconds", "s"), ("cost_usd", " USD"), ("tokens", " tokens")):
            metric = stats[key]
            value = "%g%s (%d)" % (metric["median"], unit, metric["known"]) if metric["known"] else "?" + unit
            values.append(value)
        return ", ".join(values)

    return ["%s / %s / %s   %s -> %s" % (group["family"], group["difficulty"], group["rubric"],
                                           row(group["baseline"]), row(group["current"]))
            for group in report["groups"]]
