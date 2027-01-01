"""One watchdog publishes snapshots. Inbox and console never run a probe.

The watchdog owns probe results. A separate follow-up record survives a running
older watchdog and supervisor restarts. Legacy receipts cannot close an alert.
Only a new, healthy sample plus the supervisor's verification can do that.
"""
from __future__ import annotations

import fcntl
import json
import math
import os
import sqlite3
import stat
import threading
from uuid import uuid4

from .coordination import coordinate
from .lock import locked
from .monitor_compounding import compounding
from .monitor_progress import progress
from .monitor_system import system
from .progress_evidence import WAIT_REASONS
from .redact import Redactor
from .resources import GREEN
from .storage import Preserve, durable_json, open_directory, read_regular
from .task import check_task_id
from .worker_progress import MAX_WAIT

SYSTEM, COMPOUNDING = "@system", "@compounding"
GLOBAL = (SYSTEM, COMPOUNDING)
FAST, RETRO, FOLLOW_UP = 30, 300, 300
ALERT = ("warning", "critical")
WAIT_CODES = {"CI": "ci", "review": "review", "user decision": "user",
              **{label: code for code, label in WAIT_REASONS.items()}}


def _read(path, *, optional=False):
    try:
        value = json.loads(read_regular(path))
        if isinstance(value, dict):
            return value
    except FileNotFoundError:
        return None if optional else {}
    except (OSError, ValueError, Preserve, RecursionError):
        pass
    return {}


def _transition(record):
    change = record.get("transition")
    if (isinstance(change, dict) and isinstance(change.get("token"), str)
            and change.get("change") in ("raised", "escalated", "changed", "recovered", "inconclusive")
            and type(change.get("since")) in (float, int)):
        out = {key: change[key] for key in ("token", "change", "since")}
        if isinstance(change.get("source"), str):
            out["source"] = change["source"]
            out["previous_reason"] = change.get("previous_reason", "")
        return out
    return None


def _missing(summary, reason="unavailable", *details):
    return dict(level="unknown", reason=reason, summary=summary,
                details=list(details), metrics={}, at=None)


