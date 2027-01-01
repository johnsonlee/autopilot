"""The shared machine is the efficiency ceiling.

``ResourceProbe`` samples load, memory, disk and network; ``Capacity`` turns
a ``Snapshot`` into decisions the supervisor acts on: whether another inner
agent may start, how patient stall detection must be, and what to tell the
inner agent about parallelism.
"""
from __future__ import annotations

import os
import re
import shutil
import socket
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .runner import Runner
from .tmux import sessions

GIB = 1024 ** 3
GREEN, YELLOW, RED = "green", "yellow", "red"


@dataclass(frozen=True)
class Snapshot:
    cpus: int
    load1: float
    load5: float
    load15: float
    memory_total: int
    memory_available: int
    disk_free: int
    rx_bps: float
    tx_bps: float
    rtt_ms: Optional[float]
    network_probed: bool
    sessions: Tuple[str, ...]
    top: Tuple[Tuple[str, float, float], ...]

    @property
    def cpu_pressure(self) -> float:
        return self.load1 / max(1, self.cpus)

    @property
    def memory_free_ratio(self) -> float:
        return self.memory_available / self.memory_total if self.memory_total else 1.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def tcp_rtt(host: str, timeout: float = 3.0) -> Optional[float]:
    """Milliseconds to open a TCP connection, or ``None`` when unreachable."""
    started = time.monotonic()
    try:
        with socket.create_connection((host, 443), timeout=timeout):
            return (time.monotonic() - started) * 1000.0
    except OSError:
        return None


def network_interfaces(system, report):
    """Non-loopback link counters, keyed by interface for reset detection."""
    counters = {}
    for line in report.splitlines():
        if system == "Darwin":
            fields = line.split()
            if len(fields) >= 10 and "<Link#" in line and not fields[0].startswith("lo"):
                counters[fields[0]] = int(fields[-5]), int(fields[-2])
        else:
            name, _, rest = line.partition(":")
            fields = rest.split()
            if len(fields) >= 9 and name.strip() != "lo":
                counters[name.strip()] = int(fields[0]), int(fields[8])
    return counters


class ResourceProbe:
    def __init__(self, runner: Runner, *, system: str, sleep: Callable[[float], None],
                 read: Optional[Callable[[str], str]] = None,
                 loadavg: Optional[Callable[[], Tuple[float, float, float]]] = None,
                 cpu_count: Optional[Callable[[], Optional[int]]] = None,
                 disk_free: Optional[Callable[[str], int]] = None,
                 rtt: Optional[Callable[[str], Optional[float]]] = None):
        self.runner = runner
        self.system = system
        self.sleep = sleep
        self.read = read or (lambda path: Path(path).read_text())
        self.loadavg = loadavg or (lambda: os.getloadavg())
        self.cpu_count = cpu_count or (lambda: os.cpu_count())
        self.disk_free = disk_free or (lambda path: shutil.disk_usage(path).free)
        self.rtt = rtt or (lambda host: tcp_rtt(host))

    def snapshot(self, path: str, *, sample: float = 1.0, host: str = "",
                 inventory: bool = True) -> Snapshot:
        """``sample`` seconds between the two network counter reads; ``host``
        (optional) is probed for reachability and latency."""
        load1, load5, load15 = self.loadavg()
        total, available = self._memory()
        rx, tx = self._throughput(sample)
        return Snapshot(
            cpus=self.cpu_count() or 1, load1=load1, load5=load5, load15=load15,
            memory_total=total, memory_available=available,
            disk_free=self.disk_free(path), rx_bps=rx, tx_bps=tx,
            rtt_ms=self.rtt(host) if host else None, network_probed=bool(host),
            sessions=tuple(sessions(self.runner)) if inventory else (),
            top=self._top() if inventory else ())

    def _memory(self) -> Tuple[int, int]:
        if self.system == "Darwin":
            total = int(self.runner.run(["sysctl", "-n", "hw.memsize"]).out.strip() or 0)
            result = self.runner.run(["vm_stat"])
            report = result.out if result.ok else ""
            page = re.search(r"page size of (\d+) bytes", report)
            counts = re.findall(
                r"Pages (?:free|inactive|speculative|purgeable):\s+(\d+)", report)
            # An unavailable counter is not evidence that the last page is in use.
            if not counts:
                return 0, 0
            return total, sum(map(int, counts)) * (int(page.group(1)) if page else 4096)
        fields = dict(re.findall(r"^(\w+):\s+(\d+) kB", self.read("/proc/meminfo"), re.M))
        if not ({"MemAvailable", "MemFree"} & fields.keys()):
            return 0, 0
        total = int(fields.get("MemTotal", 0)) * 1024
        return total, int(fields.get("MemAvailable", fields.get("MemFree", 0))) * 1024

    def _counters(self) -> Tuple[int, int]:
        """Bytes received and sent on all non-loopback interfaces."""
        report = (self.runner.run(["netstat", "-ib"]).out if self.system == "Darwin"
                  else self.read("/proc/net/dev"))
        counters = network_interfaces(self.system, report).values()
        return sum(rx for rx, tx in counters), sum(tx for rx, tx in counters)

    def _throughput(self, sample: float) -> Tuple[float, float]:
        if sample <= 0:
            return 0.0, 0.0
        rx0, tx0 = self._counters()
        self.sleep(sample)
        rx1, tx1 = self._counters()
        return max(0, rx1 - rx0) * 8 / sample, max(0, tx1 - tx0) * 8 / sample

    def _top(self, limit: int = 5) -> Tuple[Tuple[str, float, float], ...]:
        rows: List[Tuple[str, float, float]] = []
        for line in self.runner.run(["ps", "-Ao", "pcpu,pmem,comm"]).out.splitlines()[1:]:
            fields = line.split(None, 2)
            try:
                rows.append((os.path.basename(fields[2].strip()), float(fields[0]), float(fields[1])))
            except (IndexError, ValueError):
                continue
        rows.sort(key=lambda row: row[1], reverse=True)
        return tuple(rows[:limit])


