#!/bin/bash
# Explore Amazon for several hours to grow the site map, then summarise every new page.
# Usage: scripts/explore_long.sh [HOURS] [--fair] [--delay SECONDS]     (default 6 hours, 2.5 s between pages)
# - Keeps the Mac awake (caffeinate) while it runs.
# - If Amazon shows a sign-in or verification page, it waits up to 30 minutes for you to complete it in the
#   Chrome window, then stops if it is still there.
# - If Chrome or the explorer crashes, it restarts after 30 seconds and continues where it left off.
# - Close the agent's Chrome window, the chats and any experiment first (they share the browser profile).
# Ctrl+C stops it; everything explored so far is kept, and running it again continues.
cd "$(dirname "$0")/.." || exit 1
PY=.venv/bin/python
[ -x "$PY" ] || { echo "Missing .venv - create it as described in README.md"; exit 1; }
HOURS=6; DB=site_map/site_map.sqlite3; DELAY=2.5; NEXT=""
for arg in "$@"; do
  if [ "$NEXT" = delay ]; then DELAY="$arg"; NEXT=""; continue; fi
  case "$arg" in
    --fair) DB=site_map/site_map_fair.sqlite3 ;;
    --delay) NEXT=delay ;;
    *) HOURS="$arg" ;;
  esac
done
if [ -z "$CAFFEINATED" ] && command -v caffeinate >/dev/null 2>&1; then
  echo "Keeping the Mac awake while exploring..."
  CAFFEINATED=1 exec caffeinate -dimsu "$0" "$@"
fi
END=$(( $(date +%s) + $(printf '%.0f' "$(echo "$HOURS * 3600" | bc)") ))
mkdir -p runs/server-logs
LOG=runs/server-logs/explore-$(date +%Y-%m-%d_%H-%M-%S).log
echo "$(date '+%Y-%m-%d %H:%M:%S') exploring for $HOURS hours into $DB (log: $LOG)" | tee -a "$LOG"
if [ "$DB" = site_map/site_map_fair.sqlite3 ]; then
  "$PY" -m browser_agent.sitemap --db "$DB" harvest --skip-task-runs | tail -3
else
  "$PY" -m browser_agent.sitemap --db "$DB" harvest | tail -3
fi
while :; do
  LEFT=$(( END - $(date +%s) ))
  [ "$LEFT" -le 60 ] && break
  HOURS_LEFT=$(echo "scale=3; $LEFT / 3600" | bc)
  OUT=$(mktemp)
  echo "$(date '+%Y-%m-%d %H:%M:%S') explore started (${HOURS_LEFT} h left)" | tee -a "$LOG"
  "$PY" -m browser_agent.sitemap --db "$DB" explore --max-pages 100000 --max-depth 4 --max-hours "$HOURS_LEFT" --delay "$DELAY" \
        --wait-verification 30 2>&1 | tee "$OUT"
  STATUS=${PIPESTATUS[0]}
  cat "$OUT" >> "$LOG"
  echo "$(date '+%Y-%m-%d %H:%M:%S') explore ended (status $STATUS)" | tee -a "$LOG"
  # Check this attempt's whole output, not just its last lines.
  if grep -q '"stopped": "time limit reached"\|nothing left to explore' "$OUT"; then rm -f "$OUT"; break; fi
  if grep -q '"stopped": "Amazon is asking for sign-in' "$OUT"; then
    rm -f "$OUT"
    echo "Several pages in a row asked for sign-in and nobody completed it within 30 minutes."
    echo "Sign in again: $PY -m browser_agent.agents.amazon_agent --login --profile pilot-new-account"
    echo "then run this script again."
    break
  fi
  rm -f "$OUT"
  echo "Explorer exited (status $STATUS); restarting in 30 seconds..."
  sleep 30
done
echo "Summarising new pages..."
"$PY" -m browser_agent.sitemap --db "$DB" summarize | tee -a "$LOG"
"$PY" -m browser_agent.sitemap --db "$DB" stats | tee -a "$LOG"
echo "$(date '+%Y-%m-%d %H:%M:%S') done. Log: $LOG" | tee -a "$LOG"
