"""Expandable controls ("All", "See all", "See more") are surfaced when the agent struggles."""
import unittest

from browser_agent.agents import amazon_agent
from browser_agent.agents.browser_prompt import (exploration_feedback, expandable_controls, repeated_noop_action,
                                                 scroll_stall)

A = 'https://www.amazon.com'


def page(path='/gp/css/homepage.html', labels=('Your Orders', 'See all', 'All', 'See more', 'Show more brands', 'Allergy relief')):
    return {'url': A + path, 'title': 'Your Account', 'text': 'x',
            'controls': [{'index': i, 'type': 'a', 'label': l} for i, l in enumerate(labels)]}


class ExpandableControlTests(unittest.TestCase):
    def test_detects_expand_labels_only(self):
        labels = [c['label'] for c in expandable_controls(page(), [])]
        self.assertEqual(labels, ['See all', 'All', 'See more', 'Show more brands'])

    def test_skips_controls_already_opened_on_this_page(self):
        history = [{'observation': page(), 'action': {'type': 'click', 'index': 1}}]
        self.assertNotIn('See all', [c['label'] for c in expandable_controls(page(), history)])
        other = [{'observation': page('/a/addresses'), 'action': {'type': 'click', 'index': 1}}]
        self.assertIn('See all', [c['label'] for c in expandable_controls(page(), other)])

    def test_listed_in_struggle_signals(self):
        loop = [{'observation': page(p), 'action': {'type': 'click', 'index': 0}} for p in ['/a', '/b'] * 3]
        fb = exploration_feedback(loop, page('/a'), [], set())
        self.assertTrue(fb['expandable_controls'])
        self.assertIn('open one first', fb['note'])
        scrolls = [{'observation': page(), 'action': {'type': 'scroll', 'direction': 'down'}, 'execution': 'succeeded'}] * 2
        self.assertTrue(scroll_stall(scrolls, page())['expandable_controls'])
        repeat = [{'observation': page(), 'action': {'type': 'click', 'index': 0}, 'execution': 'succeeded'}] * 2
        self.assertTrue(repeated_noop_action(repeat, page())['expandable_controls'])

    def test_prompt_mentions_hidden_options(self):
        self.assertIn('"See all"', amazon_agent.PROMPT)
        self.assertIn('expandable_controls', amazon_agent.PROMPT)


if __name__ == '__main__':
    unittest.main()
