import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from browser_agent.agents.action_graph import ActionGraph


def observation(value=''):
    return {'url': 'https://www.amazon.com/s?k=mug', 'title': 'Search', 'text': 'Search for mugs',
            'controls': [{'index': 0, 'type': 'input', 'label': 'Search Amazon', 'input_type': 'search'}],
            'form_state': [{'index': 0, 'value': value}], 'scroll': {'x': 0, 'y': 0}}


def review(step=1, recommendation='continue'):
    return {'assessment': 'no_progress', 'what_went_wrong': 'Search has not been submitted.',
            'evidence_steps': [step], 'improvement': 'Press Enter on the search input.',
            'uncertainty': 'No search results observed.', 'recommendation': recommendation}


class GraphTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.graph = ActionGraph('Find a mug', Path(self.tmp.name)/'action_graph.json')

    def test_filling_changes_state_then_repeated_fill_forms_self_loop(self):
        a = {'type': 'fill', 'index': 0, 'value': 'mug'}
        e = self.graph.begin(1, observation(), a)
        self.graph.finish(e, observation('mug'), 'succeeded')
        self.assertNotEqual(e['from'], e['to'])
        self.assertNotIn('observation_unchanged', e['signals'])
        for step in [2, 3]:
            e = self.graph.begin(step, observation('mug'), a)
            self.graph.finish(e, observation('mug'), 'succeeded')
        self.assertEqual(e['from'], e['to'])
        self.assertIn('repeated_action_from_same_observation', e['signals'])
        self.assertEqual(len(self.graph.data['nodes']), 2)

    def test_feedback_is_not_a_new_page_and_pending_edge_survives(self):
        before = observation()
        e = self.graph.begin(1, before, {'type': 'click', 'index': 0})
        saved = json.loads(self.graph.path.read_text())
        self.assertEqual(saved['edges'][0]['execution'], 'pending')
        after = {**before, 'graph_feedback': {'new': 'advice'}, 'retrieved_memories': ['memory']}
        self.graph.finish(e, after, 'failed', 'timeout')
        self.assertEqual(e['from'], e['to'])
        self.assertIn('action_did_not_complete', e['signals'])

    def test_missing_outcome_is_not_recorded_as_unchanged(self):
        e = self.graph.begin(1, observation(), {'type': 'click', 'index': 0})
        self.graph.finish(e, None, 'succeeded', unavailable='manual_verification_required')
        self.assertIsNone(e['to'])
        self.assertNotIn('observation_unchanged', e['signals'])

    def test_return_to_prior_state_and_scroll_changes(self):
        first = observation()
        second = {**first, 'scroll': {'x': 0, 'y': 650}}
        for step, before, after in [(1, first, second), (2, second, first)]:
            e = self.graph.begin(step, before, {'type': 'scroll', 'direction': 'down'})
            self.graph.finish(e, after, 'succeeded')
        self.assertIn('returned_to_prior_observation', e['signals'])
        self.assertNotEqual(e['from'], e['to'])

    def test_model_gets_graph_and_its_review_is_saved_with_usage(self):
        e = self.graph.begin(1, observation(), {'type': 'fill', 'index': 0, 'value': 'mug'})
        self.graph.finish(e, observation('mug'), 'succeeded')
        with patch('browser_agent.agents.action_graph.model_action', return_value=(review(), 'RAW', {'total_tokens': 42})) as model:
            self.graph.reflect(e)
        self.assertEqual(model.call_args.args[1]['action_graph']['edges'][0]['to'], e['to'])
        saved = json.loads(self.graph.path.read_text())['edges'][0]
        self.assertEqual(saved['reflection']['improvement'], 'Press Enter on the search input.')
        self.assertEqual(saved['reflection_usage']['total_tokens'], 42)

    def test_reviewer_sees_page_possibilities_action_and_new_page(self):
        e = self.graph.begin(1, observation(), {'type': 'fill', 'index': 0, 'value': 'mug'})
        self.graph.finish(e, observation('mug'), 'succeeded')
        trajectory = self.graph.context()['trajectory']
        self.assertEqual(len(trajectory), 3)
        self.assertNotIn('possible_actions', trajectory[0])
        self.assertEqual(trajectory[0]['page_summary']['form_state'][0]['value'], '')
        self.assertEqual(trajectory[1]['chosen_action']['value'], 'mug')
        self.assertEqual(trajectory[2]['page_summary']['form_state'][0]['value'], 'mug')
        self.assertIn('possible_actions', trajectory[2])

    def test_graph_reviewer_gets_short_history_and_full_latest_page(self):
        before = {**observation(), 'text':' '.join('old'+str(i) for i in range(100))}
        after = {**observation(), 'text':' '.join('new'+str(i) for i in range(150))}
        edge = self.graph.begin(1,before,{'type':'click','index':0})
        self.graph.finish(edge,after,'succeeded')
        trajectory = self.graph.context()['trajectory']
        self.assertLess(len(trajectory[0]['page_summary']['visible_text_excerpt'].split()),50)
        self.assertEqual(trajectory[-1]['page_summary']['visible_text_excerpt'],after['text'])

    def test_invalid_citation_and_bad_json_are_logged(self):
        e = self.graph.begin(1, observation(), {'type': 'done'})
        self.graph.finish(e, observation(), 'done')
        with patch('browser_agent.agents.action_graph.model_action', return_value=(review(999), 'bad citation', {})):
            with self.assertRaises(ValueError): self.graph.reflect(e)
        self.assertIn('recorded steps', e['reflection_error'])
        error = ValueError('Model returned invalid JSON')
        error.raw_model_response = 'not json'
        with patch('browser_agent.agents.action_graph.model_action', side_effect=error):
            with self.assertRaises(ValueError): self.graph.reflect(e)
        self.assertEqual(json.loads(self.graph.path.read_text())['edges'][0]['raw_reflection_response'], 'not json')


if __name__ == '__main__':
    unittest.main()
