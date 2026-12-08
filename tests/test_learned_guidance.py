"""Learned guidance: validation, versioned saves, prompt composition and revision after reflections."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from browser_agent import run_amazon_batch as batch
from browser_agent.memory import guidance

GUIDE = '## Account pages\n- Settings for messages live under the "Communication and content" section of Your Account.\n'


class GuidanceTests(unittest.TestCase):
    def test_validate(self):
        self.assertEqual(guidance.validate({'guidance': GUIDE, 'changes': []})['guidance'], GUIDE.strip())
        for bad in ({'guidance': ''}, {'guidance': 'no bullets here'}, {'guidance': GUIDE + '- call +1 805 555 0100'},
                    {'guidance': 'x' * 7000 + '\n- a'}, {'guidance': GUIDE, 'changes': [{'type': 'rewrite'}]}):
            with self.assertRaises(ValueError):
                guidance.validate(bad)

    def test_compact_keeps_strategies_and_route(self):
        record = {'memory_id': 'm1', 'task_id': 'v3-011', 'category': 'preferences_and_settings', 'judge_verdict': 'pass',
                  'goal': 'Go to the Advertising Preferences page. Do not change any preference.',
                  'reflection': 'Operational evidence:\n- long\nInterpretation and reusable strategies:\n- Use Your Account.',
                  'successful_route': {'steps': [{'action': 'click', 'target': "click on 'Advertising preferences' (succeeded)",
                                                  'page_path': '/gp/css/homepage.html', 'next_page_path': '/adprefs'}]}}
        c = guidance.compact(record)
        self.assertEqual(c['strategies'], '- Use Your Account.')
        self.assertEqual(c['goal'], 'Go to the Advertising Preferences page.')
        self.assertEqual(c['route'][0]['next_page_path'], '/adprefs')

    def test_save_versions_and_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(guidance.read(tmp), ('', 0))
            guidance.save(tmp, {'guidance': GUIDE, 'changes': [{'type': 'add', 'rule': 'x'}], 'source_memory_ids': ['m1']}, trigger='build')
            v = guidance.save(tmp, {'guidance': GUIDE + '- Another rule.', 'changes': [{'type': 'add', 'rule': 'y'}]}, trigger='v3-013 attempt 1 (fail)')
            text, version = guidance.read(tmp)
            self.assertEqual((v, version), (2, 2))
            self.assertIn('Another rule', text)
            history = [json.loads(l) for l in (Path(tmp) / guidance.HISTORY_FILE).read_text().splitlines()]
            self.assertEqual([h['trigger'] for h in history], ['build', 'v3-013 attempt 1 (fail)'])

    def test_update_retries_malformed_output(self):
        replies = iter([({'guidance': 'no bullets'}, '{}', {}), ({'guidance': GUIDE, 'changes': []}, '{}', {'total_tokens': 5})])
        with patch('browser_agent.agents.agent.model_action', side_effect=lambda *a, **k: next(replies)), \
             patch('browser_agent.agents.agent.load_env'):
            result = guidance.update('', [{'memory_id': 'm1', 'reflection': 'x'}])
        self.assertEqual((result['attempts'], result['source_memory_ids']), (2, ['m1']))

    def test_compose_tells_agent_to_follow_guidance(self):
        block = guidance.compose(GUIDE)
        self.assertIn('[LEARNED GUIDANCE FROM EARLIER ATTEMPTS]', block)
        self.assertIn('Follow them', block)
        self.assertNotIn('can be wrong', block)


class BatchGuidanceTests(unittest.TestCase):
    def setUp(self):
        for target, attr, kwargs in [(batch.outcome_memory, 'health', {'return_value': {'ok': True}}),
                                     (batch.outcome_memory, 'OutcomeStore', {}),
                                     (batch.reflection_memory_client, 'load', {'return_value': []})]:
            p = patch.object(target, attr, **kwargs); p.start(); self.addCleanup(p.stop)

    def run_batch(self, extra, update_effect=None):
        tasks = [{'id': 'v3-013', 'goal': 'Go to the notification preferences page.', 'category': 'preferences_and_settings'}]
        prompts = []
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); (root / 'action_memory').mkdir()
            guidance.save(root / 'action_memory', {'guidance': GUIDE, 'changes': []}, trigger='build')
            verdicts = iter(['fail', 'pass'])
            def run(goal, *a, **kwargs):
                prompts.append(kwargs.get('learned_guidance'))
                trace = root / f'trace-{len(prompts)}.json'; trace.write_text(json.dumps({'actions': []}))
                return {'termination': 'agent_done', 'trace_path': str(trace), 'decisions': 1}
            def reflect(task, source, verdict, examples):
                return {'memory_id': f'm{len(prompts)}', 'task_id': task['id'], 'goal': task['goal'], 'category': task['category'],
                        'judge_verdict': verdict, 'reflection': 'r', 'reflection_seconds': 1}
            update = update_effect or (lambda current, records: {'guidance': current + f'\n- Rule from {records[0]["memory_id"]}.',
                                                                 'changes': [{'type': 'add', 'rule': 'r'}], 'seconds': 1, 'usage': {}})
            with patch.object(batch, 'ROOT', root), patch.object(batch, 'reset_cart', return_value=0), \
                 patch.object(batch, 'run', side_effect=run), patch.object(batch, 'judge', side_effect=lambda *a: {'verdict': next(verdicts)}), \
                 patch.object(batch.reflection_memory_client, 'generate', side_effect=reflect), \
                 patch.object(batch.guidance, 'update', side_effect=update), contextlib.redirect_stdout(io.StringIO()):
                summary = batch.main(['--auto', '--start', '1', '--end', '1', '--max-attempts', '3', '--continue-on-failure'] + extra,
                                     tasks_override=tasks)
            final = guidance.read(root / 'action_memory')
        return summary, prompts, final

    def test_guidance_in_prompt_and_revised_after_each_reflection(self):
        summary, prompts, (text, version) = self.run_batch(['--memory-mode', 'on', '--learned-guidance'])
        self.assertEqual(prompts[0], GUIDE.strip())
        self.assertIn('Rule from m1', prompts[1])  # the retry sees the revision made after attempt 1
        self.assertEqual(version, 3)
        attempts = summary['tasks'][0]['attempts']
        self.assertEqual([a['learned_guidance_version'] for a in attempts], [1, 2])
        self.assertEqual(attempts[0]['learned_guidance_update']['version'], 2)

    def test_failed_update_keeps_guidance(self):
        def broken(current, records): raise ValueError('bad output')
        summary, prompts, (text, version) = self.run_batch(['--memory-mode', 'on', '--learned-guidance'], broken)
        self.assertEqual((version, prompts[1]), (1, GUIDE.strip()))
        self.assertIn('error', summary['tasks'][0]['attempts'][0]['learned_guidance_update'])

    def test_not_used_without_flag_or_memory(self):
        _, prompts, _ = self.run_batch(['--memory-mode', 'on'])
        self.assertEqual(prompts, [None, None])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.run_batch(['--memory-mode', 'off', '--learned-guidance'])


if __name__ == '__main__':
    unittest.main()
