import unittest
from unittest.mock import patch
from browser_agent.agents import amazon_agent
class DecisionReasonTests(unittest.TestCase):
    def test_missing_reason_is_retried_and_saved(self):
        responses=[({'type':'scroll','direction':'down'},'first',{'total_tokens':2}),
                   ({'type':'scroll','direction':'down','reason':'Look for more help topics.'},'second',{'total_tokens':3})]
        with patch.object(amazon_agent,'model_action',side_effect=responses) as model:
            action,raw,usage,attempts=amazon_agent.choose_action('goal',{},[{'role':'user','content':'page'}],'system')
        self.assertEqual(action['reason'],'Look for more help topics.')
        self.assertEqual([a['status'] for a in attempts],['invalid','succeeded'])
        self.assertEqual(attempts[0]['raw_model_response'],'first')
        self.assertIn('reason field',model.call_args.kwargs['prompt_messages'][-1]['content'])

    def test_invalid_reason_twice_stops_before_action(self):
        with patch.object(amazon_agent,'model_action',return_value=({'type':'done'},'raw',{})):
            with self.assertRaises(ValueError) as caught:
                amazon_agent.choose_action('goal',{},[],'system')
        self.assertEqual(len(caught.exception.decision_attempts),2)
