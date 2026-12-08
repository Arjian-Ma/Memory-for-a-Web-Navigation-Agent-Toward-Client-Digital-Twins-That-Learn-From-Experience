"""The four planning agents. Each returns the same plan object (see the "Plan format" section of the prompts doc).

1 same-task planner: copies the shortest stored route of the matched pass (code, no model call).
2 exploration planner: picks a site-map page per subgoal (one call), then the shortest known route through them.
3 failure planner: reads the failed attempts and picks a new target and pages to avoid (one call).
4 similar-task planner: marks each step of similar passes follow / adapt / explore (one call).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from browser_agent.memory.simple_memory import core_goal
from browser_agent.redesign import llm, prompts
from browser_agent.redesign.filter_agent import SCENARIOS
from browser_agent.redesign.routes import ROUTE_ACTIONS, describe, first_line, for_prompt, generic_label, page_of
from browser_agent.sitemap.keys import key_path, template

ALIASES_PATH = Path(__file__).with_name('aliases.json')
START_PAGE = '/'
STATUSES = ('follow', 'adapt', 'explore')


def aliases(key: str | None) -> list:
    """Every address of the same page (checked in a browser), the key itself first."""
    if not key:
        return []
    try:
        groups = json.loads(ALIASES_PATH.read_text()).get('groups') or []
    except (OSError, ValueError):
        groups = []
    for group in groups:
        if key in group:
            return [key] + [k for k in group if k != key]
    return [key]


class SiteRoutes:
    """The Website DB as planners use it: page search, titles and shortest known routes."""

    def __init__(self, planner):
        self.planner = planner

    @classmethod
    def open(cls):
        from browser_agent.sitemap.plan import Planner
        from browser_agent.sitemap.store import SiteMap
        site = SiteMap.open_existing()
        if not site:
            return None
        # Loaded once per process and used by every task; the chat runs each task in its own thread, so the
        # (read-only) connection must not be tied to the thread that opened it.
        import sqlite3
        site.db.close()
        site.db = sqlite3.connect(site.path, check_same_thread=False)
        return cls(Planner(site))

    def title(self, key) -> str:
        page = self.planner.pages.get(key) or {}
        return page.get('title') or page.get('page_type') or ''

    def has_link(self, page: str | None, label) -> bool:
        """Does the site map know a link with this label on this page?"""
        want = ' '.join(str(label or '').split()).casefold()
        return bool(want) and any(' '.join(str(l).split()).casefold() == want
                                  for _, l, _, _ in getattr(self.planner, 'graph', {}).get(page, ()))

    def known(self, key) -> bool:
        return bool(key) and key in self.planner.pages

    def candidates(self, query: str, limit: int = 20) -> list:
        found = self.planner.search(query, limit)
        out = []
        for n, (score, key) in enumerate(found, 1):
            page = self.planner.pages.get(key) or {}
            out.append({'id': n, 'key': key, 'title': page.get('title') or '', 'page_type': page.get('page_type'),
                        'address': key_path(key), 'summary': (page.get('summary') or '')[:300],
                        'links_that_lead_here': sorted((self.planner.incoming or {}).get(key, ()))[:5],
                        'visited': bool(page.get('visits'))})
        return out

    def path(self, start: str, target: str, max_steps: int = 6, avoid=()) -> list | None:
        """Cheapest known click path. Like the site map's own search, but links with a generic label ("See more")
        cost much more: a page has many of them and the map cannot say which one it saw."""
        import heapq
        import math
        if start == target:
            return []
        queue, best = [(0.0, 0, start, [])], {start: 0.0}
        while queue:
            cost, steps, page, route = heapq.heappop(queue)
            if page == target:
                return route
            if steps >= max_steps or (template(page) and page != start):
                continue
            for weight, label, to_page, verified in self.planner.graph.get(page, ()):
                if to_page in avoid and to_page != target:
                    continue          # never pass through a page the task should reach later
                new = cost + weight + (3.0 if generic_label(label) else 0.0)
                if new < best.get(to_page, math.inf):
                    best[to_page] = new
                    heapq.heappush(queue, (new, steps + 1, to_page, route + [(page, label, to_page, verified)]))
        return None

    def route(self, start: str | None, target: str | None, avoid=()) -> list | None:
        """Shortest known route as plan steps; [] when already there; None when unknown. The route never passes
        through a page in avoid."""
        if not start or not target:
            return None
        path = self.path(start, target, avoid=set(avoid)) if hasattr(self.planner, 'graph') else self.planner.path(start, target)
        if path is None:
            return None
        return [{'on': a, 'on_title': self.title(a), 'do': 'click', 'label': label, 'to': b, 'to_title': self.title(b),
                 'status': 'follow', 'replay': bool(verified) and not generic_label(label), 'verified': bool(verified),
                 'source': 'site_map', **({'note': f"several links say '{label}': take the one that leads to {self.title(b) or b}"}
                                          if generic_label(label) else {})}
                for a, label, b, verified in path]


# ---------------------------------------------------------------- shared helpers
def _number(steps: list) -> list:
    return [{**s, 'n': n} for n, s in enumerate(steps, 1)]


def _finish_when(final_desc: str, constraints: list) -> str:
    return f'The final page is {final_desc}' + (f" and shows: {'; '.join(constraints)}." if constraints else '.')


def _explore_step(on: str | None, to_desc: str, note: str = '') -> dict:
    return {'on': on, 'on_title': '', 'do': 'explore', 'label': '', 'to': to_desc, 'to_title': '', 'status': 'explore',
            'replay': False, 'note': note}


def route_through(site: SiteRoutes | None, start: str | None, targets: list, subgoals: list, constraints: list,
                  later=()) -> list:
    """Site-map routes from start through each target in order; an explore step where no route is known.
    A route to one target never passes through a target that comes after it (or a page in later)."""
    steps, here = [], start
    for i, (target, sub) in enumerate(zip(targets, subgoals)):
        avoid = {t for t in list(targets[i + 1:]) + list(later) if t and t != target}
        part = site.route(here, target, avoid) if site and target else None
        if part is None:
            to = describe(target, site.title(target) if site and target else '') if target else sub['page']
            note = 'Search, filter and sort here to meet: ' + '; '.join(constraints) if target and template(target) in ('search', 'product') and constraints else ''
            steps.append(_explore_step(here, to, note))
        else:
            steps += part
        here = target or None
    return steps


SEARCH_TERM = re.compile(r'\bsearch(?:ing)?\s+(?:amazon\s+)?for\s+["“\']([^"”\']{1,80})["”\']', re.I)


def product_search(goal: str) -> str | None:
    """The quoted product-search term of a task ('Search for "desk lamp" ...'); None for Help searches."""
    match = SEARCH_TERM.search(goal or '')
    return match.group(1).strip() if match and not re.search(r'\bhelp\b', goal, re.I) else None


def search_route(goal: str, site, start: str | None, targets: list, subgoals: list, constraints: list) -> list | None:
    """For a product search: type the term in the search box, submit, then go on from the results page.
    Rewrites the final target to the results page when the task finishes on results. None when no search."""
    term = product_search(goal)
    if not term or start != START_PAGE:
        return None
    final = targets[-1]
    if final is None or template(final) in ('search', 'product') or re.search(r'\bresults?\b', subgoals[-1]['page'], re.I):
        if not (final and template(final) == 'product'):
            targets[-1] = final = 'search:/s'
    steps = [{'on': START_PAGE, 'on_title': '', 'do': 'fill', 'label': 'Search Amazon', 'value': term, 'to': START_PAGE,
              'to_title': '', 'status': 'follow', 'replay': True, 'source': 'search'},
             {'on': START_PAGE, 'on_title': '', 'do': 'press', 'label': 'Search Amazon', 'value': 'Enter', 'to': 'search:/s',
              'to_title': 'search results', 'status': 'follow', 'replay': True, 'source': 'search'}]
    if final != 'search:/s':
        steps += route_through(site, 'search:/s', [final], [subgoals[-1]], constraints)
    return steps


def make_plan(scenario: int, info: dict, steps: list, targets: list, *, avoid=(), extra=None) -> dict:
    final = targets[-1] if targets else None
    steps = _number(steps)
    replayable = bool(steps) and all(s.get('replay') for s in steps)
    final_desc = describe(final, next((s.get('to_title') for s in reversed(steps) if s.get('to') == final), '')) if final \
        else info['subgoals'][-1]['page']
    plan = {'scenario': SCENARIOS[scenario], 'mode': 'replay' if replayable else 'guide',
            'subgoals': info['subgoals'], 'targets': targets, 'goal_pages': aliases(final),
            'steps': steps, 'avoid': list(avoid), 'finish_when': _finish_when(final_desc, info['constraints'])}
    plan.update(extra or {})
    return plan


def _check_picks(subgoals: list, candidates: dict):
    def check(data):
        picks = data.get('picks') if isinstance(data, dict) else None
        if not isinstance(picks, list):
            raise ValueError('Return {"picks": [...]}.')
        chosen = {}
        for item in picks:
            if not isinstance(item, dict) or type(item.get('subgoal')) is not int:
                continue
            options = candidates.get(str(item['subgoal'])) or []
            pid = item.get('id')
            if pid is None:
                chosen[item['subgoal']] = None
            elif type(pid) is int and 1 <= pid <= len(options):
                chosen[item['subgoal']] = options[pid - 1]['key']
            else:
                raise ValueError(f"Subgoal {item['subgoal']}: id {pid} is not one of its candidates.")
        return {**data, 'chosen': [chosen.get(s['n']) for s in subgoals]}
    return check


def _subgoal_candidates(site: SiteRoutes, goal: str, subgoals: list, exclude=()) -> dict:
    out = {}
    for sub in subgoals:
        query = sub['page'] + (' ' + core_goal(goal) if sub['kind'] == 'final' else '')
        options = [c for c in site.candidates(query, 30) if c['key'] not in exclude][:20]
        out[str(sub['n'])] = [{**c, 'id': n} for n, c in enumerate(options, 1)]
    return out


def _public(candidates: dict) -> dict:
    return {n: [{k: v for k, v in c.items() if k != 'key'} for c in options] for n, options in candidates.items()}


# ---------------------------------------------------------------- 1 same task
def _core(goal: str) -> str:
    return ' '.join(core_goal(goal or '').split()).casefold().rstrip('.')


def same_task(info: dict, start: str = START_PAGE, goal: str = '') -> dict:
    """Replays a pass of the best-matching task only: the exact goal if it is there, else the "same" task ranked
    highest by retrieval. Passes of different tasks are never pooled."""
    groups = [g for g in info['same'] if g['passes']]
    group = next((g for g in groups if goal and _core(g['goal']) == _core(goal)), groups[0])
    passes = sorted(group['passes'], key=lambda p: (p['route_len'], p.get('created_at') or ''))
    best = passes[0]
    steps = [{**s, 'status': 'follow', 'replay': True} for s in best['route']]
    return make_plan(1, info, steps, [best['final_page']],
                     extra={'source_run': best['run_id'], 'source_goal': best['goal'], 'calls': []})


# ---------------------------------------------------------------- 2 exploration
def exploration(info: dict, goal: str, site: SiteRoutes | None, start: str = START_PAGE) -> dict:
    subgoals = info['subgoals']
    if not site:
        return make_plan(2, info, [_explore_step(start, subgoals[-1]['page'])], [None] * len(subgoals),
                         extra={'calls': [], 'note': 'No site map: the decision agent explores.'})
    candidates = _subgoal_candidates(site, goal, subgoals)
    payload = {'task': goal, 'subgoals': subgoals, 'constraints': info['constraints'], 'candidates': _public(candidates)}
    try:
        data, calls = llm.call_json('exploration_planner', prompts.EXPLORATION_PLANNER, payload,
                                    validate=_check_picks(subgoals, candidates))
        targets, reasons = data['chosen'], data.get('picks')
    except llm.ModelError as exc:
        calls, reasons = exc.calls, 'model unavailable: keyword ranking'
        targets = [None] * (len(subgoals) - 1) + [(candidates.get(str(subgoals[-1]['n'])) or [{}])[0].get('key')]
    steps = search_route(goal, site, start, targets, subgoals, info['constraints'])
    if steps is None:
        steps = route_through(site, start, targets, subgoals, info['constraints'])
    return make_plan(2, info, steps, targets, extra={'calls': calls, 'picks': reasons})


# ---------------------------------------------------------------- 3 failure
def _wrong_page(failure: dict) -> bool:
    reason = (failure.get('judge_reason') or '').lower()
    return failure.get('cause') == 'wrong_page' or 'path differs' in reason or 'title differs' in reason


def _check_failure_plan(subgoals: list, candidates: dict, failed_pages: set, pass_pages: set, passes: list):
    picks = _check_picks(subgoals, candidates)

    def check(data):
        data = picks(data)
        avoid = []
        for item in data.get('avoid') or []:
            page = page_of(item.get('page')) if isinstance(item, dict) else None
            if page and page in failed_pages and page not in pass_pages and page not in ('/', 'search:/s') \
                    and page not in data['chosen']:
                avoid.append({'page': page, 'why': str(item.get('why') or '')[:160]})
        borrowed = []
        for item in data.get('borrow') or []:
            if not isinstance(item, dict) or type(item.get('from_pass')) is not int or not 1 <= item['from_pass'] <= len(passes):
                continue
            route = passes[item['from_pass'] - 1]['route']
            wanted = {s for s in item.get('steps') or [] if type(s) is int}
            borrowed += [{**s, 'status': 'follow', 'replay': False, 'from_task': item['from_pass']} for s in route if s['n'] in wanted]
        return {**data, 'avoid_checked': avoid, 'borrowed': borrowed}
    return check


def failure(info: dict, goal: str, site: SiteRoutes | None, start: str = START_PAGE) -> dict:
    subgoals = info['subgoals']
    failures = [f for g in info['same'] for f in g['failures']][-5:]
    passes = [min(g['passes'], key=lambda p: p['route_len']) for g in info['similar']][:3]
    failed_pages = {p for f in failures for p in [f['final_page']] + [s['on'] for s in f['route']] + [s['to'] for s in f['route']] if p}
    pass_pages = {p for s in passes for p in [s['final_page']] + [x['on'] for x in s['route']] + [x['to'] for x in s['route']] if p}
    wrong = {f['final_page'] for f in failures if _wrong_page(f)} - {p['final_page'] for p in passes}
    candidates = _subgoal_candidates(site, goal, subgoals, exclude=wrong) if site else {str(s['n']): [] for s in subgoals}
    payload = {'task': goal, 'subgoals': subgoals, 'constraints': info['constraints'],
               'failures': [{'final_page': describe(f['final_page'], f.get('final_title') or ''), 'route': for_prompt(f['route'])[:15],
                             'judge_reason': f.get('judge_reason'), 'failed_step': f.get('failed_step'),
                             'reflection': f.get('reflection')} for f in failures],
               'similar_passes': [{'index': n, 'goal': p['goal'], 'route': for_prompt(p['route'])} for n, p in enumerate(passes, 1)],
               'candidates': _public(candidates)}
    try:
        data, calls = llm.call_json('failure_planner', prompts.FAILURE_PLANNER, payload,
                                    validate=_check_failure_plan(subgoals, candidates, failed_pages, pass_pages, passes))
    except llm.ModelError as exc:
        plan = exploration(info, goal, site, start)
        plan.update(scenario=SCENARIOS[3], calls=exc.calls + plan.get('calls', []), note='failure planner unavailable; explored instead')
        plan['avoid'] = [{'page': p, 'why': 'earlier attempts ended here and failed'} for p in sorted(wrong)]
        return plan
    targets, borrowed = data['chosen'], data['borrowed']
    steps = None if borrowed else search_route(goal, site, start, targets, subgoals, info['constraints'])
    if steps is None:
        steps = assemble(site, start, targets, subgoals, info['constraints'], borrowed)
    return make_plan(3, info, steps, targets, avoid=data['avoid_checked'],
                     extra={'calls': calls, 'diagnosis': str(data.get('diagnosis') or '')[:300], 'picks': data.get('picks')})


def _join(site, here: str | None, borrowed: list) -> int | None:
    """The first borrowed step that can be taken from `here`: it is on this page, or this page has a link with
    the same label (a site-wide link such as "Customer Service" is on most pages)."""
    for k, step in enumerate(borrowed):
        if step.get('on') == here:
            return k
        if here and site and step.get('do') == 'click' and site.has_link(here, step.get('label')):
            return k
    return None


def assemble(site, start: str, targets: list, subgoals: list, constraints: list, borrowed: list) -> list:
    """Required pages first, in the task's order; then the borrowed steps, joined where they fit the page
    reached; then the rest of the way to the final page."""
    steps, here = [], start
    required = [(t, sub) for t, sub in zip(targets, subgoals) if sub['kind'] != 'final']
    for i, (target, sub) in enumerate(required):
        steps += route_through(site, here, [target], [sub], [], later=[t for t, _ in required[i + 1:]] + [targets[-1]])
        here = target or None
    final, final_sub = targets[-1], subgoals[-1]
    if borrowed:
        k = _join(site, here, borrowed)
        if k is not None:
            first = dict(borrowed[k])
            if first.get('on') != here:
                first.update(on=here, on_title='', note=(first.get('note') or '') + ' (same link, from this page)')
            part = [first] + borrowed[k + 1:]
        else:
            part = (route_through(site, here, [borrowed[0]['on']], [{'n': 0, 'page': borrowed[0]['on'], 'kind': 'required'}], [])
                    if borrowed[0].get('on') else []) + borrowed
        steps += part
        here = part[-1].get('to') or here
    if final and here != final:
        steps += route_through(site, here, [final], [final_sub], constraints)
    elif not final and not borrowed:
        steps.append(_explore_step(here, final_sub['page']))
    return steps


# ---------------------------------------------------------------- 4 similar
def _check_similar(passes: list):
    labels = {first_line(s.get('label')).casefold() for p in passes for s in p['route'] if s.get('label')}

    def check(data):
        raw = data.get('steps') if isinstance(data, dict) else None
        if not isinstance(raw, list) or not raw:
            raise ValueError('Return {"steps": [...], "finish_when": "..."} with at least one step.')
        steps = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            status = item.get('status') if item.get('status') in STATUSES else 'explore'
            do = item.get('do') if item.get('do') in ROUTE_ACTIONS else 'explore'
            label = first_line(item.get('label'))
            if status != 'explore' and (do == 'explore' or label.casefold() not in labels):
                status, do, label = 'explore', 'explore', ''     # never a label the routes did not show
            if status == 'adapt' and not str(item.get('value') or '').strip():
                status = 'follow'
            if status == 'explore':
                do, label = 'explore', ''
            on, to = str(item.get('on') or ''), str(item.get('to') or '')
            steps.append({'on': page_of(on), 'on_title': on.split(' (', 1)[1].rstrip(')') if ' (' in on else '',
                          'do': do, 'label': label, 'value': (str(item['value']).strip()[:80] if item.get('value') not in (None, '') else None),
                          'to': page_of(to) if do != 'explore' else to[:160],
                          'to_title': to.split(' (', 1)[1].rstrip(')') if ' (' in to and do != 'explore' else '',
                          'status': status, 'replay': False, 'from_task': item.get('from_task'),
                          'note': str(item.get('note') or '')[:160]})
        if not steps:
            raise ValueError('No usable steps.')
        return {'steps': steps, 'finish_when': str(data.get('finish_when') or '')[:300]}
    return check


def similar(info: dict, goal: str, site: SiteRoutes | None, start: str = START_PAGE) -> dict:
    passes = [min(g['passes'], key=lambda p: p['route_len']) for g in info['similar']][:3]
    payload = {'task': goal, 'subgoals': info['subgoals'], 'constraints': info['constraints'],
               'similar': [{'id': n, 'goal': p['goal'], 'judge_reason': p.get('judge_reason'), 'route': for_prompt(p['route'])}
                           for n, p in enumerate(passes, 1)]}
    try:
        data, calls = llm.call_json('similar_planner', prompts.SIMILAR_PLANNER, payload, validate=_check_similar(passes))
    except llm.ModelError as exc:
        plan = exploration(info, goal, site, start)
        plan.update(scenario=SCENARIOS[4], calls=exc.calls + plan.get('calls', []), note='similar planner unavailable; explored instead')
        return plan
    steps, here = [], start
    for step in data['steps']:
        target = page_of(step['to']) if step['status'] == 'explore' else None
        part = site.route(here, target) if site and target and site.known(target) else None
        if part:
            steps += [{**s, 'note': 'site-map route to an explore point'} for s in part]
            here = target
            continue
        steps.append(step)
        if step['do'] != 'explore' and step.get('to'):
            here = step['to']
    final = next((s['to'] for s in reversed(steps) if s['do'] != 'explore' and s.get('to')), None)
    last_explore = steps[-1]['do'] == 'explore'
    targets = [None] * (len(info['subgoals']) - 1) + [None if last_explore else final]
    plan = make_plan(4, info, steps, targets, extra={'calls': calls, 'similar_runs': [p['run_id'] for p in passes]})
    if data['finish_when']:
        plan['finish_when'] = data['finish_when']
    return plan


# ---------------------------------------------------------------- dispatch and re-planning
def plan_for(info: dict, goal: str, site: SiteRoutes | None, start: str = START_PAGE) -> dict:
    scenario = info['scenario']
    if scenario == 1:
        return same_task(info, start, goal)
    if scenario == 3:
        return failure(info, goal, site, start)
    if scenario == 4:
        return similar(info, goal, site, start)
    return exploration(info, goal, site, start)


def replan(plan: dict, here: str | None, site: SiteRoutes | None, reached: int = 0) -> list | None:
    """New steps from the current page to the targets not reached yet (graph search, no model call)."""
    targets = [t for t in (plan.get('targets') or [])[reached:]]
    if not site or not here or not any(targets):
        return None
    subgoals = (plan.get('subgoals') or [])[reached:]
    steps = route_through(site, here, targets, subgoals, [])
    return None if all(s['do'] == 'explore' for s in steps) and len(steps) == len(targets) else steps
