"""Small local lexical RAG memory for previous web-agent attempts."""
from __future__ import annotations
import json
import math
import re
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

STOP = set('a an and are as at be by can do for from how i if in is it its of on or page report task that the then this to was what whether with you your'.split())

# Generic navigation verbs and site words carry no information about which page a task needs.
RETRIEVAL_STOP = STOP | set('go goes open find navigate visit finish start starting land reach amazon home using use'.split())
# Constraint clauses ("Do not change any setting ...", "without changing ...") repeat across tasks.
CONSTRAINT = re.compile(r"(?:\b(?:do not|don't|never)\b|\bwithout\b)[^.;]*[.;]?", re.I)


def tokenize(text):
    return [x for x in re.findall(r'[a-z0-9]+', str(text).lower()) if len(x) > 1 and x not in STOP]


def core_goal(text) -> str:
    """The part of a goal that names the destination: constraint clauses removed."""
    return ' '.join(CONSTRAINT.sub(' ', str(text or '')).split())


def retrieval_terms(text):
    return [x for x in tokenize(text) if x not in RETRIEVAL_STOP]


PERSONAL = re.compile(r'[\w.+-]+@[\w-]+\.[\w.]+|\+?\d[\d\s().-]{5,}\d')
GREETING = re.compile(r'^(hello|hi|hey|welcome)\b.*$', re.I | re.M)


def safe_label(text, limit=80) -> str:
    """A control label or page title without greetings (which carry the account name), emails or long numbers."""
    text = GREETING.sub(' ', str(text or ''))
    text = PERSONAL.sub('[redacted]', text)
    text = ' '.join(text.split())
    return text[:limit].rstrip() + ('…' if len(text) > limit else '')


NAVIGATION_WORDS = set('''
a about account accounts add com address addresses advertising again alexa all amazon and app apps archived
assistance audible back balance basics best books browse browsing business buy by cancel card cards cart
center change chat communication contact content continue control credit customer customers deals default
delete deliveries delivery department departments details devices digital display down e edit email
english family find for from gift gifting go handmade has help history home household in information
invoice items join kindle language learn list lists login lockers mail manage manager media membership
memberships message messages more music my name new notification notifications of on options or order
orders other out page password passwords payment payments personal photos policy preferences prime
privacy profile profiles program purchase recently refund refunds registries registry remove request
return returns reviews save saved search security see seller sellers service services set settings
shipping shop shopping show sign site status store subscribe subscriptions support the to today today's
todays track transactions up update us video view wallet watch watchlist your youre
'''.split())


def navigation_label(text, limit=60) -> str:
    """For account pages: a label or title kept only if every word is navigation vocabulary.

    Account pages show names, addresses and payment details in clickable cards; only generic
    navigation labels ("Your Account", "Login & security") are safe to store in memory.
    """
    lines = [line for line in GREETING.sub(' ', str(text or '')).split('\n') if line.strip()]
    label = safe_label(lines[0] if lines else '', limit)  # a card's title line, not its description
    words = re.findall(r"[a-z']+|\d", label.lower().replace('…', ''))
    if not words or any(w.isdigit() or w.strip("'") not in NAVIGATION_WORDS for w in words):
        return ''
    return label


def page_id(url) -> str:
    """Page identity for exploration: path plus the parameters that select content."""
    from urllib.parse import parse_qsl
    parts = urlsplit(url or '')
    path = re.sub(r'/ref=[^/]*', '', parts.path) or '/'
    params = dict(parse_qsl(parts.query))
    keep = [f'{k}={params[k]}' for k in ('nodeId', 'node', 'k') if params.get(k)]
    return path + ('?' + '&'.join(keep) if keep else '')


