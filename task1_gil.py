"""Compare threads and processes on deterministic CPU-bound Python work."""

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from hashlib import sha256
from math import isqrt
import os
import statistics
import sys

from common import (
    CONTEXT, WORKERS, arguments, calibrate, cpu_topology, emit, host_seed, trial,
)

TASK = "task1"
BLOCK_SIZE = 16_384
PRIME_START = 10_000_001


def prime_flags(first, last, primes):
    flags = bytearray(b"\x01") * (last - first)
    for prime in primes:
        if prime * prime >= last:
            break
        multiple = max(prime * prime, (first + prime - 1) // prime * prime)
        if multiple < last:
            offset = multiple - first
            count = (len(flags) - 1 - offset) // prime + 1
            flags[offset::prime] = b"\x00" * count
    return flags


def calculate_block(job):
    start, stop, seed, primes = job
    seed_value = int.from_bytes(seed[:8], "little")
    digest = sha256()
    for nonce in range(start, stop):
        value = pow(seed_value ^ nonce, 65537, 2_305_843_009_213_693_951)
        digest.update(nonce.to_bytes(8, "little") + value.to_bytes(8, "little"))
    first = PRIME_START + start
    flags = prime_flags(first, PRIME_START + stop, primes)
    first_prime = previous = 0
    max_gap = gap_squares = 0
    for offset, flag in enumerate(flags):
        if flag:
            prime = first + offset
            if previous:
                gap = prime - previous
                max_gap = max(max_gap, gap)
                gap_squares += gap * gap
            else:
                first_prime = prime
            previous = prime
    return digest.digest(), first_prime, previous, max_gap, gap_squares, os.getpid()


def run(size, seed, workers, model):
    upper = isqrt(PRIME_START + size) + 1
    # Mark potential prime divisors once, before distributing independent blocks.
    small = bytearray(b"\x01") * upper
    for prime in range(2, isqrt(upper - 1) + 1):
        if small[prime]:
            small[prime * prime::prime] = b"\x00" * ((upper - 1 - prime * prime) // prime + 1)
    primes = tuple(i for i in range(2, upper) if small[i])
    jobs = [(start, min(start + BLOCK_SIZE, size), seed, primes)
            for start in range(0, size, BLOCK_SIZE)]
    if model == "serial":
        results = list(map(calculate_block, jobs))
    else:
        options = {"mp_context": CONTEXT} if model == "process" else {}
        executor = ProcessPoolExecutor if model == "process" else ThreadPoolExecutor
        with executor(max_workers=workers, **options) as pool:
            results = list(pool.map(calculate_block, jobs))
    combined = sha256()
    pids = set()
    previous = max_gap = gap_squares = 0
    for digest, first_prime, last_prime, local_max, local_squares, pid in results:
        combined.update(digest)
        pids.add(pid)
        max_gap = max(max_gap, local_max)
        gap_squares += local_squares
        if first_prime:
            if previous:
                gap = first_prime - previous
                max_gap = max(max_gap, gap)
                gap_squares += gap * gap
            previous = last_prime
    combined.update(f"{max_gap}:{gap_squares}".encode())
    return combined.hexdigest(), pids, {"max_prime_gap": max_gap, "prime_gap_squares": gap_squares}


def main():
    args = arguments(__doc__).parse_args()
    seed = host_seed()
    if args.smoke:
        size, pilots = 65_536, []
    else:
        size, pilots = calibrate(lambda n: run(n, bytes.fromhex(seed), 1, "serial"), 200_000, 795)
    physical = cpu_topology()["physical"]
    if physical is None:
        print("Physical core count unavailable; using the full workload.", file=sys.stderr)
    repeats = 1 if args.smoke else 3

    def measure(model, workers, item_count, repeat, baseline=None):
        workload = {"size": item_count, "seed": seed}
        return trial(
            TASK, model, workers, repeat, workload,
            lambda: run(item_count, bytes.fromhex(seed), workers, model), baseline,
        )

    if not args.smoke:
        # Confirm the 720–900 s target with a complete run. Calibration samples
        # are excluded from the verifier's timed trial total.
        for _ in range(3):
            first = measure("serial", 1, size, 1)
            seconds = first["wall_ns"] / 1e9
            if 720 <= seconds <= 900:
                break
            pilots.append({"size": size, "seconds": seconds})
            size = round(size * 795 / seconds)
        else:
            raise SystemExit("Could not calibrate a single-worker runtime between 720 and 900 seconds.")
        first["calibration_pilots"] = pilots
        emit(first)
    else:
        first = measure("serial", 1, size, 1)
        emit(first)

    sweep_size = max(1, size // 4) if physical is not None and physical < 8 else size
    baselines = [first["wall_ns"]] if sweep_size == size else []
    for repeat in range(len(baselines) + 1, repeats + 1):
        row = measure("serial", 1, sweep_size, repeat)
        baselines.append(row["wall_ns"])
        emit(row)
    baseline = round(statistics.median(baselines))
    for model in ("thread", "process"):
        for workers in WORKERS[1:]:
            for repeat in range(1, repeats + 1):
                emit(measure(model, workers, sweep_size, repeat, baseline))


if __name__ == "__main__":
    main()
