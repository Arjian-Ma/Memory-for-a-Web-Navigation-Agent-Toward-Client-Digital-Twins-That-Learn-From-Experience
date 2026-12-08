# Shared by scripts/run_stream_a.sh and scripts/run_stream_b.sh (sourced, not run).
cd "$(dirname "$0")/.." || exit 1
PY=.venv/bin/python
V4=tasks/amazon_goals_v4_gold.json
V3=tasks/amazon_goals_v3_gold.json
DIR=runs/repeats-2026-11-23
mkdir -p "$DIR"
export AGENT_HEADLESS=${AGENT_HEADLESS:-1}       # no Chrome window; one pops up only when Amazon asks for sign-in
caffeinate -ims -w $$ &                          # keep the Mac awake while this stream runs

say() { echo "== $(date '+%F %T') [$STREAM] $*" | tee -a "$DIR/log-$STREAM.txt" >/dev/tty 2>/dev/null || echo "== $*" >>"$DIR/log-$STREAM.txt"; }

round() {   # task file, batch name, run options...  (re-running continues a stopped round)
  local set=$1 name=$2; shift 2
  for try in 1 2 3 4 5; do
    if "$PY" scripts/round_complete.py "repeats-2026-11-23/$name" "$set" >>"$DIR/log-$STREAM.txt" 2>&1; then
      "$PY" scripts/repeat_report.py -q >>"$DIR/log-$STREAM.txt" 2>&1
      say "$name: done"
      return 0
    fi
    say "$name: running (pass $try); finished tasks are skipped, interrupted ones are redone"
    "$PY" -m browser_agent.redesign run --task-set "$set" --max-actions 40 --batch "repeats-2026-11-23/$name" "$@" \
         >>"$DIR/log-$STREAM.txt" 2>&1 || sleep 60
  done
  if "$PY" scripts/round_complete.py "repeats-2026-11-23/$name" "$set" >>"$DIR/log-$STREAM.txt" 2>&1; then
    say "$name: done"; return 0
  fi
  # Still missing after 5 passes: usually tasks that need a sign-in nobody answered. Move on rather than stop the
  # stream; those tasks keep fewer runs (the report counts what exists). Re-running the script retries them.
  say "$name: some tasks still have no valid run after 5 passes (likely unanswered sign-ins); moving on"
  "$PY" scripts/repeat_report.py -q >>"$DIR/log-$STREAM.txt" 2>&1
  return 0
}

mark() { touch "$DIR/.$1"; }
wait_for() { while [ ! -f "$DIR/.$1" ]; do sleep 60; done; }
done_already() { [ -f "$DIR/.$1" ]; }