def explored_pages(traces, limit=15) -> list:
    """Pages visited by earlier failed attempts of the current task, most visited first."""
    pages = {}
    for number, trace in enumerate(traces, 1):
        actions = trace.get('actions') or []
        for entry in actions:
            observation = entry.get('observation') or {}
            if not observation.get('url'):
                continue
            key = page_id(observation['url'])
            info = pages.setdefault(key, {'page': key, 'title': navigation_label(observation.get('title'), 90),
                                          'visits': 0, 'attempts': [], 'ended_attempts': []})
            info['visits'] += 1
            if number not in info['attempts']:
                info['attempts'].append(number)
        final = (trace.get('final_page') or {}).get('url') or ((actions[-1].get('observation') or {}).get('url') if actions else '')
        if final:
            key = page_id(final)
            pages.setdefault(key, {'page': key, 'title': navigation_label((trace.get('final_page') or {}).get('title'), 90),
                                   'visits': 0, 'attempts': [number], 'ended_attempts': []})['ended_attempts'].append(number)
    return sorted(pages.values(), key=lambda p: (-len(p['ended_attempts']), -p['visits']))[:limit]


def retrieve(records, goal, category='', limit=3):
    """BM25 over goal, category, reflection text and legacy structured facts."""
    records=active_memories(records)
    docs=[retrieval_terms(' '.join([core_goal(r.get('goal','')),r.get('category',''),core_goal(r.get('reflection','')),
                                    ' '.join(r.get('facts',[]))])) for r in records]
    query=retrieval_terms(core_goal(goal)+' '+category)
    if not docs or not query: return []
    avg=sum(len(d) for d in docs)/len(docs) or 1
    df=Counter(word for doc in docs for word in set(doc))
    ranked=[]
    for rec,doc in zip(records,docs):
        freq=Counter(doc);score=0.0
        for term in set(query):
            if not freq[term]: continue
            idf=math.log(1+(len(docs)-df[term]+0.5)/(df[term]+0.5))
            score+=idf*freq[term]*2.2/(freq[term]+1.2*(0.25+0.75*len(doc)/avg))
        if score>0: ranked.append((score,rec))
    ranked.sort(key=lambda x:(-x[0],x[1]['memory_id']))
    return [{**record, 'score':round(score,3)} for score,record in ranked[:limit]]


def active_memories(records):
    """Keep immutable revisions in the log but retrieve only latest versions."""
    superseded={r.get('supersedes_memory_id') for r in records if r.get('supersedes_memory_id')}
    return [r for r in records if r.get('memory_id') not in superseded]


def is_reflection_memory(record):
    """Accept both generated legacy records and the evidence/strategy format."""
    if not isinstance(record,dict): return False
    required=('memory_id','task_id','goal','reflection','reflection_model')
    if not all(isinstance(record.get(k),str) and record[k].strip() for k in required): return False
    return (record.get('reflection_format') == 'evidence_strategy_v2'
            or isinstance(record.get('reflection_fields'),dict))


def _local_trace(path):
    """A recorded trace path, also when it was recorded on another machine or the runs folder moved."""
    if not path:
        return None
    from browser_agent.paths import ROOT
    text = str(path)
    for candidate in (Path(text), ROOT / text.split('/browser-agent/', 1)[-1], ROOT / 'runs' / Path(text).parent.name / Path(text).name):
        if candidate.exists():
            return candidate
    return None


def _first_line(label):
    return ' '.join(str(label or '').split('\n')[0].split()).casefold()


