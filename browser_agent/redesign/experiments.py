"""Repeated-run experiments for the redesigned agent.

  same        one task that memory already holds a pass of, run N times with memory on and N times without
  paraphrase  the same task in N different wordings (same final page): does the filter still find the stored pass?
  similar     N new tasks similar to one stored task: can the similar-task planner reuse its route?

Every experiment works on its own frozen copy of the task memory (memory.sqlite3 in the experiment folder), so all
runs see the same memory and the main memory is never changed; --learn lets the copy learn from each run instead.
Memory-on and memory-off runs are interleaved so that time of day and Amazon changes hit both alike.
Results: results.jsonl (one line per run), summary.json and report.md, rewritten after every run. Interrupted
experiments continue with --resume FOLDER.
"""
from __future__ import annotations

import json
import math
import sqlite3
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path

from browser_agent.paths import ROOT
from browser_agent.redesign.stores import DEFAULT_PATH, TaskMemory, scrub

TASK_SETS = (ROOT / 'tasks' / 'amazon_goals_v3_gold.json', ROOT / 'tasks' / 'amazon_goals_v4_gold.json')
EXPERIMENT_TASKS = ROOT / 'tasks' / 'redesign_experiments'


# ---------------------------------------------------------------- which runs
def base_task(task_id: str, task_set=TASK_SETS) -> dict:
    """The task with this id from the v3 or v4 task set (or from the given file)."""
    tasks = {}
    for path in ([task_set] if isinstance(task_set, (str, Path)) else task_set):
        if Path(path).exists():
            tasks.update({t['id']: t for t in json.loads(Path(path).read_text())['tasks']})
    if task_id not in tasks:
        raise SystemExit(f'Unknown task {task_id} (looked in {", ".join(Path(p).name for p in ([task_set] if isinstance(task_set, (str, Path)) else task_set))})')
    return tasks[task_id]


CONDITIONS = {'on': 'memory on', 'off': 'memory off', 'old': 'old agent, memory off'}


def interleave(tasks: list, conditions: list, runs_off: int | None = None) -> list:
    """One run per task and condition, alternating conditions: task 1 on, task 1 off, task 2 on, ...
    With runs_off, the memory-off conditions (off, old) stop after that many tasks."""
    runs = []
    for n, task in enumerate(tasks, 1):
        for condition in conditions:
            if condition != 'on' and runs_off is not None and n > runs_off:
                continue
            runs.append({'run': f'{n:03d}-{condition}', 'n': n, 'condition': condition, 'task': task})
    return runs


def same_runs(task_id: str, runs: int, conditions: list, runs_off: int | None = None) -> list:
    task = base_task(task_id)
    return interleave([dict(task) for _ in range(runs)], conditions, runs_off)


def run_old_agent(goal, *, task_id, category, memory, max_actions, profile, store=None) -> dict:
    """Last week's agent (browser_agent/agents/amazon_agent.py) with memory off, unchanged: its own prompt, guards and
    per-step progress reviewer. It needs the local action-memory server, which is started if it is down."""
    from browser_agent.agents.amazon_agent import run
    from browser_agent.web.chat_server import ensure_memory_servers
    ensure_memory_servers()
    result = run(goal, max_actions, profile, task_id, [], 0, action_memory_enabled=False)
    actions = result.get('actions') or []
    decision_usage = [a.get('usage') or {} for a in actions] + [att.get('usage') or {} for a in actions
                                                                for att in (a.get('decision_attempts') or [])[:-1]]
    tokens = sum(u.get('total_tokens') or 0 for u in decision_usage) + \
        ((result.get('action_progress_review_usage') or {}).get('total_tokens') or 0)
    result['usage'] = {'total_tokens': tokens}
    result['decision_model_calls'] = sum(len(a.get('decision_attempts') or []) or 1 for a in actions)
    result['review_model_calls'] = result.get('action_progress_review_calls') or 0
    return result


def paraphrase_tasks(path: Path, limit: int | None = None) -> list:
    data = json.loads(Path(path).read_text())
    base = base_task(data['base'])
    tasks = [{**base, 'id': f"{data['base']}-p{p['n']:02d}", 'goal': p['goal'], 'group': p.get('group', ''),
              'base_goal': base['goal']} for p in data['paraphrases']]
    return tasks[:limit] if limit else tasks


