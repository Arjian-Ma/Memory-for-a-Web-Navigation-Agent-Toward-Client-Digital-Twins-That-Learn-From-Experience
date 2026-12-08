"""Seeding memory-on with the memory-off baseline: gold-verdict reflections, seeded databases, explored pages."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from browser_agent import run_amazon_batch as batch
from browser_agent.experiments import memory_experiment as experiment
from browser_agent.memory import build_reflections

A = 'https://www.amazon.com'
TASK = {'id': 'v3-013', 'goal': 'Go to the notification preferences page.', 'category': 'preferences_and_settings',
        'gold_page': {'kind': 'fixed', 'path': '^/preferences/cpc'}}


def write_trace(folder, name, final_path, termination='agent_done'):
    path = folder / name / 'trace.json'; path.parent.mkdir(parents=True)
    path.write_text(json.dumps({'termination': termination, 'actions': [{'observation': {'url': A + final_path}, 'action': {'type': 'done'}}],
                                'final_page': {'url': A + final_path}}))
    return str(path)


class GoldVerdictReflectionTests(unittest.TestCase):
    def test_action_limit_attempts_reflected_and_stop_at_first_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'tasks.json').write_text(json.dumps({'tasks': [TASK]}))
            attempts = [{'id': 'v3-013', 'trace_path': write_trace(root, 'a1', '/ap/cnep', 'action_limit')},
                        {'id': 'v3-013', 'trace_path': write_trace(root, 'a2', '/preferences/cpc/homepage/account-shipping/')},
                        {'id': 'v3-013', 'trace_path': write_trace(root, 'a3', '/preferences/cpc/homepage/account-shipping/')}]
            (root / 'summary.json').write_text(json.dumps({'tasks': [{'id': 'v3-013', 'attempts': attempts}]}))
            seen = []
            def generate(task, trace, judgment, source, *, examples):
                seen.append(judgment['verdict'])
                return {'memory_id': str(len(seen)), 'task_id': task['id'], 'source_trace': source, 'judge_verdict': judgment['verdict']}
            argv = ['build_reflections', '--output', str(root / 'out.jsonl'), '--summary', str(root / 'summary.json'),
                    '--task-set', str(root / 'tasks.json'), '--gold-verdicts']
            with patch.object(sys, 'argv', argv), patch.object(build_reflections, 'generate', side_effect=generate), \
                 contextlib.redirect_stdout(io.StringIO()):
                build_reflections.main()
            self.assertEqual(seen, ['fail', 'pass'])


class SeedConditionTests(unittest.TestCase):
    def test_seed_databases_copied_and_seed_memory_only_first_batch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); (root / 'runs').mkdir(); memory = root / 'action_memory'; memory.mkdir()
            seeds = root / 'seed'; seeds.mkdir(); (seeds / 'outcomes.sqlite3').write_text('db'); (seeds / 'actions.sqlite3').write_text('db')
            statuses = iter([('judge_failed', ['v3-013']), ('finished', ['v3-023'])]); commands = []
            def fake_run(command, cwd=None):
                commands.append(command); status, ids = next(statuses)
                b = root / 'runs' / f'batch-{len(commands)}'; b.mkdir()
                (b / 'summary.json').write_text(json.dumps({'status': status, 'tasks': [{'id': i, 'attempts': []} for i in ids]}))
            args = type('A', (), {'start': 1, 'end': 2, 'task_set': root / 't.json', 'max_attempts': 5, 'max_actions': 40,
                                  'profile': 'p', 'reset_cart': 'cart', 'seed_memory': root / 'seed.jsonl', 'seed_databases': seeds})()
            manifest = {'conditions': {}}
            with patch.object(experiment, 'ROOT', root), patch.object(experiment, 'MEMORY_DIR', memory), \
                 patch.object(experiment, 'free_ports'), patch.object(experiment, 'start_servers', side_effect=lambda d: self.assertTrue((memory / 'outcomes.sqlite3').exists()) or []), \
                 patch.object(experiment, 'move_memory', return_value=[]), patch.object(experiment.subprocess, 'run', side_effect=fake_run), \
                 contextlib.redirect_stdout(io.StringIO()):
                experiment.run_condition('on', args, root, manifest)
            self.assertIn('--seed-memory', commands[0])
            self.assertNotIn('--seed-memory', commands[1])
            self.assertEqual(manifest['conditions']['on']['seeded_databases']['files'], ['actions.sqlite3', 'outcomes.sqlite3'])


class SeededExploredPagesTests(unittest.TestCase):
    def test_first_attempt_sees_pages_from_seeded_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seeded_trace = write_trace(root, 'off-1', '/ap/cnep')
            records = [{'memory_id': 'm', 'task_id': 'v3-013', 'goal': TASK['goal'], 'judge_verdict': 'fail', 'source_trace': seeded_trace,
                        'reflection': 'r', 'reflection_format': 'evidence_strategy_v2', 'reflection_model': 'x', 'category': TASK['category']}]
            seen = []
            for target, attr, kwargs in [(batch.outcome_memory, 'health', {'return_value': {'ok': True}}), (batch.outcome_memory, 'OutcomeStore', {}),
                                         (batch.reflection_memory_client, 'load', {'return_value': records})]:
                p = patch.object(target, attr, **kwargs); p.start(); self.addCleanup(p.stop)
            def run(goal, *a, **kwargs):
                seen.append(kwargs.get('explored_pages'))
                return {'termination': 'agent_done', 'trace_path': write_trace(root, f'on-{len(seen)}', '/preferences/cpc/x'), 'decisions': 1}
            with patch.object(batch, 'ROOT', root), patch.object(batch, 'reset_cart', return_value=0), patch.object(batch, 'run', side_effect=run), \
                 patch.object(batch, 'judge', return_value={'verdict': 'pass'}), \
                 patch.object(batch.reflection_memory_client, 'generate', side_effect=lambda t, s, v, e: {**records[0], 'memory_id': 'n', 'judge_verdict': 'pass', 'source_trace': s}), \
                 contextlib.redirect_stdout(io.StringIO()):
                batch.main(['--auto', '--start', '1', '--end', '1', '--memory-mode', 'on', '--continue-on-failure'], tasks_override=[TASK])
            self.assertEqual(seen[0][0]['page'], '/ap/cnep')


if __name__ == '__main__':
    unittest.main()