def shortest_route(route, trace_path=None):
    """Remove detours from a successful route: loops back to an earlier page, and clicks that were already
    available on an earlier page of the route. Steps that change filters or sorting are never skipped."""
    from browser_agent.agents.browser_prompt import link_target_key
    steps = [s for s in (route or {}).get('steps') or [] if s.get('execution') in (None, 'succeeded') and s.get('action') != 'done']
    if not steps:
        return route
    entries = {}
    trace_file = _local_trace(trace_path)
    if trace_file:
        try:
            entries = {e.get('step'): e for e in json.loads(trace_file.read_text()).get('actions') or []}
        except (OSError, ValueError):
            entries = {}

    def page_key(step):
        obs = (entries.get(step.get('step')) or {}).get('observation') or {}
        if obs.get('url'):
            return link_target_key(obs['url']) or obs['url']
        return None if step.get('page_path') in (None, '', '/s') else step.get('page_path')

    # Loops: coming back to a page means everything since the first visit was a detour.
    kept = []
    for step in steps:
        key = page_key(step)
        # Several actions on one page in a row (type, then press Enter) are not a loop.
        if not (kept and key and page_key(kept[-1]) == key):
            first = next((i for i, s in enumerate(kept) if key and page_key(s) == key), None)
            if first is not None:
                kept = kept[:first]
        kept.append(step)

    def chosen(step):
        entry = entries.get(step.get('step')) or {}
        controls = (entry.get('observation') or {}).get('controls') or []
        index = (entry.get('action') or {}).get('index')
        return controls[index] if type(index) is int and 0 <= index < len(controls) else None

    def available(step_on, target):
        controls = ((entries.get(step_on.get('step')) or {}).get('observation') or {}).get('controls') or []
        label, href = _first_line(target.get('label')), link_target_key(target.get('href'))
        return any(_first_line(c.get('label')) == label and (not href or link_target_key(c.get('href')) == href) for c in controls)

    def navigation_only(part):
        # Only plain clicks that moved to a different page may be skipped (never filters, sorts or form input).
        for s in part:
            if s.get('action') != 'click' or not s.get('next_page_path'):
                return False
            if s.get('page_path') == '/s' and s.get('next_page_path') == '/s':   # a filter or sort on results
                return False
        return True

    short, i = [], 0
    while i < len(kept):
        jump = i
        if entries:
            for k in range(len(kept) - 1, i, -1):
                target = chosen(kept[k])
                if kept[k].get('action') == 'click' and target and navigation_only(kept[i:k]) and available(kept[i], target):
                    jump = k
                    break
        step = dict(kept[jump])
        if jump != i:
            step.update({key: kept[i].get(key) for key in ('page_path', 'page_title', 'page_type')})
        short.append(step)
        i = jump + 1
    if len(short) == len(steps):
        return route
    return {**route, 'steps': short, 'trimmed_from_steps': len(steps),
            'note': (route.get('note') or '') + ' Detours were removed: this is the shortest path through the pages the passing attempt visited.'}


def prefer_short_routes(records, limit=3):
    """Among passes of the same task, show the shortest route first and drop routes that repeat another."""
    def length(r):
        return len((shortest_route(r.get('successful_route'), r.get('source_trace')) or {}).get('steps') or []) or 999
    order, groups = [], {}
    for r in records:
        if r.get('task_id') not in groups:
            order.append(r.get('task_id')); groups[r.get('task_id')] = []
        groups[r.get('task_id')].append(r)
    result = []
    for task in order:
        seen = set()
        for r in sorted(groups[task], key=length):
            route = shortest_route(r.get('successful_route'), r.get('source_trace')) or {}
            signature = tuple(str(s.get('target')) for s in route.get('steps') or [])
            if signature and signature in seen:
                continue
            seen.add(signature)
            result.append(r)
    return result[:limit]


def for_prompt(record):
    """Project either memory schema without requiring legacy facts."""
    keys=('memory_id','task_id','goal','category','facts','termination','judge_verdict',
          'reflection','reflection_format','provenance','score','successful_route','failed_trajectory')
    projected={key:record[key] for key in keys if key in record}
    if projected.get('successful_route'):
        projected['successful_route']=shortest_route(projected['successful_route'],record.get('source_trace'))
    if record.get('judge_verdict')=='fail' and not projected.get('failed_trajectory'):
        # Existing records may predate structured failed trajectories.
        from browser_agent.memory.outcome_memory import failed_attempt_steps
        steps=failed_attempt_steps(record.get('source_trace'),record.get('task_id'),record.get('goal'))
        if steps:
            projected['failed_trajectory']={'steps':steps,'note':'Recorded actions in a failed attempt; the verdict does not prove which action caused failure.'}
    return projected


