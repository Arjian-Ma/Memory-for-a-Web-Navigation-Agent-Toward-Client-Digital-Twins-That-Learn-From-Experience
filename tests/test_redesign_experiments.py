"""Experiment runner and task sets: 50 rewordings, 30 similar tasks, interleaving, statistics, resume."""
import json
import re
import tempfile
import unittest
from pathlib import Path

from browser_agent.evaluation.amazon_judge import compare_page
from browser_agent.redesign import experiments as ex
from browser_agent.redesign.stores import TaskMemory


class TaskSetTests(unittest.TestCase):
    def test_fifty_distinct_rewordings_share_the_answer_key(self):
        tasks = ex.paraphrase_tasks(ex.EXPERIMENT_TASKS / 'paraphrases_v3-013.json')
        base = ex.base_task('v3-013')
        self.assertEqual(len(tasks), 50)
        self.assertEqual(len({t['goal'] for t in tasks}), 50)
        self.assertTrue(all(t['gold_page'] == base['gold_page'] and t['base_goal'] == base['goal'] for t in tasks))
        self.assertEqual(tasks[0]['id'], 'v3-013-p01')

    def test_thirty_similar_tasks_have_answer_keys_that_check_the_url(self):
        tasks = ex.similar_tasks(ex.EXPERIMENT_TASKS / 'similar_v3-043.json')
        self.assertEqual(len(tasks), 30)
        self.assertEqual(len({t['goal'] for t in tasks}), 30)
        good = {'url': 'https://www.amazon.com/s?k=Water+Bottles&rh=n%3A1%2Cp_72%3A1248879011&high-price=24'}
        too_dear = {'url': 'https://www.amazon.com/s?k=water+bottle&rh=p_72%3A1&high-price=30'}
        no_stars = {'url': 'https://www.amazon.com/s?k=water+bottle&high-price=20'}
        water = next(t for t in tasks if '"water bottle"' in t['goal'])
        self.assertTrue(compare_page(water['gold_page'], good)['same_page'])
        self.assertFalse(compare_page(water['gold_page'], too_dear)['same_page'])
        self.assertFalse(compare_page(water['gold_page'], no_stars)['same_page'])
        for t in tasks:
            term = re.search(r'"([^"]+)"', t['goal']).group(1)
            self.assertTrue(re.search(t['gold_page']['params']['k'], term, re.I), t['id'])
            self.assertEqual('rh' in t['gold_page']['params'], '4 Stars' in t['goal'], t['id'])

    def test_runs_alternate_conditions(self):
        runs = ex.same_runs('v3-013', 2, ['on', 'off'])
        self.assertEqual([r['run'] for r in runs], ['001-on', '001-off', '002-on', '002-off'])


