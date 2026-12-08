"""Menu links to the current page stay offered; reasons must name the clicked control; dropdown safety filter."""
import unittest
from unittest.mock import patch

from browser_agent.agents import amazon_agent
from browser_agent.agents.browser_prompt import label_mismatch, possible_actions

HERE = 'https://www.amazon.com/fmc/everyday-essentials-category?node=3760901&ref_=eemb_redirect_hpc'


def page():
    menu = ['Electronics', 'Computers', 'Home, Garden & Tools', 'Pets']
    controls = [{'index': i, 'type': 'a', 'label': l, 'href': HERE} for i, l in enumerate(menu)]
    controls += [{'index': 4, 'type': 'a', 'label': 'Household, Health & Baby Care',
                  'href': 'https://www.amazon.com/b/?node=3760901&ref_=nav_cs_hpc'},
                 {'index': 5, 'type': 'a', 'label': 'Household (more)', 'href': 'https://www.amazon.com/b/?node=3760901&ref_=x'},
                 {'index': 6, 'type': 'select', 'label': 'All Departments\nGarden & Outdoor\nSubscribe & Save',
                  'options': ['All Departments', 'Garden & Outdoor', 'Subscribe & Save', 'Credit and Payment Cards']}]
    return {'url': HERE, 'title': 'Everyday Essentials', 'text': 'x', 'controls': controls}


class MenuLinkTests(unittest.TestCase):
    def test_links_to_current_page_are_not_merged(self):
        offered = possible_actions(page())
        labels = [c['label'] for c in offered['controls']]
        self.assertIn('Home, Garden & Tools', labels)
        self.assertEqual(sum(l.startswith('Household') for l in labels), 1)  # real duplicates still merge

    def test_dropdown_offered_without_blocked_options(self):
        select = next(c for c in possible_actions(page())['controls'] if c['control_type'] == 'select')
        self.assertEqual(select['options'], ['All Departments', 'Garden & Outdoor'])


class DropdownExecutionTests(unittest.TestCase):
    def test_dropdown_with_blocked_options_is_not_blocked(self):
        from unittest.mock import MagicMock
        browser = MagicMock()
        obs = page(); obs['controls'] = sorted(obs['controls'], key=lambda c: c['index'])
        for action in ({'type': 'select', 'index': 6, 'value': 'Garden & Outdoor'}, {'type': 'click', 'index': 6}):
            amazon_agent.execute_action(browser, obs, action)  # must not raise ActionBlocked
        with self.assertRaises(amazon_agent.ActionBlocked):
            amazon_agent.execute_action(browser, obs, {'type': 'select', 'index': 6, 'value': 'Subscribe & Save'})


class LabelMismatchTests(unittest.TestCase):
    def test_flags_reason_naming_another_control(self):
        action = {'type': 'click', 'index': 4, 'reason': "Selects 'Garden & Outdoor' to reach the 'Patio, Lawn & Garden' department."}
        message = label_mismatch(action, page())
        self.assertIn("'Household, Health & Baby Care'", message)

    def test_accepts_matching_or_unquoted_reasons(self):
        for reason in ("Opens 'Home, Garden & Tools' in the menu.", "Opens 'Home Garden and Tools'.",
                       "Toward the 'Patio, Lawn & Garden' page via 'Home, Garden & Tools'.", 'Opens the garden menu.',
                       "Navigates to the 'Your Account' section.", "Clicks the search box to type 'lawn'.",
                       "Jordan's menu item."):
            self.assertIsNone(label_mismatch({'type': 'click', 'index': 2, 'reason': reason}, page()), reason)
        self.assertIsNone(label_mismatch({'type': 'fill', 'index': 2, 'reason': "Types 'lawn'"}, page()))

    def test_choose_action_retries_once_then_accepts(self):
        bad = {'type': 'click', 'index': 4, 'reason': "Selects 'Garden & Outdoor'."}
        good = {'type': 'click', 'index': 2, 'reason': "Opens 'Home, Garden & Tools'."}
        with patch.object(amazon_agent, 'model_action', side_effect=[(dict(bad), '{}', {}), (dict(good), '{}', {})]):
            action, _, _, attempts = amazon_agent.choose_action('goal', page(), [], 'system')
        self.assertEqual((action['index'], attempts[0]['status']), (2, 'invalid'))
        with patch.object(amazon_agent, 'model_action', side_effect=[(dict(bad), '{}', {}), (dict(bad), '{}', {})]):
            action, _, _, attempts = amazon_agent.choose_action('goal', page(), [], 'system')
        self.assertEqual(action['index'], 4)
        self.assertIn('label_mismatch_accepted', attempts[1])


if __name__ == '__main__':
    unittest.main()
