"""Chat UI server: submit, progress events, one task at a time, browser kept open, stop, CSRF guard, run() hooks."""
import inspect
import json
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from browser_agent.agents import amazon_agent
from browser_agent.web import chat_server


class FakePage:
    def wait_for_timeout(self, ms):
        time.sleep(ms / 10000)


def fake_runner(job, profile):
    job.add('page', step=1, url='https://www.amazon.com/', title='Amazon', previous_execution=None)
    job.add('decision', step=1, action={'type': 'click', 'index': 3}, reason="Opens 'All'.", target='All')
    for _ in range(200):
        if job.stop.is_set():
            break
        if job.goal != 'slow task':
            break
        time.sleep(0.01)
    result = {'termination': 'user_stopped' if job.stop.is_set() else 'agent_done',
              'final_page': {'url': 'https://www.amazon.com/b?node=1'}}
    job.add('final', url='https://www.amazon.com/b?node=1', title='Garden', termination=result['termination'])
    job.keep_open(FakePage())
    return result


class ChatServerTests(unittest.TestCase):
    def setUp(self):
        self.state = chat_server.ChatState(runner=fake_runner, profile='test')
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), chat_server.make_handler(self.state))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f'http://127.0.0.1:{self.server.server_address[1]}'

    def tearDown(self):
        self.state.close_browser()
        self.server.shutdown(); self.server.server_close()

    def call(self, path, body=None, header=True):
        request = urllib.request.Request(self.base + path, data=None if body is None else json.dumps(body).encode(),
                                         headers={'Content-Type': 'application/json', **({'X-Agent-Chat': '1'} if header else {})})
        try:
            with urllib.request.urlopen(request, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def wait(self, job_id, status):
        for _ in range(300):
            code, data = self.call(f'/api/tasks/{job_id}')
            if data['status'] == status:
                return data
            time.sleep(0.01)
        self.fail(f'never reached {status}: {data["status"]}')

    def test_page_served(self):
        with urllib.request.urlopen(self.base + '/', timeout=5) as r:
            self.assertIn(b'Amazon agent', r.read())

    def test_submit_runs_and_keeps_browser_open_until_closed(self):
        code, job = self.call('/api/tasks', {'goal': 'Go to the garden page.', 'memory': False})
        self.assertEqual(code, 202)
        data = self.wait(job['id'], 'finished')
        self.assertEqual([e['kind'] for e in data['events']], ['page', 'decision', 'final'])
        later = self.call(f'/api/tasks/{job["id"]}?after=2')[1]
        self.assertEqual([e['kind'] for e in later['events']], ['final'])
        self.call('/api/close-browser', {})
        data = self.wait(job['id'], 'closed')
        self.assertEqual(data['result']['final_url'], 'https://www.amazon.com/b?node=1')

    def test_one_task_at_a_time_and_stop(self):
        _, job = self.call('/api/tasks', {'goal': 'slow task'})
        code, data = self.call('/api/tasks', {'goal': 'another'})
        self.assertEqual(code, 409)
        self.call(f'/api/tasks/{job["id"]}/stop', {})
        self.assertEqual(self.wait(job['id'], 'finished')['events'][-1]['termination'], 'user_stopped')
        # the next task closes the previous browser and starts
        code, second = self.call('/api/tasks', {'goal': 'next'})
        self.assertEqual(code, 202)
        self.assertEqual(self.wait(job['id'], 'closed')['status'], 'closed')

    def test_rejects_requests_without_header_or_bad_input(self):
        self.assertEqual(self.call('/api/tasks', {'goal': 'x'}, header=False)[0], 403)
        self.assertEqual(self.call('/api/tasks', {'goal': '  '})[0], 400)

    def test_fixed_memory_mode_overrides_checkbox(self):
        for mode, expected in (('on', True), ('off', False)):
            state = chat_server.ChatState(runner=fake_runner, profile='p', memory_mode=mode)
            job = state.submit('Go to the garden page.', not expected, 5)
            self.assertEqual(job.memory, expected)
            state.close_browser(); state.thread.join(5)
        with self.assertRaises(ValueError):
            chat_server.ChatState(memory_mode='maybe')

    def test_state_reports_mode(self):
        self.assertEqual(self.call('/api/state')[1]['memory_mode'], 'choice')

    def test_run_has_optional_hooks(self):
        params = inspect.signature(amazon_agent.run).parameters
        for name in ('on_event', 'ask_user', 'keep_open', 'stop_event'):
            self.assertIsNone(params[name].default)


if __name__ == '__main__':
    unittest.main()
