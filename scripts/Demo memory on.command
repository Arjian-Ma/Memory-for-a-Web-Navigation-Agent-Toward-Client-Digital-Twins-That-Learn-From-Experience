#!/bin/bash
# Double-click in Finder: the redesigned agent with memory ON for a screen recording.
# Chrome opens on Amazon at the top left in a fixed-size window and stays open; every task runs in it (change WINDOW_SIZE to fit your screen) and the chat page
# opens in your default browser: put it on the right, type the task there, and the agent works in Chrome on the left.
# The red marker glides to each control and pulses when it clicks. Ctrl+C stops it.
cd "$(dirname "$0")/.." || exit 1
WINDOW_SIZE=1100,860
# Memory exactly as in the evaluation: held-out tasks are hidden from task memory and the site map, so a held-out
# task (e.g. v4-190 luggage scale) is planned from similar tasks, as in the paper. A copy, so the results stay untouched.
export REDESIGN_MEMORY_DB=redesign_memory/demo-memory-without-heldout.sqlite3
export SITE_MAP_DB=site_map/site_map_no_heldout.sqlite3
pkill -f "browser_agent.redesign chat" 2>/dev/null
sleep 1
exec .venv/bin/python -m browser_agent.redesign chat --memory on --port 8791 --window-position 0,0 --window-size "$WINDOW_SIZE" --keep-browser --open
