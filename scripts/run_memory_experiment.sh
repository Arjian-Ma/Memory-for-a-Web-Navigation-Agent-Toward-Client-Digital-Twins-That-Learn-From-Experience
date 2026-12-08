#!/bin/bash
# Run the memory experiment: the same tasks with memory off, then on (fresh memory for each),
# up to 5 attempts per task. Results: runs/experiments/memory-<time>/report.md and task_metrics.csv.
# Usage: scripts/run_memory_experiment.sh [--start 1 --end 50] [--max-attempts 5] [--conditions off,on]
cd "$(dirname "$0")/.." || exit 1
PY=.venv/bin/python
[ -x "$PY" ] || { echo "Missing .venv - create it as described in README.md"; exit 1; }
"$PY" -m browser_agent.experiments.memory_experiment run "$@"
STATUS=$?
echo; echo "Finished with exit code $STATUS. The report is in the newest runs/experiments/memory-* folder."
exit $STATUS
