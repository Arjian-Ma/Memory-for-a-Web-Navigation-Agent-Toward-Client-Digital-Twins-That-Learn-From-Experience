"""Reflection agent: after a failed attempt, find the failing step and say why (one model call)."""
from __future__ import annotations

from browser_agent.agents.browser_prompt import page_change
from browser_agent.redesign import llm, prompts
from browser_agent.redesign.routes import _control, _value, describe, first_line, label_line, page_of, page_title
from browser_agent.redesign.stores import scrub
from browser_agent.sitemap.keys import clean_label, page_key, strict_labels


def reflection_steps(trace: dict) -> list:
    """Every recorded action with its execution result and what changed on the page (facts, not opinions)."""
    actions = trace.get('actions') or []
    steps = []
    for i, entry in enumerate(actions):
        action = entry.get('action') or {}
        kind = action.get('type')
        obs = entry.get('observation') or {}
        key = page_key(obs.get('url'))
        control = _control(entry)
        nxt = actions[i + 1].get('observation') if i + 1 < len(actions) else (trace.get('final_page') or None)
        step = {'n': entry.get('step', i + 1), 'on': describe(key, page_title(key, obs.get('title'))), 'do': kind,
                'execution': entry.get('execution')}
        label = clean_label(label_line(control.get('label')), on_sensitive_page=strict_labels(key)) if control else ''
        if label:
            step['label'] = label
        value = _value(kind, action, control, key) if kind in ('fill', 'press', 'select', 'set') else None
        if value:
            step['value'] = value
        if entry.get('error'):
            step['error'] = scrub(entry['error'], 200)
        detail = entry.get('execution_detail') or {}
        if detail:
            step['execution_detail'] = {k: detail.get(k) for k in ('target', 'amount', 'reached_target', 'value_text', 'page_reloaded')
                                        if detail.get(k) is not None}
            if 'value_text' in step['execution_detail']:
                step['execution_detail']['value_text'] = first_line(step['execution_detail']['value_text'])[:40]
        if nxt is not None and entry.get('execution') in ('succeeded', 'failed'):
            change = page_change(obs, nxt)
            change.pop('note', None)
            change.pop('title', None)   # titles of account pages can carry names; the page keys say where it went
            step['page_change'] = change
            to = page_key(nxt.get('url'))
            step['to'] = describe(to, page_title(to, nxt.get('title')))
        if kind == 'done':
            step['reason'] = scrub(action.get('reason'), 200)
        steps.append(step)
    return steps


def _validate(n_steps: int):
    def check(data):
        if not isinstance(data, dict):
            raise ValueError('Return one JSON object.')
        step = data.get('failed_step')
        if step is not None and (type(step) is not int or not 1 <= step <= max(1, n_steps + 1)):
            raise ValueError(f'failed_step must be a step number from 1 to {n_steps} or null.')
        cause = data.get('cause')
        if cause not in prompts.CAUSES:
            raise ValueError('cause must be one of ' + ', '.join(prompts.CAUSES) + '.')
        text = str(data.get('reflection') or '').strip()
        if not text:
            raise ValueError('reflection must be a nonempty string.')
        avoid = [page_of(p) for p in data.get('avoid_pages') or [] if isinstance(p, str)]
        keep = [s for s in data.get('keep_steps') or [] if type(s) is int]
        return {'failed_step': step, 'cause': cause if step is not None or cause == 'unclear' else 'unclear',
                'reflection': scrub(text, 800), 'avoid_pages': [p for p in avoid if p and p not in ('/', 'search:/s')],
                'keep_steps': keep}
    return check


def reflect_failure(task: dict, trace: dict, verdict: dict, *, subgoals=None, constraints=None, plan=None) -> dict:
    """Returns {failed_step, cause, reflection, avoid_pages, keep_steps, calls}."""
    steps = reflection_steps(trace)
    final_key = page_key(((trace.get('final_page') or {}).get('url')) or '')
    payload = {'task': task['goal'], 'subgoals': subgoals or [], 'constraints': constraints or [],
               'verdict': {'result': 'fail', 'reason': scrub(verdict.get('reason'), 400), 'final_page': final_key,
                           'goal_pages': verdict.get('goal_pages') or []},
               'plan': {'scenario': plan.get('scenario'), 'left_at_step': plan.get('left_at_step')} if plan else None,
               'termination': trace.get('termination'), 'steps': steps}
    data, calls = llm.call_json('reflection', prompts.REFLECTION, payload, validate=_validate(len(steps)))
    return {**data, 'calls': calls}
