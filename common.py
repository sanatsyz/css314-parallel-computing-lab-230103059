"""Timing, deterministic configuration, and shared lab utilities."""

import argparse
import hashlib
import json
import os
import pwd
import resource
import subprocess
import sys
import time
from pathlib import Path

WORKERS = (1, 2, 4, 8)
CONTEXT = __import__("multiprocessing").get_context("spawn")


def host_seed():
    node = os.uname().nodename
    username = pwd.getpwuid(os.getuid()).pw_name
    try:
        login = os.getlogin()
    except OSError:
        login = username
    # A detached terminal can report the login of the terminal's original owner.
    if login != username:
        login = username
    return hashlib.sha256(f"{node}:{login}".encode()).hexdigest()


def cpu_topology():
    logical = os.cpu_count()
    physical = None
    if sys.platform == "darwin":
        result = subprocess.run(
            ["sysctl", "-n", "hw.physicalcpu"], capture_output=True, text=True
        )
        if result.returncode == 0:
            physical = int(result.stdout)
        elif os.uname().machine == "arm64":
            physical = logical  # Apple Silicon exposes one logical CPU per core.
    elif sys.platform == "linux":
        try:
            records = Path("/proc/cpuinfo").read_text().strip().split("\n\n")
            cores = set()
            for record in records:
                fields = dict(
                    tuple(part.strip() for part in line.split(":", 1))
                    for line in record.splitlines()
                    if ":" in line
                )
                cores.add((fields["physical id"], fields["core id"]))
            physical = len(cores)
        except (OSError, KeyError):
            pass
    return {"logical": logical, "physical": physical}


def counters():
    usage = resource.getrusage(resource.RUSAGE_SELF)
    return {
        "perf_counter_ns": time.perf_counter_ns(),
        "process_time_ns": time.process_time_ns(),
        "voluntary_context_switches": usage.ru_nvcsw,
        "involuntary_context_switches": usage.ru_nivcsw,
    }


def metrics(baseline_ns, elapsed_ns, workers):
    speedup = baseline_ns / elapsed_ns
    efficiency = speedup / workers
    karp_flatt = None
    if workers > 1:
        karp_flatt = (workers * elapsed_ns - baseline_ns) / (
            baseline_ns * (workers - 1)
        )
    return {
        "baseline_ns": baseline_ns,
        "speedup": speedup,
        "efficiency": efficiency,
        "karp_flatt": karp_flatt,
    }


def trial(task, variant, workers, repeat, workload, operation, baseline_ns=None):
    started = counters()
    digest, pids, details = operation()
    finished = counters()
    differences = {
        key: finished[key] - value for key, value in started.items()
    }
    elapsed = differences["perf_counter_ns"]
    return {
        "task": task,
        "variant": variant,
        "workers": workers,
        "trial": repeat,
        "workload": workload,
        "pid": os.getpid(),
        "worker_pids": sorted(set(pids)),
        "hostname": os.uname().nodename,
        "cpu_topology": cpu_topology(),
        "started": started,
        "finished": finished,
        "wall_ns": elapsed,
        "cpu_ns": differences["process_time_ns"],
        "voluntary_context_switches": differences["voluntary_context_switches"],
        "involuntary_context_switches": differences["involuntary_context_switches"],
        "output_sha256": digest,
        **metrics(baseline_ns or elapsed, elapsed, workers),
        **details,
    }


def emit(record):
    print(json.dumps(record, sort_keys=True), flush=True)


def calibrate(operation, initial, target_seconds):
    """Estimate a workload size using progressively longer real pilot runs."""
    n = initial
    measurements = []
    for _ in range(5):
        start = time.perf_counter_ns()
        operation(n)
        elapsed = (time.perf_counter_ns() - start) / 1e9
        measurements.append({"size": n, "seconds": elapsed})
        print(f"Calibration: {n:,} units in {elapsed:.3f}s", file=sys.stderr, flush=True)
        if elapsed >= 3:
            break
        n = max(n + 1, round(n * min(8, 4 / max(elapsed, 0.001))))
    return max(1, round(n * target_seconds / elapsed)), measurements


def arguments(description):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument(
        "--smoke", action="store_true", help="run small workloads for a quick check"
    )
    return parser


def partition(size, workers):
    return [(index * size // workers, (index + 1) * size // workers)
            for index in range(workers)]


def read_rows(path):
    with Path(path).open(encoding="utf-8") as source:
        return [json.loads(line) for line in source if line.strip()]
