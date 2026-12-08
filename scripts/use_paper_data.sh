#!/bin/bash
# Put the paper's task memory and run summaries where the code reads them:
#   data/task_memory.sqlite3                 -> redesign_memory/tasks.sqlite3                     (memory on)
#   data/task_memory_without_heldout.sqlite3 -> redesign_memory/demo-memory-without-heldout.sqlite3 (demo launcher)
#   results/*                                -> runs/                (scripts/repeat_report.py and scripts/ab_test.py)
# Existing files are kept: nothing is overwritten.
cd "$(dirname "$0")/.." || exit 1
mkdir -p redesign_memory runs
cp -n data/task_memory.sqlite3 redesign_memory/tasks.sqlite3
cp -n data/task_memory_without_heldout.sqlite3 redesign_memory/demo-memory-without-heldout.sqlite3
cp -R -n results/repeats-2026-11-23 results/redesign-batch-* runs/ 2>/dev/null
echo "Task memory in redesign_memory/, run summaries in runs/."
echo "The site map is not included: build it with scripts/build_site_map.sh or copy site_map/ from the original project."
