"""Whether a declared observation deserves a reader's attention.

An observation is a dictionary. ``task``, ``topic`` and ``metric`` name what was
observed; ``impact`` and ``decision`` state what the observer concluded; anything
else, such as ``value``, is evidence and never read here. No number, unit or
language is interpreted: whoever measured judges the impact against the criteria
of the task, and this module only keeps a conclusion already known from being
told again.

``impact`` is one of:

``none``      known not to affect a criterion or actual use
``material``  affects one
``limit``     a criterion or hard gate is crossed, however small the margin
``failure``   something did not work
``unknown``   evidence is missing or inconclusive
``recovery``  an earlier problem is resolved
``user``      the user asked for this detail

Anything else, including an impact that was not declared, surfaces: not knowing
the impact is different from knowing there is none.

The module loads with the standard library alone.
"""
from __future__ import annotations

IDENTITY = ("task", "topic", "metric")
IMPACTS = ("none", "material", "limit", "failure", "unknown", "recovery", "user")
UNCHANGED = "unchanged"
# An observation may carry a ``priority``. One of these is always shown, repeated or not.
PRESSING = ("high", "urgent")


def _word(value):
    return isinstance(value, str) and bool(value.strip())


def identity(event):
    """``(task, topic, metric)`` of an observation, or None when any is missing."""
    if not isinstance(event, dict) or not all(_word(event.get(key)) for key in IDENTITY):
        return None
    return tuple(event[key] for key in IDENTITY)


def should_surface(event, previous=None):
    """True unless ``event`` tells the reader nothing new.

    ``previous`` is the last observation of the same object the reader saw. Two
    cases stay out of sight, and every doubt surfaces:

    - impact ``none`` with decision ``unchanged``: an ordinary measurement;
    - impact ``material`` with the decision the reader last saw for the same
      task, topic and metric, also as material.

    A ``priority`` of ``high`` or ``urgent`` overrides both.
    """
    key = identity(event)
    if key is None or not _word(event.get("impact")) or not _word(event.get("decision")):
        return True
    if event.get("priority") in PRESSING:
        return True
    impact, decision = event["impact"], event["decision"]
    if impact == "none":
        return decision != UNCHANGED
    if impact != "material":
        return True
    return not (identity(previous) == key and previous.get("impact") == "material"
                and previous.get("decision") == decision)


def fold(events, shown=None):
    """Yield ``(event, surfaced)`` for observations in the order they were made.

    ``shown`` maps an identity to the last observation of it that surfaced. Pass
    the same dictionary again to continue where an earlier sequence ended.
    """
    shown = {} if shown is None else shown
    for event in events:
        key = identity(event)
        surfaced = should_surface(event, shown.get(key))
        if surfaced and key:
            shown[key] = event
        yield event, surfaced