class StatisticsTests(unittest.TestCase):
    def test_wilson_interval(self):
        self.assertEqual(ex.wilson(50, 50), (0.929, 1.0))
        self.assertEqual(ex.wilson(0, 50), (0.0, 0.071))
        low, high = ex.wilson(25, 50)
        self.assertTrue(low < 0.5 < high)


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.source = Path(self.tmp.name) / 'memory.sqlite3'
        TaskMemory(self.source).add_success(run_id='r', goal='g', route=[], final_page='/x')

    def fake_runner(self, outcomes):
        def runner(goal, *, task_id, category, memory, max_actions, profile, store):
            termination = outcomes.pop(0)
            return {'termination': termination, 'decisions': 3, 'decision_model_calls': 1, 'planning_model_calls': 1 if memory else 0,
                    'usage': {'total_tokens': 100}, 'elapsed_seconds': 5.0, 'trace_path': '/tmp/t.json',
                    'plan': {'scenario': 'same', 'mode': 'replay'} if memory else None,
                    'plan_progress': {'replayed': 2} if memory else None,
                    'filter': {'candidates': [{'goal': 'g', 'label': 'same'}]} if memory else None}
        return runner

    def judge(self, result, task, profile):
        return {'verdict': 'pass' if result['termination'] == 'agent_done' else 'fail', 'reason': 'x'}

    def test_runs_are_recorded_summarized_and_resumed(self):
        folder = Path(self.tmp.name) / 'exp'
        runs = ex.same_runs('v3-013', 3, ['on', 'off'])
        outcomes = ['agent_done', 'action_limit', 'agent_done', 'user_stopped']
        summary = ex.run_experiment('same', runs, folder, runner=self.fake_runner(outcomes), judge=self.judge, pause=0,
                                    memory_source=self.source, log=lambda *a: None)
        self.assertEqual(summary['runs'], 3)                       # the user-stopped run is not counted
        self.assertEqual(summary['conditions']['on']['passes'], 2)
        self.assertEqual(summary['conditions']['off']['passes'], 0)
        self.assertEqual(summary['conditions']['on']['scenarios'], {'same': 2})
        self.assertTrue((folder / 'memory.sqlite3').exists() and (folder / 'report.md').exists())
        summary = ex.run_experiment('same', runs, folder, runner=self.fake_runner(['agent_done', 'agent_done', 'agent_done']),
                                    judge=self.judge, pause=0, memory_source=self.source, log=lambda *a: None)
        self.assertEqual(summary['runs'], 6)
        self.assertEqual([json.loads(l)['run'] for l in (folder / 'results.jsonl').read_text().splitlines()],
                         ['001-on', '001-off', '002-on', '002-off', '003-on', '003-off'])
        self.assertIn('| memory on | 3 | 3 |', (folder / 'report.md').read_text())

    def test_plan_only_shows_whether_the_stored_task_is_found(self):
        from browser_agent.redesign import llm
        base = ex.base_task('v3-013')
        TaskMemory(self.source).add_success(run_id='p', goal=base['goal'], route=[{'n': 1, 'on': '/', 'do': 'click',
                                            'label': 'Account & Lists', 'to': '/gp/css/homepage.html'}], final_page='/preferences/cpc')
        replies = [{'labels': [{'id': 1, 'label': 'same'}]}] * 2
        old = llm.CALLER
        llm.CALLER = lambda messages, timeout: (replies.pop(0), '{}', {})
        self.addCleanup(setattr, llm, 'CALLER', old)
        runs = ex.interleave(ex.paraphrase_tasks(ex.EXPERIMENT_TASKS / 'paraphrases_v3-013.json', 2), ['on'])
        rows = ex.plan_only('paraphrase', runs, Path(self.tmp.name) / 'plans', memory_source=self.source, log=lambda *a: None)
        self.assertEqual([(r['scenario'], r['base_task_label']) for r in rows], [('same', 'same'), ('same', 'same')])

    def test_memory_off_can_have_its_own_step_limit(self):
        limits = []

        def runner(goal, *, task_id, category, memory, max_actions, profile, store):
            limits.append((memory, max_actions))
            return {'termination': 'action_limit', 'trace_path': '/tmp/t.json'}
        ex.run_experiment('same', ex.same_runs('v3-013', 1, ['on', 'off']), Path(self.tmp.name) / 'lim', runner=runner,
                          judge=self.judge, pause=0, memory_source=self.source, max_actions=40, max_actions_off=20,
                          log=lambda *a: None)
        self.assertEqual(limits, [(True, 40), (False, 20)])

    def test_old_agent_condition_and_fewer_memory_off_runs_resume_an_existing_folder(self):
        folder = Path(self.tmp.name) / 'old'
        calls = []

        def make(name):
            def runner(goal, *, task_id, category, memory, max_actions, profile, store):
                calls.append((name, max_actions))
                return {'termination': 'agent_done' if name == 'on' else 'action_limit', 'decisions': 3,
                        'review_model_calls': 2 if name == 'old' else None, 'trace_path': '/tmp/t.json'}
            return runner
        runners = {'on': make('on'), 'off': make('off'), 'old': make('old')}
        first = ex.same_runs('v3-013', 2, ['on', 'off'])
        ex.run_experiment('same', first, folder, runner=runners, judge=self.judge, pause=0, memory_source=self.source,
                          max_actions_off=20, log=lambda *a: None)
        runs = ex.same_runs('v3-013', 4, ['on', 'off', 'old'], runs_off=2)
        self.assertEqual([r['run'] for r in runs], ['001-on', '001-off', '001-old', '002-on', '002-off', '002-old', '003-on', '004-on'])
        calls.clear()
        summary = ex.run_experiment('same', runs, folder, runner=runners, judge=self.judge, pause=0, memory_source=self.source,
                                    max_actions_off=20, log=lambda *a: None)
        self.assertEqual(calls, [('old', 20), ('old', 20), ('on', 40), ('on', 40)])
        self.assertEqual({c: s['runs'] for c, s in summary['conditions'].items()}, {'off': 2, 'old': 2, 'on': 4})
        self.assertEqual(summary['conditions']['old']['mean_model_calls'], 2.0)
        self.assertIn('| old agent, memory off | 2 | 0 |', (folder / 'report.md').read_text())
        meta = json.loads((folder / 'experiment.json').read_text())
        self.assertEqual((meta['runs_by_condition'], len(meta['resumed_at'])), ({'on': 4, 'off': 2, 'old': 2}, 1))


if __name__ == '__main__':
    unittest.main()
