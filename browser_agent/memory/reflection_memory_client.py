"""Reflection endpoints on the local memory server."""
import json
import urllib.request
import urllib.error
from browser_agent.memory.action_memory_client import BASE


def request(path,data,timeout=10):
    req=urllib.request.Request(BASE+path,data=json.dumps(data,ensure_ascii=False).encode(),headers={'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(req,timeout=timeout) as response: return json.load(response)
    except urllib.error.HTTPError as exc:
        try: payload=json.load(exc)
        except Exception: raise RuntimeError(f'Reflection service returned HTTP {exc.code}.') from exc
        error=RuntimeError(payload.get('error','Reflection service failed.'))
        error.reflection_diagnostics_path=payload.get('diagnostics_path')
        raise error from exc

def load(verdict=None): return request('/reflection/list',{'verdict':verdict})['memories']
def put(record): return request('/reflection/put',{'memory':record})
def generate(task,trace_path,verdict,examples):
    safe_task={k:task.get(k) for k in ('id','goal','category')}
    return request('/reflection/generate',{'task':safe_task,'trace_path':str(trace_path),'verdict':verdict,'examples':examples},timeout=180)['memory']
