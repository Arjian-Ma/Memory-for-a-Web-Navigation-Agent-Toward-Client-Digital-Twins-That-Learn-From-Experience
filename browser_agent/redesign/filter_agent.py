"""Task filter agent: split the goal, retrieve similar earlier tasks (RAG), judge them, pick the scenario.

Scenarios: 1 same (a judged pass of the same task), 3 failure (the same task only ever failed), 4 similar (passes of
similar tasks), 2 explore (nothing related). Model calls: the judge (when memory has candidates) and the goal split
(only when no pattern fits).
"""
from __future__ import annotations

import math
import re
from collections import Counter

from browser_agent.memory.simple_memory import core_goal
from browser_agent.redesign import llm, prompts
from browser_agent.redesign.routes import product_choice_task
from browser_agent.sitemap.plan import terms

SCENARIOS = {1: 'same', 2: 'explore', 3: 'failure', 4: 'similar'}
TOP_K = 5
MAX_REPLAY_STEPS = 10   # longer stored passes are not replayed (scenario 1) but borrowed from

START = re.compile(r'^\s*(?:from|starting from|start (?:from|on|at))\s+(?:the\s+)?(?P<page>[^,]+?)(?:\s+page)?\s*,\s*', re.I)
THEN = re.compile(r'\s*(?:,\s*)?(?:and\s+)?then\s+', re.I)
AMBIGUOUS = re.compile(r'(?:\band\b|,)\s+(?:go to|open|navigate|click|search|add|sort|filter|set|select|choose|remove)\b', re.I)
LEAD = re.compile(r'^(?:and\s+)?(?:go|navigate|head)\s+(?:back\s+)?to\s+|^open\s+|^(?:and\s+)?to\s+', re.I)
CONSTRAINTS = (
    re.compile(r'(?:under|below|less than|up to|at most|no more than|maximum(?: price)? of)\s+\$\s?\d+(?:\.\d+)?', re.I),
    re.compile(r'\$\s?\d+(?:\.\d+)?\s*(?:and (?:above|up|over)|or (?:more|less)|to\s+\$\s?\d+(?:\.\d+)?)', re.I),
    re.compile(r'(?:over|above|at least|minimum(?: price)? of)\s+\$\s?\d+(?:\.\d+)?', re.I),
    re.compile(r'sorted by\s+[^,.;]+', re.I),
    re.compile(r'\d(?:\.\d)?\s+stars?\s*(?:&|and)\s*up', re.I),
    re.compile(r'search(?:ing)? for\s+["“\'][^"”\']+["”\']', re.I),
)


def _home(page: str) -> bool:
    return bool(re.fullmatch(r'(?:amazon\s+)?home(?:\s+page)?|amazon(?:\.com)?(?:\s+home(?:\s+page)?)?', page.strip(), re.I))


def constraints_of(goal: str) -> list:
    found = []
    for pattern in CONSTRAINTS:
        found += [' '.join(m.group(0).split()) for m in pattern.finditer(goal)]
    return list(dict.fromkeys(found))


def pattern_split(goal: str) -> list | None:
    """Subgoals from the wording, or None when the wording needs the model."""
    text = core_goal(goal).strip().rstrip('.')
    required = []
    start = START.match(text)
    if start:
        if not _home(start.group('page')):
            required.append(start.group('page').strip())
        text = text[start.end():]
    clauses = [c.strip(' ,.') for c in THEN.split(text) if c.strip(' ,.')]
    if not clauses or any(AMBIGUOUS.search(c) for c in clauses):
        return None
    pages = required + [LEAD.sub('', c).strip() or c for c in clauses]
    return [{'n': n, 'page': p, 'kind': 'final' if n == len(pages) else 'required'} for n, p in enumerate(pages, 1)]


def _check_split(data):
    if not isinstance(data, dict) or not isinstance(data.get('subgoals'), list) or not data['subgoals']:
        raise ValueError('Return {"subgoals": [...], "constraints": [...]} with at least one subgoal.')
    subgoals = []
    for n, item in enumerate(data['subgoals'], 1):
        if not isinstance(item, dict) or not str(item.get('page') or '').strip():
            raise ValueError('Each subgoal needs a page description.')
        subgoals.append({'n': n, 'page': ' '.join(str(item['page']).split())[:160], 'kind': 'required'})
    subgoals[-1]['kind'] = 'final'
    finals = [s for s in data['subgoals'] if isinstance(s, dict) and s.get('kind') == 'final']
    if len(finals) != 1 or data['subgoals'][-1].get('kind') != 'final':
        raise ValueError('Exactly one subgoal, the last, must be "final".')
    constraints = [' '.join(str(c).split())[:120] for c in data.get('constraints') or [] if str(c).strip()]
    return {'subgoals': subgoals, 'constraints': constraints}


def split_goal(goal: str) -> tuple[list, list, list]:
    """(subgoals, constraints, model calls)."""
    subgoals = pattern_split(goal)
    if subgoals:
        return subgoals, constraints_of(goal), []
    try:
        data, calls = llm.call_json('goal_split', prompts.GOAL_SPLIT, {'task': goal}, validate=_check_split)
        return data['subgoals'], list(dict.fromkeys(data['constraints'] + constraints_of(goal))), calls
    except llm.ModelError as exc:
        return [{'n': 1, 'page': core_goal(goal).strip().rstrip('.'), 'kind': 'final'}], constraints_of(goal), exc.calls


