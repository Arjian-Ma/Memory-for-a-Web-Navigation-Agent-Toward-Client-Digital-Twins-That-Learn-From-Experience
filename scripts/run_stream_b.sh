#!/bin/bash
# Stream B (Terminal 2, profile pilot-new-account-nomem) of the 4-runs-per-task evaluation:
#   200 v4 tasks: memory off round 4 (saved into memory)
#   50 v3 tasks: memory off rounds 1-4 (not saved: v3 tasks are already in memory)
#   -> waits for stream A's site map -> 200 v4 tasks: memory on round 4 -> 50 v3 tasks: memory on rounds 1-4
# Run in the foreground and leave the window open:  scripts/run_stream_b.sh
# Re-running it continues where it stopped. Progress: runs/repeats-2026-11-23/report.md and log-B.txt
STREAM=B
source "$(dirname "$0")/repeat_lib.sh"
P=(--profile pilot-new-account-nomem)

round "$V4" off-4 --memory off --learn "${P[@]}"
mark off-4-done
for r in 1 2 3 4; do round "$V3" "v3-off-$r" --memory off --no-learn "${P[@]}"; done
say "waiting for stream A's site map"
wait_for sitemap-ready
export SITE_MAP_DB=site_map/site_map_no_heldout.sqlite3
# (the new tasks' memory-on round 4 moved to stream A on 24 Nov)
for r in 1 2 3 4; do round "$V3" "v3-on-$r" --memory on --no-learn "${P[@]}"; done
mark b-done
say "stream B finished"