class Health:
    """State-root-wide host and retrospective plus one progress record per task."""

    def __init__(self, home, now):
        self.root = home.root.resolve() / "shared-supervisor" / "health"
        self.now = now
        self.clean = Redactor().redact

    def sample(self, scope, probe):
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = self.root / scope
        old = _read(path)
        previous = old.get("state", {})
        try:
            # Sleep, a paused supervisor or a failed probe must never accrue
            # unobserved stall time or connect unrelated network failures.
            last = previous.get("at", old.get("at", self.now))
            if not 0 <= self.now - last <= 3 * FAST:
                previous = {} if scope == SYSTEM else dict(previous, at=self.now)
            result = probe(previous)
        except Exception:
            # A probe may read arbitrary local records. Never publish their errors,
            # paths or contents, or forget the progress baseline during an outage.
            result = dict(_missing("Probe failed · check local records"), level="warning",
                          reason="probe_failed", state=previous)
        result["at"] = self.now
        # Never hold a lock during a probe. Serialize only publication with
        # concurrent claims and verification of the last published sample.
        with locked(self.root / ".lock"):
            # A late probe must not overwrite a newer escalation.
            if _read(path) == old:
                self._publish(path, old, result)

    def _publish(self, path, old, result):
        before, after = old.get("level"), result["level"]
        transition, case = self._incident(path, old)
        if (before, old.get("reason")) == (after, result["reason"]):
            result["transition"] = transition
        elif after in ALERT or before in ALERT or (transition and case["status"] != "verified"):
            if after not in ALERT:
                change = "recovered" if after == "ok" else "inconclusive"
            elif before not in ALERT:
                change = "raised"
            else:
                change = "escalated" if before == "warning" and after == "critical" else "changed"
            result["transition"] = dict(token=uuid4().hex, change=change, since=self.now)
            if after not in ALERT and transition:
                # Legacy recovery samples have a token but no source. The
                # accepted follow-up still identifies the original alert.
                result["transition"]["source"] = case.get("source", transition.get("source", transition["token"]))
                result["transition"]["previous_reason"] = transition.get("previous_reason", old.get("reason", ""))
        durable_json(path, result)

    def view(self, scope, record, tasks=()):
        try:
            age = self.now - record["at"]
            if not 0 <= age <= 3 * (RETRO if scope == COMPOUNDING else FAST):
                return _missing("Sample expired · check watchdog")
            level = record["level"]
            if level not in (*ALERT, "ok", "unknown"):
                raise ValueError()
            view = dict(level=level, reason=self.clean(record["reason"]),
                        summary=self.clean(record["summary"]),
                        details=[self.clean(line) for line in record["details"]],
                        metrics={k: v for k, v in record["metrics"].items()
                                 if v is None or type(v) in (float, int) and math.isfinite(v)},
                        at=record["at"])
            # A failed probe retains the last state. An expired wait can also
            # raise long_wait. Publish only a current, recognized wait code.
            if scope not in GLOBAL and (level, record["reason"]) in (("ok", ""), ("warning", "long_wait")):
                state = record.get("state", {})
                code = WAIT_CODES.get(state.get("waiting"))
                until = state.get("wait_until")
                if code in WAIT_REASONS:
                    if (type(until) in (int, float) and self.now < until <= record["at"] + MAX_WAIT
                            and until != state.get("released")):
                        view["wait_reason"] = code
                elif code and until is None:
                    view["wait_reason"] = code
            if scope == SYSTEM and record["reason"] != "probe_failed":
                state = record.get("state", {})
                limits, replies = state.get("limits", {}), state.get("replies", {})
                workers = [dict(task=task, limit=limits[task], reply=replies[task]) for task in tasks
                           if limits.get(task) in ("hold", "serial")
                           and replies.get(task) in ("pending", "reported", "blocked")]
                if workers:
                    view["workers"] = workers
            return view
        except (KeyError, ValueError, AttributeError, TypeError, OverflowError):
            return _missing("Sample unavailable")

    def _before_first_sample(self, tasks):
        # The legacy watchdog owns a different lock. Never create a lock file,
        # start a collector or wait for it while serving a read-only snapshot.
        root = self.root.parent
        try:
            if (root / "paused").exists():
                return _missing("Supervision paused", "paused")
            if not tasks:
                return _missing("No assigned tasks", "idle")
            with open_directory(root) as parent:
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                fd = os.open("monitors.lock", flags, dir_fd=parent)
                try:
                    info = os.fstat(fd)
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                        raise Preserve("invalid collector lock")
                    fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
                except BlockingIOError:
                    return _missing("Awaiting first sample", "starting")
                finally:
                    os.close(fd)
        except FileNotFoundError:
            pass
        except (OSError, Preserve):
            return _missing("Collector status unavailable")
        return _missing("Health collector not running", "collector_stopped",
                        "Check the installed Autopilot version and the supervisor inbox.")

    @staticmethod
    def _incident(path, record):
        change = _transition(record)
        case = _read(path.with_suffix(".case"))
        # A partial follow-up cannot suppress a valid alert.
        active = case.get("status") in ("working", "delegated")
        times = ("followed_at", "due") if active else ("followed_at", "sample_at", "verified_at")
        if not (isinstance(case.get("source"), str) and isinstance(case.get("action"), str)
                and all(type(case.get(key)) in (int, float) for key in times)
                and (active or (case.get("status") == "verified" and record.get("level") == "ok"
                                and case.get("evidence") and case["followed_at"] < case["sample_at"]
                                <= case["verified_at"]))):
            return change, {"status": "open"}
        if active and not change:
            # Older watchdogs drop transitions on unknown -> ok. Bind the
            # fallback token to this claim and state, not the sample clock.
            state = "recovered" if record.get("level") == "ok" else "inconclusive"
            change = dict(token=f'{case["source"]}-{state}', change=state,
                          since=case["followed_at"], source=case["source"])
        if change and (case.get("token") == change["token"] or (
                active and change["change"] in ("recovered", "inconclusive")
                and change.get("source", case["source"]) == case["source"])):
            return change, case
        return change, {"status": "open"}

    def snapshot(self, tasks):
        pending = None

        def current(scope):
            nonlocal pending
            path = self.root / scope
            record = _read(path, optional=True)
            if record is None:
                if pending is None:
                    pending = self._before_first_sample(tasks)
                return pending
            view = self.view(scope, record, tasks)
            change, case = self._incident(path, record)
            if change:
                view["incident"] = {key: case[key] for key in
                                    ("status", "due", "followed_at", "verified_at") if key in case}
            return view
        return dict(system=current(SYSTEM), compounding=current(COMPOUNDING),
                    progress=[dict(current(check_task_id(task)), task=task) for task in tasks])

    def events(self, tasks):
        if not tasks:
            return []
        events = []
        for scope in (*GLOBAL, *tasks):
            path = self.root / scope
            record = _read(path)
            change, case = self._incident(path, record)
            if not change or case["status"] == "verified":
                continue
            view = self.view(scope, record, tasks)
            ready = self._ready(view, case)
            awaiting_review = (case.get("token") == change["token"]
                               and case["followed_at"] <= self.now < case["due"])
            if awaiting_review and not ready:
                continue
            instruction = ("Verify recovery and run supervisor resolve SCOPE TOKEN --evidence TEXT"
                           if ready else "Act or delegate with supervisor follow SCOPE TOKEN --action TEXT "
                           "[--assistant TASK:SLOT] and keep checking until verified")
            incident = {key: case[key] for key in
                        ("status", "action", "assistant", "followed_at", "due") if key in case}
            if change.get("previous_reason"):
                incident["previous_reason"] = self.clean(str(change["previous_reason"]))
            events.append(dict(task=scope, event="health", incident=incident, next=instruction,
                               monitor=scope[1:] if scope in GLOBAL else "progress",
                               token=change["token"], change=change["change"], since=change["since"], **view))
        return events

    @staticmethod
    def _ready(view, case):
        return (case["status"] in ("working", "delegated") and view["level"] == "ok"
                and view["at"] > case["followed_at"])

    def ack(self, scope, token):
        change, _ = self._incident(self.root / scope, _read(self.root / scope))
        if change and change["token"] == token:
            raise ValueError("health alerts require supervisor follow and verified supervisor resolve")
        return False

    def follow(self, scope, token, action, assistant=""):
        """Record the action or delegation. A reminder is due even without new signals."""
        if not action.strip():
            raise ValueError("describe the action taken or delegated")
        return self._update(scope, token, action=self.clean(action.strip()), assistant=self.clean(assistant))

    def resolve(self, scope, token, evidence):
        if not evidence.strip():
            raise ValueError("provide verification evidence")
        return self._update(scope, token, evidence=self.clean(evidence.strip()))

    def _update(self, scope, token, *, action="", assistant="", evidence=""):
        if scope not in GLOBAL:
            check_task_id(scope)
        path = self.root / scope
        with locked(self.root / ".lock"):
            record = _read(path)
            change, case = self._incident(path, record)
            if not change or change["token"] != token or case["status"] == "verified":
                raise ValueError("the health event has changed or closed; read the inbox again")
            if action:
                case = dict(status="delegated" if assistant else "working",
                            source=change.get("source", case.get("source", token)), token=token,
                            action=action, assistant=assistant, followed_at=self.now,
                            due=self.now + FOLLOW_UP)
            else:
                view = self.view(scope, record)
                if not self._ready(view, case):
                    raise ValueError("record supervisor follow and wait for a fresh healthy sample afterwards")
                case.update(status="verified", token=token, evidence=evidence,
                            verified_at=self.now, sample_at=view["at"])
                del case["due"]
            durable_json(path.with_suffix(".case"), case)
            return case


