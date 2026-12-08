"""Memory ablation experiment: run the same tasks with memory off and on, then compare.

  python -m browser_agent.experiments.memory_experiment run [--start 1 --end 50] [--max-attempts 5]
  python -m browser_agent.experiments.memory_experiment report runs/experiments/<experiment folder>

Each condition starts from an empty memory store: existing databases in action_memory/ are
moved into the experiment folder first, both memory servers are started fresh for every
condition, and each condition's databases are moved into its own folder afterwards. Batches
run with --continue-on-failure, so a task that fails every attempt is recorded as failed and
the next task runs. If a batch stops for another reason (for example a judge error), that task
is recorded as an error and the experiment resumes with the next task.

Metrics per task and condition: outcome, attempts used, retries (attempts - 1), the attempt
that passed, steps (agent decisions and executed browser actions) in the passing attempt,
steps over all attempts, time and model tokens. The report compares conditions overall, by
difficulty, and on tasks both conditions passed.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import socket
import statistics
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

from browser_agent.paths import ROOT

MEMORY_DIR = ROOT / 'action_memory'
DEFAULT_TASK_SET = ROOT / 'tasks' / 'amazon_goals_v3_gold.json'
SERVERS = (('action_memory_server', 8765), ('outcome_memory_server', 8766))
STOPPED = {'stopped_by_user', 'interrupted'}
DIFFICULTIES = ('easy', 'medium', 'hard')


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec='seconds')


# ------------------------------------------------------------------ memory servers
def _healthy(port: int) -> bool:
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=2) as response:
            return response.status == 200
    except Exception:
        return False


def _listening(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(('127.0.0.1', port)) == 0


def free_ports() -> None:
    """Stop anything serving the memory ports so the condition starts with its own servers."""
    for name, port in SERVERS:
        if not _listening(port):
            continue
        pids = subprocess.run(['lsof', '-ti', f'tcp:{port}', '-sTCP:LISTEN'], capture_output=True, text=True).stdout.split()
        if not pids:
            raise RuntimeError(f'Port {port} is in use but its process could not be found. Stop the {name} and retry.')
        print(f'Stopping the running {name} on port {port} (pid {", ".join(pids)}) so this condition starts fresh.', flush=True)
        subprocess.run(['kill', *pids], check=False)
        for _ in range(40):
            if not _listening(port):
                break
            time.sleep(0.25)
        else:
            raise RuntimeError(f'Port {port} is still in use. Stop the {name} and retry.')


def start_servers(log_dir: Path) -> list:
    log_dir.mkdir(parents=True, exist_ok=True)
    processes = []
    for name, port in SERVERS:
        log = open(log_dir / f'{name}.log', 'a')
        processes.append(subprocess.Popen([sys.executable, '-m', f'browser_agent.memory.{name}'], cwd=ROOT,
                                          stdout=log, stderr=subprocess.STDOUT))
        for _ in range(60):
            if _healthy(port):
                break
            if processes[-1].poll() is not None:
                break
            time.sleep(0.25)
        if not _healthy(port):
            stop_servers(processes)
            raise RuntimeError(f'{name} did not start; see {log_dir / (name + ".log")}')
    return processes


def stop_servers(processes: list) -> None:
    for process in processes:
        if process.poll() is None:
            process.terminate()
    for process in processes:
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()


def move_memory(destination: Path) -> list:
    """Move the memory databases out of action_memory/ (servers must be stopped)."""
    destination.mkdir(parents=True, exist_ok=True)
    moved = []
    for path in sorted(list(MEMORY_DIR.glob('*.sqlite3*')) + list(MEMORY_DIR.glob('learned_guidance*'))):
        shutil.move(str(path), destination / path.name)
        moved.append(path.name)
    return moved


def restore_memory(folder: Path) -> list:
    """Put the memory from before the experiment back, even after an interruption.

    Whatever a condition left in action_memory/ is kept in the experiment folder first. The originals are
    copied (not moved), so memory_before_experiment/ stays as a record."""
    free_ports()
    if list(MEMORY_DIR.glob('*.sqlite3*')) + list(MEMORY_DIR.glob('learned_guidance*')):
        move_memory(folder / 'memory_left_after_experiment')
    restored = []
    for path in sorted((folder / 'memory_before_experiment').glob('*')):
        if path.is_file():
            shutil.copy2(path, MEMORY_DIR / path.name)
            restored.append(path.name)
    return restored


# ------------------------------------------------------------------ running
def _sha256(paths) -> str:
    digest = hashlib.sha256()
    for path in sorted(Path(p).resolve() for p in paths):
        name = path.relative_to(ROOT) if path.is_relative_to(ROOT) else path.name
        digest.update(str(name).encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _save(manifest: dict, folder: Path) -> None:
    (folder / 'experiment.json').write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + '\n')


def _batches() -> set:
    return set((ROOT / 'runs').glob('batch-*'))


def run_condition(condition: str, args, folder: Path, manifest: dict) -> str:
    entry = manifest['conditions'][condition] = {'memory_mode': condition, 'started_at': now(), 'batches': [], 'status': 'running'}
    _save(manifest, folder)
    condition_dir = folder / f'memory_{condition}'
    free_ports()
    seed_dbs = getattr(args, 'seed_databases', None) if condition == 'on' else None
    seed_memory = getattr(args, 'seed_memory', None) if condition == 'on' else None
    if seed_dbs:
        copied = []
        for path in sorted(list(Path(seed_dbs).glob('*.sqlite3')) + list(Path(seed_dbs).glob('learned_guidance*'))):
            shutil.copyfile(path, MEMORY_DIR / path.name)
            copied.append(path.name)
        entry['seeded_databases'] = {'from': str(seed_dbs), 'files': copied}
    if seed_memory:
        entry['seed_memory'] = str(seed_memory)
    servers = start_servers(condition_dir / 'server-logs')
    status = 'finished'
    try:
        start = args.start
        while start <= args.end:
            before = _batches()
            command = [sys.executable, '-m', 'browser_agent.run_amazon_batch', '--auto', '--continue-on-failure',
                       '--start', str(start), '--end', str(args.end), '--task-set', str(args.task_set),
                       '--memory-mode', condition, '--max-attempts', str(args.max_attempts),
                       '--max-actions', str(args.max_actions), '--profile', args.profile, '--reset-cart', args.reset_cart]
            if condition == 'on' and getattr(args, 'learned_guidance', False):
                command.append('--learned-guidance')
            if condition == 'on' and getattr(args, 'site_map', False):
                command.append('--site-map')
            if condition == 'on' and getattr(args, 'site_map_replay', False):
                command.append('--site-map-replay')
            if seed_memory and not entry['batches']:
                command += ['--seed-memory', str(seed_memory)]  # first batch only; resumed batches reuse the server's memory
            print(f'\n=== Memory {condition.upper()}: tasks {start}-{args.end} ===', flush=True)
            subprocess.run(command, cwd=ROOT)  # inherits the terminal so verification pauses work
            new = sorted(_batches() - before)
            if not new:
                status = 'batch_did_not_start'
                break
            batch = new[-1]
            entry['batches'].append(str(batch))
            _save(manifest, folder)
            summary = json.loads((batch / 'summary.json').read_text())
            if summary.get('status') == 'finished':
                break
            if summary.get('status') in STOPPED:
                status = 'stopped_by_user'
                break
            processed = len(summary.get('tasks', []))
            if processed == 0:
                status = f"batch_failed:{summary.get('status')}"
                break
            print(f"Batch stopped ({summary.get('status')}) on {summary['tasks'][-1]['id']}; "
                  'recording that task as an error and continuing with the next one.', flush=True)
            start += processed
    finally:
        stop_servers(servers)
        entry['memory_databases'] = move_memory(condition_dir / 'memory_db')
        entry['ended_at'] = now()
        entry['status'] = status
        _save(manifest, folder)
    return status


def run(args) -> Path:
    tasks = json.loads(args.task_set.read_text())['tasks']
    args.end = min(args.end or len(tasks), len(tasks))
    folder = ROOT / 'runs' / 'experiments' / ('memory-' + datetime.now().strftime('%Y-%m-%d_%H-%M-%S'))
    folder.mkdir(parents=True)
    code = list((ROOT / 'browser_agent').rglob('*.py')) + list((ROOT / 'browser_agent').rglob('*.md'))
    baseline = None
    if args.baseline:
        baseline = json.loads((Path(args.baseline) / 'experiment.json').read_text())
        if baseline.get('task_set_sha256') != _sha256([args.task_set]):
            raise SystemExit('The baseline experiment used a different task set; its results cannot be reused.')
        if 'off' not in baseline.get('conditions', {}):
            raise SystemExit('The baseline experiment has no memory-off condition.')
        args.start, args.end = baseline['start'], baseline['end']
        args.max_attempts, args.max_actions = baseline['max_attempts'], baseline['max_actions']
    manifest = {'started_at': now(), 'task_set': str(args.task_set), 'task_set_sha256': _sha256([args.task_set]),
                'code_sha256': _sha256(code), 'start': args.start, 'end': args.end, 'max_attempts': args.max_attempts,
                'max_actions': args.max_actions, 'profile': args.profile, 'reset_cart': args.reset_cart,
                'condition_order': args.conditions, 'learned_guidance': getattr(args, 'learned_guidance', False), 'site_map': getattr(args, 'site_map', False), 'site_map_replay': getattr(args, 'site_map_replay', False), 'conditions': {}}
    if baseline:
        # Reuse the memory-off results as they were recorded; the report re-scores both conditions identically.
        manifest['conditions']['off'] = {**baseline['conditions']['off'], 'reused_from': str(args.baseline),
                                         'reused_code_sha256': baseline.get('code_sha256')}
        manifest['baseline'] = str(args.baseline)
        args.conditions = [c for c in args.conditions if c != 'off']
    free_ports()  # servers must be stopped before their databases are moved
    manifest['memory_before_experiment'] = move_memory(folder / 'memory_before_experiment')
    _save(manifest, folder)
    print(f'Experiment folder: {folder}', flush=True)
    print(f"Existing memory moved to {folder / 'memory_before_experiment'}; each condition starts empty.", flush=True)
    try:
        for condition in args.conditions:
            if run_condition(condition, args, folder, manifest) == 'stopped_by_user':
                print('Stopped by user; writing the report for what has run so far.', flush=True)
                break
    except KeyboardInterrupt:
        print('\nExperiment interrupted; writing the report for what has run so far.', flush=True)
    finally:
        manifest['memory_restored'] = restore_memory(folder)
        print(f"Restored the memory from before the experiment into {MEMORY_DIR}.", flush=True)
    manifest['ended_at'] = now()
    _save(manifest, folder)
    report(folder)
    return folder


# ------------------------------------------------------------------ metrics
def _local(path) -> Path | None:
    """Resolve a recorded path, also when the runs folder was copied elsewhere."""
    if not path:
        return None
    path = Path(path)
    if path.exists():
        return path
    candidate = ROOT / 'runs' / path.parent.name / path.name
    return candidate if candidate.exists() else None


def _tokens(attempt: dict) -> int:
    total = 0
    trace_path = _local(attempt.get('trace_path'))
    if trace_path:
        trace = json.loads(trace_path.read_text())
        total += sum(((a.get('usage') or {}).get('total_tokens') or 0) for a in trace.get('actions', []))
    total += (attempt.get('action_progress_review_usage') or {}).get('total_tokens') or 0
    judge_path = _local(attempt.get('judge_path'))
    if judge_path:
        total += (json.loads(judge_path.read_text()).get('usage') or {}).get('total_tokens') or 0
    return total


def rescore(task: dict, attempts: list) -> list:
    """Re-judge gold-page attempts with the current comparison rules, stopping at the first pass.

    Judging is deterministic, so both conditions are scored by identical rules even if the rules were
    corrected during the experiment. Attempts after the first pass would not have run, so they are dropped.
    """
    from browser_agent.evaluation.amazon_judge import gold_page_verdict
    scored = []
    for attempt in attempts:
        trace_path = _local(attempt.get('trace_path'))
        verdict = attempt.get('evaluation')
        if trace_path:
            judge_path = _local(attempt.get('judge_path'))
            fresh = (json.loads(judge_path.read_text()).get('fresh_page') or {}) if judge_path else {}
            verdict = gold_page_verdict(task, json.loads(trace_path.read_text()), fresh)['verdict']
        scored.append({**attempt, 'evaluation_recorded': attempt.get('evaluation'), 'evaluation': verdict})
        if verdict == 'pass':
            break
    return scored


def task_row(condition: str, task: dict, recorded: dict | None) -> dict:
    row = {'condition': condition, 'task_id': task['id'], 'difficulty': task.get('difficulty', ''),
           'category': task.get('category', ''), 'outcome': 'not_run', 'attempts_used': 0, 'retries': 0,
           'passed_on_attempt': '', 'first_attempt_pass': False, 'steps_to_success': '', 'browser_actions_to_success': '',
           'steps_all_attempts': 0, 'browser_actions_all_attempts': 0, 'seconds_all_attempts': 0.0, 'tokens_all_attempts': 0,
           'last_failure': '', 'rescored_change': ''}
    if not recorded:
        return row
    attempts = recorded.get('attempts') or [recorded]
    if task.get('gold_page'):
        recorded_pass = next((a.get('attempt_number') for a in attempts if a.get('evaluation') == 'pass'), None)
        attempts = rescore(task, attempts)
        new_pass = next((a.get('attempt_number') for a in attempts if a.get('evaluation') == 'pass'), None)
        if new_pass != recorded_pass:
            row['rescored_change'] = f'pass on attempt {recorded_pass or "none"} -> {new_pass or "none"}'
    passing = next((a for a in attempts if a.get('evaluation') == 'pass'), None)
    if passing:
        row['outcome'] = 'passed'
    elif recorded.get('outcome') == 'passed':
        row['outcome'] = 'failed'
    else:
        row['outcome'] = recorded.get('outcome') or 'error'
    row['attempts_used'] = len(attempts)
    row['retries'] = len(attempts) - 1
    row['steps_all_attempts'] = sum(a.get('decisions') or 0 for a in attempts)
    row['browser_actions_all_attempts'] = sum(a.get('browser_actions') or 0 for a in attempts)
    row['seconds_all_attempts'] = round(sum(a.get('elapsed_seconds') or 0 for a in attempts), 1)
    row['tokens_all_attempts'] = sum(_tokens(a) for a in attempts)
    if passing:
        row['passed_on_attempt'] = passing.get('attempt_number')
        row['first_attempt_pass'] = passing.get('attempt_number') == 1
        row['steps_to_success'] = passing.get('decisions')
        row['browser_actions_to_success'] = passing.get('browser_actions')
    last = attempts[-1]
    if not passing:
        row['last_failure'] = last.get('error') or last.get('termination') or last.get('evaluation') or ''
    return row


def _mean(values):
    values = [v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]
    return round(statistics.mean(values), 2) if values else None


def _median(values):
    values = [v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]
    return statistics.median(values) if values else None


def aggregate(rows: list) -> dict:
    ran = [r for r in rows if r['outcome'] != 'not_run']
    passed = [r for r in ran if r['outcome'] == 'passed']
    return {'tasks_run': len(ran), 'passed': len(passed), 'failed': sum(r['outcome'] == 'failed' for r in ran),
            'errors': sum(r['outcome'] == 'error' for r in ran),
            'pass_rate': round(len(passed) / len(ran), 3) if ran else None,
            'pass_at_1': round(sum(r['first_attempt_pass'] for r in ran) / len(ran), 3) if ran else None,
            'mean_attempts': _mean([r['attempts_used'] for r in ran]),
            'mean_retries': _mean([r['retries'] for r in ran]),
            'mean_retries_when_passed': _mean([r['retries'] for r in passed]),
            'mean_steps_to_success': _mean([r['steps_to_success'] for r in passed]),
            'median_steps_to_success': _median([r['steps_to_success'] for r in passed]),
            'mean_browser_actions_to_success': _mean([r['browser_actions_to_success'] for r in passed]),
            'total_steps': sum(r['steps_all_attempts'] for r in ran),
            'total_minutes': round(sum(r['seconds_all_attempts'] for r in ran) / 60, 1),
            'total_tokens': sum(r['tokens_all_attempts'] for r in ran)}


def _recorded_tasks(entry: dict) -> dict:
    recorded = {}
    for batch in entry.get('batches', []):
        summary_path = _local(Path(batch) / 'summary.json')
        if summary_path:
            for item in json.loads(summary_path.read_text()).get('tasks', []):
                recorded[item['id']] = item
    return recorded


def report(folder: Path) -> dict:
    folder = Path(folder)
    manifest = json.loads((folder / 'experiment.json').read_text())
    task_set = _local(manifest['task_set']) or Path(manifest['task_set'])
    tasks = json.loads(Path(task_set).read_text())['tasks'][manifest['start'] - 1:manifest['end']]
    rows = []
    for condition, entry in manifest['conditions'].items():
        recorded = _recorded_tasks(entry)
        rows += [task_row(condition, task, recorded.get(task['id'])) for task in tasks]
    with open(folder / 'task_metrics.csv', 'w', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()) if rows else ['condition'])
        writer.writeheader()
        writer.writerows(rows)
    conditions = list(manifest['conditions'])
    summary = {'experiment': str(folder), 'conditions': {}, 'paired': None}
    for condition in conditions:
        mine = [r for r in rows if r['condition'] == condition]
        summary['conditions'][condition] = {'all': aggregate(mine),
                                            **{d: aggregate([r for r in mine if r['difficulty'] == d]) for d in DIFFICULTIES}}
    if {'off', 'on'} <= set(conditions):
        off = {r['task_id']: r for r in rows if r['condition'] == 'off'}
        on = {r['task_id']: r for r in rows if r['condition'] == 'on'}
        both = [t for t in off if off[t]['outcome'] == 'passed' and on.get(t, {}).get('outcome') == 'passed']
        summary['paired'] = {
            'tasks_passed_in_both': len(both),
            'mean_steps_to_success_off': _mean([off[t]['steps_to_success'] for t in both]),
            'mean_steps_to_success_on': _mean([on[t]['steps_to_success'] for t in both]),
            'mean_attempts_off': _mean([off[t]['attempts_used'] for t in both]),
            'mean_attempts_on': _mean([on[t]['attempts_used'] for t in both]),
            'passed_only_with_memory': sorted(t for t in on if on[t]['outcome'] == 'passed' and off.get(t, {}).get('outcome') != 'passed'),
            'passed_only_without_memory': sorted(t for t in off if off[t]['outcome'] == 'passed' and on.get(t, {}).get('outcome') != 'passed')}
    summary['rescored_changes'] = [{'condition': r['condition'], 'task_id': r['task_id'], 'change': r['rescored_change']}
                                   for r in rows if r['rescored_change']]
    (folder / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    (folder / 'report.md').write_text(markdown(summary, manifest))
    print((folder / 'report.md').read_text(), flush=True)
    return summary


def markdown(summary: dict, manifest: dict) -> str:
    conditions = list(summary['conditions'])
    fmt = lambda v, pct=False: '–' if v is None else (f'{v:.0%}' if pct else f'{v}')
    lines = [f"# Memory experiment: {Path(summary['experiment']).name}", '',
             f"Tasks {manifest['start']}–{manifest['end']} of `{Path(manifest['task_set']).name}`, up to "
             f"{manifest['max_attempts']} attempts and {manifest['max_actions']} decisions per attempt, profile "
             f"`{manifest['profile']}`. Conditions in run order: {', '.join(conditions)}. Each condition started from empty memory.", '']
    metrics = [('Tasks run', 'tasks_run', False), ('Passed', 'passed', False), ('Pass rate', 'pass_rate', True),
               ('Pass on first attempt', 'pass_at_1', True), ('Mean attempts', 'mean_attempts', False),
               ('Mean retries', 'mean_retries', False), ('Mean steps to success', 'mean_steps_to_success', False),
               ('Median steps to success', 'median_steps_to_success', False),
               ('Mean browser actions to success', 'mean_browser_actions_to_success', False),
               ('Total steps (all attempts)', 'total_steps', False), ('Total minutes', 'total_minutes', False),
               ('Total tokens', 'total_tokens', False)]
    for group in ('all',) + DIFFICULTIES:
        lines += [f"## {'All tasks' if group == 'all' else group.capitalize()}", '',
                  '| Metric | ' + ' | '.join(f'Memory {c}' for c in conditions) + ' |',
                  '|---|' + '---|' * len(conditions)]
        for label, key, pct in metrics:
            lines.append(f'| {label} | ' + ' | '.join(fmt(summary['conditions'][c][group].get(key), pct) for c in conditions) + ' |')
        lines.append('')
    paired = summary.get('paired')
    if paired:
        lines += ['## Tasks passed in both conditions', '',
                  f"{paired['tasks_passed_in_both']} tasks. Mean steps to success: off {fmt(paired['mean_steps_to_success_off'])}, "
                  f"on {fmt(paired['mean_steps_to_success_on'])}. Mean attempts: off {fmt(paired['mean_attempts_off'])}, "
                  f"on {fmt(paired['mean_attempts_on'])}.", '',
                  f"Passed only with memory: {', '.join(paired['passed_only_with_memory']) or 'none'}.",
                  f"Passed only without memory: {', '.join(paired['passed_only_without_memory']) or 'none'}.", '']
    changes = summary.get('rescored_changes') or []
    if changes:
        lines += ['## Re-scored attempts', '',
                  'Gold-page attempts were re-judged with the final comparison rules so both conditions use identical '
                  'rules. These verdicts differ from the ones recorded during the run:', '']
        lines += [f"- memory {c['condition']}, {c['task_id']}: {c['change']}" for c in changes]
        lines.append('')
    lines += ['Steps are agent decisions in the attempt that passed; retries are attempts after the first. '
              'Per-task values are in `task_metrics.csv`. One run per condition on a live site, so small differences '
              'may be noise; conditions also ran at different times.', '']
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Run tasks with memory off and on and compare steps and retries.')
    sub = parser.add_subparsers(dest='command', required=True)
    go = sub.add_parser('run', help='Run the experiment')
    go.add_argument('--task-set', type=Path, default=DEFAULT_TASK_SET)
    go.add_argument('--start', type=int, default=1)
    go.add_argument('--end', type=int, default=None, help='Last task number (default: all)')
    go.add_argument('--max-attempts', type=int, default=5)
    go.add_argument('--max-actions', type=int, default=40)
    go.add_argument('--profile', default='pilot-new-account')
    go.add_argument('--reset-cart', choices=('always', 'cart', 'never'), default='cart')
    go.add_argument('--conditions', default=None, help='Comma-separated order, e.g. off,on or on,off (default off,on; on with --baseline)')
    go.add_argument('--baseline', type=Path, help='Reuse the memory-off condition of this experiment folder and run memory on only')
    go.add_argument('--seed-memory', type=Path, help='Memory on: load these reflection memories (JSONL) before the first task')
    go.add_argument('--learned-guidance', action='store_true', help='Memory on: use and keep revising learned guidance')
    go.add_argument('--site-map', action='store_true', help='Memory on: use the site map')
    go.add_argument('--site-map-replay', action='store_true', help='Memory on: take the site map path without asking the model')
    go.add_argument('--seed-databases', type=Path, help='Memory on: start from copies of the *.sqlite3 memory databases in this folder')
    rep = sub.add_parser('report', help='Recompute the report for an experiment folder')
    rep.add_argument('folder', type=Path)
    args = parser.parse_args(argv)
    for name in ('task_set', 'seed_memory', 'seed_databases', 'baseline'):
        if getattr(args, name, None):
            setattr(args, name, getattr(args, name).resolve())  # relative paths are relative to where the command runs
    if args.command == 'report':
        report(args.folder)
        return
    args.conditions = [c.strip() for c in (args.conditions or ('on' if args.baseline else 'off,on')).split(',') if c.strip()]
    if not args.conditions or any(c not in ('off', 'on') for c in args.conditions):
        parser.error('--conditions must list off and/or on.')
    if not 1 <= args.max_attempts <= 20:
        parser.error('--max-attempts must be between 1 and 20.')
    run(args)


if __name__ == '__main__':
    main()