def similar_tasks(path: Path, limit: int | None = None) -> list:
    data = json.loads(Path(path).read_text())
    tasks = [{**t, 'base': data['base']} for t in data['tasks']]
    return tasks[:limit] if limit else tasks


# ---------------------------------------------------------------- statistics
def wilson(passes: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson interval for a pass rate."""
    if n == 0:
        return (0.0, 0.0)
    p = passes / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return (round(max(0.0, centre - half), 3), round(min(1.0, centre + half), 3))


def _mean(values) -> float | None:
    values = [v for v in values if isinstance(v, (int, float))]
    return round(sum(values) / len(values), 2) if values else None


def summarize(rows: list, kind: str) -> dict:
    out = {'kind': kind, 'runs': len(rows), 'conditions': {}}
    for condition in sorted({r['condition'] for r in rows}):
        part = [r for r in rows if r['condition'] == condition]
        passes = sum(r['verdict'] == 'pass' for r in part)
        stats = {'runs': len(part), 'passes': passes, 'pass_rate': round(passes / len(part), 3) if part else None,
                 'pass_rate_95ci': wilson(passes, len(part)),
                 'mean_decisions': _mean(r.get('decisions') for r in part),
                 'mean_model_calls': _mean((r.get('decision_model_calls') or 0) + (r.get('planning_model_calls') or 0)
                                           + (r.get('review_model_calls') or 0) + (r.get('check_model_calls') or 0) for r in part),
                 'runs_with_rejected_done': sum(1 for r in part if r.get('done_rejections')),
                 'mean_tokens': _mean(r.get('tokens') for r in part),
                 'mean_seconds': _mean(r.get('seconds') for r in part),
                 'terminations': _count(r.get('termination') for r in part)}
        if condition == 'on':
            stats.update({'scenarios': _count(r.get('scenario') for r in part),
                          'pass_rate_by_scenario': {s: f"{sum(r['verdict'] == 'pass' for r in part if r.get('scenario') == s)}"
                                                       f"/{sum(1 for r in part if r.get('scenario') == s)}"
                                                    for s in sorted({str(r.get('scenario')) for r in part})},
                          'mean_replayed_steps': _mean(r.get('replayed') for r in part),
                          'runs_where_a_replayed_route_broke': sum(1 for r in part if r.get('broken_at')),
                          'runs_that_left_the_plan': sum(1 for r in part if r.get('left_at_step')),
                          'runs_with_replans': sum(1 for r in part if (r.get('replans') or 0) + (r.get('auto_replans') or 0))})
        groups = sorted({r.get('group') for r in part if r.get('group')})
        if groups:
            stats['pass_rate_by_group'] = {g: f"{sum(r['verdict'] == 'pass' for r in part if r.get('group') == g)}"
                                              f"/{sum(1 for r in part if r.get('group') == g)}" for g in groups}
        out['conditions'][condition] = stats
    return out


def _count(values) -> dict:
    counts = {}
    for v in values:
        counts[str(v)] = counts.get(str(v), 0) + 1
    return counts


def report(summary: dict, rows: list, title: str) -> str:
    lines = [f'# {title}', '', f"{summary['runs']} runs. Pass rates with 95% Wilson intervals.", '',
             '| Condition | Runs | Passed | Pass rate (95% CI) | Mean steps | Mean model calls | Mean tokens | Mean seconds |',
             '| --- | --- | --- | --- | --- | --- | --- | --- |']
    for condition, s in summary['conditions'].items():
        low, high = s['pass_rate_95ci']
        lines.append(f"| {CONDITIONS.get(condition, condition)} | {s['runs']} | {s['passes']} | {s['pass_rate']:.0%} ({low:.0%}–{high:.0%}) | "
                     f"{s['mean_decisions']} | {s['mean_model_calls']} | {s['mean_tokens']} | {s['mean_seconds']} |")
    on = summary['conditions'].get('on')
    if on:
        lines += ['', '**Memory on:** scenarios ' + ', '.join(f'{k} {v}' for k, v in on['scenarios'].items()) +
                  '; pass rate by scenario ' + ', '.join(f'{k} {v}' for k, v in on['pass_rate_by_scenario'].items()) +
                  f"; mean replayed steps {on['mean_replayed_steps']}; replayed route broke in {on['runs_where_a_replayed_route_broke']} runs; "
                  f"left the plan in {on['runs_that_left_the_plan']}; re-planned in {on['runs_with_replans']}."]
    for condition, s in summary['conditions'].items():
        if s.get('pass_rate_by_group'):
            lines += ['', f'**Memory {condition} by group:** ' + ', '.join(f'{k} {v}' for k, v in s['pass_rate_by_group'].items())]
    failed = [r for r in rows if r['verdict'] != 'pass']
    if failed:
        lines += ['', '## Failed runs', '', '| Run | Condition | Scenario | Task | Reason |', '| --- | --- | --- | --- | --- |']
        for r in failed:
            lines.append(f"| {r['run']} | {r['condition']} | {r.get('scenario') or ''} | {r['goal'][:70]} | {(r.get('reason') or '')[:110]} |")
    return '\n'.join(lines) + '\n'


# ---------------------------------------------------------------- running
def snapshot(source: Path, target: Path) -> None:
    """A consistent copy of the task memory (SQLite backup API)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(f'file:{source}?mode=ro', uri=True)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)


