"""Exploration-oriented memory: explored pages, exploration feedback, core-goal retrieval, concrete routes, baseline reuse."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from browser_agent import run_amazon_batch as batch
from browser_agent.agents.browser_prompt import build_browser_prompt, exploration_feedback
from browser_agent.experiments import memory_experiment as experiment
from browser_agent.memory import simple_memory as sm
from browser_agent.memory.reflection import observed_route, trajectory

A = 'https://www.amazon.com'
BOILER = ' Do not change any setting, list, order or address.'


def obs(path, title=''):
    return {'url': A + path, 'title': title, 'text': 'x', 'controls': []}


class CoreGoalRetrievalTests(unittest.TestCase):
    def test_boilerplate_and_generic_verbs_do_not_match(self):
        devices = {'memory_id': 'm1', 'task_id': 'v3-012', 'goal': 'From Your Account, go to Manage Your Content and Devices.' + BOILER,
                   'category': 'account_and_history', 'reflection': 'Opened Manage Your Content and Devices.'}
        self.assertEqual(sm.retrieve([devices], 'Go to the Buy Again page.' + BOILER), [])

    def test_shared_destination_words_still_match(self):
        prefs = {'memory_id': 'm2', 'task_id': 'v3-011', 'goal': 'Go to the Advertising Preferences page. Do not change any preference.',
                 'category': 'preferences_and_settings', 'reflection': 'Found Advertising Preferences under Your Account.'}
        found = sm.retrieve([prefs], 'Go to the notification preferences page.' + BOILER, 'preferences_and_settings')
        self.assertEqual([r['task_id'] for r in found], ['v3-011'])

    def test_core_goal(self):
        self.assertEqual(sm.core_goal('Go to Your Orders.' + BOILER), 'Go to Your Orders.')
        self.assertEqual(sm.core_goal('Go to the browsing history page without clearing it.'), 'Go to the browsing history page')


class LabelTests(unittest.TestCase):
    def test_navigation_labels_kept_personal_labels_dropped(self):
        self.assertEqual(sm.navigation_label('Hello, Jordan\nAccount & Lists'), 'Account & Lists')
        self.assertEqual(sm.navigation_label('Amazon.com: Manage Your Content and Devices'), 'Amazon.com: Manage Your Content and Devices')
        self.assertEqual(sm.navigation_label('Jane Doe 123 Main Street'), '')
        self.assertEqual(sm.navigation_label('Primary mobile number: +18055550100'), '')

    def test_routes_record_labels_and_pages_for_account_tasks(self):
        task = {'id': 't', 'goal': 'Go to Your Addresses.', 'category': 'account_navigation'}
        controls = [{'index': 0, 'type': 'a', 'label': 'Hello, Jordan\nAccount & Lists'},
                    {'index': 1, 'type': 'a', 'label': 'Jane Doe 123 Main Street'}]
        trace = {'actions': [
            {'step': 1, 'observation': {**obs('/', 'Amazon.com. Spend less. Smile more.'), 'controls': controls},
             'action': {'type': 'click', 'index': 0}, 'execution': 'succeeded'},
            {'step': 2, 'observation': {**obs('/gp/css/homepage.html', 'Your Account'), 'controls': controls},
             'action': {'type': 'click', 'index': 1}, 'execution': 'succeeded'}],
            'final_page': obs('/a/addresses', 'Your Addresses')}
        route = observed_route(trajectory(task, trace, {'verdict': 'pass'}))
        first, second = route['steps']
        self.assertIn("'Account & Lists'", first['target'])
        self.assertEqual((first['next_page_path'], first['next_page_title']), ('/gp/css/homepage.html', 'Your Account'))
        self.assertNotIn('Jane', json.dumps(route))
        self.assertEqual(second['next_page_title'], 'Your Addresses')


class ExploredPagesTests(unittest.TestCase):
    def test_summary_of_earlier_attempts(self):
        attempt1 = {'actions': [{'observation': obs('/')}, {'observation': obs('/hz/mycd/digital-console/contentlist/booksAll/dateDsc/')}],
                    'final_page': obs('/hz/mycd/preferences/myx', 'Preferences')}
        attempt2 = {'actions': [{'observation': obs('/hz/mycd/preferences/myx/ref=x?ie=UTF8')}] * 3,
                    'final_page': obs('/hz/mycd/preferences/myx')}
        pages = sm.explored_pages([attempt1, attempt2])
        self.assertEqual(pages[0]['page'], '/hz/mycd/preferences/myx')
        self.assertEqual((pages[0]['ended_attempts'], pages[0]['visits'], pages[0]['attempts']), ([1, 2], 3, [1, 2]))

    def test_help_articles_are_distinct_pages(self):
        self.assertNotEqual(sm.page_id(A + '/gp/help/customer/display.html?nodeId=A1'), sm.page_id(A + '/gp/help/customer/display.html?nodeId=B2'))


class ExplorationFeedbackTests(unittest.TestCase):
    def history(self, *paths):
        return [{'observation': obs(p), 'action': {'type': 'click', 'index': 0}} for p in paths]

    def test_on_failed_page(self):
        fb = exploration_feedback(self.history('/', '/gp/css/homepage.html'), obs('/hz/mycd/preferences/myx'), [], {'/hz/mycd/preferences/myx'})
        self.assertEqual(fb['on_recorded_failed_page'], '/hz/mycd/preferences/myx')
        self.assertIn('Stop alternating', fb['note'])
        self.assertNotIn('Communication', fb['note'])  # no task-specific hints

    def test_loop_between_two_pages(self):
        a, b = '/hz/mycd/digital-console/contentlist/booksAll/dateDsc/', '/hz/mycd/preferences/myx'
        fb = exploration_feedback(self.history(a, b, a, b, a, b), obs(a), [], set())
        self.assertEqual(fb['looping_between'], sorted({sm.page_id(A + a), sm.page_id(A + b)}))

    def test_fresh_exploration_has_no_feedback(self):
        self.assertIsNone(exploration_feedback(self.history('/', '/gp/css/homepage.html'), obs('/a/addresses'), [], set()))

    def test_feedback_and_explored_pages_reach_prompt(self):
        page = {**obs('/hz/mycd/preferences/myx'), 'previously_explored_pages': [{'page': '/hz/mycd/preferences/myx', 'visits': 3}],
                'exploration_feedback': {'note': 'Leave it'}}
        current = json.loads(build_browser_prompt('Go', page, [], system_prompt='agent')[-1]['content'])
        self.assertIn('previously_explored_pages', current)
        self.assertEqual(current['exploration_feedback']['note'], 'Leave it')


class BatchTests(unittest.TestCase):
    def setUp(self):
        for target, attr, kwargs in [(batch.outcome_memory, 'health', {'return_value': {'ok': True}}),
                                     (batch.outcome_memory, 'OutcomeStore', {}),
                                     (batch.reflection_memory_client, 'load', {'return_value': []})]:
            p = patch.object(target, attr, **kwargs); p.start(); self.addCleanup(p.stop)

    def run_batch(self, memory, reflect_error=False):
        tasks = [{'id': 'v3-013', 'goal': 'Go to the notification preferences page.', 'category': 'preferences_and_settings'}]
        seen = []
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); verdicts = iter(['fail', 'pass'])
            def run(goal, *a, **kwargs):
                seen.append(kwargs.get('explored_pages'))
                trace = root / f'trace-{len(seen)}.json'
                trace.write_text(json.dumps({'actions': [{'observation': obs('/hz/mycd/preferences/myx')}], 'final_page': obs('/hz/mycd/preferences/myx')}))
                return {'termination': 'agent_done', 'trace_path': str(trace), 'decisions': 1, 'browser_actions': 0, 'elapsed_seconds': 1}
            def reflect(task, source, verdict, examples):
                if reflect_error: raise ValueError('bad reflection')
                return {'memory_id': f'm{len(seen)}', 'task_id': task['id'], 'goal': task['goal'], 'category': task['category'],
                        'reflection': 'r', 'reflection_format': 'evidence_strategy_v2', 'reflection_model': 'x', 'source_trace': source}
            with patch.object(batch, 'ROOT', root), patch.object(batch, 'reset_cart', return_value=0), \
                 patch.object(batch, 'run', side_effect=run), patch.object(batch, 'judge', side_effect=lambda *a: {'verdict': next(verdicts)}), \
                 patch.object(batch.reflection_memory_client, 'generate', side_effect=reflect), contextlib.redirect_stdout(io.StringIO()):
                summary = batch.main(['--auto', '--start', '1', '--end', '1', '--memory-mode', 'on' if memory else 'off',
                                      '--max-attempts', '3', '--continue-on-failure'], tasks_override=tasks)
        return summary, seen

    def test_memory_retry_receives_explored_pages(self):
        summary, seen = self.run_batch(memory=True)
        self.assertIsNone(seen[0])
        self.assertEqual(seen[1][0]['page'], '/hz/mycd/preferences/myx')
        self.assertEqual(summary['tasks'][0]['outcome'], 'passed')

    def test_memory_off_retry_gets_nothing(self):
        _, seen = self.run_batch(memory=False)
        self.assertEqual(seen, [None, None])

    def test_reflection_failure_does_not_stop_experiment_batch(self):
        summary, seen = self.run_batch(memory=True, reflect_error=True)
        self.assertEqual((summary['status'], len(seen)), ('finished', 2))


class BaselineTests(unittest.TestCase):
    def test_baseline_off_condition_is_reused_and_only_on_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); (root / 'runs').mkdir()
            task_set = root / 'tasks.json'; task_set.write_text(json.dumps({'tasks': [{'id': 'v3-001', 'goal': 'g'}]}))
            base = root / 'baseline'; base.mkdir()
            (base / 'experiment.json').write_text(json.dumps({'task_set_sha256': experiment._sha256.__wrapped__([task_set]) if hasattr(experiment._sha256, '__wrapped__') else None,
                'start': 1, 'end': 1, 'max_attempts': 5, 'max_actions': 40, 'code_sha256': 'old', 'conditions': {'off': {'batches': ['b-off'], 'status': 'finished'}}}))
            with patch.object(experiment, 'ROOT', root):
                manifest = json.loads((base / 'experiment.json').read_text())
                manifest['task_set_sha256'] = experiment._sha256([task_set])
                (base / 'experiment.json').write_text(json.dumps(manifest))
                ran = []
                with patch.object(experiment, 'free_ports'), patch.object(experiment, 'move_memory', return_value=[]), \
                     patch.object(experiment, 'run_condition', side_effect=lambda c, *a: ran.append(c) or 'finished'), \
                     patch.object(experiment, 'report'), contextlib.redirect_stdout(io.StringIO()):
                    experiment.main(['run', '--task-set', str(task_set), '--baseline', str(base)])
                folder = next((root / 'runs' / 'experiments').iterdir())
                saved = json.loads((folder / 'experiment.json').read_text())
            self.assertEqual(ran, ['on'])
            self.assertEqual(saved['conditions']['off']['batches'], ['b-off'])
            self.assertEqual(saved['conditions']['off']['reused_from'], str(base))


if __name__ == '__main__':
    unittest.main()
