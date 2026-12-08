#!/bin/bash
# Run one benchmark task end to end (agent -> judge -> reflection, with retries).
# Starts the two memory servers if they are not already running, and stops the ones it started.
# Usage: scripts/run_task.sh TASK_ID [extra amazon_agent args...]
cd "$(dirname "$0")/.." || exit 1
TASK_ID="${1:?usage: scripts/run_task.sh TASK_ID [args...]}"; shift
PY=.venv/bin/python
[ -x "$PY" ] || { echo "Missing .venv - create it as described in README.md"; exit 1; }
mkdir -p runs/server-logs
STARTED=""
start_server() {  # name port
  if curl -sf -m 2 "http://127.0.0.1:$2/health" >/dev/null 2>&1; then
    echo "$1 already running on port $2 (restart it if it was started before the restructure)."
  else
    "$PY" -m "browser_agent.memory.$1" >>"runs/server-logs/$1.log" 2>&1 &
    pid=$!; STARTED="$STARTED $pid"
    for _ in $(seq 1 20); do curl -sf -m 1 "http://127.0.0.1:$2/health" >/dev/null 2>&1 && break; sleep 0.5; done
    echo "Started $1 (pid $pid)"
  fi
}
cleanup() { for p in $STARTED; do kill "$p" 2>/dev/null; done; }
trap cleanup EXIT
start_server action_memory_server 8765
start_server outcome_memory_server 8766
"$PY" -m browser_agent.agents.amazon_agent --benchmark-task "$TASK_ID" \
  --task-set tasks/hard_pilot_5.json --profile pilot-new-account --memory-mode on "$@"
STATUS=$?
echo; echo "Finished with exit code $STATUS. You can close this window."
exit $STATUS
