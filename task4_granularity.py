"""Compare contiguous blocks with dynamic chunks on skewed Mandelbrot work."""

from hashlib import sha256
import os
import statistics
import struct

from common import CONTEXT, arguments, calibrate, emit, trial

TASK = "task4"
MAX_ITERATIONS = 1200
VARIANTS = ("static", "medium", "fine")


def escape(job):
    index, size = job
    # Contiguous regions have different costs. The dense interior is clustered
    # at the end so contiguous worker blocks see sharply different workloads.
    fraction = index / size
    x_noise = ((index * 2_654_435_761) & 0xffff) / 65536
    y_noise = ((index * 2_246_822_519) & 0xffff) / 65536
    if fraction < 0.83:
        real, imaginary = 0.55 + 1.15 * x_noise, 0.85 + 0.65 * y_noise
    elif fraction < 0.96:
        real, imaginary = -0.90 + 0.5 * x_noise, 0.03 + 0.55 * y_noise
    else:
        real, imaginary = -0.2 + 0.2 * x_noise, 0.01 + 0.12 * y_noise
    x = y = 0.0
    for count in range(1, MAX_ITERATIONS + 1):
        x, y = x * x - y * y + real, 2 * x * y + imaginary
        if x * x + y * y > 4:
            break
    return count, os.getpid()


def escape_block(bounds):
    start, stop, size = bounds
    return [escape((index, size)) for index in range(start, stop)]


def run(size, workers, variant):
    jobs = ((index, size) for index in range(size))
    chunk = 0
    if workers == 1:
        results = list(map(escape, jobs))
    else:
        with CONTEXT.Pool(workers) as pool:
            if variant == "static":
                chunk = size // workers
                blocks = [(i * chunk, (i + 1) * chunk, size) for i in range(workers)]
                results = [result for group in pool.map(escape_block, blocks, chunksize=1)
                           for result in group]
            else:
                chunk = max(1, size // (8 * workers)) if variant == "medium" else 1
                results = pool.map(escape, jobs, chunksize=chunk)
    digest = sha256()
    work_by_pid = {}
    for count, pid in results:
        digest.update(struct.pack("<H", count))
        work_by_pid[pid] = work_by_pid.get(pid, 0) + count
    return digest.hexdigest(), work_by_pid, {"chunksize": chunk, "iterations_by_pid": work_by_pid}


def main():
    args = arguments(__doc__).parse_args()
    if args.smoke:
        size, pilots = 768, []
    else:
        size, pilots = calibrate(lambda n: run(n, 1, "serial"), 8192, 240)
        size = max(64, size // 64 * 64)
    workload = {"size": size, "max_iterations": MAX_ITERATIONS}
    baselines = []
    for repeat in range(1, 2 if args.smoke else 5):
        record = trial(TASK, "serial", 1, repeat, workload, lambda: run(size, 1, "serial"))
        baselines.append(record["wall_ns"])
        if repeat == 1:
            record["calibration_pilots"] = pilots
        emit(record)
    baseline = round(statistics.median(baselines))
    for workers in (4, 8):
        for variant in VARIANTS:
            emit(trial(TASK, variant, workers, 1, workload,
                       lambda: run(size, workers, variant), baseline))


if __name__ == "__main__":
    main()
