#!/bin/bash
# Double-click in Finder: the redesigned agent with memory OFF for a screen recording.
# Chrome opens on Amazon at the top left in a fixed-size window and stays open; every task runs in it (change WINDOW_SIZE to fit your screen) and the chat page
# opens in your default browser: put it on the right, type the task there, and the agent works in Chrome on the left.
# The red marker glides to each control and pulses when it clicks. Ctrl+C stops it.
cd "$(dirname "$0")/.." || exit 1
WINDOW_SIZE=1100,860
pkill -f "browser_agent.redesign chat" 2>/dev/null
sleep 1
exec .venv/bin/python -m browser_agent.redesign chat --memory off --port 8790 --window-position 0,0 --window-size "$WINDOW_SIZE" --keep-browser --open
