"""Price filters encoded as rh=p_36, and re-scoring of gold-page attempts in the experiment report."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from browser_agent.evaluation.amazon_judge import compare_page
from browser_agent.experiments import memory_experiment as experiment

TASKS = {t['id']: t for t in json.loads((Path(__file__).resolve().parents[1] / 'tasks' / 'amazon_goals_v3_gold.json').read_text())['tasks']}
A = 'https://www.amazon.com'


class PriceEncodingTests(unittest.TestCase):
    def test_minimum_from_rh_with_sort(self):
        # Recorded in the memory-off run for v3-042: a correct result the old rule rejected.
        url = A + '/s?k=insulated+water+bottle&rh=p_36%3A2500-&s=review-rank'
        self.assertTrue(compare_page(TASKS['v3-042']['gold_page'], {'url': url})['same_page'])

    def test_maximum_from_rh_is_still_bounded(self):
        # Recorded for v3-043: "Up To $40" does not meet "at most $30".
        url = A + '/s?k=desk+lamp&rh=p_36%3A-4000%2Cp_72%3A2661618011'
        self.assertEqual(compare_page(TASKS['v3-043']['gold_page'], {'url': url})['params_failed'], ['high-price'])
        ok = A + '/s?k=desk+lamp&rh=p_36%3A-3000%2Cp_72%3A2661618011'
        self.assertTrue(compare_page(TASKS['v3-043']['gold_page'], {'url': ok})['same_page'])

    def test_slider_parameters_still_work(self):
        url = A + '/s?k=USB-C+cables&low-price=54&high-price='
        self.assertTrue(compare_page(TASKS['v3-031']['gold_page'], {'url': url})['same_page'])


class RescoreTests(unittest.TestCase):
    def test_report_rescores_and_truncates_at_first_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            task = TASKS['v3-042']
            (folder / 'tasks.json').write_text(json.dumps({'tasks': [task]}))
            good = A + '/s?k=insulated+water+bottle&rh=p_36%3A2500-&s=review-rank'
            attempts = []
            for n in range(1, 6):
                run = folder / f'run-{n}'; run.mkdir()
                (run / 'trace.json').write_text(json.dumps({'termination': 'agent_done', 'actions': [
                    {'observation': {'url': A + '/'}, 'action': {'type': 'fill'}, 'usage': {'total_tokens': 10}},
                    {'observation': {'url': good}, 'action': {'type': 'done'}, 'usage': {'total_tokens': 10}}]}))
                (run / 'judge.json').write_text(json.dumps({'fresh_page': {'url': good}}))
                attempts.append({'attempt_number': n, 'evaluation': 'fail', 'termination': 'agent_done', 'decisions': 5,
                                 'browser_actions': 4, 'elapsed_seconds': 20, 'trace_path': str(run / 'trace.json'),
                                 'judge_path': str(run / 'judge.json')})
            batch = folder / 'batch'; batch.mkdir()
            (batch / 'summary.json').write_text(json.dumps({'status': 'finished', 'tasks': [{'id': 'v3-042', 'outcome': 'failed', 'attempts': attempts}]}))
            (folder / 'experiment.json').write_text(json.dumps({'task_set': str(folder / 'tasks.json'), 'start': 1, 'end': 1,
                'max_attempts': 5, 'max_actions': 40, 'profile': 'p', 'conditions': {'off': {'batches': [str(batch)]}}}))
            with contextlib.redirect_stdout(io.StringIO()):
                summary = experiment.report(folder)
            row = summary['conditions']['off']['all']
            self.assertEqual((row['passed'], row['mean_attempts'], row['pass_at_1']), (1, 1, 1.0))
            self.assertEqual(summary['rescored_changes'][0]['change'], 'pass on attempt none -> 1')
            self.assertIn('Re-scored attempts', (folder / 'report.md').read_text())


if __name__ == '__main__':
    unittest.main()
