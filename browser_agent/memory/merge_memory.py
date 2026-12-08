"""Merge every memory from earlier runs into one memory store (default: action_memory/, used by the chat UI).

  python -m browser_agent.memory.merge_memory            # dry run: show what would be merged
  python -m browser_agent.memory.merge_memory --write    # back up action_memory/, then merge into it

Sources (all optional): runs/memory_seed/*, runs/experiments/*/memory_*/memory_db, runs/batch-*/memory.jsonl,
action_memory/ itself and action_memory/archive-*. What is merged:
- reflections: every model-generated reflection with a pass/fail verdict, once per memory_id (newest copy wins);
- outcomes: judged task outcomes (used by the failed-page guard), once per run_id;
- learned guidance: the most recently saved version, with its history.
Verdicts are re-checked: for gold-page tasks whose trace still exists, the attempt is re-scored with the current
deterministic judge, and records whose stored verdict disagrees are left out (their reflection text was written
for the wrong verdict). Per-run action histories (actions.sqlite3) are not merged; they only matter inside a run.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from browser_agent.agents.agent import ROOT
from browser_agent.memory.simple_memory import is_reflection_memory, load as load_jsonl

GOLD_TASKS = ROOT / 'tasks' / 'amazon_goals_v3_gold.json'
MAC_ROOT_MARKER = '/browser-agent/'


def local(path) -> Path | None:
    """Map a recorded absolute path (possibly from another machine) into this checkout."""
    if not path:
        return None
    text = str(path)
    if MAC_ROOT_MARKER in text:
        candidate = ROOT / text.split(MAC_ROOT_MARKER, 1)[1]
    else:
        candidate = Path(text) if Path(text).is_absolute() else ROOT / text
    return candidate if candidate.exists() else None


def sources(root: Path) -> list:
    found = [root / 'action_memory', *sorted((root / 'action_memory').glob('archive-*'))]
    found += sorted((root / 'runs' / 'memory_seed').glob('*'))
    found += sorted((root / 'runs' / 'experiments').glob('*/memory_*/memory_db'))
    found += sorted((root / 'runs').glob('batch-*/memory.jsonl'))
    return [p for p in found if p.exists()]


def _rows(db: Path, sql: str) -> list:
    try:
        with closing(sqlite3.connect(f'file:{db}?mode=ro', uri=True)) as conn:
            return conn.execute(sql).fetchall()
    except sqlite3.Error:
        return []


def reflections_in(source: Path) -> list:
    records = []
    files = [source] if source.is_file() else [*source.glob('*.jsonl')]
    for f in files:
        records += load_jsonl(f)
    if source.is_dir():
        for db in [*source.glob('reflections*.sqlite3')]:
            records += [json.loads(data) for (data,) in _rows(db, 'SELECT data FROM memories')]
    return [r for r in records if is_reflection_memory(r) and r.get('judge_verdict') in ('pass', 'fail')]


def outcomes_in(source: Path) -> list:
    db = source / 'outcomes.sqlite3' if source.is_dir() else None
    if not db or not db.exists():
        return []
    columns = ('run_id', 'profile', 'task_id', 'goal', 'page', 'verdict', 'reflection', 'trace_path')
    return [dict(zip(columns, row)) for row in _rows(db, f"SELECT {', '.join(columns)} FROM outcomes")]


def judge_paths(root: Path) -> dict:
    """trace path -> judge record path, from every batch summary."""
    mapping = {}
    for summary in (root / 'runs').glob('batch-*/summary.json'):
        try:
            data = json.loads(summary.read_text())
        except ValueError:
            continue
        for task in data.get('tasks') or []:
            for attempt in task.get('attempts') or []:
                if attempt.get('trace_path') and attempt.get('judge_path'):
                    mapping[Path(attempt['trace_path']).parent.name] = attempt['judge_path']
    return mapping


class Rescorer:
    def __init__(self, root: Path):
        self.tasks = {}
        if GOLD_TASKS.exists():
            self.tasks = {t['id']: t for t in json.loads(GOLD_TASKS.read_text())['tasks'] if t.get('gold_page')}
        self.judges = judge_paths(root)
        self.cache = {}

    def verdict(self, task_id, trace_path):
        """Current gold-page verdict, or None when it cannot be checked."""
        task, trace = self.tasks.get(task_id), local(trace_path)
        if not task or not trace:
            return None
        if trace not in self.cache:
            from browser_agent.evaluation.amazon_judge import gold_page_verdict
            judge = local(self.judges.get(trace.parent.name))
            fresh = (json.loads(judge.read_text()).get('fresh_page') or {}) if judge else {}
            try:
                self.cache[trace] = gold_page_verdict(task, json.loads(trace.read_text()), fresh)['verdict']
            except (ValueError, KeyError, OSError):
                self.cache[trace] = None
        return self.cache[trace]


def collect(root: Path) -> dict:
    rescorer = Rescorer(root)
    reflections, outcomes, report = {}, {}, {'sources': 0, 'reflections_seen': 0, 'outcomes_seen': 0,
                                             'dropped_wrong_verdict': [], 'unchecked': 0}
    # Oldest source first so newer copies of the same memory replace older ones.
    for source in sorted(sources(root), key=lambda p: p.stat().st_mtime):
        report['sources'] += 1
        for record in reflections_in(source):
            report['reflections_seen'] += 1
            reflections[record['memory_id']] = record
        for row in outcomes_in(source):
            report['outcomes_seen'] += 1
            outcomes[row['run_id']] = row
    kept_reflections, kept_outcomes = [], []
    # Memories removed on purpose (action_memory/removed_memories.json) are never merged back in.
    removed_file = root / 'action_memory' / 'removed_memories.json'
    removed = set(json.loads(removed_file.read_text()).get('memories', {})) if removed_file.exists() else set()
    report['skipped_removed'] = 0
    for record in reflections.values():
        if record['memory_id'] in removed:
            report['skipped_removed'] += 1
            continue
        current = rescorer.verdict(record.get('task_id'), record.get('source_trace'))
        if current is None:
            report['unchecked'] += 1
        elif current != record['judge_verdict']:
            report['dropped_wrong_verdict'].append(f"reflection {record['task_id']} {record['judge_verdict']}->{current}")
            continue
        kept_reflections.append(record)
    report['skipped_unjudged_outcomes'] = 0
    for row in outcomes.values():
        if row.get('verdict') not in ('pass', 'fail'):
            report['skipped_unjudged_outcomes'] += 1   # never used by the failed-page guard
            continue
        current = rescorer.verdict(row.get('task_id'), row.get('trace_path'))
        if current is not None and current != row['verdict']:
            report['dropped_wrong_verdict'].append(f"outcome {row['task_id']} {row['verdict']}->{current}")
            continue
        kept_outcomes.append(row)
    guidance = None
    for source in sources(root):
        history = source / 'learned_guidance_history.jsonl' if source.is_dir() else None
        if history and history.exists() and (source / 'learned_guidance.md').exists():
            lines = [json.loads(l) for l in history.read_text().splitlines() if l.strip()]
            if lines and (guidance is None or lines[-1].get('saved_at', '') > guidance[1]):
                guidance = (source, lines[-1].get('saved_at', ''), len(lines))
    return {'reflections': kept_reflections, 'outcomes': kept_outcomes, 'guidance': guidance, 'report': report}


def write(target: Path, merged: dict) -> Path:
    stamp = datetime.now().strftime('%Y-%m-%d_%H%M%S')
    backup = target / f'archive-{stamp}'
    backup.mkdir(parents=True)
    for f in target.iterdir():
        if f.is_file():
            shutil.copy2(f, backup / f.name)
    from browser_agent.memory.reflection_store import ReflectionStore
    for name in ('reflections_success.sqlite3', 'reflections_failure.sqlite3', 'outcomes.sqlite3'):
        (target / name).unlink(missing_ok=True)
    store = ReflectionStore(target / 'reflections_success.sqlite3', target / 'reflections_failure.sqlite3')
    with closing(sqlite3.connect(target / 'reflections_success.sqlite3')) as db, db:
        db.execute("INSERT OR REPLACE INTO metadata VALUES ('legacy_migrated','1')")  # nothing left to migrate
    for record in merged['reflections']:
        store._insert(record, replace=True)
    from browser_agent.memory.outcome_memory import OutcomeStore
    OutcomeStore(target / 'outcomes.sqlite3')   # creates the table
    with closing(sqlite3.connect(target / 'outcomes.sqlite3')) as db, db:
        db.executemany('INSERT OR REPLACE INTO outcomes VALUES (?,?,?,?,?,?,?,?)',
                       [tuple(r[k] for k in ('run_id', 'profile', 'task_id', 'goal', 'page', 'verdict', 'reflection', 'trace_path'))
                        for r in merged['outcomes']])
    if merged['guidance'] and merged['guidance'][0].resolve() != target.resolve():
        for name in ('learned_guidance.md', 'learned_guidance_history.jsonl'):
            shutil.copy2(merged['guidance'][0] / name, target / name)
    (target / 'merge_manifest.json').write_text(json.dumps({
        'merged_at': datetime.now().astimezone().isoformat(timespec='seconds'), 'backup': backup.name,
        'reflections': len(merged['reflections']), 'outcomes': len(merged['outcomes']),
        'learned_guidance_from': str(merged['guidance'][0].relative_to(ROOT)) if merged['guidance'] else None,
        **merged['report']}, indent=2) + '\n')
    return backup


def main(argv=None):
    parser = argparse.ArgumentParser(description='Merge all earlier memory into one store.')
    parser.add_argument('--target', type=Path, default=ROOT / 'action_memory')
    parser.add_argument('--write', action='store_true', help='Back up the target and write the merged memory')
    args = parser.parse_args(argv)
    merged = collect(ROOT)
    r = merged['report']
    passes = sum(x['judge_verdict'] == 'pass' for x in merged['reflections'])
    tasks = len({x['task_id'] for x in merged['reflections']})
    print(f"Sources: {r['sources']}. Reflections: {len(merged['reflections'])} unique ({passes} pass, "
          f"{len(merged['reflections']) - passes} fail) covering {tasks} tasks, from {r['reflections_seen']} copies.")
    print(f"Outcomes: {len(merged['outcomes'])} unique from {r['outcomes_seen']} copies.")
    from collections import Counter
    flips = Counter(x.rsplit(' ', 1)[0].split(' ')[0] + ' ' + x.rsplit(' ', 1)[1] for x in r['dropped_wrong_verdict'])
    print(f"Left out because the current judge disagrees with the stored verdict: {len(r['dropped_wrong_verdict'])}"
          + (f" ({', '.join(f'{n} {k}' for k, n in sorted(flips.items()))})" if flips else ''))
    print(f"Outcomes without a pass/fail verdict skipped: {r.get('skipped_unjudged_outcomes', 0)}")
    print(f"Reflections that could not be re-checked (no gold page or trace): {r['unchecked']}")
    print(f"Skipped because they are on the removal list (action_memory/removed_memories.json): {r.get('skipped_removed', 0)}")
    g = merged['guidance']
    print(f"Learned guidance: {'version ' + str(g[2]) + ' from ' + str(g[0].relative_to(ROOT)) if g else 'none found'}")
    if not args.write:
        print('Dry run. Add --write to merge into', args.target)
        return
    backup = write(args.target, merged)
    print(f'Merged into {args.target} (previous contents backed up in {backup.name}). Restart the chat or memory servers.')


if __name__ == '__main__':
    main()
