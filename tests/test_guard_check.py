"""Failed-page guard yields to a pass on the same page; the chat grades runs that restate a test task."""
import json
import tempfile
import unittest
from pathlib import Path

from browser_agent.memory.outcome_memory import OutcomeStore
from browser_agent.web import chat_server

GOAL = 'Search for "desk lamp", filter to 4 Stars & Up, sort by Price: Low to High, and finish on the product page of a result that is not marked Sponsored.'
PRODUCT = 'https://www.amazon.com/gp/aw/d/B0FBGH7ZKV?pd_rd_plhdr=t&qid=1'


class GuardTests(unittest.TestCase):
    def store(self, verdicts):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        store = OutcomeStore(Path(tmp.name) / 'outcomes.sqlite3')
        for i, v in enumerate(verdicts):
            store.save(run_id=f'r{i}', profile='p', task_id='v3-044', goal=GOAL, url=PRODUCT, verdict=v)
        return store

    def test_failures_alone_still_block(self):
        self.assertEqual(len(self.store(['fail', 'fail']).failed_matches(profile='p', task_id='chat', goal=GOAL, url=PRODUCT)), 2)

    def test_a_pass_on_the_same_page_lifts_the_block(self):
        store = self.store(['fail', 'fail', 'pass'])
        self.assertEqual(store.failed_matches(profile='p', task_id='chat', goal=GOAL.replace('"', '“'), url=PRODUCT), [])
        # a pass for a different goal does not count
        other = self.store(['fail'])
        other.save(run_id='x', profile='p', task_id='v3-001', goal='Go to Your Orders.', url=PRODUCT, verdict='pass')
        self.assertEqual(len(other.failed_matches(profile='p', task_id='chat', goal=GOAL, url=PRODUCT)), 1)


class ChatCheckTests(unittest.TestCase):
    def test_matches_test_tasks_with_or_without_constraints(self):
        self.assertEqual(chat_server.matching_test_task('Go to the Patio, Lawn & Garden department page.')['id'], 'v3-023')
        self.assertEqual(chat_server.matching_test_task('Go to the notification preferences page')['id'], 'v3-013')
        self.assertIsNone(chat_server.matching_test_task('add a water bottle to cart'))

    def test_grades_final_page_even_when_stopped(self):
        gold = 'https://www.amazon.com/Patio-Lawn-Garden/b/?ie=UTF8&node=2972638011&ref_=sv_hg_7'
        trace = {'termination': 'user_stopped', 'actions': [], 'final_page': {'url': gold, 'text': 'Shop by category'}}
        check = chat_server.check_final_page('Go to the Patio, Lawn & Garden department page.', trace)
        self.assertEqual((check['task_id'], check['verdict'], check['agent_said_done']), ('v3-023', 'pass', False))
        wrong = {'termination': 'agent_done', 'actions': [], 'final_page': {'url': 'https://www.amazon.com/s?k=patio&i=lawngarden', 'text': ''}}
        self.assertEqual(chat_server.check_final_page('Go to the Patio, Lawn & Garden department page.', wrong)['verdict'], 'fail')

    def test_trace_is_not_stored_in_events(self):
        job = chat_server.Job('Go to the Patio, Lawn & Garden department page.', False, 10)
        job.on_event('final', {'url': 'u', 'trace': {'termination': 'agent_done', 'actions': [], 'final_page': {'url': 'https://www.amazon.com/', 'text': ''}}})
        self.assertNotIn('trace', job.events[0])
        self.assertEqual(job.events[0]['check']['verdict'], 'fail')
        json.dumps(job.events)


if __name__ == '__main__':
    unittest.main()
