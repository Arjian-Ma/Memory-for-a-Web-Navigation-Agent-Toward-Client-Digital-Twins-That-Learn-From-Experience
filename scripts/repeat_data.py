"""Where the runs of the 4-runs-per-task evaluation are, and how to read them (used by repeat_report.py and ab_test.py).

250 tasks: the 200 v4 tasks (100 seen, 100 held-out) and the 50 v3 tasks (all seen); memory off and memory on, rounds
1-4. Runs that stopped on an OpenAI server error or a missed Amazon sign-in say nothing about the agent and are left out.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / 'runs' / 'repeats-2026-11-23'
R = 'repeats-2026-11-23/'
TASK_FILES = {'v4': ROOT / 'tasks' / 'amazon_goals_v4_gold.json', 'v3': ROOT / 'tasks' / 'amazon_goals_v3_gold.json',
              'ebay': ROOT / 'tasks' / 'ebay_goals_gold.json'}
ROUNDS = {   # task set -> condition -> round -> batch folders under runs/ (a later folder overrides an earlier one per task)
    'v4': {'off': {1: ['redesign-batch-2026-11-20_16-30-07-40179', 'redesign-batch-2026-11-20_20-42-39-86c89'],
                   2: [R + 'off-2'], 3: [R + 'off-3'], 4: [R + 'off-4']},
           'on': {1: ['redesign-batch-2026-11-20_20-51-39-ce321', 'redesign-batch-2026-11-20_23-03-36-281f1'],
                  2: [R + 'on-2'], 3: [R + 'on-3'],
                  # on-4 ran with an empty task-memory copy (disk full on 24 Nov): it is the site-map-only ablation,
                  # not memory on. Round 4 is the rerun.
                  4: [R + 'on-4-retry-seen', R + 'on-4-retry-heldout', R + 'on-4-retry-heldout-a']}},
    'v3': {'off': {r: [R + f'v3-off-{r}'] for r in (1, 2, 3, 4)},
           'on': {r: [R + f'v3-on-{r}'] for r in (1, 2, 3, 4)}},
    'ebay': {'off': {r: [R + f'ebay-off-{r}'] for r in (1, 2, 3, 4)},
             'on': {r: [R + f'ebay-on-{r}'] for r in (1, 2, 3, 4)}},
}
GROUPS = [   # (key, title, filter on a task)
    ('all', 'All 250 Amazon tasks', lambda t: t['set'] != 'ebay'),
    ('seen', 'All seen tasks (150: 100 new seen + 50 original; memory on sees their task memory)',
     lambda t: t['set'] != 'ebay' and t['split'] == 'seen'),
    ('v4_seen', 'New tasks, seen (100)', lambda t: t['set'] == 'v4' and t['split'] == 'seen'),
    ('v4_heldout', 'New tasks, held-out (100)', lambda t: t['set'] == 'v4' and t['split'] == 'heldout'),
    ('v3', 'Original tasks (50, all seen)', lambda t: t['set'] == 'v3'),
    ('v4', 'New tasks, all (200)', lambda t: t['set'] == 'v4'),
    ('ebay', 'eBay transfer (50 tasks; memory on uses Amazon memory)', lambda t: t['set'] == 'ebay'),
]
API_ERROR = 'Model request failed'


def tasks() -> dict:
    out = {}
    for name, path in TASK_FILES.items():
        for t in json.loads(path.read_text())['tasks']:
            out[t['id']] = dict(t, set=name, split=t.get('split', 'seen'))
    return out


def _trace_error(attempt) -> str:
    text = attempt.get('error') or ''
    if not text and attempt.get('trace_path'):
        path = Path(attempt['trace_path'])
        path = path if path.exists() else ROOT / 'runs' / path.parent.name / path.name
        try:
            text = str(json.loads(path.read_text()).get('error') or '')
        except (OSError, ValueError):
            text = ''
    return text


def not_about_agent(attempt) -> bool:
    if attempt.get('termination') in ('sign_in_required', 'user_stopped'):
        return True
    text = _trace_error(attempt) if attempt.get('termination') == 'error' else ''
    return any(e in text for e in (API_ERROR, 'No space left', 'ProcessSingleton', 'profile is already in use'))


def load():
    """runs[condition][task] = list of attempts (one per round); progress = [(set, condition, round, done, total, status)]."""
    meta = tasks()
    runs = {'off': {}, 'on': {}}
    progress = []
    for name, conds in ROUNDS.items():
        total = sum(1 for t in meta.values() if t['set'] == name)
        for cond, rounds in conds.items():
            for rnd, folders in rounds.items():
                got, status = {}, []
                for folder in folders:
                    path = ROOT / 'runs' / folder / 'summary.json'
                    if not path.exists():
                        continue
                    data = json.loads(path.read_text())
                    status.append(data.get('status') or '?')
                    for row in data['tasks']:
                        if row['attempts']:
                            got[row['id']] = row['attempts'][-1]
                kept = {i: a for i, a in got.items() if not not_about_agent(a)}
                for i, a in kept.items():
                    runs[cond].setdefault(i, []).append(a)
                progress.append((name, cond, rnd, len(got), total, ', '.join(status) or 'not started', len(got) - len(kept)))
    return meta, runs, progress


def tokens(a) -> int:
    t = a.get('tokens')
    return (t.get('total_tokens') if isinstance(t, dict) else t) or 0
