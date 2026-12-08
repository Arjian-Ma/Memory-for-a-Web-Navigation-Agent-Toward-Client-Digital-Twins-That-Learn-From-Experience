"""Combined table for Experiment A: one row per task and condition, from runs/expA-<stage>-<date>/<task>/results.jsonl.

  .venv/bin/python scripts/experiment_a_report.py runs/expA-screen-2026-11-20
"""
import json
import math
import sqlite3
import statistics
import sys
from pathlib import Path

NAMES = {'on': 'memory on', 'off': 'memory off', 'old': 'old agent, memory off'}


def wilson(k, n, z=1.96):
    if not n:
        return 0.0, 0.0
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def route_len(folder: Path, task_id: str):
    db = folder / 'memory.sqlite3'
    if not db.exists():
        return None
    con = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
    try:
        row = con.execute('SELECT MIN(route_len) FROM successes WHERE task_id=? AND retired=0', (task_id,)).fetchone()
    finally:
        con.close()
    return row[0] if row else None


def med(xs):
    return statistics.median(xs) if xs else None


def fmt(x):
    return '-' if x is None else (f'{x:g}' if isinstance(x, (int, float)) else str(x))


def rows_for(folder: Path):
    path = folder / 'results.jsonl'
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()] if path.exists() else []


def table(root: Path) -> dict:
    out = []
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        rows = rows_for(folder)
        if not rows:
            continue
        task = rows[0]['task_id']
        route = route_len(folder, task)
        for cond in ('on', 'off', 'old'):
            rs = [r for r in rows if r['condition'] == cond and r.get('verdict') in ('pass', 'fail')]
            if not rs:
                continue
            passes = [r for r in rs if r['verdict'] == 'pass']
            steps = [r.get('decisions') or 0 for r in rs]
            pass_steps = [r.get('decisions') or 0 for r in passes]
            lo, hi = wilson(len(passes), len(rs))
            out.append({'task': task, 'goal': rows[0]['goal'], 'condition': cond, 'runs': len(rs), 'passes': len(passes),
                        'pass_rate': len(passes) / len(rs), 'ci': [lo, hi], 'route': route,
                        'median_steps': med(steps), 'median_steps_pass': med(pass_steps), 'steps': steps,
                        'pass_steps': pass_steps, 'passed': [r['verdict'] == 'pass' for r in rs], 'median_seconds': med([r.get('seconds') or 0 for r in rs]),
                        'median_tokens': med([r.get('tokens') or 0 for r in rs]),
                        'median_model_calls': med([(r.get('decision_model_calls') or 0) + (r.get('planning_model_calls') or 0)
                                                   + (r.get('check_model_calls') or 0) for r in rs])})
    return {'rows': out}


def keep(row) -> bool:
    """Screening rule from the plan: pass rate 10-80%, or median steps on passes at least twice the stored route."""
    slow = row['route'] and row['median_steps_pass'] is not None and row['median_steps_pass'] >= 2 * row['route']
    return 0.1 <= row['pass_rate'] <= 0.8 or bool(slow)


def report(root: Path, data: dict) -> str:
    lines = [f'# Experiment A: {root.name}', '',
             '| Task | Condition | Pass | 95% interval | Stored route | Median steps (all) | Median steps (passes) | Steps per run | Median s | Median tokens | Keep? |',
             '| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |']
    for r in data['rows']:
        mark = ('yes' if keep(r) else 'no') if r['condition'] != 'on' else ''
        steps = ' '.join(f"{s}{'*' if ok else ''}" for s, ok in zip(r['steps'], r['passed']))
        lines.append(f"| {r['task']} | {NAMES[r['condition']]} | {r['passes']}/{r['runs']} ({r['pass_rate']:.0%}) | "
                     f"{r['ci'][0]:.0%}-{r['ci'][1]:.0%} | {fmt(r['route'])} | {fmt(r['median_steps'])} | "
                     f"{fmt(r['median_steps_pass'])} | {steps} | {fmt(r['median_seconds'] and round(r['median_seconds']))} | "
                     f"{fmt(r['median_tokens'] and round(r['median_tokens']))} | {mark} |")
    lines += ['', 'Steps per run: * marks a passing run. Keep? applies the screening rule: memory-off pass rate 10-80%, '
              'or median steps on passing runs at least twice the stored route.']
    pairs = {}
    for r in data['rows']:
        pairs.setdefault(r['task'], {})[r['condition']] = r
    gains = [(t, p['on'], p['off']) for t, p in pairs.items() if 'on' in p and 'off' in p]
    if gains:
        lines += ['', '## Memory on vs memory off', '', '| Task | Pass rate on / off | Gain (points) | Median steps on passes on / off | Steps saved |',
                  '| --- | --- | --- | --- | --- |']
        for t, on, off in gains:
            saved = (f"{off['median_steps_pass'] / on['median_steps_pass']:.1f}x" if on['median_steps_pass'] and off['median_steps_pass'] else '-')
            lines.append(f"| {t} | {on['pass_rate']:.0%} / {off['pass_rate']:.0%} | {100 * (on['pass_rate'] - off['pass_rate']):+.0f} | "
                         f"{fmt(on['median_steps_pass'])} / {fmt(off['median_steps_pass'])} | {saved} |")
    return '\n'.join(lines) + '\n'


def main(argv):
    root = Path(argv[1]) if len(argv) > 1 else sorted(Path('runs').glob('expA-*'))[-1]
    data = table(root)
    (root / 'summary.json').write_text(json.dumps(data, indent=1, ensure_ascii=False) + '\n')
    (root / 'report.md').write_text(report(root, data))
    print(f'{root}/report.md: {len(data["rows"])} rows')


if __name__ == '__main__':
    main(sys.argv)