def route_page(url):
    """Coarse page identity; never store query strings or account-specific paths."""
    path=urlsplit(url or '').path.lower()
    if path in ('', '/'): return 'home'
    if path == '/s': return 'product_search_results'
    if '/dp/' in path: return 'product_page'
    if 'contact-us' in path: return 'customer_service'
    if '/gp/help/' in path: return 'help'
    return 'other'


def route_action(entry):
    action=entry.get('action') or {}; kind=action.get('type')
    if kind not in ('click','fill','select','press'): return None
    controls=(entry.get('observation') or {}).get('controls') or []
    index=action.get('index')
    if type(index) is not int or not 0 <= index < len(controls): return None
    # Use a conservative allowlist, not arbitrary labels or user-entered text.
    label=str(controls[index].get('label') or '').strip().lower()
    allowed=('customer service','search amazon','search our help content','help','your orders')
    if label not in allowed: return None
    return {'page':route_page((entry.get('observation') or {}).get('url')),
            'action':kind,'control':label}


def failed_route(trace, verdict):
    """Record only observed actions and ensuing page types, never judge reasons."""
    if verdict != 'fail': return None
    actions=trace.get('actions') or []; steps=[]
    for i,entry in enumerate(actions):
        signature=route_action(entry)
        if not signature or entry.get('execution') not in ('succeeded','success','executed','ok',None): continue
        next_obs=(actions[i+1].get('observation') or {}) if i+1 < len(actions) else (trace.get('final_page') or {})
        steps.append({**signature,'step':entry.get('step'), 'next_page':route_page(next_obs.get('url'))})
    return {'verdict':'fail','steps':steps} if steps else None


def repeated_routes(history, routes):
    """Find a matching prior failed-route prefix; advisory, not a hard block."""
    current=[s for e in history if e.get('execution') in ('succeeded','success','executed','ok',None) and (s:=route_action(e))]
    warnings=[]
    for route in routes or []:
        steps=route.get('steps') or []
        signatures=[{k:s.get(k) for k in ('page','action','control')} for s in steps]
        if not current or len(current)>=len(signatures) or current != signatures[:len(current)]: continue
        nxt=steps[len(current)]
        warnings.append({'matched_steps':len(current),'next_failed_action':{k:nxt.get(k) for k in ('page','action','control')},
                         'observed_next_page':nxt.get('next_page'),'verdict':'fail',
                         'note':'This action appeared in a failed attempt; that does not prove it caused failure. Consider a different available route.'})
    return warnings[:5]


def task_failed_routes(records, task, limit=20):
    """Use saved structured routes, or derive legacy ones from their own traces."""
    routes=[]
    for record in records:
        if record.get('task_id') != task.get('id') or record.get('goal') != task.get('goal') or record.get('judge_verdict') != 'fail': continue
        route=record.get('failed_route')
        if not route and record.get('source_trace'):
            try:
                route=failed_route(json.loads(Path(record['source_trace']).read_text()), 'fail')
            except (OSError, ValueError, TypeError):
                continue
        if route: routes.append(route)
    return routes[-limit:]


def action_fact(step):
    action=step.get('action') or {}; kind=action.get('type','unknown'); obs=step.get('observation') or {}; controls=obs.get('controls') or []; idx=action.get('index')
    label=controls[idx].get('label','') if type(idx) is int and 0 <= idx < len(controls) else ''
    # The clicked control's label, without greetings, emails or long numbers; never typed values or page text.
    target=navigation_label(label, 60)
    if kind=='done': return None
    return f"{kind}"+(f" on '{target}'" if target else ' on a page control')+f" ({step.get('execution','unknown')})"


def load(path):
    path=Path(path)
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []


def append(path, record):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('a',encoding='utf-8') as f: f.write(json.dumps(record,ensure_ascii=False)+'\n')


