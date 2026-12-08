"""Offline tests for the goal-066 fixes: price sliders, list trimming, off-page controls and scroll loops."""
import json
import unittest
from unittest.mock import MagicMock

from browser_agent.agents import amazon_agent
from browser_agent.agents.browser_prompt import (action_result, apply_scroll_stall, build_browser_prompt,
                                                 link_target_key, possible_actions, scroll_stall,
                                                 validate_offered_action)

RESULTS = 'https://www.amazon.com/s?k=USB-C+cables'


def results_page(controls, text='USB-C cable results', url=RESULTS):
    return {'url': url, 'title': 'Amazon.com : USB-C cables', 'text': text,
            'controls': [{'index': i, **c} for i, c in enumerate(controls)]}


SLIDERS = [{'type': 'input', 'input_type': 'range', 'label': 'Minimum price',
            'range': {'min': '0', 'max': '20', 'step': '1', 'value': '0', 'value_text': '$0'}},
           {'type': 'input', 'input_type': 'range', 'label': 'Maximum price',
            'range': {'min': '0', 'max': '20', 'step': '1', 'value': '20', 'value_text': '$2,900+'}}]


class SliderOfferTests(unittest.TestCase):
    def test_range_inputs_offer_set_with_their_state(self):
        offered = possible_actions(results_page(SLIDERS))
        minimum = offered['controls'][0]
        self.assertEqual(minimum['actions'], ['set'])
        self.assertEqual(minimum['range']['value_text'], '$0')
        self.assertIn('units', minimum['value_format'])

    def test_set_requires_numeric_value_and_a_slider(self):
        page = results_page(SLIDERS + [{'type': 'input', 'input_type': 'search', 'label': 'Search Amazon'}])
        offered = possible_actions(page)
        validate_offered_action({'type': 'set', 'index': 0, 'value': '$50.01'}, offered)
        with self.assertRaisesRegex(ValueError, 'numeric'):
            validate_offered_action({'type': 'set', 'index': 0, 'value': 'fifty'}, offered)
        with self.assertRaisesRegex(ValueError, 'not among'):
            validate_offered_action({'type': 'set', 'index': 2, 'value': '50'}, offered)

    def test_set_result_reaches_next_prompt(self):
        entry = {'execution': 'succeeded', 'execution_detail': {'value_text': '$50', 'reached_target': True}}
        self.assertEqual(action_result(entry)['execution_detail']['value_text'], '$50')


class FakeSlider:
    """A range input whose steps map to dollars non-linearly, like Amazon's price slider."""
    def __init__(self, prices, value=0, labelled=True):
        self.prices, self.value, self.labelled, self.keys = prices, value, labelled, []

    def press(self, key, timeout=None):
        self.keys.append(key)
        last = len(self.prices) - 1
        self.value = {'Home': 0, 'End': last, 'ArrowRight': min(last, self.value + 1),
                      'ArrowLeft': max(0, self.value - 1)}[key]

    def evaluate(self, script, previous=None):
        assert script == amazon_agent.SLIDER_STATE
        text = f'${self.prices[self.value]:,}' if self.labelled else ''
        return {'value': str(self.value), 'value_text': text, 'min': '0', 'max': str(len(self.prices) - 1), 'step': '1'}


PRICES = [0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55, 60, 70, 80, 90, 100, 150, 200, 500, 2900]


