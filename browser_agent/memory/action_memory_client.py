"""HTTP client for the local action-memory process."""
import json
import urllib.request

BASE='http://127.0.0.1:8765'

def request(path, data=None):
    body=None if data is None else json.dumps(data,ensure_ascii=False).encode()
    req=urllib.request.Request(BASE+path,data=body,headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(req,timeout=5) as response: return json.load(response)

def health(): return request('/health')
def put(event): return request('/event',event)
def history(run_id): return request('/history',{'run_id':run_id})['events']
def search(query,run_id,limit=5): return request('/search',{'query':query,'exclude_run':run_id,'limit':limit})['events']
