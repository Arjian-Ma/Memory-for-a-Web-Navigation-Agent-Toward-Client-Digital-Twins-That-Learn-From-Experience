#!/bin/bash
# Waits for the memory-off run on the v4 tasks to finish, reruns the 5 runs that hit OpenAI server errors (saved into
# memory like the rest), then runs memory on for the 100 seen tasks with memory frozen.
cd "$(dirname "$0")/.." || exit 1
PY=.venv/bin/python
SET=tasks/amazon_goals_v4_gold.json
while pgrep -f "browser_agent.redesign run --memory off" >/dev/null; do
  echo "$(date +%H:%M) memory-off run still going; checking again in 1 minute..."; sleep 60
done
echo "Rerunning the 5 runs that stopped on HTTP 500 (memory off, saved)..."
"$PY" -m browser_agent.redesign run --memory off --learn --max-actions 40 --task-set "$SET" \
      --ids v4-177,v4-178,v4-181,v4-182,v4-185
echo; echo "Memory on, 100 seen tasks, memory frozen..."
"$PY" -m browser_agent.redesign run --memory on --no-learn --max-actions 40 --task-set "$SET" --split seen
echo; read -n 1 -s -r -p "Done. Press any key to close."
