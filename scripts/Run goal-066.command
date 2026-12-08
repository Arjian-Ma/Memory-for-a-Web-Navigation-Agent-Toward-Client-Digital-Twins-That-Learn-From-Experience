#!/bin/bash
# Double-click in Finder to run goal-066 (USB-C cables price filter), up to 3 attempts, 40 decisions each.
exec "$(dirname "$0")/run_task.sh" goal-066 --max-attempts 3 --max-actions 40
