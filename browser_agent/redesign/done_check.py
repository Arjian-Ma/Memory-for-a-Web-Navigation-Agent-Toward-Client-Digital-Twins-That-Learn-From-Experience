"""The done check: before the agent stops, confirm every condition of the task is met.

Both conditions (memory on and off): one model call (prompts.DONE_CHECK) that lists the task's conditions and checks
each against the page and the recorded action results. Memory on also checks the results-page address in code first
(search term, price limit, 4-star filter, sort): knowledge of Amazon's addresses, so memory-off runs do not get it.
A rejected done is sent back to the agent with what is missing; after MAX_DONE_REJECTIONS the next done stands.
"""
from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlsplit

from browser_agent.agents.browser_prompt import page_change, summarize_page
from browser_agent.redesign import llm, prompts
from browser_agent.redesign.routes import label_line

MAX_DONE_REJECTIONS = 2
SEARCH_TERM = re.compile(r'\bsearch(?:ing)?\s+(?:amazon\s+)?for\s+["“\']([^"”\']{1,80})["”\']', re.I)
MAX_PRICE = re.compile(r'(?:maximum price[^$]{0,25}|at most|under|below|less than|up to|no more than)\s*\$\s?(\d+(?:\.\d+)?)', re.I)
MIN_PRICE = re.compile(r'(?:minimum price[^$]{0,25}|at least|over|above|more than|strictly above)\s*\$\s?(\d+(?:\.\d+)?)', re.I)
SORTS = {'price: low to high': 'price-asc-rank', 'price: high to low': 'price-desc-rank',
         'avg. customer review': 'review-rank', 'average customer review': 'review-rank', 'newest arrivals': 'date-desc-rank'}


def _words(text) -> list:
    return [w.rstrip('s') for w in re.findall(r'[a-z0-9]+', str(text or '').lower())]


def address_missing(goal: str, url: str) -> list:
    """Conditions of a product-search task that the results-page address does not show (memory on only)."""
    term = SEARCH_TERM.search(goal or '')
    if not term or re.search(r'\bhelp\b|\bcart\b', goal, re.I):
        return []
    parts = urlsplit(url or '')
    if parts.path.rstrip('/') != '/s':
        return [f'the page is not the search results for "{term.group(1)}"']
    params = dict(parse_qsl(parts.query, keep_blank_values=True))
    missing = []
    if not set(_words(term.group(1))) <= set(_words(params.get('k', ''))):
        missing.append(f'the search term is not "{term.group(1)}"')
    p36 = re.search(r'p_36:(\d*)-(\d*)', params.get('rh', ''))
    high = params.get('high-price') or (str(int(p36.group(2)) / 100) if p36 and p36.group(2) else None)
    low = params.get('low-price') or (str(int(p36.group(1)) / 100) if p36 and p36.group(1) else None)
    if (m := MAX_PRICE.search(goal)) and not (high and float(high) <= float(m.group(1)) + 1e-9):
        missing.append(f'the maximum price is not set to at most ${m.group(1)}')
    if (m := MIN_PRICE.search(goal)) and not (low and float(low) >= float(m.group(1)) - 1e-9):
        missing.append(f'the minimum price is not set to at least ${m.group(1)}')
    if re.search(r'4 stars? (?:&|and) up', goal, re.I) and 'p_72' not in params.get('rh', ''):
        missing.append('the results are not filtered to 4 Stars & Up')
    for name, code in SORTS.items():
        if re.search(r'sorted by\s+' + re.escape(name), goal, re.I) and params.get('s') != code:
            missing.append(f'the results are not sorted by {name.title()}')
    return missing


def _history(history: list, current: dict | None = None) -> list:
    out = []
    for i in range(max(0, len(history) - 15), len(history)):
        entry = history[i]
        action, obs = entry.get('action') or {}, entry.get('observation') or {}
        control = next((c for c in obs.get('controls') or [] if c.get('index') == action.get('index')), {})
        row = {'step': entry.get('step'), 'do': action.get('type'), 'label': label_line(control.get('label'))[:80] or None,
               'value': action.get('value'), 'execution': entry.get('execution')}
        nxt = history[i + 1].get('observation') if i + 1 < len(history) else current
        if nxt and entry.get('execution') == 'succeeded':
            change = page_change(obs, nxt)
            change.pop('note', None)
            row['page_change'] = change
        detail = entry.get('execution_detail') or {}
        if detail.get('amount') is not None:
            row['slider_landed_on'] = detail.get('amount')
        out.append({k: v for k, v in row.items() if v not in (None, '')})
    return out


def _check(data):
    if not isinstance(data, dict) or not isinstance(data.get('all_met'), bool) or not isinstance(data.get('conditions'), list):
        raise ValueError('Return {"conditions": [...], "all_met": true|false, "next_step": "..."}.')
    unmet = [c for c in data['conditions'] if isinstance(c, dict) and c.get('met') is False]
    return {'all_met': data['all_met'] and not unmet,
            'missing': [str(c.get('condition') or '')[:160] for c in unmet][:6],
            'next_step': str(data.get('next_step') or '')[:300],
            'conditions': [{k: str(c.get(k))[:160] for k in ('condition', 'met', 'evidence')} for c in data['conditions'][:10]
                           if isinstance(c, dict)]}


def check_done(goal: str, observation: dict, history: list, *, memory: bool, finish_when: str | None = None) -> dict:
    """{'all_met', 'missing', 'next_step', 'source', 'calls'}. A model error lets the done stand."""
    from browser_agent.sites import is_amazon
    if memory and is_amazon():     # the address rules are Amazon's (search term, price, 4-star filter, sort)
        missing = address_missing(goal, observation.get('url'))
        if missing:
            return {'all_met': False, 'missing': missing, 'next_step': 'Apply ' + missing[0].replace(' is not', ' should be')
                    .replace(' are not', ' should be'), 'source': 'address', 'calls': []}
    page = summarize_page(observation, goal, max_chars=2500)
    payload = {'task': goal, 'current_page': {k: page.get(k) for k in ('url', 'title', 'visible_text_excerpt')},
               'actions': _history(history, observation)}
    if memory and finish_when:
        payload['expected_final_page'] = finish_when
    try:
        data, calls = llm.call_json('done_check', prompts.DONE_CHECK, payload, validate=_check, timeout=30)
    except llm.ModelError as exc:
        return {'all_met': True, 'missing': [], 'next_step': '', 'source': 'model unavailable', 'calls': exc.calls}
    return {**data, 'source': 'model', 'calls': calls}
