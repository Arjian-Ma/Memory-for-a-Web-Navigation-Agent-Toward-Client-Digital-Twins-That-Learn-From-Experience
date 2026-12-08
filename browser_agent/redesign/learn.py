"""After the judge: write the attempt into memory (code, not a model), except the failure reflection."""
from __future__ import annotations

import json
from pathlib import Path

from browser_agent.redesign.routes import final_page, keeps_detours, route_from_trace, trim
from browser_agent.redesign.stores import TaskMemory


def learn(result: dict, task: dict, judgment: dict, store: TaskMemory | None = None, *, reflect: bool = True,
          harvest: bool = True) -> dict:
    """Successful Task DB on a pass; Failed Task DB (with the reflection agent's failing step) on a failure;
    replay counts for the route that was replayed; new pages and clicks into the Website DB."""
    store = store or TaskMemory()
    trace = result
    run_id = Path(result['trace_path']).parent.name
    verdict = judgment.get('verdict')
    if verdict not in ('pass', 'fail'):
        return {'saved': None, 'reason': 'no verdict'}
    route = trim(route_from_trace(trace), trace, keep_detours=keeps_detours(task['goal']))
    key, title = final_page(trace)
    common = dict(run_id=run_id, goal=task['goal'], route=route, final_page=key, final_title=title,
                  task_id=task.get('id'), category=task.get('category', ''), judge_reason=judgment.get('reason') or '')
    report = {'saved': verdict, 'route_steps': len(route)}
    progress = result.get('plan_progress') or {}
    plan = result.get('plan') or {}
    if plan.get('scenario') == 'same' and plan.get('source_run'):
        store.mark_replay(plan['source_run'], ok=verdict == 'pass', step=progress.get('broken_at') or progress.get('left_at_step'))
        report['replay_recorded'] = plan['source_run']
    if verdict == 'pass':
        if key:
            store.add_success(**common)
        else:
            report['saved'] = None
    else:
        fields = {}
        if reflect:
            from browser_agent.redesign.reflect import reflect_failure
            info = result.get('filter') or {}
            try:
                out = reflect_failure(task, trace, {'reason': judgment.get('reason'), 'goal_pages': plan.get('goal_pages')},
                                      subgoals=info.get('subgoals'), constraints=info.get('constraints'),
                                      plan={'scenario': plan.get('scenario'), 'left_at_step': progress.get('left_at_step')} if plan else None)
                fields = {k: out[k] for k in ('failed_step', 'cause', 'reflection', 'avoid_pages', 'keep_steps')}
                report['reflection_calls'] = out['calls']
            except Exception as exc:
                report['reflection_error'] = str(exc)[:300]
                report['reflection_calls'] = getattr(exc, 'calls', [])
        store.add_failure(**common, **fields)
        report['failed_step'] = fields.get('failed_step')
    if harvest:
        try:
            from browser_agent.sitemap.harvest import harvest_trace
            from browser_agent.sitemap.store import SiteMap
            with SiteMap() as site:
                report['site_map_clicks'] = harvest_trace(site, trace)
        except Exception as exc:
            report['site_map_error'] = str(exc)[:200]
    return report