def _row(spec: dict, result: dict, judgment: dict) -> dict:
    plan = result.get('plan') or {}
    progress = result.get('plan_progress') or {}
    info = result.get('filter') or {}
    task = spec['task']
    labels = [c.get('label') for c in info.get('candidates') or []]
    base_goal = task.get('base_goal')
    base_label = next((c.get('label') for c in info.get('candidates') or [] if base_goal and c.get('goal') == base_goal), None)
    return {'run': spec['run'], 'n': spec['n'], 'condition': spec['condition'], 'task_id': task['id'],
            'group': task.get('group'), 'goal': task['goal'], 'verdict': judgment.get('verdict'),
            'reason': scrub(judgment.get('reason'), 300), 'termination': result.get('termination'),
            'error': scrub(result.get('error'), 200) if result.get('error') else None,
            'scenario': plan.get('scenario'), 'plan_mode': plan.get('mode'), 'plan_steps': len(plan.get('steps') or []),
            'candidate_labels': labels, 'base_task_label': base_label,
            'decisions': result.get('decisions'), 'decision_model_calls': result.get('decision_model_calls'),
            'review_model_calls': result.get('review_model_calls'), 'check_model_calls': result.get('check_model_calls'),
            'done_rejections': result.get('done_rejections'),
            'planning_model_calls': result.get('planning_model_calls'), 'tokens': (result.get('usage') or {}).get('total_tokens'),
            'replayed': progress.get('replayed'), 'replans': progress.get('replans'), 'auto_replans': progress.get('auto_replans'),
            'broken_at': progress.get('broken_at'), 'left_at_step': progress.get('left_at_step'),
            'seconds': result.get('elapsed_seconds'), 'trace_path': result.get('trace_path')}


def judge_run(result: dict, task: dict, profile: str) -> dict:
    from browser_agent.evaluation.amazon_judge import binary_verdict, judge
    if result.get('termination') != 'agent_done':
        return {'verdict': 'fail', 'reason': f"The agent did not finish ({result.get('termination')})."}
    judgment = binary_verdict(judge(Path(result['trace_path']), task, profile))
    if judgment.get('judge_execution_error'):
        return {'verdict': 'judge_error', 'reason': judgment['judge_execution_error']}
    return judgment


