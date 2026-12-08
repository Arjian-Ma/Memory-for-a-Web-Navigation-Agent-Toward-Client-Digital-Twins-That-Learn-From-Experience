"""Build the Successful and Failed Task DBs from the runs already recorded (no browser).

Sources: the judged reflections in action_memory/ (minus the removed distractors) and the outcome store; each
row's route is rebuilt from its own trace. Failures keep a short excerpt of their old reflection unless
--reflect asks the new reflection agent to write the failing step and cause (one model call per failure).
"""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from browser_agent.paths import ROOT
from browser_agent.memory.simple_memory import _local_trace
from browser_agent.redesign.routes import final_page, keeps_detours, route_from_trace, trim
from browser_agent.redesign.stores import TaskMemory, scrub

MEMORY_DIR = ROOT / 'action_memory'


def _reflection_records() -> list:
    records = []
    for name in ('reflections_success.sqlite3', 'reflections_failure.sqlite3'):
        path = MEMORY_DIR / name
        if path.exists():
            with closing(sqlite3.connect(path)) as db:
                records += [json.loads(d) for (d,) in db.execute('SELECT data FROM memories')]
    return records


def _removed() -> set:
    path = MEMORY_DIR / 'removed_memories.json'
    try:
        return set((json.loads(path.read_text()).get('memories') or {}))
    except (OSError, ValueError):
        return set()


def _outcomes() -> list:
    path = MEMORY_DIR / 'outcomes.sqlite3'
    if not path.exists():
        return []
    with closing(sqlite3.connect(path)) as db:
        return [{'task_id': t, 'goal': g, 'judge_verdict': v, 'source_trace': p}
                for t, g, v, p in db.execute('SELECT task_id, goal, verdict, trace_path FROM outcomes')]


def _categories() -> dict:
    found = {}
    for path in (ROOT / 'tasks').glob('*.json'):
        try:
            for task in json.loads(path.read_text()).get('tasks') or []:
                found.setdefault(task.get('id'), task.get('category', ''))
        except (OSError, ValueError, AttributeError):
            continue
    return found


def legacy_reflection(text: str) -> str:
    """The strategy half of an old reflection, shortened."""
    text = str(text or '')
    if 'Interpretation and reusable strategies:' in text:
        text = text.split('Interpretation and reusable strategies:', 1)[1]
    return scrub(re.sub(r'\s*\n\s*-\s*', ' ', text), 600)


def build(memory: TaskMemory | None = None, *, reflect: bool = False, log=print) -> dict:
    memory = memory or TaskMemory()
    removed, categories = _removed(), _categories()
    report = {'passes': 0, 'failures': 0, 'skipped_missing_trace': 0, 'skipped_removed': 0, 'skipped_mismatch': 0,
              'reflected': 0, 'reflect_errors': 0}
    seen = set()
    records = [r for r in _reflection_records() if r.get('judge_verdict') in ('pass', 'fail')]
    extra = [r for r in _outcomes() if r.get('judge_verdict') in ('pass', 'fail')]
    # Failures first, so that a run also recorded as a pass ends as a pass.
    ordered = sorted(records, key=lambda r: r['judge_verdict'] == 'pass') + sorted(extra, key=lambda r: r['judge_verdict'] == 'pass')
    for record in ordered:
        if record.get('memory_id') in removed:
            report['skipped_removed'] += 1
            continue
        path = _local_trace(record.get('source_trace'))
        if not path:
            report['skipped_missing_trace'] += 1
            continue
        run_id = path.parent.name
        from_outcomes = 'memory_id' not in record
        if from_outcomes and run_id in seen:
            continue
        try:
            trace = json.loads(path.read_text())
        except (OSError, ValueError):
            report['skipped_missing_trace'] += 1
            continue
        if trace.get('goal') != record.get('goal'):
            report['skipped_mismatch'] += 1
            continue
        judge = {}
        try:
            judge = json.loads(path.with_name('judge.json').read_text())
        except (OSError, ValueError):
            pass
        if from_outcomes and judge.get('verdict') != record['judge_verdict']:
            continue        # outcome rows without a matching judge record may be stale
        seen.add(run_id)
        key, title = final_page(trace)
        route = trim(route_from_trace(trace), trace, keep_detours=keeps_detours(record['goal']))
        common = dict(run_id=run_id, goal=record['goal'], route=route, final_page=key, final_title=title,
                      task_id=record.get('task_id'), category=record.get('category') or categories.get(record.get('task_id'), ''),
                      judge_reason=judge.get('reason') or '', source='recorded')
        if record['judge_verdict'] == 'pass':
            if not key:
                continue
            memory.add_success(**common)
            report['passes'] += 1
            continue
        fields = {'reflection': legacy_reflection(record.get('reflection')), 'cause': 'unclear', 'failed_step': None}
        if reflect:
            from browser_agent.redesign.reflect import reflect_failure
            try:
                task = {'id': record.get('task_id'), 'goal': record['goal']}
                result = reflect_failure(task, trace, {'reason': judge.get('reason') or ''})
                fields = {k: result[k] for k in ('failed_step', 'cause', 'reflection', 'avoid_pages', 'keep_steps')}
                report['reflected'] += 1
            except Exception as exc:
                report['reflect_errors'] += 1
                log(f'  reflection failed for {run_id}: {exc}')
        memory.add_failure(**common, **fields)
        report['failures'] += 1
    report['store'] = memory.counts()
    return report