class SetSliderTests(unittest.TestCase):
    def execute(self, slider, label, value):
        page = MagicMock()
        page.evaluate_handle.return_value.as_element.return_value = slider
        control = {'index': 0, 'type': 'input', 'input_type': 'range', 'label': label}
        obs = results_page([control])
        original = amazon_agent.move_cursor
        amazon_agent.move_cursor = lambda *args: None
        try:
            return amazon_agent.execute_action(page, obs, {'type': 'set', 'index': 0, 'value': value})
        finally:
            amazon_agent.move_cursor = original

    def test_minimum_moves_up_to_first_price_at_or_above_target(self):
        slider = FakeSlider(PRICES)
        detail = self.execute(slider, 'Minimum price', '50.01')
        self.assertEqual(detail['value_text'], '$55')
        self.assertTrue(detail['reached_target'])
        self.assertEqual(detail['amount_source'], 'aria-valuetext')
        self.assertEqual(slider.keys[0], 'Home')
        self.assertEqual(set(slider.keys[1:]), {'ArrowRight'})

    def test_maximum_moves_down_to_last_price_at_or_below_target(self):
        slider = FakeSlider(PRICES, value=len(PRICES) - 1)
        detail = self.execute(slider, 'Maximum price', '100')
        self.assertEqual(detail['value_text'], '$100')
        self.assertEqual(slider.keys[0], 'End')

    def test_target_beyond_slider_reports_not_reached(self):
        detail = self.execute(FakeSlider([0, 10, 20]), 'Minimum price', '50')
        self.assertFalse(detail['reached_target'])
        self.assertEqual(detail['value_text'], '$20')

    def test_unlabelled_slider_warns_that_amount_is_raw_position(self):
        detail = self.execute(FakeSlider(PRICES, labelled=False), 'Minimum price', '5')
        self.assertEqual(detail['amount_source'], 'raw slider value')
        self.assertIn('caution', detail)

    def test_set_is_rejected_on_non_slider_controls(self):
        page = MagicMock()
        obs = results_page([{'type': 'input', 'input_type': 'search', 'label': 'Search Amazon'}])
        with self.assertRaisesRegex(ValueError, 'slider'):
            amazon_agent.execute_action(page, obs, {'type': 'set', 'index': 0, 'value': '5'})


class TrimmingTests(unittest.TestCase):
    def card(self, asin, title):
        base = f'https://www.amazon.com/{title.replace(" ", "-")}/dp/{asin}'
        return [{'type': 'a', 'label': '', 'href': base + '/ref=sr_1_1?crid=1&qid=2'},
                {'type': 'a', 'label': title, 'href': base + '/ref=sr_1_1?crid=1&qid=2&sr=8-1'},
                {'type': 'a', 'label': '4.6 out of 5 stars', 'href': base + '#customerReviews'},
                {'type': 'a', 'label': '(3.9K)', 'href': base + '/ref=sr_1_1#customerReviews'},
                {'type': 'a', 'label': '$12.99\n$12\n.\n99', 'href': base + '/ref=sr_1_1?psc=1'},
                {'type': 'a', 'label': 'Join Prime', 'href': 'https://www.amazon.com/prime?ref=x'},
                {'type': 'span', 'label': 'Sponsored'},
                {'type': 'button', 'input_type': 'submit', 'label': 'Add to cart'}]

    def test_one_link_per_product_and_noise_omitted(self):
        controls = self.card('B0AAAAAAA1', 'Anker USB C Cable') + self.card('B0BBBBBBB2', 'Belkin USB C Cable')
        controls.append({'type': 'input', 'input_type': 'checkbox', 'label': ''})
        offered = possible_actions(results_page(controls))
        labels = [c['label'] for c in offered['controls']]
        self.assertEqual(labels, ['Anker USB C Cable', 'Add to cart', 'Belkin USB C Cable', 'Add to cart'])
        self.assertEqual(offered['omitted'], {'unlabeled': 3, 'repeated_card_labels': 4, 'duplicate_links': 6})
        # Indices still refer to the observed controls used for execution.
        self.assertEqual([c['index'] for c in offered['controls']], [1, 7, 9, 15])
        self.assertNotIn('_target', offered['controls'][0])

    def test_filter_links_to_different_results_are_kept(self):
        controls = [{'type': 'a', 'label': 'Up to $10', 'href': RESULTS + '&rh=p_36%3A-1000&ref=sr_nr_1'},
                    {'type': 'a', 'label': '$10 to $15', 'href': RESULTS + '&rh=p_36%3A1000-1500&ref=sr_nr_2'}]
        self.assertEqual(len(possible_actions(results_page(controls))['controls']), 2)

    def test_link_target_key(self):
        self.assertEqual(link_target_key('https://www.amazon.com/x/dp/B0AAAAAAA1/ref=sr_1?qid=1'), 'product:B0AAAAAAA1')
        self.assertEqual(link_target_key('/gp/help/customer/display.html?nodeId=1&ref_=x'),
                         link_target_key('/gp/help/customer/display.html?ref_=y&nodeId=1'))
        self.assertIsNone(link_target_key('javascript:void(0)'))
        self.assertIsNone(link_target_key('#'))

    def test_long_labels_truncated_but_select_options_kept(self):
        long_label = 'x' * 500
        select = {'type': 'select', 'label': 'A\nB', 'options': ['A', 'B']}
        offered = possible_actions(results_page([{'type': 'a', 'label': long_label}, select]))
        self.assertEqual(len(offered['controls'][0]['label']), 201)
        self.assertEqual(offered['controls'][1]['label'], 'A\nB')

    def test_local_site_is_not_trimmed(self):
        offered = possible_actions({'controls': [{'index': 0, 'type': 'button', 'label': ''}]}, site='local')
        self.assertEqual(len(offered['controls']), 1)
        self.assertNotIn('omitted', offered)


