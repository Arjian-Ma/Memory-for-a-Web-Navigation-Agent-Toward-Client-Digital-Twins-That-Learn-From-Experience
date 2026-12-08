"""Replaying the route of a judged pass of the exact same task."""
import unittest

from browser_agent.agents.route_replay import RouteReplay, same_task, step_label

A = 'https://www.amazon.com'
PASS = {'memory_id': 'm1', 'task_id': 'v3-013', 'judge_verdict': 'pass',
        'goal': 'Go to the notification preferences page. Do not change any setting, list, order or address.',
        'successful_route': {'steps': [
            {'step': 1, 'action': 'click', 'target': "click on 'Account & Lists' (succeeded)", 'page_path': '/'},
            {'step': 2, 'action': 'click', 'target': "click on 'Communication preferences' (succeeded)", 'page_path': '/gp/css/homepage.html'}]}}
LONG = {**PASS, 'memory_id': 'm2', 'successful_route': {'steps': PASS['successful_route']['steps'] * 3}}


def page(path, labels):
    controls = [{'index': i, 'type': 'a', 'label': l} for i, l in enumerate(labels)]
    return {'url': A + path + '?ref_=x', 'controls': controls}, {'controls': [{'index': c['index'], 'label': c['label'], 'actions': ['click']} for c in controls]}


class RouteReplayTests(unittest.TestCase):
    def test_same_task_ignores_constraints(self):
        self.assertTrue(same_task('Go to the notification preferences page.', PASS['goal']))
        self.assertFalse(same_task('Go to the Advertising Preferences page.', PASS['goal']))
        self.assertEqual(step_label({'target': "click on 'Account & Lists' (succeeded)"}), 'Account & Lists')

    def test_replays_shortest_exact_pass(self):
        replay = RouteReplay('Go to the notification preferences page.', [LONG, PASS, {**PASS, 'judge_verdict': 'fail'}])
        self.assertEqual(replay.memory['memory_id'], 'm1')
        home, offered = page('/', ['Today\'s Deals', 'Hello, Jordan\nAccount & Lists'])
        self.assertEqual(replay.next_action(home, offered)['index'], 1)
        account, offered = page('/gp/css/homepage.html', ['Your Shopping preferences', 'Communication preferences'])
        self.assertEqual(replay.hint(account, offered)['available_here']['index'], 1)
        action = replay.next_action(account, offered)
        self.assertEqual((action['type'], action['index']), ('click', 1))
        self.assertIn('Following the remembered route', action['reason'])
        self.assertIsNone(replay.next_action(account, offered))
        self.assertEqual(replay.hint(account, offered)['status'], 'route_completed')
        self.assertEqual(replay.summary()['steps_replayed'], 2)

    def test_model_decides_when_step_unavailable_and_replay_resumes(self):
        replay = RouteReplay('Go to the notification preferences page.', [PASS])
        other, offered = page('/somewhere', ['Account & Lists'])
        self.assertIsNone(replay.next_action(other, offered))          # wrong page: model decides
        home, offered = page('/', ['Hello, Jordan\nAccount & Lists'])
        replay.observe(home, {'type': 'click', 'index': 0})              # model took the step itself
        self.assertEqual(replay.position, 1)
        account, offered = page('/gp/css/homepage.html', ['Communication preferences'])
        self.assertEqual(replay.next_action(account, offered)['index'], 0)

    def test_inactive_without_exact_pass(self):
        replay = RouteReplay('Go to Your Orders.', [PASS])
        home, offered = page('/', ['Account & Lists'])
        self.assertFalse(replay.active)
        self.assertIsNone(replay.next_action(home, offered))
        self.assertIsNone(replay.hint(home, offered))


if __name__ == '__main__':
    unittest.main()
