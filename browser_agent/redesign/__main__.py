"""Command line for the redesigned agent.

  python -m browser_agent.redesign build [--reflect]         build the task DBs from recorded runs
  python -m browser_agent.redesign stats                     what the task DBs and the site map hold
  python -m browser_agent.redesign plan [--ids v3-001,...]   offline check: scenario and plan per task, no browser
  python -m browser_agent.redesign run --memory on|off ...   run tasks in the browser, judge them, learn
  python -m browser_agent.redesign experiment same|paraphrase|similar   repeated-run experiments
  python -m browser_agent.redesign chat [--memory on|off]    the chat UI with the redesigned agent
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from browser_agent.paths import ROOT

DEFAULT_TASKS = ROOT / 'tasks' / 'amazon_goals_v3_gold.json'
PENDING = ROOT / 'redesign_memory' / 'heldout_pending_harvest.txt'   # held-out traces not yet in the site map


# errors from the machine, not the agent: OpenAI API failure, full disk, Chrome profile already open elsewhere
ENV_ERRORS = ('Model request failed', 'No space left', 'ProcessSingleton', 'profile is already in use')


def api_error(attempt: dict) -> bool:
    """A run that stopped because the model API failed (not because of anything the agent did)."""
    if attempt.get('termination') != 'error':
        return False
    text = attempt.get('error') or ''
    if not text and attempt.get('trace_path'):
        path = Path(attempt['trace_path'])
        path = path if path.exists() else ROOT / 'runs' / path.parent.name / path.name
        try:
            text = str(json.loads(path.read_text()).get('error') or '')
        except (OSError, ValueError):
            text = ''
    return any(s in text for s in ENV_ERRORS)


def cmd_harvest_heldout(args):
    """After the held-out test: add the saved held-out runs to the site map."""
    from browser_agent.sitemap.harvest import harvest_trace
    from browser_agent.sitemap.store import SiteMap
    paths = [l.strip() for l in PENDING.read_text().splitlines() if l.strip()] if PENDING.exists() else []
    if not paths:
        print('No held-out runs are waiting.')
        return
    clicks = 0
    with SiteMap() as site:
        for path in paths:
            if Path(path).exists():
                clicks += harvest_trace(site, json.loads(Path(path).read_text()))
                site.db.execute("INSERT OR REPLACE INTO harvested VALUES (?,?,datetime('now'))", (Path(path).parent.name, 0))
        site.commit()
    PENDING.rename(PENDING.with_suffix('.done-' + datetime.now().strftime('%Y%m%d-%H%M%S') + '.txt'))
    print(f'Added {len(paths)} held-out runs to the site map ({clicks} clicks).')


def select_tasks(args) -> list:
    tasks = json.loads(Path(args.task_set).read_text())['tasks']
    if args.ids:
        wanted = [i.strip() for i in args.ids.split(',') if i.strip()]
        by_id = {t['id']: t for t in tasks}
        missing = [i for i in wanted if i not in by_id]
        if missing:
            raise SystemExit(f'Unknown task ids: {", ".join(missing)}')
        tasks = [by_id[i] for i in wanted]
    else:
        tasks = tasks[args.start - 1:args.end]
    if getattr(args, 'split', None):
        tasks = [t for t in tasks if t.get('split', 'seen') == args.split]
    return tasks


def cmd_build(args):
    from browser_agent.redesign.build import build
    from browser_agent.redesign.stores import TaskMemory
    report = build(TaskMemory(args.db) if args.db else None, reflect=args.reflect)
    print(json.dumps(report, indent=2))


def cmd_stats(args):
    from browser_agent.redesign.stores import TaskMemory
    from browser_agent.sitemap.store import SiteMap
    out = {'task_memory': TaskMemory(args.db).counts()}
    site = SiteMap.open_existing()
    out['site_map'] = site.stats() if site else None
    print(json.dumps(out, indent=2))


def plan_row(task, filter_info, plan) -> dict:
    from browser_agent.redesign.llm import tokens
    calls = filter_info.get('calls', []) + plan.get('calls', [])
    return {'id': task.get('id'), 'goal': task['goal'], 'scenario': plan.get('scenario'), 'mode': plan.get('mode'),
            'subgoals': [s['page'] for s in filter_info.get('subgoals', [])], 'constraints': filter_info.get('constraints'),
            'candidates': [{k: c.get(k) for k in ('goal', 'label', 'reason')} for c in filter_info.get('candidates', [])],
            'steps': [f"{s.get('do')} '{s.get('label') or ''}' → {s.get('to')}" + (' [replay]' if s.get('replay') else '')
                      for s in plan.get('steps') or []],
            'goal_pages': plan.get('goal_pages'), 'avoid': plan.get('avoid'), 'finish_when': plan.get('finish_when'),
            'model_calls': len(calls), 'tokens': tokens(calls)['total_tokens']}


class HoldOut:
    """Task memory without the records of one goal: plans a task as if it were new."""

    def __init__(self, store, goal):
        from browser_agent.memory.simple_memory import core_goal
        self.store, self.core, self.norm = store, ' '.join(core_goal(goal).split()).casefold(), core_goal

    def tasks(self):
        return [t for t in self.store.tasks() if ' '.join(self.norm(t['goal']).split()).casefold() != self.core]


def cmd_plan(args):
    """Scenario and plan for each task without opening a browser (model calls only)."""
    from browser_agent.agents.agent import load_env
    from browser_agent.redesign.agent import build_plan, site_routes
    from browser_agent.redesign.stores import TaskMemory
    from browser_agent.evaluation.amazon_judge import compare_page
    load_env()
    if args.no_model:
        from browser_agent.redesign import llm

        def no_model(messages, timeout):
            raise RuntimeError('no-model check')
        llm.CALLER = no_model
    store, site = TaskMemory(args.db), site_routes()
    rows = []
    for task in select_tasks(args):
        memory = HoldOut(store, task['goal']) if args.hold_out else store
        info, plan = build_plan(task['goal'], category=task.get('category', ''), store=memory, site=site)
        row = plan_row(task, info, plan)
        gold = task.get('gold_page') or {}
        if gold.get('kind') == 'fixed' and plan.get('goal_pages') and site:
            urls = [((site.planner.pages.get(k) or {}).get('example_url') or '') for k in plan['goal_pages']]
            row['target_matches_gold'] = any(compare_page({k: gold[k] for k in ('path', 'params') if k in gold}, {'url': u})['same_page']
                                             for u in urls if u)
        rows.append(row)
        print(f"{row['id']}: scenario {row['scenario']} ({row['mode']}), {len(row['steps'])} steps, "
              f"{row['model_calls']} calls" + (f", target {'right' if row.get('target_matches_gold') else 'WRONG'}"
                                               if 'target_matches_gold' in row else ''), flush=True)
    out = ROOT / 'runs' / f"redesign-plans-{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}.json"
    out.write_text(json.dumps(rows, indent=2, ensure_ascii=False) + '\n')
    scen = {}
    for r in rows:
        scen[r['scenario']] = scen.get(r['scenario'], 0) + 1
    checked = [r for r in rows if 'target_matches_gold' in r]
    print(json.dumps({'tasks': len(rows), 'scenarios': scen,
                      'fixed_target_right': f"{sum(r['target_matches_gold'] for r in checked)} of {len(checked)}",
                      'output': str(out)}, indent=2))


def cmd_run(args):
    from browser_agent.agents.agent import load_env, now
    from browser_agent.evaluation.amazon_judge import binary_verdict, judge
    from browser_agent.redesign.agent import run_task
    from browser_agent.redesign.learn import learn
    from browser_agent.redesign.stores import TaskMemory
    load_env()
    if getattr(args, 'site', None):
        os.environ['AGENT_SITE'] = args.site
    from browser_agent.sites import is_amazon
    from browser_agent.redesign.stores import DEFAULT_PATH, copy_without, heldout_ids
    memory = args.memory == 'on'
    store = TaskMemory(args.db)
    name = getattr(args, 'batch', None) or ('redesign-batch-' + datetime.now().strftime('%Y-%m-%d_%H-%M-%S') + '-' + uuid4().hex[:5])
    batch = ROOT / 'runs' / name
    batch.mkdir(parents=True, exist_ok=True)
    learning = (memory or args.learn) and not args.no_learn and is_amazon()   # memory is never written off Amazon
    tasks = select_tasks(args)
    previous = json.loads((batch / 'summary.json').read_text()) if (batch / 'summary.json').exists() else None
    hidden = None
    if memory and any(t.get('split') == 'heldout' for t in tasks):
        # A held-out test must not see held-out runs: use a copy of the task memory without any held-out task.
        hidden = heldout_ids(args.task_set, ROOT / 'tasks' / 'amazon_goals_v4_gold.json')
        copy = batch / 'memory-without-heldout.sqlite3'
        if not copy.exists():    # a resumed batch keeps the copy it started with
            removed = copy_without(Path(args.db or DEFAULT_PATH), copy, hidden)
            print(f'Held-out test: memory copy without the {len(hidden)} held-out tasks '
                  f"(removed {removed['successes']} passes and {removed['failures']} failures); nothing is learned.", flush=True)
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(f'file:{copy}?mode=ro', uri=True)) as db:
            kept = db.execute('SELECT COUNT(*) FROM successes').fetchone()[0]
        if kept == 0:   # e.g. the copy was made while the disk was full: never run memory on with an empty memory
            raise SystemExit(f'{copy} has no saved runs: the memory copy failed. Move this batch folder aside and '
                             'start the round again.')
        print(f'Memory copy: {kept} saved passes.', flush=True)
        store = TaskMemory(copy)
        learning = False
    summary = previous or {'agent': 'redesign', 'memory': memory, 'learn': learning, 'started_at': now(),
                           'task_set': str(args.task_set), 'tasks': [], 'status': 'in_progress',
                           'heldout_hidden': len(hidden) if hidden else 0}
    if previous:
        # Resume: keep finished tasks; redo tasks that never ran or stopped on an API error.
        # (and runs that ended because nobody completed an Amazon sign-in): neither says anything about the agent
        keep = [r for r in previous['tasks'] if r['attempts'] and not api_error(r['attempts'][-1])
                and r['attempts'][-1].get('termination') not in ('sign_in_required', 'user_stopped')]
        done = {r['id'] for r in keep}
        summary['tasks'], summary['status'] = keep, 'in_progress'
        summary.setdefault('resumed_at', []).append(now())
        tasks = [t for t in tasks if t['id'] not in done]
        print(f'Resuming {name}: {len(done)} tasks done, {len(tasks)} to go.', flush=True)
    summary['site_map'] = os.getenv('SITE_MAP_DB') or 'site_map/site_map.sqlite3'
    save = lambda: (batch / 'summary.json').write_text(json.dumps(summary, indent=2, ensure_ascii=False) + '\n')
    save()
    print(f'Batch output: {batch}', flush=True)
    try:
        for task in tasks:
            row = {'id': task['id'], 'goal': task['goal'], 'attempts': []}
            summary['tasks'].append(row)
            for attempt in range(1, args.max_attempts + 1):
                print(f"\n{task['id']} attempt {attempt}: {task['goal']}", flush=True)
                if task.get('category') == 'cart_workflows' and not args.no_cart_reset:
                    from browser_agent.run_amazon_batch import reset_cart
                    print(f'Cart reset: removed {reset_cart(args.profile)} item(s).', flush=True)
                result = run_task(task['goal'], task_id=task['id'], category=task.get('category', ''), memory=memory,
                                  max_actions=args.max_actions, profile=args.profile, store=store)
                judgment = {'verdict': 'fail', 'reason': f"The agent did not finish ({result.get('termination')})."}
                if result.get('termination') == 'agent_done':
                    judgment = binary_verdict(judge(Path(result['trace_path']), task, args.profile))
                    if judgment.get('judge_execution_error'):
                        summary['status'] = 'judge_failed'
                        raise SystemExit('Judge failed: ' + judgment['judge_execution_error'])
                elif result.get('termination') == 'user_stopped':
                    summary['status'] = 'stopped_by_user'
                    raise KeyboardInterrupt
                # Held-out runs go into the task memory (a held-out test removes them from its copy) but not yet into
                # the site map, which cannot tell runs apart: harvest them after the held-out test (harvest-heldout).
                heldout = task.get('split') == 'heldout'
                learned = (learn(result, task, judgment, store, reflect=True, harvest=not heldout)
                           if summary['learn'] and result.get('termination') != 'sign_in_required' else None)
                if learned is not None and heldout:
                    with open(PENDING, 'a') as fh:
                        fh.write(str(result['trace_path']) + '\n')
                progress = result.get('plan_progress') or {}
                row['attempts'].append({'attempt': attempt, 'verdict': judgment['verdict'], 'reason': judgment.get('reason'),
                                        'termination': result.get('termination'), 'trace_path': result['trace_path'],
                                        'error': str(result.get('error') or '')[:300] or None,
                                        'scenario': (result.get('plan') or {}).get('scenario'), 'plan_mode': (result.get('plan') or {}).get('mode'),
                                        'decisions': result.get('decisions'), 'decision_model_calls': result.get('decision_model_calls'),
                                        'planning_model_calls': result.get('planning_model_calls'), 'tokens': result.get('usage'),
                                        'replayed': progress.get('replayed'), 'replans': progress.get('replans'),
                                        'left_at_step': progress.get('left_at_step'), 'broken_at': progress.get('broken_at'),
                                        'elapsed_seconds': result.get('elapsed_seconds'),
                                        'learned': {k: v for k, v in (learned or {}).items() if k != 'reflection_calls'} or None})
                row['outcome'] = 'passed' if judgment['verdict'] == 'pass' else 'failed'
                save()
                print(f"Verdict: {judgment['verdict']} - {judgment.get('reason')}", flush=True)
                if judgment['verdict'] == 'pass':
                    break
        summary['status'] = 'finished'
    except KeyboardInterrupt:
        summary['status'] = summary['status'] if summary['status'] != 'in_progress' else 'interrupted'
    finally:
        rows = summary['tasks']
        summary['passed_first_attempt'] = sum(1 for r in rows if r['attempts'] and r['attempts'][0]['verdict'] == 'pass')
        summary['passed'] = sum(1 for r in rows if r.get('outcome') == 'passed')
        summary['ended_at'] = now()
        save()
        print(f"\nPassed {summary['passed']} of {len(rows)} (first attempt: {summary['passed_first_attempt']}). "
              f"Summary: {batch / 'summary.json'}", flush=True)


def cmd_experiment(args):
    from browser_agent.agents.agent import load_env
    from browser_agent.redesign.experiments import main as experiment_main
    load_env()
    experiment_main(args)


def cmd_chat(args):
    from browser_agent.redesign.chat import main as chat_main
    chat_main([])


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ['chat']:
        # The chat server has its own options (--port, --memory, --profile, ...): hand them over unparsed.
        from browser_agent.redesign.chat import main as chat_main
        return chat_main(argv[1:])
    parser = argparse.ArgumentParser(prog='python -m browser_agent.redesign', description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--db', help='Task memory file (default redesign_memory/tasks.sqlite3)')
    sub = parser.add_subparsers(dest='command', required=True)
    b = sub.add_parser('build', help='Build the task DBs from recorded runs')
    b.add_argument('--reflect', action='store_true', help='Write failing step and cause for each failure (one model call each)')
    sub.add_parser('stats', help='What the task DBs and the site map hold')
    sub.add_parser('harvest-heldout', help='After the held-out test: add the saved held-out runs to the site map')
    for name in ('plan', 'run'):
        p = sub.add_parser(name)
        p.add_argument('--task-set', default=str(DEFAULT_TASKS))
        p.add_argument('--ids', help='Comma-separated task ids (instead of --start/--end)')
        p.add_argument('--start', type=int, default=1)
        p.add_argument('--end', type=int, default=10**6)
        p.add_argument('--split', choices=('seen', 'heldout'), help='Only tasks with this split (v4 / 250-task sets)')
        if name == 'plan':
            p.add_argument('--hold-out', action='store_true',
                           help="Leave out each task's own records, as if the task were new (tests planners 2-4)")
            p.add_argument('--no-model', action='store_true',
                           help='No model calls: the fallbacks decide (text match, keyword ranking)')
        if name == 'run':
            p.add_argument('--memory', choices=('on', 'off'), default='on')
            p.add_argument('--max-actions', type=int, default=60)
            p.add_argument('--max-attempts', type=int, default=1)
            p.add_argument('--profile', default='pilot-new-account')
            p.add_argument('--no-learn', action='store_true', help='Memory on: do not write the results into memory')
            p.add_argument('--learn', action='store_true',
                           help='Memory off: still write each run into the task memory and the site map '
                                '(the agent does not read memory; held-out tasks are never written)')
            p.add_argument('--no-cart-reset', action='store_true')
            p.add_argument('--batch', help='Folder name under runs/; if it exists, continue it (redoing API-error runs)')
            p.add_argument('--site', choices=('amazon', 'ebay'), help='Website (default amazon). On eBay memory on reads '
                           'the Amazon task memory as guidance only and nothing is saved.')
    e = sub.add_parser('experiment', help='Repeated-run experiments: same task, reworded task, similar tasks')
    e.add_argument('kind', choices=('same', 'paraphrase', 'similar'))
    e.add_argument('--task', help='same: the task id (default v3-013)')
    e.add_argument('--tasks-file', help='paraphrase / similar: the task file (defaults in tasks/redesign_experiments/)')
    e.add_argument('--runs', type=int, help='same: runs per condition (default 50); paraphrase / similar: use only the first N tasks')
    e.add_argument('--conditions', default='on,off',
                   help='Any of on, off, old (old = last week\'s agent with memory off); default on,off; runs alternate')
    e.add_argument('--runs-off', type=int, help='Runs (or tasks) for the memory-off conditions off and old (default: as --runs)')
    e.add_argument('--max-actions', type=int, default=40, help='Step limit per run (default 40)')
    e.add_argument('--max-actions-off', type=int, help='Step limit for memory-off runs (default: --max-actions)')
    e.add_argument('--profile', default='pilot-new-account')
    e.add_argument('--pause', type=float, default=3.0, help='Seconds between runs')
    e.add_argument('--learn', action='store_true', help="Let the experiment's memory copy learn from each run (default: frozen)")
    e.add_argument('--resume', help='Continue an interrupted experiment in this folder')
    e.add_argument('--plan-only', action='store_true', help='No browser: show the scenario and plan each task would get')
    sub.add_parser('chat', help='Chat UI with the redesigned agent: chat [--port N] [--memory on|off|choice] '
                                '[--profile NAME] [--window-position X,Y] [--open]')
    args = parser.parse_args(argv)
    {'build': cmd_build, 'stats': cmd_stats, 'plan': cmd_plan, 'run': cmd_run, 'experiment': cmd_experiment, 'chat': cmd_chat,
     'harvest-heldout': cmd_harvest_heldout}[args.command](args)


if __name__ == '__main__':
    main()
