"""Paired A/B test: A = memory off, B = memory on, every task run in both (up to 4 runs each).

  .venv/bin/python scripts/ab_test.py        # writes runs/repeats-2026-11-23/ab_test.md and ab_test.json

Primary questions (fixed in advance), per task:
  1. accuracy = share of the task's runs that pass                        -> does memory on raise it?
  2. steps    = mean steps over the task's runs (runs that hit the limit count as 40) -> does memory on lower it?
Test: two-sided paired sign-flip permutation test on per-task differences (20,000 permutations); 95% intervals by
bootstrapping tasks; Holm correction over the two primary tests in each group. Secondary: steps on tasks both
conditions passed at least once (mean over passing runs).
"""
import json
import random
import statistics as st
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from repeat_data import DIR, GROUPS, load   # noqa: E402


def permutation_p(diffs, n=20000, seed=11):
    observed = abs(st.mean(diffs))
    rng = random.Random(seed)
    hits = sum(abs(sum(d if rng.random() < 0.5 else -d for d in diffs)) / len(diffs) >= observed - 1e-12 for _ in range(n))
    return (hits + 1) / (n + 1)


def bootstrap(diffs, n=5000, seed=3):
    rng = random.Random(seed)
    means = sorted(st.mean(rng.choices(diffs, k=len(diffs))) for _ in range(n))
    return means[int(0.025 * n)], means[int(0.975 * n) - 1]


def holm(ps):
    order = sorted(range(len(ps)), key=lambda i: ps[i])
    adjusted, running = [0.0] * len(ps), 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (len(ps) - rank) * ps[i]))
        adjusted[i] = running
    return adjusted


def fmt_p(p):
    return '< 0.001' if p < 0.001 else f'{p:.3f}'


def main():
    meta, runs, _ = load()
    off, on = runs['off'], runs['on']
    lines = ['# A/B test: memory off (A) vs memory on (B), paired by task', '']
    result = {}
    for key, title, keep in GROUPS:
        ids = [i for i, t in meta.items() if keep(t) and off.get(i) and on.get(i)]
        if not ids:
            continue
        acc = {i: (st.mean(a['verdict'] == 'pass' for a in off[i]), st.mean(a['verdict'] == 'pass' for a in on[i])) for i in ids}
        steps = {i: (st.mean(a.get('decisions') or 0 for a in off[i]), st.mean(a.get('decisions') or 0 for a in on[i])) for i in ids}
        d_acc = [b - a for a, b in acc.values()]
        d_steps = [b - a for a, b in steps.values()]
        p_acc, p_steps = permutation_p(d_acc), permutation_p(d_steps)
        h_acc, h_steps = holm([p_acc, p_steps])
        both = [i for i in ids if any(a['verdict'] == 'pass' for a in off[i]) and any(a['verdict'] == 'pass' for a in on[i])]
        pairs = [(st.mean(a.get('decisions') or 0 for a in off[i] if a['verdict'] == 'pass'),
                  st.mean(a.get('decisions') or 0 for a in on[i] if a['verdict'] == 'pass')) for i in both]
        d_pass = [b - a for a, b in pairs]
        runs_n = (sum(len(off[i]) for i in ids), sum(len(on[i]) for i in ids))
        r = {'tasks': len(ids), 'runs_off': runs_n[0], 'runs_on': runs_n[1],
             'accuracy': {'A': st.mean(a for a, _ in acc.values()), 'B': st.mean(b for _, b in acc.values()),
                          'diff': st.mean(d_acc), 'ci': bootstrap(d_acc), 'p': p_acc, 'p_holm': h_acc,
                          'better': sum(d > 0 for d in d_acc), 'worse': sum(d < 0 for d in d_acc)},
             'steps': {'A': st.mean(a for a, _ in steps.values()), 'B': st.mean(b for _, b in steps.values()),
                       'diff': st.mean(d_steps), 'ci': bootstrap(d_steps), 'p': p_steps, 'p_holm': h_steps,
                       'fewer': sum(d < 0 for d in d_steps), 'more': sum(d > 0 for d in d_steps)},
             'steps_when_both_pass': ({'tasks': len(both), 'A': st.mean(a for a, _ in pairs), 'B': st.mean(b for _, b in pairs),
                                       'diff': st.mean(d_pass), 'ci': bootstrap(d_pass), 'p': permutation_p(d_pass)} if both else None)}
        result[key] = r
        a, s, w = r['accuracy'], r['steps'], r['steps_when_both_pass']
        lines += [f'## {title} ({len(ids)} tasks; {runs_n[0]} runs A, {runs_n[1]} runs B)', '',
                  '| Question | A: memory off | B: memory on | Change (95% interval) | p | p (Holm) | Tasks better / worse |',
                  '| --- | --- | --- | --- | --- | --- | --- |',
                  f"| Accuracy (share of runs passing) | {a['A']:.1%} | {a['B']:.1%} | {a['diff']:+.1%} ({a['ci'][0]:+.1%} to {a['ci'][1]:+.1%}) | "
                  f"{fmt_p(a['p'])} | {fmt_p(a['p_holm'])} | {a['better']} / {a['worse']} |",
                  f"| Average steps per run | {s['A']:.1f} | {s['B']:.1f} | {s['diff']:+.1f} ({s['ci'][0]:+.1f} to {s['ci'][1]:+.1f}) | "
                  f"{fmt_p(s['p'])} | {fmt_p(s['p_holm'])} | {s['fewer']} / {s['more']} |"]
        if w:
            lines += ['', f"Secondary: on the {w['tasks']} tasks both conditions passed at least once, passing runs took "
                          f"{w['A']:.1f} steps with memory off and {w['B']:.1f} with memory on ({w['diff']:+.1f}, 95% interval "
                          f"{w['ci'][0]:+.1f} to {w['ci'][1]:+.1f}; p {fmt_p(w['p'])})."]
        lines.append('')
    lines += ['Per task: accuracy = share of its runs passing; steps = mean over its runs (runs that hit the 40-step limit count '
              'as 40). Test: two-sided paired sign-flip permutation test on per-task differences; intervals bootstrap tasks; '
              'Holm correction over the two primary questions in each group. Runs stopped by an OpenAI server error or a '
              'missed Amazon sign-in are left out.']
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / 'ab_test.md').write_text('\n'.join(lines) + '\n')
    (DIR / 'ab_test.json').write_text(json.dumps(result, indent=1) + '\n')
    print('\n'.join(lines))


if __name__ == '__main__':
    main()