def run_experiment(kind: str, runs: list, folder: Path, *, profile: str = 'pilot-new-account', max_actions: int = 40,
                   max_actions_off: int | None = None, learn: bool = False, pause: float = 3.0, title: str = '', memory_source: Path | None = None,
                   runner=None, judge=None, log=print) -> dict:
    """Run every spec not yet in results.jsonl; return the summary. runner/judge are replaced in tests."""
    from browser_agent.redesign.agent import run_task
    runners = runner if isinstance(runner, dict) else {'on': runner or run_task, 'off': runner or run_task,
                                                       'old': runner or run_old_agent}
    judge = judge or judge_run
    folder.mkdir(parents=True, exist_ok=True)
    memory_path = folder / 'memory.sqlite3'
    if not memory_path.exists():
        heldout = {s['task']['id'] for s in runs if s['task'].get('split') == 'heldout'}
        if heldout:     # a held-out test: the copy holds no held-out task (their runs stay in the main memory)
            from browser_agent.redesign.stores import copy_without, heldout_ids
            removed = copy_without(Path(memory_source or DEFAULT_PATH), memory_path, heldout_ids() | heldout)
            log(f'Held-out tasks: removed {removed} from this memory copy.')
        else:
            snapshot(Path(memory_source or DEFAULT_PATH), memory_path)
    store = TaskMemory(memory_path)
    meta = folder / 'experiment.json'
    info = json.loads(meta.read_text()) if meta.exists() else {
        'kind': kind, 'started_at': datetime.now().astimezone().isoformat(timespec='seconds'),
        'memory_snapshot_of': str(memory_source or DEFAULT_PATH),
        'tasks': [{k: s['task'].get(k) for k in ('id', 'goal', 'group')} for s in runs if s['condition'] == runs[0]['condition']]}
    by_condition = {}
    for s in runs:
        by_condition[s['condition']] = by_condition.get(s['condition'], 0) + 1
    if meta.exists():
        info.setdefault('resumed_at', []).append(datetime.now().astimezone().isoformat(timespec='seconds'))
    info.update({'title': title, 'profile': profile, 'max_actions': max_actions, 'max_actions_memory_off': max_actions_off or max_actions,
                 'learn': learn, 'runs': len(runs), 'runs_by_condition': by_condition})
    meta.write_text(json.dumps(info, indent=1, ensure_ascii=False) + '\n')
    results_path = folder / 'results.jsonl'
    rows = [json.loads(l) for l in results_path.read_text().splitlines() if l.strip()] if results_path.exists() else []
    done = {r['run'] for r in rows}
    todo = [s for s in runs if s['run'] not in done]
    log(f'{kind}: {len(done)} of {len(runs)} runs done; {len(todo)} to go. Folder: {folder}')

    def save():
        summary = summarize(rows, kind)
        (folder / 'summary.json').write_text(json.dumps(summary, indent=1, ensure_ascii=False) + '\n')
        (folder / 'report.md').write_text(report(summary, rows, title or kind))
        return summary
    summary = save()
    try:
        for i, spec in enumerate(todo, 1):
            task, memory = spec['task'], spec['condition'] == 'on'
            log(f"\n[{len(done) + i}/{len(runs)}] {spec['run']} {CONDITIONS.get(spec['condition'], spec['condition'])}: {task['goal']}")
            limit = max_actions if memory else (max_actions_off or max_actions)
            result = runners[spec['condition']](task['goal'], task_id=task['id'], category=task.get('category', ''), memory=memory,
                            max_actions=limit, profile=profile, store=store)
            if result.get('termination') == 'user_stopped':
                log('Stopped by the user; this run is not counted.')
                break
            judgment = judge(result, task, profile)
            if judgment.get('verdict') == 'judge_error':
                log(f"Judge error ({judgment.get('reason')}); this run is not counted. Stopping.")
                break
            if learn and memory:
                from browser_agent.redesign.learn import learn as learn_run
                learn_run(result, task, judgment, store, harvest=False)
            row = _row(spec, result, judgment)
            rows.append(row)
            with results_path.open('a', encoding='utf-8') as f:
                f.write(json.dumps(row, ensure_ascii=False) + '\n')
            summary = save()
            s = summary['conditions'][spec['condition']]
            log(f"-> {row['verdict']} ({row.get('scenario') or 'no memory'}, {row['decisions']} steps, {row['seconds']} s). "
                f"Memory {spec['condition']} so far: {s['passes']}/{s['runs']}")
            if pause and i < len(todo):
                time.sleep(pause)
    except KeyboardInterrupt:
        log('\nInterrupted; finished runs are kept. Continue with --resume ' + str(folder))
    summary = save()
    log('\n' + (folder / 'report.md').read_text())
    return summary


