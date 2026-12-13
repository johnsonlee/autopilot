"""Validate the quality floor before dispatch and bind independent review to it."""
from __future__ import annotations

import hashlib
import json
import stat
import subprocess
from pathlib import Path
from typing import Any, Dict


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def required(record: dict, key: str) -> str:
    value = record.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError("acceptance requires " + key)
    return value


def contract(data: bytes) -> Dict[str, Any]:
    record = json.loads(data)
    if not isinstance(record, dict):
        raise ValueError("expected an acceptance contract")
    for key in ("minimum", "comparison", "deliverable"):
        required(record, key)
    sources = record.get("sources")
    if not isinstance(sources, list) or not sources:
        raise ValueError("identify the user's evidence or benchmark a widely adopted comparable")
    for source in sources:
        if not isinstance(source, dict) or source.get("kind") not in ("user", "benchmark"):
            raise ValueError("identify each source as user or benchmark")
        required(source, "reference")
        required(source, "observation")
        if source["kind"] == "benchmark":
            required(source, "adoption")
            required(source, "comparable_because")
    return record


def check_receipt(floor: dict, floor_digest: str, receipt: dict, review: dict,
                  evidence: str, delivery: str) -> None:
    """The receipt comes from an independent authority, never from --quality-review."""
    if review["minimum"] != floor["minimum"] or receipt.get("contract_sha256") != floor_digest:
        raise ValueError("the review does not match the pre-dispatch quality bar")
    if receipt.get("verdict") != "exceeds":
        raise ValueError("independent verification has not established exceeds")
    if receipt.get("deliverable_sha256") != delivery:
        raise ValueError("independent verification is for a different deliverable revision")
    if receipt.get("evidence_sha256") != digest(evidence.encode("utf-8")):
        raise ValueError("evidence differs from the independent verification")
    for field in ("observed", "exceeds_because"):
        if required(receipt, field) != review[field]:
            raise ValueError("review differs from independent observation: " + field)


def check_adapter(adapter: Path) -> None:
    for path in (*reversed(adapter.parents), adapter):
        info = path.lstat()
        if info.st_uid != 0 or info.st_mode & 0o022 or stat.S_ISLNK(info.st_mode):
            raise ValueError("independent acceptance adapter must be protected from supervisor writes")


def authority(operation: str, task, number: int) -> dict:
    """Contact the operator's read-only adapter. The caller cannot select its executable."""
    adapter = Path("/etc").resolve() / "autopilot" / "acceptance-verifier"
    check_adapter(adapter)
    request = {"operation": operation, "task": task.id, "created": task.data["created"],
               "workspace": str(task.home.root.resolve()), "round": number}
    try:
        result = subprocess.run([str(adapter)], input=json.dumps(request), capture_output=True,
                                text=True, cwd="/", env={"PATH": "/usr/bin:/bin"}, timeout=30)
    except subprocess.TimeoutExpired as error:
        raise ValueError("independent acceptance authority timed out") from error
    if result.returncode:
        raise ValueError("independent acceptance authority refused " + operation)
    response = json.loads(result.stdout)
    if not isinstance(response, dict) or response.get("request") != request:
        raise ValueError("independent acceptance response does not match this task and round")
    return response


def frozen_bar(response: dict) -> tuple:
    floor = response.get("contract")
    data = json.dumps(floor, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return contract(data), digest(data)
