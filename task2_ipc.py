"""Run a periodic stencil using serialized slices and ghost cells."""

from hashlib import sha256
import os
import statistics

from common import CONTEXT, WORKERS, arguments, calibrate, emit, partition, trial
from stencil import SMOKE_SIZE, SMOKE_STEPS, STEPS, initial_grid, run_serial, step_local

TASK = "task2"


def advance(job):
    segment, left_ghost, right_ghost = job
    return step_local(segment, left_ghost, right_ghost), os.getpid()


def run(size, steps, workers):
    if workers == 1:
        grid = run_serial(size, steps)
        return sha256(grid).hexdigest(), {os.getpid()}, {"grid_bytes_transferred": 0}

    grid = initial_grid(size)
    slices = partition(size, workers)
    pids = set()
    with CONTEXT.Pool(workers) as pool:
        for _ in range(steps):
            jobs = [(grid[start:stop], grid[(start - 1) % size], grid[stop % size])
                    for start, stop in slices]
            updated = pool.map(advance, jobs, chunksize=1)
            grid = bytearray().join(segment for segment, _ in updated)
            pids.update(pid for _, pid in updated)
    # Counts numerical payload bytes. Pickle headers and IPC framing add more.
    return sha256(grid).hexdigest(), pids, {
        "grid_bytes_transferred": steps * (2 * size + 2 * workers)
    }


def main():
    args = arguments(__doc__).parse_args()
    steps = SMOKE_STEPS if args.smoke else STEPS
    if args.smoke:
        size, pilots = SMOKE_SIZE, []
    else:
        # Each cell has the same update cost. Scale a probe at the same 500 steps.
        size, pilots = calibrate(lambda n: run_serial(n, steps), 4_096, 300)
    workload = {"size": size, "steps": steps}
    repeats = 1 if args.smoke else 3
    baselines = []
    for workers in WORKERS:
        for repeat in range(1, repeats + 1):
            baseline = round(statistics.median(baselines)) if workers > 1 else None
            row = trial(TASK, "ipc", workers, repeat, workload,
                        lambda: run(size, steps, workers), baseline)
            if workers == 1:
                baselines.append(row["wall_ns"])
                if repeat == 1:
                    row["calibration_pilots"] = pilots
            emit(row)


if __name__ == "__main__":
    main()
