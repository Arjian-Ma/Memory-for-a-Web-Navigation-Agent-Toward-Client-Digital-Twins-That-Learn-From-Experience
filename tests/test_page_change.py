"""Tests for page_change feedback, search-submit labels and the no-op repeat guard (goal-066 run 3)."""
import json
import unittest

from browser_agent.agents.browser_prompt import (action_result, apply_noop_guard, build_browser_prompt,
                                                 page_change, possible_actions, repeated_noop_action)

PLAIN = 'https://www.amazon.com/s?k=USB-C+cables&crid=VAOB1VXSPTD4&sprefix=usb-c+cables%2Caps%2C185&ref=nb_sb_noss_1'
FILTERED = ('https://www.amazon.com/s?k=USB-C+cables&crid=VAOB1VXSPTD4&qid=1793912308&rnid=386442011'
            '&sprefix=usb-c+cables%2Caps%2C185&ref=sr_nr_p_36_0_0&low-price=54&high-price=')


def page(url, minimum='$0', title='Amazon.com : USB-C cables'):
    return {'url': url, 'title': title, 'text': 'results',
            'controls': [{'index': 0, 'type': 'input', 'input_type': 'search', 'label': 'Search Amazon'},
                         {'index': 1, 'type': 'input', 'input_type': 'submit', 'label': 'Go', 'submits_search': True},
                         {'index': 2, 'type': 'input', 'input_type': 'range', 'label': 'Minimum price',
                          'range': {'value': '0', 'value_text': minimum + '\n Most results are in this price range'}}]}


def entry(obs, action, execution='succeeded', step=1):
    return {'step': step, 'observation': obs, 'action': action, 'execution': execution}


SET = {'type': 'set', 'index': 2, 'value': '50.01', 'reason': 'Set minimum price.'}


class PageChangeTests(unittest.TestCase):
    def test_slider_filter_shows_url_and_slider_change(self):
        change = page_change(page(PLAIN), page(FILTERED, '$54'))
        self.assertEqual(change['url_query']['added'], {'low-price': '54', 'high-price': ''})
        self.assertEqual(change['sliders'], {'Minimum price': {'from': '$0', 'to': '$54'}})
        self.assertNotIn('qid', json.dumps(change))  # volatile parameters are ignored

    def test_search_resubmit_shows_filter_removed(self):
        change = page_change(page(FILTERED, '$54'), page(PLAIN))
        self.assertEqual(change['url_query']['removed'], {'low-price': '54', 'high-price': ''})

    def test_no_change_is_reported(self):
        self.assertTrue(page_change(page(FILTERED, '$54'), page(FILTERED, '$54'))['unchanged'])

    def test_change_reaches_current_and_history_prompts(self):
        history = [entry(page(PLAIN), SET, step=1),
                   entry(page(FILTERED, '$54'), {'type': 'press', 'index': 1, 'key': 'Enter', 'reason': 'x'}, step=2)]
        messages = build_browser_prompt('Filter', page(PLAIN), history, system_prompt='agent')
        second = json.loads(messages[-3]['content'])
        current = json.loads(messages[-1]['content'])
        self.assertEqual(second['previous_action_result']['page_change']['url_query']['added']['low-price'], '54')
        self.assertEqual(current['previous_action_result']['page_change']['url_query']['removed']['low-price'], '54')

    def test_action_result_without_next_observation_is_unchanged(self):
        self.assertNotIn('page_change', action_result({'execution': 'succeeded', 'observation': page(PLAIN)}))


class SearchSubmitLabelTests(unittest.TestCase):
    def test_search_go_is_labelled(self):
        labels = [c['label'] for c in possible_actions(page(PLAIN))['controls']]
        self.assertIn('Go (search box submit)', labels)


class NoopRepeatTests(unittest.TestCase):
    def test_repeated_set_without_change_is_withheld(self):
        filtered = page(FILTERED, '$54')
        history = [entry(filtered, SET, step=8), entry(filtered, SET, step=9)]
        warning = repeated_noop_action(history, filtered)
        self.assertEqual((warning['action'], warning['current_index']), ('set', 2))
        offered = apply_noop_guard(possible_actions(filtered), warning)
        self.assertNotIn(2, [c['index'] for c in offered['controls']])
        self.assertIn('done', [a['type'] for a in offered['global']])

    def test_repeat_that_changed_the_page_is_allowed(self):
        history = [entry(page(PLAIN), SET, step=1), entry(page(PLAIN), SET, step=2)]
        self.assertIsNone(repeated_noop_action(history, page(FILTERED, '$54')))

    def test_different_actions_are_allowed(self):
        filtered = page(FILTERED, '$54')
        press = {'type': 'press', 'index': 0, 'key': 'Enter', 'reason': 'x'}
        self.assertIsNone(repeated_noop_action([entry(filtered, SET), entry(filtered, press)], filtered))

    def test_single_action_is_allowed(self):
        filtered = page(FILTERED, '$54')
        self.assertIsNone(repeated_noop_action([entry(filtered, SET)], filtered))


if __name__ == '__main__':
    unittest.main()
