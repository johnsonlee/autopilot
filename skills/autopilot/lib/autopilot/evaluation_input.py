"""Validate the optional evidence a supervisor can add to a task evaluation."""
from __future__ import annotations

import sys
from typing import Any, Dict

from .evaluation_metrics import COHORT
from .redact import Redactor

LABELS = set(COHORT) | {"approach", "usage_source"}
MEASURES = {"tokens", "cost_usd"}
CASES = {"failures": {"approach", "conditions", "reason", "evidence"},
         "goldens": {"input", "expected", "evidence", "reviewer"}}


def _text(field: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("evaluation requires nonblank text for " + field)
    return value


def validate(data: Any) -> Dict[str, Any]:
    """Keep unmeasured fields absent and preserve exact golden inputs and outputs."""
    if not isinstance(data, dict) or not data:
        raise ValueError("expected a nonempty evaluation object")
    keys = set(data)
    if keys - LABELS - MEASURES - CASES.keys() - {"tools"}:
        raise ValueError("unknown evaluation field")
    if keys.intersection(COHORT) and not keys.issuperset(COHORT):
        raise ValueError("supply family, difficulty and rubric together")
    if keys & MEASURES and "usage_source" not in data:
        raise ValueError("measured usage requires usage_source")

    result: Dict[str, Any] = {key: _text(key, data[key]).strip() for key in keys & LABELS}
    for key in keys & MEASURES:
        value = data[key]
        types = (int,) if key == "tokens" else (int, float)
        if type(value) not in types or not 0 <= value <= sys.float_info.max:
            raise ValueError("invalid evaluation measure " + key)
        result[key] = value
    if "tools" in data:
        if not isinstance(data["tools"], list):
            raise ValueError("tools must be a list")
        result["tools"] = sorted({_text("tools", name).strip() for name in data["tools"]})
    for key in keys & CASES.keys():
        cases = data[key]
        if not isinstance(cases, list) or not cases:
            raise ValueError(key + " must be a nonempty list")
        result[key] = []
        for case in cases:
            if not isinstance(case, dict) or set(case) != CASES[key]:
                raise ValueError(key + " require " + ", ".join(sorted(CASES[key])))
            result[key].append({name: _text(name, text) for name, text in case.items()})

    # Masking could silently merge distinct cohorts or change a test's expected answer.
    if Redactor().scrub(result) != result:
        raise ValueError("remove sensitive data from evaluation evidence")
    return result
