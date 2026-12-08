"""Loopback-only service holding judged task outcomes."""
import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from browser_agent.memory.outcome_memory import OutcomeStore, DB_PATH, MATCHER_VERSION


def handler(store):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def respond(self,status,data):
            body=json.dumps(data,ensure_ascii=False).encode();self.send_response(status)
            self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
        def do_GET(self):
            self.respond(200,{'ok':True,'service':'outcomes'}) if self.path=='/health' else self.respond(404,{'error':'not found'})
        def do_POST(self):
            try:
                if self.headers.get('Origin') or not self.headers.get('Content-Type','').lower().startswith('application/json'):
                    return self.respond(403,{'error':'Local JSON clients only.'})
                size=int(self.headers.get('Content-Length','0'))
                if size>2000000: raise ValueError('Request too large.')
                data=json.loads(self.rfile.read(size))
                if self.path=='/outcome/save': store.save(**data); result={'ok':True}
                elif self.path=='/outcome/failed-matches': result={'matches':store.failed_matches(**data),'matcher_version':MATCHER_VERSION}
                else: return self.respond(404,{'error':'not found'})
                self.respond(200,result)
            except Exception as exc: self.respond(400,{'error':str(exc)})
    return Handler

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--port',type=int,default=8766);parser.add_argument('--db',type=Path,default=DB_PATH)
    args=parser.parse_args();server=ThreadingHTTPServer(('127.0.0.1',args.port),handler(OutcomeStore(args.db)))
    print(f'Outcome server listening at http://127.0.0.1:{args.port}; database: {args.db}',flush=True)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()

if __name__=='__main__': main()
