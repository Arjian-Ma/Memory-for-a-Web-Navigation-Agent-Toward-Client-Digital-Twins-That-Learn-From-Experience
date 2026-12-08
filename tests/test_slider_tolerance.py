"""The nearest slider step that meets a bound is recorded and passed to the judge."""
import unittest
from unittest.mock import MagicMock

from browser_agent.agents import amazon_agent
from browser_agent.evaluation.amazon_judge import JUDGE_PROMPT, step_evidence
from test_agent_fixes import PRICES, FakeSlider, results_page


class NearestStepTests(unittest.TestCase):
    def set_minimum(self, prices, value):
        page = MagicMock()
        page.evaluate_handle.return_value.as_element.return_value = FakeSlider(prices)
        obs = results_page([{'type': 'input', 'input_type': 'range', 'label': 'Minimum price'}])
        original = amazon_agent.move_cursor
        amazon_agent.move_cursor = lambda *args: None
        try:
            return amazon_agent.execute_action(page, obs, {'type': 'set', 'index': 0, 'value': value})
        finally:
            amazon_agent.move_cursor = original

    def test_amazon_like_steps_record_the_step_below(self):
        detail = self.set_minimum([0, 10, 20, 30, 40, 49, 54, 60, 2900], '50.01')
        self.assertEqual((detail['step_before_target'], detail['value_text']), ('$49', '$54'))
        self.assertIn('closest available value', detail['note'])

    def test_exact_step_still_reports_neighbour(self):
        detail = self.set_minimum(PRICES, '50')
        self.assertEqual((detail['step_before_target'], detail['value_text']), ('$45', '$50'))

    def test_no_note_when_target_unreachable(self):
        detail = self.set_minimum([0, 10, 20], '50')
        self.assertNotIn('note', detail)

    def test_judge_sees_slider_result_and_tolerance_rule(self):
        detail = {'value_text': '$54', 'step_before_target': '$49', 'reached_target': True}
        trace = {'actions': [{'step': 3, 'observation': {'url': 'u', 'title': 't', 'text': 'x',
                                                          'controls': [{'label': 'Minimum price'}]},
                              'action': {'type': 'set', 'index': 0, 'value': '50.01'},
                              'execution': 'succeeded', 'execution_detail': detail}]}
        step = step_evidence(trace)[0]
        self.assertEqual(step['execution_detail'], detail)
        self.assertEqual(step['target_label'], 'Minimum price')
        self.assertIn('first available step that meets the requested bound', JUDGE_PROMPT)


if __name__ == '__main__':
    unittest.main()
