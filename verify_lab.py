"""Audit real timing records and print the unified terminal results table."""

from collections import Counter, defaultdict
from hashlib import sha256
import math
from pathlib import Path
import re
import statistics
import sys

from common import WORKERS, metrics, read_rows
from task4_granularity import VARIANTS

MINIMUM_NS = 7_000 * 10**9
COUNTERS = (
    "perf_counter_ns",
    "process_time_ns",
    "voluntary_context_switches",
    "involuntary_context_switches",
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def workload_key(row):
    return tuple(sorted(row["workload"].items()))


def series(rows):
    return Counter((row["variant"], row["workers"]) for row in rows)


def audit_coverage(groups):
    gil = groups["task1"]
    calibration = next((row for row in gil if "calibration_pilots" in row), None)
    require(calibration is not None, "Task 1 is missing calibration evidence")
    require(calibration["workers"] == 1 and 720 <= calibration["wall_ns"] / 1e9 <= 900,
            "Task 1 calibration must complete in 720–900 seconds")
    physical = calibration["cpu_topology"]["physical"]
    scaled = physical is not None and physical < 8
    expected = {(model, workers): 3 for model in ("thread", "process") for workers in WORKERS[1:]}
    expected[("serial", 1)] = 4 if scaled else 3
    require(series(gil) == expected, "Task 1 trial counts differ from the protocol")
    calibrated_size = calibration["workload"]["size"]
    sweep_size = calibrated_size // 4 if scaled else calibrated_size
    require(all(row["workload"]["size"] == sweep_size for row in gil if row is not calibration),
            "Task 1 workload differs from the calibrated sweep size")

    ipc = groups["task2"]
    shared = groups["task3"]
    require(series(ipc) == {("ipc", workers): 3 for workers in WORKERS},
            "Task 2 trial counts differ from the protocol")
    expected = {("shared", workers): 3 for workers in WORKERS}
    expected[("shared_aligned", 8)] = 3
    require(series(shared) == expected, "Task 3 trial counts differ from the protocol")
    stencil_workloads = {workload_key(row) for row in ipc + shared}
    require(len(stencil_workloads) == 1 and ipc[0]["workload"]["steps"] == 500,
            "Tasks 2 and 3 must run the same 500-step stencil")
    require(len({row["output_sha256"] for row in ipc + shared}) == 1,
            "Task 2 and Task 3 stencil hashes differ")

    granularity = groups["task4"]
    expected = {(variant, workers): 1 for variant in VARIANTS for workers in (4, 8)}
    expected[("serial", 1)] = 4
    require(series(granularity) == expected, "Task 4 trial counts differ from the protocol")
    require(len({workload_key(row) for row in granularity}) == 1,
            "Task 4 must run the same input for every chunk size")
    for row in granularity:
        size, workers = row["workload"]["size"], row["workers"]
        chunks = {"serial": 0, "static": size // workers,
                  "medium": max(1, size // (8 * workers)), "fine": 1}
        require(row["chunksize"] == chunks[row["variant"]],
                f"Task 4 recorded an incorrect {row['variant']} chunk size")


def verify(log_directory):
    groups = {}
    all_rows = []
    previous_end = 0
    for number in range(1, 5):
        task = f"task{number}"
        rows = read_rows(log_directory / f"{task}.jsonl")
        require(rows, f"{task}: empty log")
        groups[task] = rows
        all_rows.extend(rows)
        baselines = defaultdict(list)
        baseline_hashes = defaultdict(set)
        ids = set()
        for row in rows:
            require(row["task"] == task, f"{task}: unexpected task identifier")
            key = workload_key(row)
            identifier = (row["variant"], row["workers"], row["trial"], key)
            require(identifier not in ids, f"{task}: repeated trial {identifier}")
            ids.add(identifier)
            digest = row["output_sha256"]
            require(re.fullmatch("[a-f0-9]{64}", digest), f"{task}: invalid SHA-256")
            require(row["pid"] > 0 and row["worker_pids"]
                    and all(pid > 0 for pid in row["worker_pids"]),
                    f"{task}: invalid PID telemetry")
            for counter in COUNTERS:
                start, end = row["started"][counter], row["finished"][counter]
                require(isinstance(start, int) and isinstance(end, int) and 0 <= start <= end,
                        f"{task}: invalid {counter} telemetry")
            require(row["started"]["perf_counter_ns"] >= previous_end,
                    f"{task}: overlapping or out-of-order trials")
            previous_end = row["finished"]["perf_counter_ns"]
            started, finished = row["started"], row["finished"]
            for field, counter in (("wall_ns", "perf_counter_ns"),
                                   ("cpu_ns", "process_time_ns"),
                                   ("voluntary_context_switches", "voluntary_context_switches"),
                                   ("involuntary_context_switches", "involuntary_context_switches")):
                require(row[field] == finished[counter] - started[counter],
                        f"{task}: mismatched {field} delta")
            require(row["wall_ns"] > 0, f"{task}: nonpositive duration")
            if row["workers"] == 1:
                baselines[key].append(row["wall_ns"])
                baseline_hashes[key].add(digest)
        for row in rows:
            key = workload_key(row)
            require(baseline_hashes[key] == {row["output_sha256"]},
                    f"{task}: output mismatch for {row['variant']} p={row['workers']}")
            baseline_ns = row["wall_ns"]
            if row["workers"] > 1:
                baseline_ns = round(statistics.median(baselines[key]))
            for name, value in metrics(baseline_ns, row["wall_ns"], row["workers"]).items():
                if value is None:
                    require(row[name] is None, f"{task}: {name} must be undefined at p=1")
                else:
                    require(math.isclose(row[name], value, rel_tol=1e-12),
                            f"{task}: invalid {name} for {row['variant']}")
    require(len({row["hostname"] for row in all_rows}) == 1, "Mixed host telemetry")
    require(all(row["workload"]["seed"] == all_rows[0]["workload"]["seed"]
                for row in groups["task1"]), "Task 1 seed varies across trials")
    audit_coverage(groups)
    elapsed = sum(row["wall_ns"] for row in all_rows)
    require(elapsed >= MINIMUM_NS, f"Only {elapsed / 1e9:.2f} measured seconds; 7000 required")
    return all_rows, elapsed


def print_results(rows, elapsed, log_directory):
    print("KARP-FLATT SCALABILITY LAB")
    print(f"Verified {len(rows)} trials and {elapsed / 1e9:,.2f} measured seconds.")
    print(f"Host {rows[0]['hostname']} | CPU topology {rows[0]['cpu_topology']}")
    print("Parallel trials use the median p=1 time for the same task and workload.")
    print("p=1 rows show their actual trial time. Karp-Flatt is undefined at p=1.")
    columns = (
        f"{'Task':<6} {'Variant':<15} {'p':>3} {'Trial':>5} "
        f"{'T1 (s)':>11} {'Tp (s)':>11} {'S(p)':>9} {'E(p)':>9} {'e(p)':>9}"
    )
    print(columns)
    print("-" * len(columns))
    summaries = defaultdict(list)
    for row in rows:
        fraction = row["karp_flatt"]
        displayed = "--" if fraction is None else f"{fraction:.5f}"
        print(
            f"{row['task']:<6} {row['variant']:<15} {row['workers']:>3} {row['trial']:>5} "
            f"{row['baseline_ns'] / 1e9:>11.3f} {row['wall_ns'] / 1e9:>11.3f} "
            f"{row['speedup']:>9.5f} {row['efficiency']:>9.5f} {displayed:>9}"
        )
        if fraction is not None:
            summaries[row["task"], row["variant"], row["workers"]].append(fraction)
    print("\nMedian Karp-Flatt by task, variant, and worker count")
    for (task, variant, workers), values in summaries.items():
        print(f"{task:<6} {variant:<15} p={workers}  {statistics.median(values): .5f}")
    print("\nComparison at matched worker counts")
    for workers in WORKERS[1:]:
        threads = statistics.median(summaries["task1", "thread", workers])
        processes = statistics.median(summaries["task1", "process", workers])
        ipc = statistics.median(summaries["task2", "ipc", workers])
        shared = statistics.median(summaries["task3", "shared", workers])
        print(f"p={workers}  Thread e(p) {threads:.5f}; process e(p) {processes:.5f}; "
              f"IPC e(p) {ipc:.5f}; shared e(p) {shared:.5f}")
    print("p=8  Shared-memory alignment comparison")
    for variant in ("shared", "shared_aligned"):
        trials = [row for row in rows if row["variant"] == variant and row["workers"] == 8]
        wall = statistics.median(row["wall_ns"] for row in trials) / 1e9
        waiting = statistics.median(
            statistics.mean(row["barrier_wait_ns_by_partition"]) for row in trials
        ) / 1e9
        print(f"     {variant:<15} median wall {wall:.3f}s, typical mean worker wait {waiting:.3f}s")
    print("Mandelbrot scheduling")
    for workers in (4, 8):
        trials = [row for row in rows if row["task"] == "task4" and row["workers"] == workers]
        fastest = min(trials, key=lambda row: row["wall_ns"])
        print(f"p={workers}  Fastest regime: {fastest['variant']}")
        for row in trials:
            loads = list(row["iterations_by_pid"].values())
            peak_to_average = max(loads) / (sum(loads) / workers)
            print(f"     {row['variant']:<6} wall {row['wall_ns'] / 1e9:.3f}s, "
                  f"peak / mean worker iterations {peak_to_average:.3f}")
    print("\nSHA-256 of verified raw logs")
    for task in range(1, 5):
        path = log_directory / f"task{task}.jsonl"
        print(f"{sha256(path.read_bytes()).hexdigest()}  {path.as_posix()}")


def main():
    try:
        directory = Path("logs")
        rows, elapsed = verify(directory)
        print_results(rows, elapsed, directory)
    except (OSError, ValueError, KeyError, StopIteration, TypeError) as error:
        print(f"Verification failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
