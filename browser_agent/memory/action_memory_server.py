"""Local, loopback-only action-event store. Run separately from the agent."""
from browser_agent.paths import ROOT as PROJECT_ROOT
import argparse
import json
import math
import re
import sqlite3
from collections import Counter
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from browser_agent.memory.reflection_store import ReflectionStore

DEFAULT_DB = PROJECT_ROOT / 'action_memory' / 'actions.sqlite3'


class Store:
    def __init__(self, path):
        self.path=Path(path); self.path.parent.mkdir(parents=True,exist_ok=True)
        with closing(self.connect()) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, run_id TEXT NOT NULL, step INTEGER NOT NULL, data TEXT NOT NULL, UNIQUE(run_id,step))')

    def connect(self):
        return sqlite3.connect(self.path,timeout=10)

    def put(self, event):
        if not isinstance(event,dict) or not isinstance(event.get('run_id'),str) or type(event.get('step')) is not int:
            raise ValueError('Event requires run_id and integer step.')
        with closing(self.connect()) as db, db:
            db.execute('INSERT INTO events(run_id,step,data) VALUES(?,?,?) ON CONFLICT(run_id,step) DO UPDATE SET data=excluded.data',
                       (event['run_id'],event['step'],json.dumps(event,ensure_ascii=False)))

    def history(self, run_id):
        with closing(self.connect()) as db:
            rows=db.execute('SELECT data FROM events WHERE run_id=? ORDER BY step',(run_id,)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def search(self, query, limit=5, exclude_run=None):
        with closing(self.connect()) as db:
            rows=db.execute('SELECT data FROM events ORDER BY id DESC LIMIT 10000').fetchall()
        docs=[json.loads(r[0]) for r in rows]
        if exclude_run: docs=[d for d in docs if d.get('run_id') != exclude_run]
        stop={'the','and','for','with','from','your','this','that','you','are','amazon','page','search','find','help','task'}
        def tokens(s): return [t for t in re.findall(r'[a-z0-9]{3,}',str(s).lower()) if t not in stop]
        q=set(tokens(query)); out=[]
        term_docs=[]; df=Counter()
        for d in docs:
            searchable=' '.join(str(x) for x in (d.get('goal',''),d.get('before_summary',''),d.get('target',''),d.get('after_summary',''),(d.get('review') or {}).get('evidence','')))
            terms=Counter(tokens(searchable)); term_docs.append(terms); df.update(set(terms))
        for d,terms in zip(docs,term_docs):
            score=sum((1+math.log(terms[t]))*math.log(1+(len(docs)+1)/(df[t]+1)) for t in q if terms[t])
            if score: out.append((score,d))
        out.sort(key=lambda x:-x[0])
        return [{k:d.get(k) for k in ('run_id','step','goal','action','target','execution','after_summary','review')} | {'score':round(s,3)} for s,d in out[:max(0,min(limit,20))]]


def handler(store, reflection_store=None):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def respond(self, status, data):
            body=json.dumps(data,ensure_ascii=False).encode(); self.send_response(status)
            self.send_header('Content-Type','application/json'); self.send_header('Content-Length',str(len(body))); self.end_headers(); self.wfile.write(body)
        def do_GET(self):
            if self.path == '/health': self.respond(200,{'ok':True,'service':'action_and_reflection_memory','reflection_enabled':reflection_store is not None})
            else: self.respond(404,{'error':'not found'})
        def do_POST(self):
            try:
                if self.headers.get('Origin') or not self.headers.get('Content-Type','').lower().startswith('application/json'):
                    return self.respond(403,{'error':'Local JSON clients only.'})
                size=int(self.headers.get('Content-Length','0'))
                if size>2000000: raise ValueError('Request too large.')
                data=json.loads(self.rfile.read(size))
                if self.path == '/event': store.put(data); result={'ok':True}
                elif self.path == '/history': result={'events':store.history(data['run_id'])}
                elif self.path == '/search': result={'events':store.search(data.get('query',''),data.get('limit',5),data.get('exclude_run'))}
                elif self.path == '/reflection/list' and reflection_store is not None: result={'memories':reflection_store.load(data.get('verdict'))}
                elif self.path == '/reflection/put' and reflection_store is not None: reflection_store.put(data['memory']); result={'ok':True}
                elif self.path == '/reflection/generate' and reflection_store is not None:
                    from browser_agent.memory import reflection
                    from browser_agent.agents.agent import ROOT
                    source=Path(data['trace_path']).resolve(); permitted=(ROOT/'runs').resolve()
                    if not source.is_relative_to(permitted) or source.name != 'trace.json': raise ValueError('Trace must be inside the runs directory.')
                    trace=json.loads(source.read_text())
                    task=data['task']; verdict=data['verdict']
                    if verdict not in ('pass','fail'): raise ValueError('Binary verdict required.')
                    if trace.get('task_id') != task.get('id') or trace.get('goal') != task.get('goal'):
                        raise ValueError('Trace does not match task.')
                    memory=reflection.generate(task,trace,{'verdict':verdict},str(source),examples=data.get('examples',[]))
                    reflection_store.put(memory); result={'memory':memory}
                else: return self.respond(404,{'error':'not found'})
                self.respond(200,result)
            except Exception as exc: self.respond(400,{'error':str(exc),'diagnostics_path':getattr(exc,'reflection_diagnostics_path',None)})
    return Handler


def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--port',type=int,default=8765); parser.add_argument('--db',type=Path,default=DEFAULT_DB)
    args=parser.parse_args(); server=ThreadingHTTPServer(('127.0.0.1',args.port),handler(Store(args.db),ReflectionStore()))
    print(f'Action and reflection memory listening at http://127.0.0.1:{args.port}; action database: {args.db}',flush=True)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()

if __name__ == '__main__': main()