@dataclass(frozen=True)
class Capacity:
    """What the machine can take right now."""

    level: str
    slots: int
    stall_factor: int
    interval: float
    reasons: Tuple[str, ...]

    CORES_PER_AGENT = 1.5
    MEMORY_PER_AGENT = 2 * GIB

    @classmethod
    def of(cls, shot: Snapshot) -> "Capacity":
        red: List[str] = []
        yellow: List[str] = []
        load = "load %.1f on %d cores" % (shot.load1, shot.cpus)
        memory = "%.0f%% memory available" % (shot.memory_free_ratio * 100)
        disk = "%.1f GiB disk free" % (shot.disk_free / GIB)
        _grade(shot.cpu_pressure >= 1.5, shot.cpu_pressure >= 0.85, load, red, yellow)
        _grade(shot.memory_free_ratio < 0.08, shot.memory_free_ratio < 0.2, memory, red, yellow)
        _grade(shot.disk_free < 2 * GIB, shot.disk_free < 10 * GIB, disk, red, yellow)
        if shot.network_probed:
            _grade(shot.rtt_ms is None, (shot.rtt_ms or 0) > 800,
                   "network unreachable" if shot.rtt_ms is None
                   else "network latency %.0f ms" % shot.rtt_ms, red, yellow)
        if red:
            return cls(RED, 0, 4, 20.0, tuple(red + yellow))
        if yellow:
            return cls(YELLOW, 0, 2, 10.0, tuple(yellow))
        by_cpu = (shot.cpus * 0.85 - shot.load1) / cls.CORES_PER_AGENT
        by_memory = (shot.memory_available - 0.2 * shot.memory_total) / cls.MEMORY_PER_AGENT
        return cls(GREEN, max(0, int(min(by_cpu, by_memory))), 1, 5.0, ())

    def admits(self, running: int) -> bool:
        """May one more inner agent start while ``running`` are alive?

        A saturated machine admits nothing; a strained one still admits the
        first agent, because a single slow task beats no task.
        """
        if self.level == RED:
            return False
        return self.slots > 0 or running == 0

    def to_dict(self) -> Dict[str, Any]:
        return {"level": self.level, "slots": self.slots, "stall_factor": self.stall_factor,
                "interval": self.interval, "reasons": list(self.reasons)}


def _grade(is_red: bool, is_yellow: bool, reason: str, red: List[str], yellow: List[str]) -> None:
    if is_red:
        red.append(reason)
    elif is_yellow:
        yellow.append(reason)
