"""Exit 0 when a round's batch has a valid run for every task (redo-able runs - API errors, missed sign-ins,
interrupted runs - do not count), else print how many are missing and exit 1.

  .venv/bin/python scripts/round_complete.py repeats-2026-11-23/off-2 tasks/amazon_goals_v4_gold.json
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from repeat_data import not_about_agent   # noqa: E402

batch, task_set = sys.argv[1], sys.argv[2]
extra = sys.argv[3:]                      # e.g. --split seen
tasks = json.loads((ROOT / task_set).read_text())['tasks']
if '--split' in extra:
    split = extra[extra.index('--split') + 1]
    tasks = [t for t in tasks if t.get('split', 'seen') == split]
if '--ids' in extra:
    ids = {item.strip() for item in extra[extra.index('--ids') + 1].split(',')}
    tasks = [t for t in tasks if t['id'] in ids]
path = ROOT / 'runs' / batch / 'summary.json'
done = set()
if path.exists():
    for row in json.loads(path.read_text())['tasks']:
        if row['attempts'] and not not_about_agent(row['attempts'][-1]):
            done.add(row['id'])
missing = [t['id'] for t in tasks if t['id'] not in done]
print(f'{batch}: {len(tasks) - len(missing)} of {len(tasks)} tasks have a valid run'
      + (f"; missing {', '.join(missing[:10])}{' ...' if len(missing) > 10 else ''}" if missing else ''))
sys.exit(1 if missing else 0)
