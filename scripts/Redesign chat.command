#!/bin/bash
# Double-click in Finder: chat UI with the redesigned agent (memory on), on port 8771.
cd "$(dirname "$0")/.." || exit 1
exec .venv/bin/python -m browser_agent.redesign chat --memory on --port 8771 --open
