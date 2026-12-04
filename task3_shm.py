"""Run the same stencil over shared memory with a barrier after every step."""

from hashlib import sha256
from multiprocessing.shared_memory import SharedMemory
from pathlib import Path
import os
import statistics
import sys
from time import perf_counter_ns

from common import CONTEXT, WORKERS, arguments, emit, partition, read_rows, trial
from stencil import initial_grid

TASK = "task3"
ALIGNMENT = 128


def update(memory, size, stride, steps, start, stop, barrier, wait_times, slot):
    buffer = memory.buf
    if buffer is None:
        raise RuntimeError("Shared memory is closed")
    waiting_ns = 0
    source, destination = 0, stride
    for step in range(steps):
        left = buffer[source + (start - 1) % size]
        for index in range(start, stop - 1):
            center = buffer[source + index]
            right = buffer[source + index + 1]
            buffer[destination + index] = (left + 2 * center + right) >> 2
            left = center
        center = buffer[source + stop - 1]
        right = buffer[source + stop % size]
        buffer[destination + stop - 1] = (left + 2 * center + right) >> 2
        if barrier is not None:
            started_waiting = perf_counter_ns()
            barrier.wait()
            waiting_ns += perf_counter_ns() - started_waiting
        source, destination = destination, source
    wait_times[slot] = waiting_ns


def attach_and_update(name, args):
    memory = SharedMemory(name=name)
    try:
        update(memory, *args)
    finally:
        memory.close()


def run(size, steps, workers, aligned):
    # Pad both buffers so that the alignment comparison affects both writes.
    stride = ((size + ALIGNMENT - 1) // ALIGNMENT) * ALIGNMENT
    bounds = partition(size, workers)
    if aligned:
        points = [0] + [stop // ALIGNMENT * ALIGNMENT for _, stop in bounds[:-1]] + [size]
        if len(set(points)) != len(points):
            raise ValueError("Grid too small to align every partition")
        bounds = list(zip(points, points[1:]))
    memory = SharedMemory(create=True, size=2 * stride)
    processes = []
    try:
        memory.buf[:size] = initial_grid(size)
        barrier = CONTEXT.Barrier(workers, timeout=120) if workers > 1 else None
        waits = CONTEXT.RawArray("Q", workers)
        for index, (start, stop) in enumerate(bounds):
            arguments = (size, stride, steps, start, stop, barrier, waits, index)
            if workers == 1:
                update(memory, *arguments)
            else:
                process = CONTEXT.Process(target=attach_and_update, args=(memory.name, arguments))
                process.start()
                processes.append(process)
        for process in processes:
            process.join()
            if process.exitcode != 0:
                raise RuntimeError(f"Shared-memory worker {process.pid} exited {process.exitcode}")
        offset = stride if steps % 2 else 0
        digest = sha256(memory.buf[offset:offset + size]).hexdigest()
        pids = {process.pid for process in processes}
        if workers == 1:
            pids.add(os.getpid())
        return digest, pids, {
            "barrier_wait_ns_by_partition": list(waits),
            "partition_stop_offsets": [stop for _, stop in bounds],
            "alignment_bytes": ALIGNMENT,
        }
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join()
        memory.close()
        memory.unlink()


def print_comparison(ipc, shared):
    print("Workers    IPC median e(p)    Shared-memory median e(p)", file=sys.stderr)
    for workers in WORKERS[1:]:
        ipc_e = statistics.median(r["karp_flatt"] for r in ipc if r["workers"] == workers)
        shm_e = statistics.median(r["karp_flatt"] for r in shared if r["workers"] == workers)
        print(f"{workers:>7} {ipc_e:>18.5f} {shm_e:>26.5f}", file=sys.stderr)


def main():
    parser = arguments(__doc__)
    parser.add_argument("--ipc-log", type=Path, default=Path("logs/task2.jsonl"))
    args = parser.parse_args()
    ipc = read_rows(args.ipc_log)
    baseline_ipc = next(row for row in ipc if row["workers"] == 1)
    workload = baseline_ipc["workload"]
    size, steps = workload["size"], workload["steps"]
    repeats = 1 if args.smoke else 3
    baselines = []
    shared = []

    def measure(workers, repeat, aligned=False):
        baseline = round(statistics.median(baselines)) if workers > 1 else None
        variant = "shared_aligned" if aligned else "shared"
        row = trial(TASK, variant, workers, repeat, workload,
                    lambda: run(size, steps, workers, aligned), baseline)
        if row["output_sha256"] != baseline_ipc["output_sha256"]:
            raise RuntimeError("Shared-memory output differs from the IPC stencil")
        emit(row)
        return row

    for workers in WORKERS:
        for repeat in range(1, repeats + 1):
            row = measure(workers, repeat)
            shared.append(row)
            if workers == 1:
                baselines.append(row["wall_ns"])
    print_comparison(ipc, shared)

    # Change partition alignment at fixed p to probe cache-line sharing.
    aligned = [measure(8, repeat, aligned=True) for repeat in range(1, repeats + 1)]
    regular = [r for r in shared if r["workers"] == 8]
    for label, rows in (("ordinary", regular), ("aligned", aligned)):
        wall = statistics.median(r["wall_ns"] for r in rows) / 1e9
        wait = statistics.median(
            statistics.mean(r["barrier_wait_ns_by_partition"]) for r in rows
        ) / 1e9
        print(f"8 workers, {label}: median wall {wall:.3f}s, "
              f"mean worker barrier wait (median trial) {wait:.3f}s", file=sys.stderr)


if __name__ == "__main__":
    main()
