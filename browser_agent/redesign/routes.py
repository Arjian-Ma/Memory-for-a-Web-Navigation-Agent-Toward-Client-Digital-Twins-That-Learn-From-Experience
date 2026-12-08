"""Routes: the steps of a recorded run, in the plan's step format, with detours removed and no personal data."""
from __future__ import annotations

import re

from browser_agent.agents.browser_prompt import link_target_key
from browser_agent.memory.simple_memory import navigation_label, safe_label
from browser_agent.sitemap.keys import clean_label, page_key, sensitive, strict_labels

ROUTE_ACTIONS = ('click', 'fill', 'press', 'select', 'set')


def first_line(text) -> str:
    return ' '.join(str(text or '').split('\n')[0].split())


GREETING_LINE = re.compile(r'^(hello|hi|hey|welcome)\b', re.I)


def label_line(text) -> str:
    """The line of a control's label that names it: the first line that is not a greeting
    ("Hello, <name>\\nAccount & Lists" -> "Account & Lists")."""
    lines = [' '.join(l.split()) for l in str(text or '').split('\n') if l.strip()]
    return next((l for l in lines if not GREETING_LINE.match(l)), '')


def page_title(key: str | None, title) -> str:
    """A page title safe to store: account pages keep only navigation words."""
    return navigation_label(title, 90) if sensitive(key) and key != '/' else safe_label(first_line(title), 90)


def describe(key: str | None, title: str = '') -> str:
    """How plans name a page: '<page key> (<title>)'."""
    if not key:
        return title or 'unknown page'
    return f'{key} ({title})' if title else key


def page_of(text: str | None) -> str | None:
    """The page key at the start of a plan's page description."""
    text = str(text or '').strip()
    if not text:
        return None
    return text.split(' (', 1)[0].strip() or None


def _url(entry_or_page) -> str:
    obs = entry_or_page.get('observation') if 'observation' in entry_or_page else entry_or_page
    return str((obs or {}).get('url') or '')


def _control(entry: dict) -> dict:
    obs = entry.get('observation') or {}
    index = (entry.get('action') or {}).get('index')
    controls = obs.get('controls') or []
    return controls[index] if type(index) is int and 0 <= index < len(controls) else {}


def _value(kind: str, action: dict, control: dict, key: str | None):
    if kind == 'press':
        return 'Enter'
    if kind == 'set':
        return str(action.get('value') or '').strip()[:20] or None
    if kind in ('fill', 'select') and not strict_labels(key):
        value = safe_label(action.get('value'), 80)
        return value if value and '[redacted]' not in value else None
    return None


def route_from_trace(trace: dict) -> list:
    """Every successful click/fill/press/select/set of a run, as plan steps (before trimming)."""
    actions = trace.get('actions') or []
    steps = []
    for i, entry in enumerate(actions):
        action = entry.get('action') or {}
        kind = action.get('type')
        if kind not in ROUTE_ACTIONS or entry.get('execution') != 'succeeded':
            continue
        obs = entry.get('observation') or {}
        key = page_key(obs.get('url'))
        if not key:
            continue
        control = _control(entry)
        label = clean_label(label_line(control.get('label')), on_sensitive_page=strict_labels(key))
        if control.get('type') == 'input' and control.get('input_type') == 'range':
            label = first_line(control.get('label')) or label   # slider labels ("Maximum price") are generic
        if not label:
            continue      # an account-specific label is never stored; the model explores that step
        nxt = actions[i + 1].get('observation') if i + 1 < len(actions) else (trace.get('final_page') or {})
        to = page_key((nxt or {}).get('url')) or key
        step = {'n': len(steps) + 1, 'trace_step': entry.get('step'), 'on': key,
                'on_title': page_title(key, obs.get('title')), 'do': kind, 'label': label,
                'value': _value(kind, action, control, key), 'to': to,
                'to_title': page_title(to, (nxt or {}).get('title'))}
        detail = entry.get('execution_detail') or {}
        if kind == 'set' and detail:
            step['landed_on'] = detail.get('amount')
        steps.append(step)
    return steps


def _navigation(step: dict) -> bool:
    return step['do'] == 'click' and step['to'] != step['on'] and not (step['on'] == step['to'] == 'search:/s')


