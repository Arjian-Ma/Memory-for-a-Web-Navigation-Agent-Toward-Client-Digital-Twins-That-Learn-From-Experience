"""Local chat UI for the Amazon agent: type a task, the agent runs it in Chrome and stays on the final page.

  python -m browser_agent.web.chat_server            # then open http://127.0.0.1:8770
  python -m browser_agent.web.chat_server --port 8771 --profile pilot-new-account

One task runs at a time (the browser profile can only be open once). When a task ends, its Chrome
window stays open on the final page until you click "Close browser" or submit the next task.
The server listens on 127.0.0.1 only and rejects requests from other web pages.
"""
from __future__ import annotations

import argparse
import atexit
import json
import queue
import re
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from browser_agent.agents.agent import ROOT

PAGE = Path(__file__).with_name('chat.html')
GOLD_TASKS = ROOT / 'tasks' / 'amazon_goals_v3_gold.json'


def matching_test_task(goal: str) -> dict | None:
    """The gold-page test task this chat goal restates, if any (same wording, constraints optional)."""
    from browser_agent.memory.outcome_memory import similarity
    from browser_agent.memory.simple_memory import core_goal
    try:
        tasks = [t for t in json.loads(GOLD_TASKS.read_text())['tasks'] if t.get('gold_page')]
    except (OSError, ValueError, KeyError):
        return None
    score = lambda t: max(similarity(goal, t['goal']), similarity(core_goal(goal), core_goal(t['goal'])))
    best = max(tasks, key=score, default=None)
    return best if best and score(best) >= 0.85 else None


def check_final_page(goal: str, trace: dict | None) -> dict | None:
    """Grade the chat run like the experiments do, when the goal matches a test task."""
    task = matching_test_task(goal)
    if not task or not trace:
        return None
    from browser_agent.evaluation.amazon_judge import gold_page_verdict
    # Judge the page and route even if the agent did not say done (e.g. it was stopped on the right page).
    verdict = gold_page_verdict(task, {**trace, 'termination': 'agent_done'}, {})
    return {'task_id': task['id'], 'verdict': verdict['verdict'], 'reason': verdict.get('reason', ''),
            'agent_said_done': trace.get('termination') == 'agent_done', 'gold_url': task['gold_page'].get('url')}
MEMORY_SERVERS = (('action_memory_server', 8765), ('outcome_memory_server', 8766))
_started = []


def ensure_memory_servers() -> None:
    """The agent needs the action-memory server even with memory off; start the servers if they are down."""
    log_dir = ROOT / 'runs' / 'server-logs'
    log_dir.mkdir(parents=True, exist_ok=True)
    for name, port in MEMORY_SERVERS:
        if _healthy(port):
            continue
        log = open(log_dir / f'{name}.log', 'a')
        _started.append(subprocess.Popen([sys.executable, '-m', f'browser_agent.memory.{name}'], cwd=ROOT,
                                         stdout=log, stderr=subprocess.STDOUT))
        for _ in range(40):
            if _healthy(port):
                break
            time.sleep(0.25)
        else:
            raise RuntimeError(f'Could not start {name} on port {port}; see runs/server-logs/{name}.log.')


def _healthy(port: int) -> bool:
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=1) as response:
            return response.status == 200
    except Exception:
        return False


@atexit.register
def _stop_started() -> None:
    for process in _started:
        process.terminate()


def run_agent(job: 'Job', profile: str) -> dict:
    """Run one task with the real agent; memory on adds retrieved reflections, outcome memory and learned guidance."""
    from browser_agent.agents.amazon_agent import run
    ensure_memory_servers()
    memories, learned, retrieval_seconds = [], None, 0
    if job.memory:
        from browser_agent.memory import guidance, reflection_memory_client, simple_memory
        start = time.monotonic()
        records = reflection_memory_client.load()
        category = 'cart_workflows' if re.search(r'\bcart\b', job.goal, re.I) else ''
        matches = (simple_memory.prefer_short_routes(simple_memory.retrieve(
                       [r for r in records if r.get('judge_verdict') == 'pass'], job.goal, category, limit=6))
                   + simple_memory.retrieve([r for r in records if r.get('judge_verdict') == 'fail'], job.goal, category))
        memories = [simple_memory.for_prompt(m) for m in matches]
        retrieval_seconds = round(time.monotonic() - start, 6)
        learned = guidance.read(ROOT / 'action_memory')[0] or None
        from browser_agent.sitemap.store import SiteMap
        site = SiteMap.open_existing()
        site_pages = site.count('pages') if site else 0
        if site:
            site.close()
        job.add('memory', retrieved=len(memories), learned_guidance=bool(learned), site_map_pages=site_pages)
    return run(job.goal, job.max_actions, profile, 'chat-task', memories, retrieval_seconds,
               action_memory_enabled=job.memory, learned_guidance=learned,
               site_map=job.memory, site_map_replay=job.memory and job.site_map_replay,
               on_event=job.on_event, ask_user=job.ask_user,
               keep_open=job.keep_open, stop_event=job.stop)


