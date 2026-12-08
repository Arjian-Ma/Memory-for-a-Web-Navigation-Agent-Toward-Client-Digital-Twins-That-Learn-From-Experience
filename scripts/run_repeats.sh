#!/bin/bash
# Two more rounds of the 200 v4 tasks: memory off twice (saved into memory), then memory on twice (memory frozen,
# held-out tasks hidden, site map without held-out runs). About 12 hours. Runs in the background:
#
#   cd /Users/arjianma/Desktop/Vanguard/Week_7/browser-agent && nohup scripts/run_repeats.sh >/dev/null 2>&1 &
#
# Progress: runs/repeats-2026-11-23/log.txt and report.md (updated after every round). Running it again continues
# where it stopped (finished tasks are kept; runs that stopped on an API error are redone).
cd "$(dirname "$0")/.." || exit 1
PY=.venv/bin/python
SET=tasks/amazon_goals_v4_gold.json
DIR=runs/repeats-2026-11-23
mkdir -p "$DIR"
exec >>"$DIR/log.txt" 2>&1
echo "== $(date '+%F %T') started (pid $$)"
caffeinate -ims -w $$ &                                        # keep the Mac awake while this runs
export AGENT_HEADLESS=${AGENT_HEADLESS:-1}                     # no Chrome window (AGENT_HEADLESS=0 to see it)

round() {   # name, run options...
  local name=$1; shift
  for try in 1 2 3; do
    echo "== $(date '+%F %T') $name (try $try)"
    if "$PY" -m browser_agent.redesign run --task-set "$SET" --max-actions 40 --batch "repeats-2026-11-23/$name" "$@"; then
      # once more: redoes any run that stopped on an API error (finished tasks are skipped)
      "$PY" -m browser_agent.redesign run --task-set "$SET" --max-actions 40 --batch "repeats-2026-11-23/$name" "$@"
      "$PY" scripts/repeat_report.py -q
      return 0
    fi
    "$PY" scripts/repeat_report.py -q
    sleep 60
  done
  echo "!! $(date '+%F %T') $name failed 3 times; stopping. Run the script again to continue."
  exit 1
}

round off-2 --memory off --learn
round off-3 --memory off --learn
echo "== $(date '+%F %T') building the site map without held-out runs"
"$PY" scripts/build_site_map_no_heldout.py || exit 1
export SITE_MAP_DB=site_map/site_map_no_heldout.sqlite3
round on-2 --memory on --no-learn
round on-3 --memory on --no-learn
"$PY" scripts/repeat_report.py -q
echo "== $(date '+%F %T') all rounds done; see $DIR/report.md"
