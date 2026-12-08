"""The redesigned decision loop in a real headless browser, on fake Amazon pages served by Playwright routing,
with a scripted fake model. Skipped when no bundled Chromium can be started."""
import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit

from browser_agent.redesign import llm
from browser_agent.redesign import agent as redesign_agent

PAGES = {
    '/': ('Amazon.com. Spend less. Smile more.',
          '<form action="/s"><input type="text" name="k" aria-label="Search Amazon"><input type="submit" value="Go"></form>'
          '<a href="/gp/css/homepage.html"><span>Hello, Jordan</span><br><span>Account &amp; Lists</span></a> '
          '<a href="/gp/help/customer">Customer Service</a> <a href="/deals">Today\'s Deals</a>'),
    '/gp/css/homepage.html': ('Your Account', '<h1>Your Account</h1><a href="/gp/your-orders">Your Orders</a> '
                              '<a href="/preferences/cpc/homepage/account-shipping">Communication preferences</a>'),
    '/preferences/cpc/homepage/account-shipping': ('Notification Preferences', '<h1>Notification Preferences</h1><a href="/">Home</a>'),
    '/gp/help/customer': ('Help', '<h1>Help &amp; Customer Service</h1><a href="/">Home</a>'),
    '/deals': ('Deals', '<h1>Deals</h1><a href="/">Home</a>'),
    '/s': ('Amazon.com : desk lamp', '<h1>Results</h1><a href="/">Home</a>'),
    '/hz/contact-us/foresight/hubgateway': ('Customer Service',
        '<h1>Customer Service</h1><form action="/s"><input type="text" name="k" aria-label="Search Amazon"></form>'
        '<button onclick="document.getElementById(\'q\').style.display=\'inline\'">Search our help content</button>'
        '<form action="/gp/help/customer/display.html"><input id="q" type="text" name="help_keywords" '
        'aria-label="Search our help content" style="display:none"></form>'),
    '/gp/help/customer/display.html': ('Help results', '<h1>Print an Invoice</h1><a href="/">Home</a>'),
}


def serve(route):
    path = urlsplit(route.request.url).path
    title, body = PAGES.get(path, ('Not found', '<h1>Not found</h1><a href="/">Home</a>'))
    route.fulfill(status=200, content_type='text/html',
                  body=f'<!doctype html><html><head><title>{title}</title></head><body>{body}</body></html>')


def setup(context):
    context.route('https://www.amazon.com/**', serve)


class FakeModel:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def __call__(self, messages, timeout):
        self.calls.append(messages)
        reply = self.replies.pop(0)
        return reply, json.dumps(reply), {'total_tokens': 5}


PLAN = {'scenario': 'same', 'mode': 'replay', 'subgoals': [{'n': 1, 'page': 'notification preferences', 'kind': 'final'}],
        'targets': ['/preferences/cpc/homepage/account-shipping'], 'goal_pages': ['/preferences/cpc/homepage/account-shipping'],
        'avoid': [], 'finish_when': 'The final page is the Notification Preferences page.', 'source_run': 'r1', 'calls': [],
        'steps': [{'n': 1, 'on': '/', 'do': 'click', 'label': 'Account & Lists', 'to': '/gp/css/homepage.html', 'status': 'follow', 'replay': True},
                  {'n': 2, 'on': '/gp/css/homepage.html', 'do': 'click', 'label': 'Communication preferences',
                   'to': '/preferences/cpc/homepage/account-shipping', 'status': 'follow', 'replay': True}]}


class BrowserLoopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as p:
                p.chromium.launch(headless=True).close()
        except Exception as exc:
            raise unittest.SkipTest(f'no headless Chromium: {exc}')

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        old = (redesign_agent.browser_options, redesign_agent.profile_path, llm.CALLER)
        redesign_agent.browser_options = lambda: {'headless': True}
        redesign_agent.profile_path = lambda name: Path(self.tmp.name) / 'profile'
        self.addCleanup(lambda: (setattr(redesign_agent, 'browser_options', old[0]), setattr(redesign_agent, 'profile_path', old[1]),
                                 setattr(llm, 'CALLER', old[2])))

    def model(self, *replies):
        llm.CALLER = FakeModel(*replies)
        return llm.CALLER

    def test_replays_a_stored_route_then_the_model_finishes(self):
        fake = self.model({'type': 'done', 'reason': 'This is the Notification Preferences page.'})
        result = redesign_agent.run_task('Go to the notification preferences page.', task_id='t', memory=True,
                                         plan=json.loads(json.dumps(PLAN)), filter_info={'calls': []}, max_actions=6,
                                         setup_context=setup)
        self.assertEqual(result['termination'], 'agent_done', result.get('error'))
        self.assertEqual(result['plan_progress']['replayed'], 2)
        self.assertEqual(result['decision_model_calls'], 1)                     # only the finishing decision used the model
        self.assertTrue(result['final_page']['url'].endswith('/preferences/cpc/homepage/account-shipping'))
        plan = json.loads(fake.calls[0][-1]['content'])['plan']
        self.assertEqual(plan['next_step']['status'], 'route_completed')
        self.assertIn('Follow it.', fake.calls[0][0]['content'])

    def test_memory_off_has_no_plan_and_wrong_labels_are_asked_again(self):
        fake = self.model({'type': 'click', 'index': 1, 'label': 'Customer Service', 'reason': 'Opens Customer Service.'},
                          {'type': 'click', 'index': 3, 'label': 'Customer Service', 'reason': 'Opens Customer Service.'},
                          {'type': 'done', 'reason': 'Help page reached.'})
        result = redesign_agent.run_task('Go to Customer Service.', task_id='t', memory=False, max_actions=6, setup_context=setup)
        self.assertEqual(result['termination'], 'agent_done', result.get('error'))
        self.assertIsNone(result.get('plan'))
        self.assertTrue(result['final_page']['url'].endswith('/gp/help/customer'))
        self.assertNotIn('plan', json.loads(fake.calls[0][-1]['content']))
        self.assertNotIn('Follow it.', fake.calls[0][0]['content'])
        self.assertIn('rejected', fake.calls[1][-1]['content'])

    def test_search_steps_replay_and_a_replan_request(self):
        plan = {**json.loads(json.dumps(PLAN)), 'scenario': 'explore', 'targets': ['search:/s'], 'goal_pages': ['search:/s'],
                'steps': [{'n': 1, 'on': '/', 'do': 'fill', 'label': 'Search Amazon', 'value': 'desk lamp', 'to': '/', 'replay': True},
                          {'n': 2, 'on': '/', 'do': 'press', 'label': 'Search Amazon', 'value': 'Enter', 'to': 'search:/s', 'replay': True}]}
        fake = self.model({'type': 'scroll', 'direction': 'down', 'plan_status': 'replan', 'reason': 'Nothing leads back.'},
                          {'type': 'done', 'reason': 'Results shown.'})
        result = redesign_agent.run_task('Search for "desk lamp".', task_id='t', memory=True, plan=plan,
                                         filter_info={'calls': []}, max_actions=8, setup_context=setup)
        self.assertEqual(result['termination'], 'agent_done', result.get('error'))
        self.assertEqual(result['plan_progress']['replayed'], 2)
        self.assertIn('k=desk+lamp', result['final_page']['url'])
        self.assertEqual([a['execution'] for a in result['actions']], ['succeeded', 'succeeded', 'succeeded', 'done'])
        self.assertEqual(result['actions'][2]['replan']['new_route'], False)   # no route left to plan: the scroll ran
        self.assertEqual(result['decision_model_calls'], 2)


    def test_a_hidden_help_search_box_is_opened_before_typing(self):
        plan = {**json.loads(json.dumps(PLAN)), 'scenario': 'failure', 'targets': [None], 'goal_pages': [],
                'steps': [{'n': 1, 'on': '/', 'do': 'click', 'label': 'Customer Service', 'to': '/hz/contact-us/foresight/hubgateway', 'replay': True},
                          {'n': 2, 'on': '/hz/contact-us/foresight/hubgateway', 'do': 'fill', 'label': 'Search our help content',
                           'value': 'print invoice', 'to': '/hz/contact-us/foresight/hubgateway', 'replay': True},
                          {'n': 3, 'on': '/hz/contact-us/foresight/hubgateway', 'do': 'press', 'label': 'Search our help content',
                           'value': 'Enter', 'to': '/gp/help/customer/display.html', 'replay': True}]}
        old_help = PAGES['/gp/help/customer']
        PAGES['/gp/help/customer'] = PAGES['/hz/contact-us/foresight/hubgateway']     # the home page's Customer Service link
        self.addCleanup(PAGES.__setitem__, '/gp/help/customer', old_help)
        for step in plan['steps']:
            step['on'] = step['on'].replace('/hz/contact-us/foresight/hubgateway', '/gp/help/customer')
            step['to'] = step['to'].replace('/hz/contact-us/foresight/hubgateway', '/gp/help/customer')
        fake = self.model({'type': 'done', 'reason': 'The help results are shown.'})
        result = redesign_agent.run_task('Search the help for printing an invoice.', task_id='t', memory=True, plan=plan,
                                         filter_info={'calls': []}, max_actions=8, setup_context=setup)
        self.assertEqual(result['termination'], 'agent_done', result.get('error'))
        kinds = [(a['action']['type'], a['action'].get('label')) for a in result['actions']]
        self.assertEqual(kinds, [('click', 'Customer Service'), ('click', 'Search our help content'),
                                 ('fill', 'Search our help content'), ('press', 'Search our help content'), ('done', None)])
        self.assertIn('help_keywords=print+invoice', result['final_page']['url'])
        self.assertEqual(result['decision_model_calls'], 1)


    def test_after_typing_in_the_help_box_its_own_search_runs_not_the_product_go(self):
        old_home = PAGES['/']
        PAGES['/'] = ('Amazon.com', '<form action="/s"><input type="text" name="field-keywords" aria-label="Search Amazon">'
                      '<input type="submit" value="Go"></form><form action="/gp/help/customer/display.html">'
                      '<input type="text" name="help_keywords" aria-label="Search our help content"></form><a href="/deals">Deals</a>')
        self.addCleanup(PAGES.__setitem__, '/', old_home)
        self.model({'type': 'fill', 'index': 2, 'label': 'Search our help content', 'value': 'invoice', 'reason': 'Types the help search.'},
                   {'type': 'press', 'index': 1, 'label': 'Go', 'key': 'Enter', 'reason': 'Submits the search.'},
                   {'type': 'done', 'reason': 'Help results shown.'})
        result = redesign_agent.run_task('Search the help for invoice.', task_id='t', memory=False, max_actions=5, setup_context=setup)
        self.assertEqual(result['termination'], 'agent_done', result.get('error'))
        self.assertIn('/gp/help/customer/display.html?help_keywords=invoice', result['final_page']['url'])
        self.assertEqual(result['actions'][1]['search_submit_redirected_from']['index'], 1)


    def test_a_planned_box_that_loads_late_is_waited_for(self):
        old_home = PAGES['/']
        PAGES['/'] = ('Amazon.com', '<form action="/s"><input type="text" name="field-keywords" aria-label="Search Amazon">'
                      '<input type="submit" value="Go"></form><div id="late"></div><a href="/deals">Deals</a>'
                      '<script>setTimeout(() => { document.getElementById("late").innerHTML = '
                      '\'<form action="/gp/help/customer/display.html"><input type="text" name="help_keywords" '
                      'aria-label="Search our help content"></form>\'; }, 1200);</script>')
        self.addCleanup(PAGES.__setitem__, '/', old_home)
        plan = {**json.loads(json.dumps(PLAN)), 'scenario': 'failure', 'targets': [None], 'goal_pages': [],
                'steps': [{'n': 1, 'on': '/', 'do': 'fill', 'label': 'Search our help content', 'value': 'invoice', 'to': '/', 'replay': True},
                          {'n': 2, 'on': '/', 'do': 'press', 'label': 'Search our help content', 'value': 'Enter',
                           'to': '/gp/help/customer/display.html', 'replay': True}]}
        fake = self.model({'type': 'done', 'reason': 'Help results shown.'})
        result = redesign_agent.run_task('Search the help for invoice.', task_id='t', memory=True, plan=plan,
                                         filter_info={'calls': []}, max_actions=5, setup_context=setup)
        self.assertEqual(result['termination'], 'agent_done', result.get('error'))
        self.assertIn('help_keywords=invoice', result['final_page']['url'])
        self.assertGreaterEqual(result['plan_progress']['waits_for_controls'], 1)
        self.assertEqual(result['decision_model_calls'], 1)


    def test_a_premature_done_is_sent_back_with_what_is_missing(self):
        old_s = PAGES['/s']
        PAGES['/s'] = ('Amazon.com : water bottle', '<h1>Results</h1><a href="/s?k=water+bottle&rh=p_72%3A1">4 Stars &amp; Up</a>')
        self.addCleanup(PAGES.__setitem__, '/s', old_s)
        fake = self.model({'type': 'fill', 'index': 0, 'label': 'Search Amazon', 'value': 'water bottle', 'reason': 'Types the search.'},
                          {'type': 'press', 'index': 0, 'label': 'Search Amazon', 'key': 'Enter', 'reason': 'Searches.'},
                          {'type': 'done', 'reason': 'Filtered to 4 stars.'},
                          {'conditions': [{'condition': '4 Stars & Up', 'met': False, 'evidence': 'no filter in the address'}],
                           'all_met': False, 'next_step': "Click '4 Stars & Up'."},
                          {'type': 'click', 'index': 0, 'label': '4 Stars & Up', 'reason': 'Applies the star filter.'},
                          {'type': 'done', 'reason': 'Filtered to 4 stars.'},
                          {'conditions': [{'condition': '4 Stars & Up', 'met': True, 'evidence': 'rh=p_72'}], 'all_met': True,
                           'next_step': ''})
        result = redesign_agent.run_task('Search for "water bottle" and finish on the results filtered to 4 Stars & Up.',
                                         task_id='t', memory=False, max_actions=8, setup_context=setup)
        self.assertEqual(result['termination'], 'agent_done', result.get('error'))
        self.assertEqual([a['execution'] for a in result['actions']], ['succeeded', 'succeeded', 'done_rejected', 'succeeded', 'done'])
        self.assertIn('rh=p_72', result['final_page']['url'])
        self.assertEqual((result['done_rejections'], result['check_model_calls']), (1, 2))
        self.assertIn('done_check', json.loads(fake.calls[4][-1]['content']))


if __name__ == '__main__':
    unittest.main()
