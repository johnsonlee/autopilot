"""Host capacity, supervisor availability and optional outbound reachability."""
import os
import platform
from dataclasses import replace

from .resources import Capacity, GIB, GREEN, RED, YELLOW, ResourceProbe
from .tmux import RUNNING, UNKNOWN, census


def system(shared, previous, *, tasks=()):
    # This target comes only from the watchdog environment, never a task or a message.
    host = shared.env.get("AUTOPILOT_MONITOR_HOST", "github.com")
    # A one-core fallback can make a failed CPU probe look like saturation.
    cpus = os.cpu_count()
    if not cpus:
        raise OSError("CPU count unavailable")
    probe = ResourceProbe(shared.runner, system=platform.system(), sleep=shared.sleep, cpu_count=lambda: cpus)
    shot = probe.snapshot(str(shared.home.root), sample=0, host=host, inventory=False)
    capacity = Capacity.of(shot)
    # A network outage or missing tmux session is not a shortage of local
    # resources. Missing memory data cannot establish that pressure cleared.
    pressure = Capacity.of(replace(shot, network_probed=False)).level
    if not shot.memory_total and pressure == GREEN:
        pressure = None
    observed = census(shared.runner)
    session, _ = observed.state(shared.session)
    workers = {task.id: observed.panes[task.data["session"]][1] for task in tasks
               if task.data.get("messaging") and task.data.get("session") in observed.panes}

    details = ["Load %.1f · %d cores" % (shot.load1, shot.cpus),
               "%.1f GiB memory available" % (shot.memory_available / GIB)
               if shot.memory_total else "Memory reading unavailable",
               "%.1f GiB free on state volume" % (shot.disk_free / GIB)]
    offline = shot.network_probed and shot.rtt_ms is None
    failures = previous.get("failures", 0) + 1 if offline else 0
    if offline:
        details.append("TCP probe failed %d time(s) in a row" % failures)
    elif shot.network_probed:
        details.append("TCP probe · %.0f ms" % shot.rtt_ms)
    else:
        details.append("TCP probe disabled")

    reasons = list(capacity.reasons)
    level = {RED: "critical", YELLOW: "warning"}.get(capacity.level, "ok")
    if reasons == ["network unreachable"] and failures == 1:
        level = "warning"
    if not shot.memory_total:
        reasons.append("memory probe unavailable")
        if level == "ok":
            level = "warning"
    if session != RUNNING:
        reasons.insert(0, "tmux unavailable" if session == UNKNOWN else "supervisor offline")
        level = "critical"
    # Only changed risk categories, not changing measurements, merit another alert.
    categories = ("memory", "disk")
    reason = ",".join(sorted(next((key for key in categories if key in item), item.split()[0])
                             for item in reasons))
    summary = " · ".join(reasons) or "Capacity available"
    return dict(level=level, reason=reason, summary=summary, details=details,
                metrics=dict(load=shot.load1, cpus=shot.cpus, memory_free=shot.memory_available,
                             disk_free=shot.disk_free, rtt_ms=shot.rtt_ms, failures=failures),
                state=dict(failures=failures, pressure=pressure, memory_known=bool(shot.memory_total),
                           workers=workers if observed.known else None))
