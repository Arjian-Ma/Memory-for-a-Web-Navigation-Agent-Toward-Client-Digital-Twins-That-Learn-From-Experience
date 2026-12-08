#!/bin/bash
# Fresh memory-on round 4, split across two Chrome profiles.
set -eu
cd "$(dirname "$0")/.."

case "${1:-}" in
  A) split=seen; profile=pilot-new-account; suffix=seen ;;
  A-heldout) split=heldout; profile=pilot-new-account; suffix=heldout-a ;;
  B) split=heldout; profile=pilot-new-account-nomem; suffix=heldout ;;
  *) echo "Usage: bash scripts/run_v4_round4_retry.sh A|A-heldout|B [comma-separated-task-ids]" >&2; exit 2 ;;
esac

batch="repeats-2026-11-23/on-4-retry-$suffix"
selection=(--split "$split")
if [ -n "${2:-}" ]; then
  selection+=(--ids "$2")
elif [ "$1" = A-heldout ]; then
  echo "Specify task IDs assigned to Stream A." >&2
  exit 2
fi
tasks=tasks/amazon_goals_v4_gold.json
memory=runs/repeats-2026-11-23/on-3/memory-without-heldout.sqlite3
PY=.venv/bin/python
export AGENT_HEADLESS=${AGENT_HEADLESS:-1}
export SITE_MAP_DB=site_map/site_map_no_heldout.sqlite3
caffeinate -ims -w "$$" &

for attempt in 1 2 3 4 5; do
  if "$PY" scripts/round_complete.py "$batch" "$tasks" "${selection[@]}"; then
    exit 0
  fi
  echo "Stream $1: round 4 $split retry, pass $attempt"
  "$PY" -m browser_agent.redesign --db "$memory" run --task-set "$tasks" \
    "${selection[@]}" --memory on --no-learn --max-actions 40 \
    --profile "$profile" --batch "$batch" || sleep 60
done
"$PY" scripts/round_complete.py "$batch" "$tasks" "${selection[@]}"