class Monitors:
    """At most one background job per kind. A slow probe cannot block the inbox,
    watchdog, or other kinds of monitoring. Only the monitors.lock owner schedules.
    """

    def __init__(self, shared, log):
        self.shared, self.log = shared, log
        self.jobs = {}
        self.assigned = set()

    def schedule(self, name, interval, work):
        now = self.shared.clock()
        job, start = self.jobs.get(name, (None, 0))
        if job and (job.is_alive() or 0 <= now - start < interval):
            return

        def run():
            try:
                work()
            except Exception as error:
                self.log(f"Cannot update {name}: {type(error).__name__}")

        job = threading.Thread(target=run, name="autopilot-" + name, daemon=True)
        self.jobs[name] = (job, now)
        job.start()

    def tick(self):
        shared = self.shared
        tasks = [task for task in shared.tasks() if task.data.get("shared_dispatched")]
        assigned = {task.id for task in tasks}
        change = assigned != self.assigned
        self.assigned = assigned
        health = Health(shared.home, shared.clock())
        if tasks or change or (shared.home.retro / "state.json").exists():
            self.schedule("compounding", 0 if change else RETRO,
                          lambda: health.sample(COMPOUNDING, lambda _: compounding(shared.home)))
        if not tasks:
            return

        def pull_requests():
            for task in tasks:
                try:
                    shared.observe_pr(task.id)
                except (OSError, RuntimeError, ValueError, KeyError) as error:
                    self.log("Cannot update PR: " + type(error).__name__)

        def check_system(previous):
            reading = system(shared, previous, tasks=tasks)
            try:
                return coordinate(shared, tasks, reading, health.now)
            except (sqlite3.Error, ValueError, OSError):
                # Preserve the host measurements when the inbox is unavailable.
                reading["details"].append("Capacity coordination unavailable · retrying")
                reading["reason"] = (reading["reason"] + ",coordination").lstrip(",")
                if reading["level"] == "ok":
                    reading.update(level="warning", summary="Capacity coordination unavailable")
                return reading

        def check_progress():
            # The probes run independently. Never release a wait based on an
            # absent, stale or failed resource sample, or a single green dip.
            cached = _read(health.root / SYSTEM)
            state = cached.get("state", {})
            limits = state.get("limits") if (health.view(SYSTEM, cached)["at"] is not None
                                             and cached.get("reason") != "probe_failed") else None
            for task in tasks:
                pressure = None if limits is None else state["pressure"] != GREEN or task.id in limits
                health.sample(task.id, lambda previous: progress(
                    task, previous, health.now, pressure=pressure,
                    pr=_read(shared.root / "pr-events" / task.id).get("pr")))

        self.schedule("system", FAST, lambda: health.sample(SYSTEM, check_system))
        self.schedule("progress", 0 if change else FAST, check_progress)
        self.schedule("prs", 0 if change else 15, pull_requests)
