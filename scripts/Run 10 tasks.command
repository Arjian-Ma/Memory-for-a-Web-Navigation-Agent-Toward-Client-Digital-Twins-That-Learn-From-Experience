#!/bin/bash
# Double-click in Finder: tasks goal-001 to goal-010, memory on, up to 3 attempts and 40 decisions each.
exec "$(dirname "$0")/run_batch.sh" 1 10 --max-attempts 3 --max-actions 40
