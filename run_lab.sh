#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
mkdir -p logs
if [[ ${1:-} == --wait-for-pid ]]; then
    runner_pid=${2:?Missing runner PID}
    echo "Waiting for the current background run to finish (PID $runner_pid)."
    while kill -0 "$runner_pid" 2>/dev/null; do
        sleep 15
    done
fi
if ! mkdir logs/.active-run 2>/dev/null; then
    echo "A lab runner is already active, or logs/.active-run survived an abrupt stop." >&2
    exit 1
fi
trap 'rmdir logs/.active-run' EXIT

run_phase() {
    local number=$1 script=$2 message=$3
    local log="logs/task${number}.jsonl"
    if git cat-file -e "HEAD:$log" 2>/dev/null; then
        if ! git diff --quiet HEAD -- "$log"; then
            echo "Recorded Task $number differs from the committed phase." >&2
            return 1
        fi
        echo "Task $number is already committed." >&2
        return
    fi
    if [[ -e "$log" ]]; then
        mv "$log" "$log.$(date +%Y%m%dT%H%M%S).partial"
    fi
    echo "Running Task $number at $(date -Iseconds)" >&2
    python3 "$script" > "$log"
    git add -- "$log"
    git commit -m "$message" -- "$log"
}

run_phase 1 task1_gil.py "Record Task 1 calibration and raw GIL trials"
run_phase 2 task2_ipc.py "Record Task 2 serialized stencil trials"
if ! git cat-file -e HEAD:logs/task3.jsonl 2>/dev/null; then
    python3 - <<'PYTHON'
from multiprocessing.shared_memory import SharedMemory

try:
    probe = SharedMemory(create=True, size=128)
except PermissionError as error:
    raise SystemExit(f"Task 3 requires POSIX shared memory: {error}")
try:
    probe.close()
finally:
    probe.unlink()
PYTHON
fi
run_phase 3 task3_shm.py "Record Task 3 shared-memory stencil trials"
run_phase 4 task4_granularity.py "Record Task 4 scheduling and granularity trials"

python3 verify_lab.py | tee RESULTS.txt
git add -- RESULTS.txt
if ! git diff --cached --quiet -- RESULTS.txt; then
    git commit -m "Capture verified lab results" -- RESULTS.txt
fi
git status --short --branch