def retrieve(goal: str, tasks: list, category: str = '', k: int = TOP_K) -> list:
    """BM25 over earlier task goals (constraint clauses ignored): the top k task groups."""
    docs = [terms(core_goal(t['goal']) + ' ' + (t.get('category') or '')) for t in tasks]
    query = set(terms(core_goal(goal) + ' ' + category))
    if not docs or not query:
        return []
    avg = sum(len(d) for d in docs) / len(docs) or 1
    df = Counter(t for d in docs for t in set(d))
    scored = []
    for task, doc in zip(tasks, docs):
        freq, score = Counter(doc), 0.0
        for term in query:
            if freq[term]:
                idf = math.log(1 + (len(docs) - df[term] + 0.5) / (df[term] + 0.5))
                score += idf * freq[term] * 2.2 / (freq[term] + 1.2 * (0.25 + 0.75 * len(doc) / avg))
        if score > 0:
            scored.append((score, task))
    scored.sort(key=lambda x: -x[0])
    return [{**t, 'score': round(s, 3)} for s, t in scored[:k]]


def _candidate(n: int, group: dict) -> dict:
    final = (group['passes'][0] if group['passes'] else group['failures'][-1])
    return {'id': n, 'goal': group['goal'], 'outcome': 'pass' if group['passes'] else 'fail',
            'passes': len(group['passes']), 'failures': len(group['failures']),
            'final_page': f"{final.get('final_page')} ({final.get('final_title') or ''})".strip()}


def _check_labels(ids: set):
    def check(data):
        labels = data.get('labels') if isinstance(data, dict) else None
        if not isinstance(labels, list):
            raise ValueError('Return {"labels": [...]}.')
        out = {}
        for item in labels:
            if isinstance(item, dict) and item.get('id') in ids and item.get('label') in ('same', 'similar', 'unrelated'):
                out[item['id']] = {'label': item['label'], 'reason': str(item.get('reason') or '')[:200]}
        missing = ids - set(out)
        if missing:
            raise ValueError(f'Label every candidate; missing ids {sorted(missing)}.')
        return out
    return check


def _fallback_labels(goal: str, candidates: list) -> dict:
    from browser_agent.agents.route_replay import same_task
    return {c['id']: {'label': 'same' if same_task(goal, c['goal']) else 'unrelated', 'reason': 'judge unavailable; text match'}
            for c in candidates}


def classify(goal: str, memory, category: str = '', k: int = TOP_K) -> dict:
    """The filter agent's result: scenario, subgoals, constraints, labelled candidates and the model calls made."""
    subgoals, constraints, calls = split_goal(goal)
    groups = retrieve(goal, memory.tasks() if memory else [], category, k)
    candidates = [_candidate(n, g) for n, g in enumerate(groups, 1)]
    labels, judge_error = {}, None
    if candidates:
        payload = {'task': goal, 'subgoals': subgoals, 'candidates': candidates}
        try:
            labels, judge_calls = llm.call_json('task_judge', prompts.JUDGE, payload,
                                                validate=_check_labels({c['id'] for c in candidates}))
            calls += judge_calls
        except llm.ModelError as exc:
            calls += exc.calls
            judge_error = str(exc)[:300]
            labels = _fallback_labels(goal, candidates)
    choice_task = product_choice_task(goal, category)
    for c, group in zip(candidates, groups):
        c.update(labels.get(c['id'], {'label': 'unrelated', 'reason': ''}))
        if c['label'] == 'same' and (choice_task or product_choice_task(c['goal'], group.get('category') or '')):
            c.update(label='similar', reason=(c['reason'] + ' (product-choice task: treated as similar)').strip())
    same = [g for c, g in zip(candidates, groups) if c['label'] == 'same']
    similar = [g for c, g in zip(candidates, groups) if c['label'] == 'similar']
    # A stored pass longer than MAX_REPLAY_STEPS is mostly wandering: it is not replayed but offered to the
    # failure or similar-task planner to borrow from.
    replayable = [g for g in same if any(p['route_len'] <= MAX_REPLAY_STEPS for p in g['passes'])]
    long_passes = [{**g, 'passes': [p for p in g['passes'] if p['route_len'] > MAX_REPLAY_STEPS]}
                   for g in same if g not in replayable and g['passes']]
    similar = similar + long_passes
    if replayable:
        scenario = 1
        same = replayable
    elif any(g['failures'] for g in same):
        scenario = 3
    elif any(g['passes'] for g in similar):
        scenario = 4
    else:
        scenario = 2
    return {'scenario': scenario, 'scenario_name': SCENARIOS[scenario], 'subgoals': subgoals, 'constraints': constraints,
            'candidates': candidates, 'same': same, 'similar': [g for g in similar if g['passes']],
            'similar_failed': [g for g in similar if not g['passes']], 'judge_error': judge_error, 'calls': calls}
