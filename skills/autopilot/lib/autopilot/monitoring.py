"""One watchdog publishes snapshots. Inbox and console never run a probe.

The latest transition per scope stays in the snapshot until superseded. Separate
ack files let a concurrent reader acknowledge exactly what it handled without
overwriting the next sample or acknowledging a later incident.
"""
from __future__ import annotations

import fcntl
import json
import math
import os
import stat
import threading
from uuid import uuid4

from .monitor_compounding import compounding
from .monitor_progress import progress
from .monitor_system import system
from .redact import Redactor
from .storage import Preserve, durable_json, open_directory, read_regular
from .task import check_task_id

SYSTEM, COMPOUNDING = "@system", "@compounding"
GLOBAL = (SYSTEM, COMPOUNDING)
FAST, RETRO = 30, 300
ALERT = ("warning", "critical")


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
        return {key: change[key] for key in ("token", "change", "since")}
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
        before, after = old.get("level"), result["level"]
        if (before, old.get("reason")) == (after, result["reason"]):
            result["transition"] = _transition(old)
        elif after in ALERT or before in ALERT:
            if after not in ALERT:
                change = "recovered" if after == "ok" else "inconclusive"
            elif before not in ALERT:
                change = "raised"
            else:
                change = "escalated" if before == "warning" and after == "critical" else "changed"
            result["transition"] = dict(token=uuid4().hex, change=change, since=self.now)
        durable_json(path, result)

    def view(self, scope, record):
        try:
            age = self.now - record["at"]
            if not 0 <= age <= 3 * (RETRO if scope == COMPOUNDING else FAST):
                return _missing("Sample expired · check watchdog")
            level = record["level"]
            if level not in (*ALERT, "ok", "unknown"):
                raise ValueError()
            return dict(level=level, reason=self.clean(record["reason"]),
                        summary=self.clean(record["summary"]),
                        details=[self.clean(line) for line in record["details"]],
                        metrics={k: v for k, v in record["metrics"].items()
                                 if v is None or type(v) in (float, int) and math.isfinite(v)},
                        at=record["at"])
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

    def snapshot(self, tasks):
        pending = None

        def current(scope):
            nonlocal pending
            record = _read(self.root / scope, optional=True)
            if record is not None:
                return self.view(scope, record)
            if pending is None:
                pending = self._before_first_sample(tasks)
            return pending
        return dict(system=current(SYSTEM), compounding=current(COMPOUNDING),
                    progress=[dict(current(check_task_id(task)), task=task) for task in tasks])

    def events(self, tasks):
        if not tasks:
            return []
        events = []
        for scope in (*GLOBAL, *tasks):
            record = _read(self.root / scope)
            change = _transition(record)
            if not change or change["token"] == _read(self.root / (scope + ".ack")).get("token"):
                continue
            view = self.view(scope, record)
            if view["at"] is not None:
                events.append(dict(task=scope, event="health",
                                   monitor=scope[1:] if scope in GLOBAL else "progress",
                                   **change, **view))
        return events

    def ack(self, scope, token):
        change = _transition(_read(self.root / scope))
        if change and change["token"] == token:
            durable_json(self.root / (scope + ".ack"), {"token": token})
            return True
        return False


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

        def check_progress():
            for task in tasks:
                health.sample(task.id, lambda previous: progress(
                    task, previous, health.now,
                    pr=_read(shared.root / "pr-events" / task.id).get("pr")))

        self.schedule("system", FAST, lambda: health.sample(SYSTEM, lambda prev: system(shared, prev)))
        self.schedule("progress", 0 if change else FAST, check_progress)
        self.schedule("prs", 0 if change else 15, pull_requests)