def memory_summary() -> dict:
    """How much memory "Use memory" will draw on (read straight from action_memory/)."""
    import sqlite3
    from contextlib import closing
    folder, counts = ROOT / 'action_memory', {}
    for verdict, name in (('pass', 'reflections_success.sqlite3'), ('fail', 'reflections_failure.sqlite3')):
        try:
            with closing(sqlite3.connect(f'file:{folder / name}?mode=ro', uri=True)) as db:
                counts[verdict] = db.execute('SELECT COUNT(*) FROM memories').fetchone()[0]
        except sqlite3.Error:
            counts[verdict] = 0
    history = folder / 'learned_guidance_history.jsonl'
    version = sum(1 for l in history.read_text().splitlines() if l.strip()) if history.exists() else 0
    return {'reflections_pass': counts['pass'], 'reflections_fail': counts['fail'], 'learned_guidance_version': version}


class Job:
    def __init__(self, goal: str, memory: bool, max_actions: int):
        self.id = uuid4().hex[:8]
        self.goal, self.memory, self.max_actions = goal, memory, max_actions
        self.status = 'queued'   # queued, running, needs_user, finished (browser open), closed, error
        self.events: list = []
        self.result: dict | None = None
        self.site_map_replay = False
        self.stop = threading.Event()
        self.release = threading.Event()
        self.answers: queue.Queue = queue.Queue()
        self.lock = threading.Lock()

    def add(self, kind: str, **data) -> None:
        with self.lock:
            self.events.append({'kind': kind, 'at': datetime.now().astimezone().isoformat(timespec='seconds'), **data})

    def on_event(self, kind: str, data: dict) -> None:
        trace = data.pop('trace', None)
        if kind == 'final':
            try:
                check = check_final_page(self.goal, trace)
            except Exception as exc:
                check = {'error': str(exc)}
            if check:
                data['check'] = check
        self.add(kind, **data)

    def ask_user(self, kind: str) -> str:
        self.status = 'needs_user'
        try:
            while True:
                try:
                    return self.answers.get(timeout=0.5)
                except queue.Empty:
                    if self.stop.is_set():
                        return 'q'
        finally:
            self.status = 'running'

    def keep_open(self, page) -> None:
        """Hold the browser on the final page until released or the window is closed."""
        self.status = 'finished'
        while not self.release.is_set():
            page.wait_for_timeout(500)   # raises when the user closes the window

    def view(self, after: int = 0) -> dict:
        with self.lock:
            events = self.events[after:]
        summary = None
        if self.result:
            summary = {k: self.result.get(k) for k in ('termination', 'error', 'answer', 'browser_actions', 'elapsed_seconds', 'trace_path')}
            summary['final_url'] = (self.result.get('final_page') or {}).get('url')
        return {'id': self.id, 'goal': self.goal, 'memory': self.memory, 'status': self.status,
                'events': events, 'next': after + len(events), 'result': summary}


class ChatState:
    def __init__(self, runner=run_agent, profile: str = 'pilot-new-account', memory_mode: str = 'choice',
                 site_map_replay: bool = False):
        self.site_map_replay = site_map_replay
        if memory_mode not in ('choice', 'on', 'off'):
            raise ValueError('memory_mode must be choice, on or off.')
        self.runner, self.profile, self.memory_mode = runner, profile, memory_mode
        self.jobs: dict = {}
        self.current: Job | None = None
        self.thread: threading.Thread | None = None
        self.lock = threading.Lock()

    def submit(self, goal: str, memory: bool, max_actions: int) -> Job:
        with self.lock:
            if self.current and self.current.status in ('queued', 'running', 'needs_user'):
                raise RuntimeError('A task is still running. Stop it or wait for it to finish.')
            if self.current:
                self.current.release.set()      # close the previous task's browser
            if self.thread:
                self.thread.join(timeout=30)
            if self.memory_mode != 'choice':
                memory = self.memory_mode == 'on'   # this server always runs with (or without) memory
            job = Job(goal, memory, max_actions)
            job.site_map_replay = self.site_map_replay
            self.jobs[job.id] = self.current = job
            self.thread = threading.Thread(target=self._work, args=(job,), daemon=True)
            job.status = 'running'
            self.thread.start()
            return job

    def _work(self, job: Job) -> None:
        try:
            job.result = self.runner(job, self.profile)
            error = job.result.get('error') or ''
            if 'has been closed' in error or 'Target closed' in error:
                job.result['termination'] = 'browser_closed'
            job.add('done', termination=job.result.get('termination'), error=job.result.get('error'),
                    final_url=(job.result.get('final_page') or {}).get('url'), answer=job.result.get('answer'),
                    browser_open=bool(job.result.get('browser_kept_open')))
            job.status = 'closed'
        except Exception as exc:
            job.add('done', termination='error', error=str(exc))
            job.status = 'error'

    def close_browser(self) -> None:
        if self.current:
            self.current.release.set()


