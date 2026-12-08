#!/bin/bash
# Memory on, seeded with the memory-off baseline, on the 9 tasks memory off never solved.
#  1. Reflect on every memory-off attempt (gold-page verdicts; resumable: reruns skip finished ones).
#  2. Run memory on for tasks/memory_off_failures.json, starting from those reflections plus the
#     memory-off action and outcome databases (runs/memory_seed/off_baseline).
cd "$(dirname "$0")/.." || exit 1
PY=.venv/bin/python
SEED=runs/memory_seed/off_baseline
OFF_SUMMARY=runs/batch-2026-11-05_16-55-24-51f04/summary.json
[ -x "$PY" ] || { echo "Missing .venv - create it as described in README.md"; exit 1; }
echo "Step 1/3: reflecting on the memory-off attempts (about one model call each)..."
"$PY" -m browser_agent.memory.build_reflections --output "$SEED/reflections.jsonl" --summary "$OFF_SUMMARY" \
  --task-set tasks/amazon_goals_v3_gold.json --gold-verdicts || echo "Some reflections could not be generated; continuing with the ones that were saved."
if [ ! -f "$SEED/learned_guidance.md" ]; then
  echo "Step 2/3: distilling learned guidance from the reflections..."
  "$PY" -m browser_agent.memory.guidance build --memory "$SEED/reflections.jsonl" --directory "$SEED" || exit 1
else
  echo "Step 2/3: learned guidance already built ($SEED/learned_guidance.md)."
fi
echo "Step 3/3: running memory on with the seeded memory and learned guidance..."
"$PY" -m browser_agent.experiments.memory_experiment run --task-set tasks/memory_off_failures.json --conditions on \
  --seed-memory "$SEED/reflections.jsonl" --seed-databases "$SEED" --learned-guidance "$@"
STATUS=$?
echo; echo "Finished with exit code $STATUS. The report is in the newest runs/experiments/memory-* folder."
exit $STATUS
