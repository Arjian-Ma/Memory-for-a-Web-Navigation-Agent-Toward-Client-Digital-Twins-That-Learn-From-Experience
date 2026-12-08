"""Build site_map/site_map_no_heldout.sqlite3: the site map as it was before the v4 runs, plus every memory-off run of a
SEEN v4 task. Held-out runs are left out, so memory-on runs of held-out tasks can't find their routes in the site map.

  .venv/bin/python scripts/build_site_map_no_heldout.py
  SITE_MAP_DB=site_map/site_map_no_heldout.sqlite3 .venv/bin/python -m browser_agent.redesign run --memory on ...
"""
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
BACKUP = ROOT / 'backups' / 'site_map-before-v4-2026-11-20.sqlite3'
OUT = ROOT / 'site_map' / 'site_map_no_heldout.sqlite3'
TASKS = ROOT / 'tasks' / 'amazon_goals_v4_gold.json'
OFF_BATCHES = ['redesign-batch-2026-11-20_16-30-07-40179', 'redesign-batch-2026-11-20_20-42-39-86c89',
               'repeats-2026-11-23/off-2', 'repeats-2026-11-23/off-3', 'repeats-2026-11-23/off-4']


def trace_file(path: str) -> Path:
    p = Path(path)
    return p if p.exists() else ROOT / 'runs' / p.parent.name / p.name


def main():
    from browser_agent.sitemap.harvest import harvest_trace
    from browser_agent.sitemap.store import SiteMap
    split = {t['id']: t['split'] for t in json.loads(TASKS.read_text())['tasks']}
    with closing(sqlite3.connect(f'file:{BACKUP}?mode=ro', uri=True)) as src, closing(sqlite3.connect(OUT)) as dst:
        src.backup(dst)
    traces = []
    for batch in OFF_BATCHES:
        path = ROOT / 'runs' / batch / 'summary.json'
        if not path.exists():
            print(f'missing {batch}; skipped')
            continue
        for row in json.loads(path.read_text())['tasks']:
            if split.get(row['id']) == 'seen':
                traces += [a['trace_path'] for a in row['attempts'] if a.get('trace_path')]
    clicks = added = 0
    with SiteMap(OUT) as site:
        for path in traces:
            f = trace_file(path)
            if f.exists():
                clicks += harvest_trace(site, json.loads(f.read_text()))
                added += 1
        site.commit()
    print(f'{OUT}: backup of 20 Nov + {added} seen memory-off runs ({clicks} clicks); no held-out runs.')


if __name__ == '__main__':
    main()