class ScrollStallTests(unittest.TestCase):
    def entry(self, obs, kind='scroll'):
        action = {'type': kind, 'direction': 'down'} if kind == 'scroll' else {'type': kind, 'index': 0}
        return {'observation': obs, 'action': action, 'execution': 'succeeded'}

    def test_two_unchanged_scrolls_withhold_scrolling(self):
        page = results_page([{'type': 'a', 'label': 'Filters'}])
        history = [self.entry(page), self.entry(page)]
        stall = scroll_stall(history, page)
        self.assertEqual(stall['consecutive_scrolls'], 2)
        offered = apply_scroll_stall(possible_actions(page), stall)
        self.assertEqual([a['type'] for a in offered['global']], ['done'])
        with self.assertRaisesRegex(ValueError, 'Scroll'):
            validate_offered_action({'type': 'scroll', 'direction': 'down'}, offered)

    def test_single_scroll_or_loading_scroll_is_allowed(self):
        page = results_page([{'type': 'a', 'label': f'item {i}'} for i in range(20)])
        grown = results_page([{'type': 'a', 'label': f'item {i}'} for i in range(40)])
        self.assertIsNone(scroll_stall([self.entry(page)], page))
        self.assertIsNone(scroll_stall([self.entry(page), self.entry(page)], grown))

    def test_other_action_resets_the_run(self):
        page = results_page([{'type': 'a', 'label': 'Filters'}])
        history = [self.entry(page), self.entry(page), self.entry(page, 'click'), self.entry(page)]
        self.assertIsNone(scroll_stall(history, page))

    def test_stall_note_is_sent_in_current_prompt(self):
        page = results_page([{'type': 'a', 'label': 'Filters'}])
        page['scroll_stall'] = scroll_stall([self.entry(page), self.entry(page)], page)
        history = [{**self.entry(results_page([])), 'step': 1}]
        messages = build_browser_prompt('Filter', page, history, system_prompt='agent')
        current = json.loads(messages[-1]['content'])
        self.assertIn('unavailable', current['scroll_stall']['note'])


class ObserverScriptTests(unittest.TestCase):
    def test_observer_excludes_off_page_controls_and_records_targets(self):
        script = amazon_agent.OBSERVE
        self.assertIn('offPage', script)
        self.assertIn("closest('[inert]')", script)
        self.assertIn('href:', script)
        self.assertIn("e.type === 'range'", script)


if __name__ == '__main__':
    unittest.main()
