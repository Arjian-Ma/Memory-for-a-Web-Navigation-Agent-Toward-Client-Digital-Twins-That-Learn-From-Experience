"""Progress and results of the 4-runs-per-task evaluation (250 tasks, memory off vs memory on).

  .venv/bin/python scripts/repeat_report.py         # writes runs/repeats-2026-11-23/report.md and summary.json

Per group: pass rate over all runs (95% interval by bootstrapping tasks, since a task's runs are not independent),
passes per round, consistency (tasks passing 4/4 ... 0/4), and steps, tokens, model calls and time per run.
Unfinished rounds count as far as they got.
"""
import json
import random
import statistics as st
import sys
from collections import Counter

sys.path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parent))
from repeat_data import DIR, GROUPS, load, tokens   # noqa: E402

NAMES = {'off': 'Memory off', 'on': 'Memory on'}


def boot(values, n=2000, seed=7):
    rng = random.Random(seed)
    means = sorted(st.mean(rng.choices(values, k=len(values))) for _ in range(n))
    return means[int(0.025 * n)], means[int(0.975 * n) - 1]


def main():
    meta, runs, progress = load()
    lines = ['# 4 runs per task: memory off vs memory on (250 tasks)', '', '## Progress', '',
             '| Tasks | Condition | Round | Done | Status | Left out (API error / missed sign-in) |',
             '| --- | --- | --- | --- | --- | --- |']
    lines += [f'| {s} | {NAMES[c]} | {r} | {d} / {t} | {st_} | {x} |' for s, c, r, d, t, st_, x in progress]
    summary = {'progress': [dict(set=s, condition=c, round=r, done=d, total=t, status=st_, left_out=x)
                            for s, c, r, d, t, st_, x in progress], 'groups': {}}
    for key, title, keep in GROUPS:
        ids = [i for i, t in meta.items() if keep(t)]
        rows = {}
        for c in ('off', 'on'):
            per = {i: runs[c][i] for i in ids if runs[c].get(i)}
            atts = [a for v in per.values() for a in v]
            if not atts:
                continue
            rate = [st.mean(a['verdict'] == 'pass' for a in v) for v in per.values()]
            lo, hi = boot(rate)
            most = max(len(v) for v in per.values())
            full = [v for v in per.values() if len(v) == most]
            cons = Counter(sum(a['verdict'] == 'pass' for a in v) for v in full)
            steps = [a.get('decisions') or 0 for a in atts]
            calls = [(a.get('decision_model_calls') or 0) + (a.get('planning_model_calls') or 0) for a in atts]
            rows[c] = dict(tasks=len(per), runs=len(atts), pass_rate=st.mean(rate), ci=[lo, hi], runs_per_task=most,
                           consistency={k: cons.get(k, 0) for k in range(most, -1, -1)}, tasks_with_all_runs=len(full),
                           mean_steps=st.mean(steps), median_steps=st.median(steps), min_steps=min(steps), max_steps=max(steps),
                           mean_tokens=st.mean(tokens(a) for a in atts), median_tokens=st.median(tokens(a) for a in atts),
                           mean_calls=st.mean(calls), mean_seconds=st.mean(a.get('elapsed_seconds') or 0 for a in atts),
                           step_limit=sum(a.get('termination') == 'action_limit' for a in atts))
        if not rows:
            continue
        summary['groups'][key] = rows
        lines += ['', f'## {title}', '',
                  '| | Tasks | Runs | Pass rate (95% interval) | Tasks passing all · ... · none of their runs | Steps: mean · median · min–max | Mean tokens | Mean model calls | Mean seconds | Hit 40-step limit |',
                  '| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |']
        for c, r in rows.items():
            cons = ' · '.join(f'{k}/{r["runs_per_task"]}: {n}' for k, n in r['consistency'].items())
            lines.append(f"| {NAMES[c]} | {r['tasks']} | {r['runs']} | {r['pass_rate']:.0%} ({r['ci'][0]:.0%}–{r['ci'][1]:.0%}) | "
                         f"{cons} (of {r['tasks_with_all_runs']}) | {r['mean_steps']:.1f} · {r['median_steps']:g} · "
                         f"{r['min_steps']}–{r['max_steps']} | {r['mean_tokens'] / 1000:.0f}k | {r['mean_calls']:.1f} | "
                         f"{r['mean_seconds']:.0f} | {r['step_limit']} |")
    lines += ['', 'Pass rate = mean over tasks of each task\'s share of passing runs; intervals bootstrap the tasks. '
                  'Runs that stopped on an OpenAI server error or a missed Amazon sign-in are left out. '
                  'The A/B test (permutation tests) is in ab_test.md.']
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / 'report.md').write_text('\n'.join(lines) + '\n')
    (DIR / 'summary.json').write_text(json.dumps(summary, indent=1) + '\n')
    if '-q' not in sys.argv:
        print('\n'.join(lines))


if __name__ == '__main__':
    main()
