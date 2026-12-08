#!/bin/bash
# Transfer test on eBay (profile "ebay", no sign-in needed): 50 eBay tasks, 4 runs with memory off and 4 with memory
# on, alternating rounds (off-1, on-1, off-2, ...). Memory on reads the Amazon task memory as guidance only: no replay
# of Amazon clicks, no Amazon site map, and nothing is saved. Runs alongside the Amazon streams.
# Start it in its own Terminal window and leave it open:  scripts/run_ebay.sh
# Re-running it continues where it stopped. Progress: runs/repeats-2026-11-23/report.md (section "eBay") and log-E.txt
STREAM=E
source "$(dirname "$0")/repeat_lib.sh"
SET=tasks/ebay_goals_gold.json
P=(--site ebay --profile ebay)

for r in 1 2 3 4; do
  round "$SET" "ebay-off-$r" --memory off --no-learn "${P[@]}"
  round "$SET" "ebay-on-$r" --memory on --no-learn "${P[@]}"
done
mark ebay-done
say "eBay transfer test finished"