def plan_only(kind: str, runs: list, folder: Path, memory_source: Path | None = None, log=print) -> list:
    """No browser: the filter agent and planner for every memory-on run (model calls only). Shows the scenario each
    task gets before spending hours in the browser."""
    from browser_agent.agents.agent import load_env
    from browser_agent.redesign.agent import build_plan, site_routes
    load_env()
    folder.mkdir(parents=True, exist_ok=True)
    memory_path = folder / 'memory.sqlite3'
    if not memory_path.exists():
        heldout = {s['task']['id'] for s in runs if s['task'].get('split') == 'heldout'}
        if heldout:     # a held-out test: the copy holds no held-out task (their runs stay in the main memory)
            from browser_agent.redesign.stores import copy_without, heldout_ids
            removed = copy_without(Path(memory_source or DEFAULT_PATH), memory_path, heldout_ids() | heldout)
            log(f'Held-out tasks: removed {removed} from this memory copy.')
        else:
            snapshot(Path(memory_source or DEFAULT_PATH), memory_path)
    store, site = TaskMemory(memory_path), site_routes()
    out, seen = [], set()
    for spec in runs:
        task = spec['task']
        if task['goal'] in seen:
            continue
        seen.add(task['goal'])
        info, plan = build_plan(task['goal'], category=task.get('category', ''), store=store, site=site)
        base_goal = task.get('base_goal')
        row = {'task_id': task['id'], 'group': task.get('group'), 'goal': task['goal'], 'scenario': plan.get('scenario'),
               'mode': plan.get('mode'), 'steps': [f"{s.get('do')} '{s.get('label') or ''}' {s.get('value') or ''}".strip() for s in plan.get('steps') or []],
               'candidates': [(c.get('goal')[:70], c.get('label')) for c in info.get('candidates') or []],
               'base_task_label': next((c.get('label') for c in info.get('candidates') or [] if base_goal and c.get('goal') == base_goal), None)}
        out.append(row)
        log(f"{row['task_id']}: {row['scenario']} ({row['mode']}) {row['steps']}")
    (folder / 'plans.json').write_text(json.dumps(out, indent=1, ensure_ascii=False) + '\n')
    log(json.dumps({'tasks': len(out), 'scenarios': _count(r['scenario'] for r in out)}, indent=1))
    return out


def folder_for(kind: str, resume: str | None) -> Path:
    if resume:
        path = Path(resume)
        return path if path.is_absolute() else ROOT / path
    return ROOT / 'runs' / f"redesign-exp-{kind}-{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}"


def main(args) -> None:
    conditions = [c.strip() for c in args.conditions.split(',') if c.strip() in CONDITIONS]
    if not conditions:
        raise SystemExit('--conditions must list on, off and/or old')
    runs_off = getattr(args, 'runs_off', None)
    if args.kind == 'same':
        task_id = args.task or 'v3-013'
        runs, title = same_runs(task_id, args.runs or 50, conditions, runs_off), f'Same task, repeated: {task_id}'
    elif args.kind == 'paraphrase':
        path = Path(args.tasks_file or EXPERIMENT_TASKS / 'paraphrases_v3-013.json')
        runs, title = interleave(paraphrase_tasks(path, args.runs), conditions, runs_off), f'Reworded task: {path.name}'
    else:
        path = Path(args.tasks_file or EXPERIMENT_TASKS / 'similar_v3-043.json')
        runs, title = interleave(similar_tasks(path, args.runs), conditions, runs_off), f'Similar tasks: {path.name}'
    folder = folder_for(args.kind, args.resume)
    if args.plan_only:
        plan_only(args.kind, runs, folder.with_name(folder.name + '-plans') if not args.resume else folder,
                  memory_source=Path(args.db) if getattr(args, 'db', None) else None)
        return
    run_experiment(args.kind, runs, folder, profile=args.profile, max_actions=args.max_actions,
                   max_actions_off=getattr(args, 'max_actions_off', None), learn=args.learn,
                   pause=args.pause, title=title, memory_source=Path(args.db) if getattr(args, 'db', None) else None)
