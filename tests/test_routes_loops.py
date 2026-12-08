"""Shortest successful routes in memory, and the in-run loop guard."""
import json
import tempfile
import unittest
from pathlib import Path

from browser_agent.agents.browser_prompt import apply_loop_guard, loop_feedback
from browser_agent.memory import simple_memory

A = 'https://www.amazon.com'


def obs(path, labels):
    return {'url': A + path, 'title': path, 'text': 'x',
            'controls': [{'index': i, 'type': 'a', 'label': l, 'href': A + '/' + l.replace(' ', '-').lower()} for i, l in enumerate(labels)]}


NAV = ['Account & Lists', 'Customer Service']
PAGES = {'/': NAV, '/gp/css/homepage.html': NAV + ['Your Shopping preferences', 'Communication preferences'],
         '/slc/hub': NAV + ['Manage your information'], '/hz/contact-us': NAV + ['Manage your communication preferences']}
# home > Account & Lists > Your Shopping preferences > Manage your information > Account & Lists (back) >
# Your Shopping preferences > Customer Service > Manage your communication preferences
CLICKS = [('/', 'Account & Lists', '/gp/css/homepage.html'), ('/gp/css/homepage.html', 'Your Shopping preferences', '/slc/hub'),
          ('/slc/hub', 'Manage your information', '/slc/hub'), ('/slc/hub', 'Account & Lists', '/gp/css/homepage.html'),
          ('/gp/css/homepage.html', 'Your Shopping preferences', '/slc/hub'), ('/slc/hub', 'Customer Service', '/hz/contact-us'),
          ('/hz/contact-us', 'Manage your communication preferences', '/preferences/cpc')]


def trace_and_route():
    actions, steps = [], []
    for n, (page, label, nxt) in enumerate(CLICKS, 1):
        o = obs(page, PAGES[page]) if page != '/slc/hub' or n != 3 else {**obs(page, PAGES[page]), 'url': A + '/slc/hub?useAiMode=1'}
        actions.append({'step': n, 'observation': o, 'action': {'type': 'click', 'index': PAGES[page].index(label)}, 'execution': 'succeeded'})
        steps.append({'step': n, 'action': 'click', 'execution': 'succeeded', 'target': f"click on '{label}' (succeeded)",
                      'page_path': page, 'next_page_path': nxt})
    return {'actions': actions}, {'steps': steps}


class ShortestRouteTests(unittest.TestCase):
    def test_detours_removed_with_trace(self):
        trace, route = trace_and_route()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'trace.json'; path.write_text(json.dumps(trace))
            short = simple_memory.shortest_route(route, str(path))
        self.assertEqual([s['target'] for s in short['steps']],
                         ["click on 'Customer Service' (succeeded)", "click on 'Manage your communication preferences' (succeeded)"])
        self.assertEqual(short['steps'][0]['page_path'], '/')
        self.assertEqual(short['trimmed_from_steps'], 7)

    def test_loops_removed_without_trace(self):
        _, route = trace_and_route()
        targets = [s['target'] for s in simple_memory.shortest_route(route)['steps']]
        self.assertNotIn("click on 'Manage your information' (succeeded)", targets)
        self.assertEqual(targets[0], "click on 'Account & Lists' (succeeded)")

    def test_typing_then_enter_on_one_page_is_kept(self):
        steps = [{'step': 1, 'action': 'fill', 'execution': 'succeeded', 'target': 'Search', 'page_path': '/', 'next_page_path': '/'},
                 {'step': 2, 'action': 'press', 'execution': 'succeeded', 'target': 'Search', 'page_path': '/', 'next_page_path': '/s'}]
        self.assertEqual(simple_memory.shortest_route({'steps': steps})['steps'], steps)

    def test_filter_and_sort_steps_are_kept(self):
        results = [{'step': 1, 'action': 'click', 'execution': 'succeeded', 'target': '4 Stars & Up', 'page_path': '/s', 'next_page_path': '/s'},
                   {'step': 2, 'action': 'select', 'execution': 'succeeded', 'target': 'Sort by', 'page_path': '/s', 'next_page_path': '/s'},
                   {'step': 3, 'action': 'click', 'execution': 'succeeded', 'target': 'Desk lamp', 'page_path': '/s', 'next_page_path': '/dp/X'}]
        self.assertEqual(simple_memory.shortest_route({'steps': results})['steps'], results)

    def test_shortest_pass_first_and_duplicates_dropped(self):
        def rec(i, n):
            return {'memory_id': str(i), 'task_id': 't', 'successful_route': {'steps': [
                {'step': k, 'action': 'click', 'execution': 'succeeded', 'target': f'link {k}', 'page_path': f'/p{k}', 'next_page_path': f'/p{k+1}'} for k in range(n)]}}
        ordered = simple_memory.prefer_short_routes([rec(1, 6), rec(2, 2), rec(3, 2)])
        self.assertEqual([r['memory_id'] for r in ordered], ['2', '1'])


class LoopGuardTests(unittest.TestCase):
    def loop(self, n):
        history = []
        for k in range(n):
            page = '/gp/css/homepage.html' if k % 2 == 0 else '/slc/hub'
            history.append({'observation': obs(page, PAGES[page]), 'action': {'type': 'click', 'index': 2 if k % 2 == 0 else 0}})
        return history

    def test_warns_then_withholds_clicked_links(self):
        current = obs('/gp/css/homepage.html', PAGES['/gp/css/homepage.html'])
        history = self.loop(6)
        first = loop_feedback(history, current)
        self.assertIn('looping_between', first)
        self.assertNotIn('withheld_links', first)
        history[-1]['observation']['loop_feedback'] = first
        second = loop_feedback(history, current)
        self.assertEqual([w['label'] for w in second['withheld_links']], ['Your Shopping preferences'])
        offered = {'controls': [{'index': i, 'label': l} for i, l in enumerate(PAGES['/gp/css/homepage.html'])], 'global': []}
        labels = [c['label'] for c in apply_loop_guard(offered, second)['controls']]
        self.assertIn('Communication preferences', labels)
        self.assertNotIn('Your Shopping preferences', labels)

    def test_no_loop_no_feedback(self):
        history = [{'observation': obs(p, NAV), 'action': {'type': 'click', 'index': 0}} for p in ['/a', '/b', '/c', '/d', '/e', '/f']]
        self.assertIsNone(loop_feedback(history, obs('/g', NAV)))


if __name__ == '__main__':
    unittest.main()
