"""Opt-in host-wide counters around the receiver. Missing samples are not zero."""

import subprocess
from pathlib import Path
from time import monotonic


def udp():
    try:
        output = subprocess.check_output(
            ["nstat", "-az", "UdpRcvbufErrors", "UdpInErrors"],
            text=True, timeout=3, stderr=subprocess.PIPE)
        rows = {key: int(value) for key, value, *_ in
                (line.split() for line in output.splitlines() if line.startswith("Udp"))}
        return {k: rows[k] for k in ("UdpRcvbufErrors", "UdpInErrors")}
    except (OSError, subprocess.SubprocessError, KeyError, ValueError):
        return None


def cpu():
    try:
        rows = {}
        for line in Path("/proc/stat").read_text().splitlines():
            name, *fields = line.split()
            if name.startswith("cpu") and name[3:].isdigit():
                rows[name] = list(map(int, fields[:8]))
        return rows
    except (OSError, ValueError):
        return {}


def utilization(before, after):
    result = {}
    for key in before.keys() | after.keys():
        ticks = [b-a for a, b in zip(before.get(key, []), after.get(key, []))]
        # usr + nice + system + irq + softirq. Steal is in the denominator.
        result[key] = (100 * (sum(ticks[:3]) + sum(ticks[5:7])) / sum(ticks)
                       if len(ticks) == 8 and min(ticks) >= 0 and sum(ticks) else None)
    return result or None


class Metrics:
    def __init__(self):
        self.before = udp()
        self.start = None

    def begin_cpu(self):
        self.start = monotonic()
        self.cores = cpu()

    def finish(self):
        cores = cpu() if self.start is not None else {}
        duration = monotonic() - self.start if self.start is not None else None
        after = udp()
        delta = None
        if self.before and after:
            delta = {k: after[k] - v if after[k] >= v else None for k, v in self.before.items()}
        warnings = []
        if delta is None:
            warnings.append("nstat UDP counters unavailable or incomplete")
        elif None in delta.values():
            warnings.append("UDP counter decreased during sampling")
        active = utilization(self.cores, cores) if cores else None
        if self.start is not None and (not active or None in active.values()):
            warnings.append("per-core CPU samples unavailable or incomplete")
        return dict(metric_warnings=warnings, udp_before=self.before, udp_after=after, udp_delta=delta,
                    cpu_active_pct=active,
                    cpu_sample_seconds=duration)
