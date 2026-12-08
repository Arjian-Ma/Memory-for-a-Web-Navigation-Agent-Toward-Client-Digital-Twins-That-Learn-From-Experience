"""Persist judged task outcomes separately from per-action memory."""
from browser_agent.paths import ROOT as PROJECT_ROOT
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

DB_PATH=PROJECT_ROOT/'action_memory'/'outcomes.sqlite3'
MATCHER_VERSION = 2


def canonical_page(url):
    """Keep page-defining parameters and omit common tracking/session parameters."""
    try: parts=urlsplit(url or '')
    except ValueError: return None
    if parts.scheme not in ('https','http') or (parts.hostname or '').lower() not in ('amazon.com','www.amazon.com'):
        return None
    ignored={'ref','ref_','qid','sr','crid','sprefix','dib','dib_tag','sushisessionid','tag','linkcode'}
    # On Amazon search results `ds` is an opaque request/session token; retain
    # substantive parameters such as k, s and rh so filters remain distinct.
    if parts.path.rstrip('/').lower() == '/s': ignored.add('ds')
    query=sorted((k.lower(),v) for k,v in parse_qsl(parts.query,keep_blank_values=True)
                 if k.lower() not in ignored and not k.lower().startswith(('ref_','pf_rd_','pd_rd_','utm_')))
    return urlunsplit(('https','www.amazon.com',parts.path or '/',urlencode(query),''))


def similarity(a,b):
    def tokens(text): return set(re.findall(r'[a-z0-9]+',str(text).lower()))
    x,y=tokens(a),tokens(b)
    # Avoid treating opposite actions or different quantities as the same task.
    critical={'add','remove','delete','change','update','create','find','report','open','close','not','never','without','only','one','two','three','four','five'}
    if (x & critical) != (y & critical) or {t for t in x if t.isdigit()} != {t for t in y if t.isdigit()}:
        return 0
    return len(x & y)/len(x | y) if x and y else 0


def failed_attempt_steps(trace_path, task_id, goal):
    """Return trace-derived action facts, never judge reasons or reference answers."""
    if not trace_path: return []
    try:
        from browser_agent.agents.agent import ROOT
        from browser_agent.memory.reflection import clean
        from browser_agent.memory.simple_memory import action_fact
        path=Path(trace_path).resolve()
        if path.name!='trace.json' or not path.is_relative_to((ROOT/'runs').resolve()): return []
        trace=json.loads(path.read_text())
        if trace.get('task_id')!=task_id or trace.get('goal')!=goal: return []
        task_file=ROOT/'tasks'/'amazon_goals_v2.json'
        tasks=json.loads(task_file.read_text()).get('tasks',[])
        category=next((t.get('category') for t in tasks if t.get('id')==task_id and t.get('goal')==goal),None)
        sensitive=category is None or category in {'account_navigation','address_navigation','account_and_history','preferences_and_settings'}
        rows=[]
        for entry in trace.get('actions',[]):
            action=entry.get('action') or {}; obs=entry.get('observation') or {}; controls=obs.get('controls') or []
            index=action.get('index'); label=controls[index].get('label','') if type(index) is int and 0<=index<len(controls) else ''
            row={'step':entry.get('step'),'action':action.get('type'),'execution':entry.get('execution'),
                 'target':action_fact(entry) if sensitive else clean(' '.join(str(label).split()),200)}
            if not sensitive and action.get('type')=='select': row['selected_option']=clean(action.get('value'),200)
            rows.append(row)
        return rows[-12:]
    except (OSError,ValueError,TypeError,KeyError): return []


class OutcomeStore:
    def __init__(self,path=None):
        self.path=Path(path or DB_PATH);self.path.parent.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS outcomes (run_id TEXT PRIMARY KEY, profile TEXT NOT NULL, task_id TEXT, goal TEXT NOT NULL, page TEXT NOT NULL, verdict TEXT NOT NULL, reflection TEXT, trace_path TEXT)')

    def save(self, *, run_id, profile, task_id, goal, url, verdict, reflection=None, trace_path=None):
        page=canonical_page(url)
        if verdict not in ('pass','fail','unjudged'): raise ValueError('Verdict must be pass, fail or unjudged.')
        if url and not page: raise ValueError('Final page must be an Amazon URL.')
        page=page or ''
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT INTO outcomes VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(run_id) DO UPDATE SET reflection=excluded.reflection,verdict=excluded.verdict,page=excluded.page',
                       (run_id,profile,task_id,goal,page,verdict,reflection,trace_path))

    def failed_matches(self, *, profile, task_id, goal, url, limit=3):
        page=canonical_page(url)
        if not page: return []
        with closing(sqlite3.connect(self.path)) as db:
            # Re-normalize previously stored pages too; older records retain ds.
            rows=db.execute("SELECT run_id,task_id,goal,reflection,trace_path,page,verdict FROM outcomes WHERE profile=? AND verdict IN ('fail','pass') ORDER BY rowid DESC",
                            (profile,)).fetchall()
        # A similar task passed on this page, so the page itself can be right: earlier failures here
        # came from something else (such as the route), and blocking completion would be wrong.
        if any(v=='pass' and canonical_page(p)==page and similarity(goal,g)>=0.85 for _,_,g,_,_,p,v in rows):
            return []
        matches=[]
        for run_id,old_id,old_goal,reflection,trace_path,stored_page,verdict in rows:
            if verdict!='fail' or canonical_page(stored_page)!=page: continue
            score=similarity(goal,old_goal)
            if score < 0.85: continue
            matches.append({'run_id':run_id,'task_id':old_id,'goal':old_goal,'verdict':'fail',
                            'reflection':reflection,'similarity':round(score,3),'trace_path':trace_path,
                            'failed_steps':failed_attempt_steps(trace_path,old_id,old_goal)})
            if len(matches)>=limit: break
        return matches
