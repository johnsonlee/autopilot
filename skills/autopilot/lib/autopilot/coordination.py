"""Cooperative load shedding over the existing private worker inboxes."""
from __future__ import annotations

import json
import re
from uuid import uuid4

from .messaging import INNER, SUPERVISOR, Principal
from .resources import GREEN, RED, YELLOW

# A skipped 30 s sample breaks a streak. Never lift a limit on a single dip.
MAX_GAP = 45
REPLY_DUE = 180


def _instruction(tag, limit, delay):
    header = f"{tag} Drain your inbox and apply only the newest capacity directive by message ID. "
    if limit == "release":
        return (header + f"Local capacity recovered. Release previous limits. Wait {delay}s before "
                "resuming heavy work, recheck the inbox and ramp up gradually. Clear resource "
                "waits with progress(wait=none) or AP progress TASK --wait none.")
    action = ("Run at most one heavy job at a time, single-threaded (-j1)."
              if limit == "serial" else "Pause new heavy jobs (limit 0).")
    return (header + f"Local resource pressure. {action} Defer new agents and parallel builds or tests. "
            "Let running work drain safely. Do not kill processes. Continue light work and check "
            "the inbox for release. If fully waiting for resources use progress(wait=resources, "
            "seconds=300) or AP progress TASK --wait resources --seconds 300 on older MCP. "
            "Clear with wait=none when work resumes. Report actual heavy job count N to the supervisor "
            f"with '{tag} applied jobs=N' or '{tag} blocked jobs=N REASON' if unable to comply.")


def workload_fields(row, text):
    """Label only intact supervisor orders in the Console's already filtered text."""
    tag = text.partition(" ")[0]
    if row["sender"] != SUPERVISOR or row["receiver"] != INNER or not re.fullmatch(r"\[capacity:[0-9a-f]{32}\]", tag):
        return {}
    for limit in ("hold", "serial"):
        if text == _instruction(tag, limit, 0):
            return {"workload": limit}
    delay = re.search(r"Wait ([0-9]{1,9})s before", text)
    if delay and text == _instruction(tag, "release", int(delay[1])):
        return {"workload": "release", "delay": int(delay[1])}
    return {}


def _reply(db, task, order):
    # A read receipt cannot establish compliance. Leave the actual worker
    # report unread so the supervisor can investigate blockers and verify it.
    row = db.execute("""SELECT content FROM messages WHERE task_id=? AND channel='inner'
                        AND sender='inner' AND id>? AND instr(content, ?)=1 ORDER BY id DESC LIMIT 1""",
                     (task, order["id"], order["tag"])).fetchone()
    reply = row["content"][len(order["tag"]):] if row else ""
    match = re.fullmatch(r" applied jobs=([0-9]{1,5})", reply)
    if match:
        return "reported" if int(match[1]) <= int(order["limit"] == "serial") else "blocked"
    if re.fullmatch(r" blocked jobs=[0-9]{1,5} \S.*", reply, re.S):
        return "blocked"
    return "pending"


def _dispatch(messages, db, live, mode, orders):
    # Keep the serial slot with its owner across polls, even if a new task
    # sorts earlier or a task update changed the database iteration order.
    workers = sorted(live, key=lambda key: (orders.get(key, {}).get("limit") != "serial", key))
    failed = released = 0
    for index, task in enumerate(workers):
        old = orders.get(task, {})
        limit = "serial" if mode == YELLOW and not index else "hold"
        if mode == GREEN:
            if not old:
                continue
            limit = "release"
        elif old.get("limit") == limit and old["session"] == live[task]:
            continue
        tag = f"[capacity:{uuid4().hex}]"
        try:
            message = messages.send_in(db, Principal(SUPERVISOR), task, INNER,
                                       _instruction(tag, limit, released * 30), "high")
        except (ValueError, PermissionError):
            # The task may have closed while we sampled. Retain the last
            # successful instruction and retry if still assigned next time.
            failed += 1
            continue
        if limit == "release":
            del orders[task]
            released += 1
        else:
            orders[task] = dict(id=message["id"], at=message["created_at"], tag=tag,
                                limit=limit, session=live[task])
    return failed, released


def coordinate(shared, tasks, reading, now):
    """Apply one system sample, atomically recording the plan and its messages."""
    state = reading["state"]
    live = state.pop("workers")
    sample = state["pressure"]
    if live is None or sample is None:
        return reading
    managed = {t.id for t in tasks if t.data.get("shared_dispatched") and t.data.get("messaging")}
    live = {key: value for key, value in live.items() if key in managed}
    with shared.messages.connect(write=True) as db:
        if shared.paused.exists():
            return reading
        # Also works on existing inbox databases. A watchdog crash commits
        # both the directives and the schedule, or neither.
        db.execute("CREATE TABLE IF NOT EXISTS capacity_plan (id INTEGER PRIMARY KEY, plan TEXT)")
        row = db.execute("SELECT plan FROM capacity_plan WHERE id=1").fetchone()
        plan = json.loads(row[0]) if row else {}
        mode = plan.get("mode", GREEN)
        if mode == RED and not state["memory_known"]:
            # Yellow CPU pressure is actionable, but it cannot clear a red
            # memory incident while that counter remains unavailable.
            sample = RED
        if sample == RED or (sample == plan.get("sample") and 0 < now - plan["at"] <= MAX_GAP):
            mode = sample
        # An exited worker gets no new work. Keep its last directive while
        # assigned, so a resumed session can receive a superseding release.
        orders = {key: value for key, value in plan.get("orders", {}).items() if key in managed}
        for key in orders.keys() - live.keys():
            orders[key]["limit"] = "inactive"  # no claim on the serial slot
        failed, released = _dispatch(shared.messages, db, live, mode, orders)
        if orders or sample != GREEN:
            data = dict(mode=mode, sample=sample, at=now, orders=orders)
            db.execute("INSERT OR REPLACE INTO capacity_plan VALUES (1, ?)", (json.dumps(data),))
        elif plan:
            db.execute("DELETE FROM capacity_plan WHERE id=1")
        current = {key: value for key, value in orders.items() if value["limit"] != "inactive"}
        replies = {key: _reply(db, key, order) for key, order in current.items()}

    state["replies"] = replies
    state["limits"] = {key: order["limit"] for key, order in current.items()}
    pending = [key for key in replies if replies[key] == "pending"]
    blocked = list(replies.values()).count("blocked")
    reading["metrics"].update(workers_limited=len(current), coordination_pending=len(pending),
                              coordination_blocked=blocked, coordination_failed=failed)
    details = reading["details"]
    if current:
        serial = list(state["limits"].values()).count("serial")
        details.append(f"Requested {serial} serial · {len(current) - serial} paused · "
                       f"{len(pending)} unconfirmed · {blocked} blocked")
    if released:
        details.append(f"Staggered release sent to {released} worker(s)")
    if failed:
        details.append(f"Could not deliver {failed} worker directive(s) · retrying")
    if any(now - current[key]["at"] >= REPLY_DUE for key in pending):
        details.append("Worker confirmation overdue · check private conversations")
        reading["reason"] += ",unconfirmed"
    if blocked or failed:
        reading["reason"] += ",coordination"
    if reading["level"] == "ok" and (current or failed):
        reading.update(level="warning", reason="release_pending", summary="Worker release pending")
    return reading
