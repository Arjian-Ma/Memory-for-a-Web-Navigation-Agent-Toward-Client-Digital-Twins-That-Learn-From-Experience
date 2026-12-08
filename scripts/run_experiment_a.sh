#!/bin/bash
# Experiment A (Week 9 plan): tasks memory off can do, but slowly or only sometimes.
#   scripts/run_experiment_a.sh screen                 # stage 1: 7 candidates x 5 memory-off runs, 40-step limit
#   scripts/run_experiment_a.sh main v3-039 v3-023     # stage 2: 20 memory-on + 20 memory-off runs per task
# Each task gets its own folder under runs/expA-<stage>-<date>/; running the same command again continues where it
# stopped. The combined table is written to runs/expA-<stage>-<date>/report.md after every task.
cd "$(dirname "$0")/.." || exit 1
PY=.venv/bin/python
[ -x "$PY" ] || { echo "Missing .venv - create it as described in README.md"; exit 1; }
STAGE=${1:-screen}; shift
LIMIT=${LIMIT:-40}
case "$STAGE" in
  screen) TASKS=${*:-"v3-009 v3-039 v3-023 v3-041 v3-050 v3-011 v3-037"}; RUNS=${RUNS:-5};  CONDITIONS=off ;;
  main)   TASKS=$*; RUNS=${RUNS:-20}; CONDITIONS=${CONDITIONS:-on,off}
          [ -n "$TASKS" ] || { echo "Name the kept tasks, e.g. scripts/run_experiment_a.sh main v3-039 v3-023"; exit 1; } ;;
  *) echo "Usage: $0 screen|main [task ids]"; exit 1 ;;
esac
DIR=${DIR:-runs/expA-$STAGE-$(date +%Y-%m-%d)}
mkdir -p "$DIR"
echo "Experiment A, $STAGE: tasks $TASKS; $RUNS runs per condition ($CONDITIONS); step limit $LIMIT; folder $DIR"
for t in $TASKS; do
  "$PY" -m browser_agent.redesign experiment same --task "$t" --runs "$RUNS" --conditions "$CONDITIONS" \
        --max-actions "$LIMIT" --resume "$DIR/$t" || { echo "Stopped during $t. Run the same command again to continue."; exit 1; }
  "$PY" scripts/experiment_a_report.py "$DIR"
done
echo; cat "$DIR/report.md"
