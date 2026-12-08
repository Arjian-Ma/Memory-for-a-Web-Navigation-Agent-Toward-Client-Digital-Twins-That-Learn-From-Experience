"""Fill the site map from what the agent already saw: every recorded page, its links, and every click."""
from __future__ import annotations

import json
from pathlib import Path

from browser_agent.paths import ROOT
from browser_agent.sitemap.keys import clean_label, norm, page_key, safe_to_click, sensitive, strict_labels, template


import re

DELIVERY_HEADER = re.compile(r'\b(?:deliver(?:ing|y|s)?|ship(?:ping)?) to\b[^.|]{0,40}?(?:\b\d{5}(?:-\d{4})?\b|update location|$)|'
                             r'\b\d{5}(?:-\d{4})?\b', re.I)


def record_page(site, observation: dict, *, visited: bool, source: str, explored: bool = False) -> str | None:
    """Store a page (title, outline for non-account pages) and the destinations of its links (from their addresses)."""
    from browser_agent.agents.browser_prompt import summarize_page
    from browser_agent.memory.simple_memory import navigation_label, safe_label
    key = page_key(observation.get('url'))
    if not key:
        return None
    secret = sensitive(key)
    title = navigation_label(observation.get('title'), 120) if secret else safe_label(observation.get('title'), 120)
    outline = ''
    if not secret and observation.get('text'):
        outline = safe_label(summarize_page(observation, '', max_chars=1500)['visible_text_excerpt'], 1500)
        outline = DELIVERY_HEADER.sub(' ', outline)   # the header names the delivery city and ZIP code
    site.upsert_page(key, url=observation.get('url'), title=title, outline=outline, visited=visited, explored=explored)
    for control in observation.get('controls') or []:
        if control.get('type') != 'a' or not control.get('href'):
            continue
        target = page_key(control['href'])
        label = clean_label(control.get('label'), on_sensitive_page=strict_labels(key))
        if target and label and safe_to_click(label):
            site.add_link(key, label, 'link', target, verified=False, source=source)
    return key


def revealed_labels(before: dict, after: dict, *, on_sensitive_page: bool) -> list:
    seen = {norm(c.get('label')) for c in before.get('controls') or []}
    labels = []
    for control in after.get('controls') or []:
        if norm(control.get('label')) in seen:
            continue
        label = clean_label(control.get('label'), on_sensitive_page=on_sensitive_page)
        if label and label not in labels:
            labels.append(label)
    return labels


def harvest_trace(site, trace: dict) -> int:
    """Record every page of a run and every successful click with the page it actually led to."""
    clicks = 0
    actions = trace.get('actions') or []
    for i, entry in enumerate(actions):
        observation = entry.get('observation') or {}
        key = record_page(site, observation, visited=True, source='trace_href')
        if not key:
            continue
        action = entry.get('action') or {}
        if action.get('type') != 'click' or entry.get('execution') != 'succeeded':
            continue
        control = next((c for c in observation.get('controls') or [] if c.get('index') == action.get('index')), None)
        following = (actions[i + 1].get('observation') if i + 1 < len(actions) else trace.get('final_page')) or {}
        target = page_key(following.get('url'))
        label = clean_label((control or {}).get('label'), on_sensitive_page=strict_labels(key))
        if not control or not target or not label:
            continue
        kind = 'link' if control.get('type') == 'a' else (control.get('type') or 'control')
        if target == key:
            if template(key):
                continue    # e.g. one product page to another: same template, not a menu on the same page
            shown = revealed_labels(observation, following, on_sensitive_page=strict_labels(key))
            if shown:   # a menu or "See all" on the same page
                site.add_reveal(key, label, shown)
                site.add_link(key, label, 'expander', key, verified=True, source='trace_click')
            continue
        site.add_link(key, label, kind, target, verified=True, source='trace_click')
        clicks += 1
    final = trace.get('final_page') or {}
    if final.get('url'):
        record_page(site, final, visited=True, source='trace_href')
    return clicks


TASK_RUN_PREFIXES = ('v3-', 'goal-')


def harvest(site, runs_dir=None, *, verbose=True, skip_task_runs=False) -> dict:
    """skip_task_runs leaves out runs of benchmark tasks (v3-*, goal-*), so an experiment's site map does not
    contain routes found while solving the tasks it is evaluated on."""
    runs_dir = Path(runs_dir or ROOT / 'runs')
    site.db.execute('CREATE TABLE IF NOT EXISTS harvested (trace TEXT PRIMARY KEY, clicks INTEGER, at TEXT)')
    done = {row[0] for row in site.db.execute('SELECT trace FROM harvested')}
    totals = {'traces': 0, 'skipped_already_harvested': 0, 'clicks': 0, 'errors': 0}
    for path in sorted(runs_dir.glob('*/trace.json')):
        name = path.parent.name
        if skip_task_runs and name.startswith(TASK_RUN_PREFIXES):
            totals.setdefault('skipped_task_runs', 0)
            totals['skipped_task_runs'] += 1
            continue
        if name in done:
            totals['skipped_already_harvested'] += 1
            continue
        try:
            clicks = harvest_trace(site, json.loads(path.read_text()))
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            totals['errors'] += 1
            continue
        site.db.execute("INSERT OR REPLACE INTO harvested VALUES (?,?,datetime('now'))", (name, clicks))
        totals['traces'] += 1
        totals['clicks'] += clicks
        if totals['traces'] % 100 == 0:
            site.commit()
            if verbose:
                print(f"  {totals['traces']} traces harvested...", flush=True)
    site.commit()
    return totals
