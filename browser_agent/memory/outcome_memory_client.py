"""Client for the separate local judged-outcome server."""
import json
import urllib.request
from browser_agent.memory.outcome_memory import canonical_page, MATCHER_VERSION

BASE='http://127.0.0.1:8766'

def request(path,data=None):
    body=None if data is None else json.dumps(data,ensure_ascii=False).encode()
    req=urllib.request.Request(BASE+path,data=body,headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(req,timeout=10) as response: return json.load(response)

def health(): return request('/health')

class OutcomeStore:
    def save(self,**kwargs): return request('/outcome/save',kwargs)
    def failed_matches(self,**kwargs):
        result=request('/outcome/failed-matches',kwargs)
        if result.get('matcher_version') != MATCHER_VERSION:
            raise RuntimeError('Outcome-memory server is running outdated code. Stop and restart python -m browser_agent.memory.outcome_memory_server in its terminal, then restart the agent. Stored memories are preserved.')
        return result['matches']
