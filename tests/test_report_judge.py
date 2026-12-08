"""Tests from the fourth goal-066 run: done without a report, and quotes cited from the wrong source."""
import unittest
from unittest.mock import patch

from browser_agent.agents import amazon_agent
from browser_agent.evaluation.amazon_judge import validated_verdict

GOAL = ('Search for USB-C cables and apply a price filter so results cost strictly more than $50 USD '
        '(minimum $50.01). Report the applied price filter and the results-page URL. Do not add anything to the cart.')
TASK = {'id': 'goal-066', 'goal': GOAL, 'category': 'comparison_and_filters'}
AGENT_URL = ('https://www.amazon.com/s?k=USB-C+cables&crid=3QLNMX67XP3HV&qid=1793912613&rnid=386442011'
             '&sprefix=usb-c+cables%2Caps%2C148&ref=sr_nr_p_36_0_0&low-price=54&high-price=')
FRESH = {'url': 'https://www.amazon.com/s?k=USB-C+cables&rh=p_36%3A5400-&ref=sr_nr_p_36_0_0',
         'title': 'Amazon.com : USB-C cables',
         'text': '1-16 of over 20,000 results for "USB-C cables"\nPrice\n$54\n–\n$8,900+\nReset price range'}


def trace(answer=None):
    final = {'step': 4, 'observation': {'url': AGENT_URL, 'title': 'Amazon.com: USB-C Cables - $54 & Above',
                                        'text': '1-16 of over 20,000 results'},
             'action': {'type': 'done', 'reason': 'Filter applied.', **({'answer': answer} if answer else {})}}
    return {'termination': 'agent_done', 'answer': answer, 'actions': [final]}


MISLABELED = {'verdict': 'pass', 'limitations': 'none', 'evidence': [
    {'source': 'fresh_page', 'quote': '1-16 of over 20,000 results for "USB-C cables"'},
    {'source': 'fresh_page', 'quote': 'Amazon.com: USB-C Cables - $54 & Above'},
    {'source': 'fresh_page', 'quote': AGENT_URL[:150]}]}


class JudgeTests(unittest.TestCase):
    def test_missing_report_fails_even_if_model_passes(self):
        result = validated_verdict(TASK, trace(), FRESH, MISLABELED)
        self.assertEqual(result['verdict'], 'fail')
        self.assertIn('without an answer', result['reason'])

    def test_mislabeled_quotes_are_corrected_to_the_step_they_came_from(self):
        answer = 'Applied filter: $54 & Above. URL: ' + AGENT_URL
        result = validated_verdict(TASK, trace(answer), FRESH, MISLABELED)
        self.assertEqual(result['verdict'], 'pass')
        self.assertEqual([e['source'] for e in result['evidence']], ['fresh_page', 'step:4', 'step:4'])
        self.assertEqual(len(result['evidence_adjustments']), 2)

    def test_invented_quote_is_still_rejected(self):
        decision = {**MISLABELED, 'evidence': [{'source': 'fresh_page', 'quote': 'Results over $50 only'}]}
        result = validated_verdict(TASK, trace('Applied $54 & Above'), FRESH, decision)
        self.assertEqual(result['verdict'], 'unknown')

    def test_quote_only_in_agent_answer_is_not_relabelled_as_page_evidence(self):
        decision = {**MISLABELED, 'evidence': [{'source': 'fresh_page', 'quote': 'Applied filter: $54'}]}
        result = validated_verdict(TASK, trace('Applied filter: $54 & Above'), FRESH, decision)
        self.assertEqual(result['verdict'], 'unknown')


class AgentReportTests(unittest.TestCase):
    def choose(self, replies):
        prompts = []
        def model(task, obs, history, timeout, *, system_prompt, prompt_messages):
            prompts.append(prompt_messages)
            return replies[len(prompts) - 1]
        with patch.object(amazon_agent, 'model_action', side_effect=model):
            result = amazon_agent.choose_action(GOAL, {}, [{'role': 'user', 'content': 'page'}], 'system')
        return result, prompts

    def test_done_without_answer_on_report_task_is_retried(self):
        replies = [({'type': 'done', 'reason': 'Filter applied.'}, '{"type":"done"}', {}),
                   ({'type': 'done', 'answer': 'Applied $54 & Above; URL https://www.amazon.com/s?k=x', 'reason': 'Done.'}, '{}', {})]
        (action, _, _, attempts), prompts = self.choose(replies)
        self.assertIn('answer', action)
        self.assertEqual([a['status'] for a in attempts], ['invalid', 'succeeded'])
        self.assertIn('"answer"', prompts[1][-1]['content'])

    def test_done_without_answer_is_fine_when_no_report_is_asked(self):
        replies = [({'type': 'done', 'reason': 'Added to cart.'}, '{}', {})]
        with patch.object(amazon_agent, 'model_action', side_effect=lambda *a, **k: replies[0]):
            action, _, _, attempts = amazon_agent.choose_action('Add one mug to the cart.', {}, [], 'system')
        self.assertEqual(attempts[0]['status'], 'succeeded')


if __name__ == '__main__':
    unittest.main()