def make_handler(state: ChatState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _send(self, code: int, body, content_type='application/json'):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(data)

        def _local(self) -> bool:
            host = (self.headers.get('Host') or '').split(':')[0]
            return host in ('127.0.0.1', 'localhost')

        def do_GET(self):
            if not self._local():
                return self._send(403, {'error': 'Open the chat at http://127.0.0.1.'})
            url = urlsplit(self.path)
            if url.path == '/':
                return self._send(200, PAGE.read_bytes(), 'text/html; charset=utf-8')
            match = re.fullmatch(r'/api/tasks/([0-9a-f]{8})', url.path)
            if match and match.group(1) in state.jobs:
                after = int((parse_qs(url.query).get('after') or ['0'])[0] or 0)
                return self._send(200, state.jobs[match.group(1)].view(after))
            if url.path == '/api/state':
                return self._send(200, {'current': state.current.view(len(state.current.events)) if state.current else None,
                                        'profile': state.profile, 'memory': memory_summary(),
                                        'memory_mode': state.memory_mode})
            self._send(404, {'error': 'Not found'})

        def do_POST(self):
            # The custom header makes other websites' requests fail the browser's CORS preflight.
            if not self._local() or self.headers.get('X-Agent-Chat') != '1':
                return self._send(403, {'error': 'Forbidden'})
            try:
                body = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
            except ValueError:
                return self._send(400, {'error': 'Invalid JSON'})
            path = urlsplit(self.path).path
            if path == '/api/tasks':
                goal = ' '.join(str(body.get('goal') or '').split())
                if not goal or len(goal) > 1000:
                    return self._send(400, {'error': 'Write a task of at most 1000 characters.'})
                try:
                    max_actions = max(1, min(100, int(body.get('max_actions') or 40)))
                    job = state.submit(goal, bool(body.get('memory')), max_actions)
                except RuntimeError as exc:
                    return self._send(409, {'error': str(exc)})
                return self._send(202, job.view())
            if path == '/api/close-browser':
                state.close_browser()
                return self._send(200, {'ok': True})
            match = re.fullmatch(r'/api/tasks/([0-9a-f]{8})/(stop|continue)', path)
            if match and match.group(1) in state.jobs:
                job = state.jobs[match.group(1)]
                if match.group(2) == 'stop':
                    job.stop.set()
                    job.answers.put('q')
                else:
                    job.answers.put('')
                return self._send(200, {'ok': True})
            self._send(404, {'error': 'Not found'})
    return Handler


def main(argv=None):
    parser = argparse.ArgumentParser(description='Chat UI for the Amazon browser agent.')
    parser.add_argument('--port', type=int, default=8770)
    parser.add_argument('--profile', default='pilot-new-account', help='Browser profile under .amazon-profiles/')
    parser.add_argument('--open', action='store_true', help='Open the chat page in your default browser')
    parser.add_argument('--memory', choices=('choice', 'on', 'off'), default='choice',
                        help='on/off fixes the memory mode for every task on this server (default: a checkbox)')
    parser.add_argument('--site-map-replay', action='store_true',
                        help='Memory on: take the site map\'s planned next click without asking the model')
    parser.add_argument('--window-position', help='Where the agent\'s Chrome window opens, as X,Y (e.g. 0,0)')
    args = parser.parse_args(argv)
    import os
    if args.window_position:
        os.environ['AGENT_WINDOW_POSITION'] = args.window_position
    server = ThreadingHTTPServer(('127.0.0.1', args.port),
                                 make_handler(ChatState(profile=args.profile, memory_mode=args.memory,
                                                        site_map_replay=args.site_map_replay)))
    url = f'http://127.0.0.1:{args.port}'
    print(f'Agent chat running at {url} (profile {args.profile}, memory {args.memory}). Press Ctrl+C to stop.', flush=True)
    if args.open:
        import webbrowser
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
