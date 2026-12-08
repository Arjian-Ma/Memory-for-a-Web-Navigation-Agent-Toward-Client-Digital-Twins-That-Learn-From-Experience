#!/bin/bash
# Stream A (Terminal 1, profile pilot-new-account) of the 4-runs-per-task evaluation:
#   200 v4 tasks: memory off rounds 2 and 3 (saved into memory)
#   -> waits for stream B's memory-off round 4 -> builds the site map without held-out runs
#   -> memory on rounds 2 and 3 (memory frozen; held-out tasks hidden)
# Run in the foreground and leave the window open:  scripts/run_stream_a.sh
# Re-running it continues where it stopped. Progress: runs/repeats-2026-11-23/report.md and log-A.txt
STREAM=A
source "$(dirname "$0")/repeat_lib.sh"
P=(--profile pilot-new-account)

round "$V4" off-2 --memory off --learn "${P[@]}"
round "$V4" off-3 --memory off --learn "${P[@]}"
say "waiting for stream B to finish memory-off round 4"
wait_for off-4-done
if ! done_already sitemap-ready; then
  say "building the site map without held-out runs"
  "$PY" scripts/build_site_map_no_heldout.py >>"$DIR/log-A.txt" 2>&1 || { say "site map build failed"; exit 1; }
  mark sitemap-ready
fi
export SITE_MAP_DB=site_map/site_map_no_heldout.sqlite3
round "$V4" on-2 --memory on --no-learn "${P[@]}"
round "$V4" on-3 --memory on --no-learn "${P[@]}"
round "$V4" on-4 --memory on --no-learn "${P[@]}"    # moved here from stream B (24 Nov) to balance the streams
mark a-done
say "stream A finished"
