#!/bin/bash
# Start the agent chat UI and open it in your browser. Press Ctrl+C here to stop it.
# Usage: scripts/run_chat.sh [--profile NAME] [--port N]
cd "$(dirname "$0")/.." || exit 1
PY=.venv/bin/python
[ -x "$PY" ] || { echo "Missing .venv - create it as described in README.md"; exit 1; }
"$PY" -m browser_agent.web.chat_server --open "$@"
