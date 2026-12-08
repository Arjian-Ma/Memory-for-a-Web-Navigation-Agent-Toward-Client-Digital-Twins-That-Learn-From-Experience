"""Experiment mode in the batch runner, and the memory experiment's runner and metrics."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from browser_agent import run_amazon_batch as batch
from browser_agent.experiments import memory_experiment as experiment


class ContinueOnFailureTests(unittest.TestCase):
    def setUp(self):
        for target, attr, kwargs in [(batch.outcome_memory, 'health', {'return_value': {'ok': True}}),
                                     (batch.outcome_memory, 'OutcomeStore', {}),
                                     (batch.reflection_memory_client, 'load', {'return_value': []})]:
            p = patch.object(target, attr, **kwargs); p.start(); self.addCleanup(p.stop)

    def exercise(self, results, verdicts, extra):
        tasks = [{'id': 'v3-001', 'goal': 'A', 'category': 'account_navigation'},
                 {'id': 'v3-002', 'goal': 'B', 'category': 'account_navigation'}]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); results = iter(results); verdicts = iter(verdicts); runs = []
            def run(goal, *a, **k):
                runs.append(goal); trace = root / f'trace-{len(runs)}.json'; trace.write_text('{}')
                return {'termination': next(results), 'trace_path': str(trace), 'decisions': 3, 'browser_actions': 2, 'elapsed_seconds': 1}
            with patch.object(batch, 'ROOT', root), patch.object(batch, 'reset_cart', return_value=0), \
                 patch.object(batch, 'run', side_effect=run), patch.object(batch, 'judge', side_effect=lambda *a: {'verdict': next(verdicts)}), \
                 contextlib.redirect_stdout(io.StringIO()):
                summary = batch.main(['--auto', '--start', '1', '--end', '2', '--memory-mode', 'off'] + extra, tasks_override=tasks)
        return summary, runs

    def test_failed_task_is_recorded_and_next_task_runs(self):
        summary, runs = self.exercise(['agent_done'] * 3, ['fail', 'fail', 'pass'], ['--max-attempts', '2', '--continue-on-failure'])
        self.assertEqual(summary['status'], 'finished')
        self.assertEqual(runs, ['A', 'A', 'B'])
        self.assertEqual([t['outcome'] for t in summary['tasks']], ['failed', 'passed'])

    def test_action_limit_counts_as_failed_attempt(self):
        summary, runs = self.exercise(['action_limit', 'agent_done', 'agent_done'], ['pass', 'pass'], ['--max-attempts', '5', '--continue-on-failure'])
        self.assertEqual(summary['status'], 'finished')
        first = summary['tasks'][0]
        self.assertEqual(([a['termination'] for a in first['attempts']], first['outcome']), (['action_limit', 'agent_done'], 'passed'))

    def test_default_behaviour_still_stops(self):
        summary, runs = self.exercise(['agent_done'] * 2, ['fail', 'fail'], ['--max-attempts', '2'])
        self.assertEqual((summary['status'], runs), ('attempt_limit', ['A', 'A']))


def attempt(n, verdict, decisions, folder, termination='agent_done'):
    trace = folder / f'run-{n}-{decisions}' / 'trace.json'; trace.parent.mkdir(parents=True, exist_ok=True)
    trace.write_text(json.dumps({'actions': [{'usage': {'total_tokens': 100}}] * decisions}))
    judge = trace.with_name('judge.json'); judge.write_text(json.dumps({'usage': {'total_tokens': 50}}))
    return {'attempt_number': n, 'evaluation': verdict, 'termination': termination, 'decisions': decisions,
            'browser_actions': decisions - 1, 'elapsed_seconds': 30, 'trace_path': str(trace), 'judge_path': str(judge),
            'action_progress_review_usage': {'total_tokens': 10}}


class ReportTests(unittest.TestCase):
    def test_metrics_and_paired_comparison(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            tasks = [{'id': 'v3-001', 'difficulty': 'easy', 'category': 'x', 'goal': 'A'},
                     {'id': 'v3-002', 'difficulty': 'hard', 'category': 'x', 'goal': 'B'},
                     {'id': 'v3-003', 'difficulty': 'hard', 'category': 'x', 'goal': 'C'}]
            (folder / 'tasks.json').write_text(json.dumps({'tasks': tasks}))
            def write_batch(name, items):
                b = folder / name; b.mkdir(); (b / 'summary.json').write_text(json.dumps({'status': 'finished', 'tasks': items}))
                return str(b)
            off = write_batch('batch-off', [
                {'id': 'v3-001', 'outcome': 'passed', 'attempts': [attempt(1, 'fail', 9, folder), attempt(2, 'pass', 7, folder)]},
                {'id': 'v3-002', 'outcome': 'failed', 'attempts': [attempt(i, 'fail', 10, folder) for i in range(1, 6)]}])
            on = write_batch('batch-on', [
                {'id': 'v3-001', 'outcome': 'passed', 'attempts': [attempt(1, 'pass', 4, folder)]},
                {'id': 'v3-002', 'outcome': 'passed', 'attempts': [attempt(1, 'fail', 8, folder), attempt(2, 'fail', 8, folder, 'action_limit'), attempt(3, 'pass', 6, folder)]}])
            manifest = {'task_set': str(folder / 'tasks.json'), 'start': 1, 'end': 3, 'max_attempts': 5, 'max_actions': 40,
                        'profile': 'p', 'conditions': {'off': {'batches': [off]}, 'on': {'batches': [on]}}}
            (folder / 'experiment.json').write_text(json.dumps(manifest))
            with contextlib.redirect_stdout(io.StringIO()):
                summary = experiment.report(folder)
            off_all, on_all = summary['conditions']['off']['all'], summary['conditions']['on']['all']
            self.assertEqual((off_all['passed'], off_all['failed'], on_all['passed']), (1, 1, 2))
            self.assertEqual((off_all['pass_at_1'], on_all['pass_at_1']), (0.0, 0.5))
            self.assertEqual((off_all['mean_attempts'], on_all['mean_attempts']), (3.5, 2.0))
            self.assertEqual((off_all['mean_steps_to_success'], on_all['mean_steps_to_success']), (7, 5))
            self.assertEqual(summary['conditions']['on']['hard']['mean_retries'], 2)
            self.assertEqual(summary['paired']['passed_only_with_memory'], ['v3-002'])
            self.assertEqual((summary['paired']['mean_steps_to_success_off'], summary['paired']['mean_steps_to_success_on']), (7, 4))
            rows = list(__import__('csv').DictReader(open(folder / 'task_metrics.csv')))
            self.assertEqual(len(rows), 6)
            self.assertEqual([r['outcome'] for r in rows if r['task_id'] == 'v3-003'], ['not_run', 'not_run'])
            off_1 = next(r for r in rows if r['condition'] == 'off' and r['task_id'] == 'v3-001')
            self.assertEqual((off_1['retries'], off_1['passed_on_attempt'], off_1['tokens_all_attempts']), ('1', '2', str(1600 + 120)))
            self.assertIn('| Pass rate | 50% | 100% |', (folder / 'report.md').read_text())


class RunConditionTests(unittest.TestCase):
    def test_resumes_after_a_batch_stops_on_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); (root / 'runs').mkdir()
            statuses = iter([('judge_failed', ['v3-001', 'v3-002']), ('finished', ['v3-003'])])
            commands = []
            def fake_run(command, cwd=None):
                commands.append(command); status, ids = next(statuses)
                b = root / 'runs' / f'batch-{len(commands)}'; b.mkdir()
                (b / 'summary.json').write_text(json.dumps({'status': status, 'tasks': [{'id': i, 'attempts': []} for i in ids]}))
            args = type('A', (), {'start': 1, 'end': 3, 'task_set': root / 't.json', 'max_attempts': 5, 'max_actions': 40,
                                  'profile': 'p', 'reset_cart': 'cart'})()
            manifest = {'conditions': {}}
            with patch.object(experiment, 'ROOT', root), patch.object(experiment, 'free_ports'), \
                 patch.object(experiment, 'start_servers', return_value=[]), patch.object(experiment, 'move_memory', return_value=['actions.sqlite3']), \
                 patch.object(experiment.subprocess, 'run', side_effect=fake_run), contextlib.redirect_stdout(io.StringIO()):
                status = experiment.run_condition('on', args, root, manifest)
            self.assertEqual(status, 'finished')
            self.assertEqual([c[c.index('--start') + 1] for c in commands], ['1', '3'])
            self.assertIn('--continue-on-failure', commands[0])
            self.assertEqual(commands[0][commands[0].index('--memory-mode') + 1], 'on')
            self.assertEqual(len(manifest['conditions']['on']['batches']), 2)


if __name__ == '__main__':
    unittest.main()


class RelativeTaskSetTests(unittest.TestCase):
    def test_relative_task_set_path_is_accepted(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve(); (root / 'tasks').mkdir()
            (root / 'tasks' / 't.json').write_text(json.dumps({'tasks': [{'id': 'v3-001', 'goal': 'g'}]}))
            cwd = os.getcwd(); os.chdir(root)
            try:
                with patch.object(experiment, 'ROOT', root), patch.object(experiment, 'free_ports'), \
                     patch.object(experiment, 'move_memory', return_value=[]), \
                     patch.object(experiment, 'run_condition', return_value='finished'), \
                     patch.object(experiment, 'report'), contextlib.redirect_stdout(io.StringIO()):
                    experiment.main(['run', '--task-set', 'tasks/t.json', '--conditions', 'on'])
            finally:
                os.chdir(cwd)
            manifest = json.loads(next((root / 'runs' / 'experiments').iterdir()).joinpath('experiment.json').read_text())
            self.assertEqual(manifest['task_set'], str(root / 'tasks' / 't.json'))
