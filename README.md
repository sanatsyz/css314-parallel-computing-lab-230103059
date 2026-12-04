# Karp-Flatt scalability lab

This Python 3 lab measures threads versus processes, serialized stencil IPC,
shared-memory stencil execution, and scheduling granularity. It uses the Python
standard library. The full run can take several hours because every baseline
and worker configuration is measured on the host.

Run from the repository root using a GIL-enabled CPython on macOS or Linux.

```bash
bash run_lab.sh
```

The runner records each phase to its own JSONL file, commits that phase after it
finishes, and captures the final audit in `RESULTS.txt`. A verified existing
phase commit is reused when resuming on the same boot. An incomplete phase log
is preserved before the phase restarts. Run only one instance at a time.

For short development checks, run each task with `--smoke` from a temporary
working directory, redirecting each JSONL stream to a separate file. Pass the
smoke Task 2 file to Task 3 via `--ipc-log`. The full verifier expects the
assignment's trial counts and at least 7,000 measured seconds.

## Measurements

- Task 1 shares a serial baseline across thread and process measurements on the
  same input. The seed is derived from the local hostname and account. Each
  block runs modular arithmetic and a prime sieve, and the summary joins prime
  gaps across block boundaries.
- Tasks 2 and 3 use the same periodic three-point stencil and initial grid.
  Task 3 records barrier wait by partition and repeats the eight-worker case
  with aligned boundaries to probe false sharing. Barrier wait includes time
  waiting for slower partitions, so the alignment comparison is an estimate
  of the effect of changing boundary placement.
- Task 4 places most of the expensive Mandelbrot points together and uses the
  same ordered input with static blocks, medium chunks, and single-item chunks.
  The per-process iteration counts help explain imbalances.
- The verifier calculates the parallel metrics against the median serial time for
  the matching workload. It checks output parity, trial coverage, timing
  telemetry, and aggregate runtime. The raw records preserve the measured
  trends even if the curves differ from the hypotheses.