GENERIC_LABEL = re.compile(r'^\s*(see (more|all)|view (all|more)|show (more|all)|all|more|shop (now|all|the deal)?|'
                           r'learn more|explore( (more|all))?|discover( more)?|click here|details|see details|'
                           r'next|previous|prev|back|go|[›»>]+)\b[^a-z0-9]{0,3}$', re.I)


def generic_label(label) -> bool:
    """A label that many links on a page share ("See more", "Shop now"): it does not say which link is meant."""
    return bool(GENERIC_LABEL.match(str(label or '').strip()))


PAGINATION = re.compile(r'^\s*(next|previous|prev|\d+)\b', re.I)
ROUTE_MATTERS = re.compile(r'\b(then|back to|via|through|starting (?:from|on|at)|start (?:from|on|at)|on the way)\b', re.I)


def keeps_detours(goal: str) -> bool:
    """Tasks that name pages to pass through ("go to X, then Y, back to X") need their whole route."""
    from browser_agent.memory.simple_memory import core_goal
    return bool(ROUTE_MATTERS.search(core_goal(goal or '')))


def trim(steps: list, trace: dict | None = None, *, keep_detours: bool = False) -> list:
    """Remove loops (coming back to a page drops everything since its first visit) and, with the trace,
    clicks that were already available on an earlier page. Filter, sort and form steps are never skipped.
    Repeated identical steps in a row are always merged; with keep_detours nothing else is removed."""
    merged = []
    for step in steps:
        if merged and all(merged[-1].get(k) == step.get(k) for k in ('on', 'do', 'label', 'value', 'to')) \
                and not PAGINATION.match(str(step.get('label') or '')):
            continue
        merged.append(step)
    steps = merged
    if keep_detours:
        return [{**s, 'n': n} for n, s in enumerate(steps, 1)]
    kept = []
    for step in steps:
        if not (kept and kept[-1]['on'] == step['on']):
            first = next((i for i, s in enumerate(kept) if s['on'] == step['on']), None)
            if first is not None:
                kept = kept[:first]
        kept.append(step)
    if trace:
        entries = {e.get('step'): e for e in trace.get('actions') or []}

        def target(step):
            control = _control(entries.get(step['trace_step']) or {})
            return first_line(control.get('label')).casefold(), link_target_key(control.get('href'))

        def available(on_step, step):
            label, href = target(step)
            controls = ((entries.get(on_step['trace_step']) or {}).get('observation') or {}).get('controls') or []
            return bool(label) and any(first_line(c.get('label')).casefold() == label and
                                       (not href or link_target_key(c.get('href')) == href) for c in controls)

        short, i = [], 0
        while i < len(kept):
            jump = i
            for k in range(len(kept) - 1, i, -1):
                if kept[k]['do'] == 'click' and all(_navigation(s) for s in kept[i:k]) and available(kept[i], kept[k]):
                    jump = k
                    break
            step = dict(kept[jump])
            if jump != i:
                step.update(on=kept[i]['on'], on_title=kept[i]['on_title'])
            short.append(step)
            i = jump + 1
        kept = short
    return [{**s, 'n': n} for n, s in enumerate(kept, 1)]


def final_page(trace: dict) -> tuple[str | None, str]:
    page = trace.get('final_page') or {}
    actions = trace.get('actions') or []
    url = page.get('url') or (_url(actions[-1]) if actions else '')
    key = page_key(url)
    title = page.get('title') or ((actions[-1].get('observation') or {}).get('title') if actions else '') or ''
    return key, page_title(key, title)


def for_prompt(steps: list) -> list:
    """Route steps as planners and the decision agent see them."""
    return [{k: v for k, v in {'n': s['n'], 'on': describe(s['on'], s.get('on_title', '')), 'do': s['do'],
                               'label': s.get('label'), 'value': s.get('value'),
                               'to': describe(s['to'], s.get('to_title', ''))}.items() if v not in (None, '')}
            for s in steps]


CART_TASK = re.compile(r'\b(add|put|remove|delete)\b[^.]*\bcart\b|\bcart\b[^.]*\b(add|remove)\b', re.I)


def product_choice_task(goal: str, category: str = '') -> bool:
    """Cart and product-choice tasks: the route is reusable but the item is the agent's own choice."""
    return category == 'cart_workflows' or bool(CART_TASK.search(goal or '')) or bool(
        re.search(r'\b(open|choose|pick|select)\b[^.]*\b(a|one|any)\b[^.]*\b(product|item|result)\b', goal or '', re.I))
