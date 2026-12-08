"""The decision retry shows the model its rejected reply, and prompt examples include reasons."""
import unittest
from unittest.mock import patch

from browser_agent.agents import amazon_agent
from browser_agent.agents.browser_prompt import SEQUENCE_GUIDANCE


class DecisionRetryTests(unittest.TestCase):
    def test_missing_reason_retry_includes_rejected_reply(self):
        replies = [({'type': 'fill', 'index': 3, 'value': 'USB-C cables'}, '{"type":"fill","index":3}', {}),
                   ({'type': 'fill', 'index': 3, 'value': 'USB-C cables', 'reason': 'Search for the product.'}, '{}', {})]
        prompts = []
        def model(task, obs, history, timeout, *, system_prompt, prompt_messages):
            prompts.append(prompt_messages)
            return replies[len(prompts) - 1]
        with patch.object(amazon_agent, 'model_action', side_effect=model):
            action, _, _, attempts = amazon_agent.choose_action('task', {}, [{'role': 'user', 'content': 'page'}], 'system')
        self.assertEqual(action['reason'], 'Search for the product.')
        self.assertEqual([a['status'] for a in attempts], ['invalid', 'succeeded'])
        retry = prompts[1]
        self.assertEqual(retry[-2], {'role': 'assistant', 'content': '{"type":"fill","index":3}'})
        self.assertIn('"reason"', retry[-1]['content'])

    def test_slider_examples_include_reason(self):
        self.assertIn('"value":"50.01","reason"', SEQUENCE_GUIDANCE)
        self.assertIn('must also contain the "reason" field', amazon_agent.PROMPT)


if __name__ == '__main__':
    unittest.main()
