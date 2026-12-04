"""Read-only host meters shared by every viewer of one local console."""
import ctypes
import platform
import re
import shutil
import threading
import time
from pathlib import Path

from .resources import network_interfaces


def mach_ticks():
    # PROCESSOR_CPU_LOAD_INFO returns four natural_t ticks per processor
    # in a VM allocation owned by the caller (user, system, idle, nice).
    lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
    task = ctypes.c_uint.in_dll(lib, "mach_task_self_").value
    host = lib.mach_host_self()
    processors, length = ctypes.c_uint32(), ctypes.c_uint32()
    data = ctypes.POINTER(ctypes.c_uint32)()
    try:
        err = lib.host_processor_info(host, 2, ctypes.byref(processors), ctypes.byref(data), ctypes.byref(length))
        if err or not data or not processors.value or length.value != processors.value * 4:
            raise OSError("processor counters unavailable")
        return {i: (data[4*i], data[4*i+1], data[4*i+3], data[4*i+2]) for i in range(processors.value)}
    finally:
        if data:
            lib.vm_deallocate(task, ctypes.cast(data, ctypes.c_void_p), ctypes.c_size_t(length.value * 4))
        lib.mach_port_deallocate(task, host)


def available(read):
    try:
        return read()
    except (OSError, ValueError, KeyError, IndexError, AttributeError):
        return None


def rate(previous, current, elapsed, calculate):
    if current is None:
        return {"state": "unavailable"}
    if previous is not None and elapsed > 0:
        result = calculate(previous, current, elapsed)
        if result is not None:
            return dict(result, state="ready")
    return {"state": "pending"}


def cpu_delta(before, after, elapsed):
    delta = [b - a for a, b in zip(before, after)]
    if len(before) == len(after) and min(delta) >= 0 and sum(delta):
        return {"percent": 100 * (1 - delta[-1] / sum(delta))}
    return None


def core_rates(previous, current, elapsed):
    if not current:
        return {"state": "unavailable", "cores": []}
    baseline = previous if previous and previous.keys() == current.keys() else {}
    cores = [dict(id=k, **rate(baseline.get(k), current[k], elapsed, cpu_delta)) for k in sorted(current)]
    return {"state": "ready" if any(c["state"] == "ready" for c in cores) else "pending", "cores": cores}


def network_delta(before, after, elapsed):
    if before.keys() != after.keys():
        return None
    deltas = [(rx - before[k][0], tx - before[k][1]) for k, (rx, tx) in after.items()]
    if any(min(pair) < 0 for pair in deltas):
        return None
    return {"down": sum(rx for rx, tx in deltas) / elapsed, "up": sum(tx for rx, tx in deltas) / elapsed}


class SystemStatus:
    def __init__(self, path, runner):
        self.path, self.runner = path, runner
        self.system = platform.system()
        self.lock = threading.Lock()
        self.at = None
        self.cpu = self.net = None
        self.read = lambda name: Path(name).read_text()

    def command(self, *args):
        result = self.runner.run(list(args), timeout=2)
        if not result.ok:
            raise OSError("counter unavailable")
        return result.out

    def ticks(self):
        if self.system == "Darwin":
            return mach_ticks()
        if self.system == "Linux":
            cores = {}
            for line in self.read("/proc/stat").splitlines():
                fields = line.split()
                if fields and re.fullmatch(r"cpu[0-9]+", fields[0]):
                    # Exclude guest ticks (already in user/nice). I/O wait is idle.
                    user, nice, system, idle, wait, *rest = map(int, fields[1:9])
                    cores[int(fields[0][3:])] = (user, nice, system, *rest, idle + wait)
            return cores or None
        return None

    def interfaces(self):
        if self.system == "Darwin":
            source = self.command("netstat", "-ibn")
        elif self.system == "Linux":
            source = self.read("/proc/net/dev")
        else:
            return None
        return network_interfaces(self.system, source) or None

    def memory(self):
        if self.system == "Darwin":
            total = int(self.command("sysctl", "-n", "hw.memsize"))
            vm = self.command("vm_stat")
            page_size = int(re.findall(r"page size of (\d+) bytes", vm)[0])
            pages = dict(re.findall(r"^Pages (free|inactive|speculative):\s*(\d+)", vm, re.M))
            free = page_size * sum(int(pages[key]) for key in ("free", "inactive", "speculative"))
        elif self.system == "Linux":
            kb = dict(re.findall(r"^(MemTotal|MemAvailable):\s*(\d+) kB", self.read("/proc/meminfo"), re.M))
            total, free = int(kb["MemTotal"]) * 1024, int(kb["MemAvailable"]) * 1024
        else:
            return None
        if total <= 0 or not 0 <= free <= total:
            return None
        return {"total": total, "used": total - free}

    def disk(self):
        total, used, free = shutil.disk_usage(self.path)
        return {"total": total, "used": used, "free": free} if total > 0 else None

    def snapshot(self):
        with self.lock:
            now = time.monotonic()
            elapsed = 0 if self.at is None else now - self.at
            if self.at is not None and 0 <= elapsed < 1:
                return self.cached
            cpu, net = available(self.ticks), available(self.interfaces)
            self.cached = dict(cpu=core_rates(self.cpu, cpu, elapsed),
                               network=rate(self.net, net, elapsed, network_delta),
                               memory=available(self.memory), disk=available(self.disk))
            self.at, self.cpu, self.net = now, cpu, net
            return self.cached
