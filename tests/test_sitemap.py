"""Site map: page keys and safety, store, harvest, explorer (fake browser), summaries, planner, prompt wiring."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from browser_agent.agents.browser_prompt import build_browser_prompt, possible_actions
from browser_agent.sitemap import keys
from browser_agent.sitemap.explore import Explorer
from browser_agent.sitemap.harvest import harvest, harvest_trace
from browser_agent.sitemap.plan import Planner
from browser_agent.sitemap.store import SiteMap
from browser_agent.sitemap.summarize import summarize, validate

A = 'https://www.amazon.com'


def obs(path, links, title='', text='Some page text'):
    return {'url': A + path, 'title': title or path, 'text': text,
            'controls': [{'index': i, 'type': 'a', 'label': l, 'href': (A + h) if h.startswith('/') else h}
                         for i, (l, h) in enumerate(links)]}


HOME = obs('/', [('Hello, Jordan\nAccount & Lists', '/gp/css/homepage.html?ref_=nav'), ('Customer Service', '/gp/help/customer/display.html'),
                 ('Sign Out', '/gp/flex/sign-out.html'), ('Garden', '/Patio-Lawn-Garden/b/?node=2972638011&ref_=x')], 'Amazon.com')
ACCOUNT = obs('/gp/css/homepage.html', [('Communication preferences', '/gp/cpc/homepage?ref_=ya'), ('Your Shopping preferences', '/slc/hub'),
                                        ('Jordan Lee 12 Elm St', '/a/addresses')], 'Your Account', text='Jordan Lee 12 Elm St')
CPC = obs('/preferences/cpc/homepage/account-shipping/', [], 'Notification Preferences-Account and shipping')


def store():
    tmp = tempfile.TemporaryDirectory()
    return tmp, SiteMap(Path(tmp.name) / 'site_map.sqlite3')


class KeyTests(unittest.TestCase):
    def test_page_keys(self):
        self.assertEqual(keys.page_key(A + '/Patio-Lawn-Garden/b/?ie=UTF8&node=2972638011&ref_=x'), '/b?node=2972638011')
        self.assertEqual(keys.page_key(A + '/gp/browse.html?node=1069756'), '/b?node=1069756')
        self.assertEqual(keys.page_key(A + '/Lamp/dp/B0BRCJL4MM/ref=sr_1'), 'product:/dp/*')
        self.assertEqual(keys.page_key(A + '/s?k=desk+lamp&rh=p_72'), 'search:/s')
        self.assertEqual(keys.page_key(A + '/gp/help/customer/display.html?nodeId=GL6&ref_=x'), '/gp/help/customer/display.html?nodeId=GL6')
        self.assertIsNone(keys.page_key('https://example.com/'))
        self.assertEqual(keys.page_type('/gp/help/customer/display.html?nodeId=GL6'), 'help_article')
        self.assertTrue(keys.sensitive('/gp/css/homepage.html'))
        self.assertTrue(keys.sensitive('/'))
        self.assertFalse(keys.sensitive('/b?node=1'))

    def test_safety(self):
        for url in ('/gp/flex/sign-out.html', '/ap/signin', '/gp/buy/spc', '/sspa/click?x', '/gp/your-account/order-details?orderID=1',
                    '/?language=es_US', '/-/es/', '/gp/redirect.html?location=x'):
            self.assertFalse(keys.safe_url(A + url), url)
        self.assertFalse(keys.safe_url('https://example.com/'))
        self.assertTrue(keys.safe_url(A + '/gp/help/customer/display.html?nodeId=1'))
        for label in ('Sign Out', 'Add to Cart', 'Buy Now', 'Proceed to checkout', 'Start your free trial', 'Delete'):
            self.assertFalse(keys.safe_to_click(label), label)
        self.assertTrue(keys.safe_to_click('See all'))

    def test_labels_are_cleaned(self):
        self.assertEqual(keys.clean_label('Hello, Jordan\nAccount & Lists', on_sensitive_page=False), 'Account & Lists')
        self.assertEqual(keys.clean_label('Jordan Lee 12 Elm St', on_sensitive_page=True), '')
        self.assertEqual(keys.clean_label('Communication preferences', on_sensitive_page=True), 'Communication preferences')
        self.assertEqual(keys.clean_label('Delivering to Philadelphia 19104\nUpdate location', on_sensitive_page=False), '')
        self.assertEqual(keys.clean_label('Delivery to 19104', on_sensitive_page=False), '')
        from browser_agent.sitemap.harvest import DELIVERY_HEADER
        self.assertNotIn('19104', DELIVERY_HEADER.sub(' ', 'Delivering to Philadelphia 19104 Update location Shop deals'))
        self.assertNotIn('Philadelphia', DELIVERY_HEADER.sub(' ', 'Delivering to Philadelphia 19104 Update location Shop deals'))
        self.assertFalse(keys.strict_labels('/'))
        self.assertTrue(keys.strict_labels('/gp/css/homepage.html'))


class StoreAndHarvestTests(unittest.TestCase):
    def setUp(self):
        self.tmp, self.site = store()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.site.close)

    def test_verified_destination_wins_and_redirects(self):
        self.site.add_link('/', 'Health', 'link', '/b?node=1', verified=False, source='href')
        self.site.redirect('/b?node=1', '/fmc/essentials')
        self.assertEqual(self.site.links_from('/')[0]['to_page'], '/fmc/essentials')
        self.site.add_link('/', 'Health', 'link', '/elsewhere', verified=False, source='href')
        self.assertEqual(self.site.links_from('/')[0]['to_page'], '/fmc/essentials')   # unverified never overrides

    def test_harvest_records_clicks_pages_and_privacy(self):
        trace = {'actions': [
            {'step': 1, 'observation': HOME, 'action': {'type': 'click', 'index': 0}, 'execution': 'succeeded'},
            {'step': 2, 'observation': ACCOUNT, 'action': {'type': 'click', 'index': 0}, 'execution': 'succeeded'}],
            'final_page': {'url': CPC['url'], 'text': 'Notification preferences'}}
        self.assertEqual(harvest_trace(self.site, trace), 2)
        account = {l['label']: l for l in self.site.links_from('/gp/css/homepage.html')}
        self.assertEqual(account['Communication preferences']['to_page'], '/preferences/cpc/homepage/account-shipping')
        self.assertTrue(account['Communication preferences']['verified'])
        self.assertNotIn('Jordan Lee 12 Elm St', account)                       # personal label not stored
        self.assertFalse(self.site.page('/gp/css/homepage.html')['outline'])   # no text from account pages
        home = {l['label'] for l in self.site.links_from('/')}
        self.assertIn('Account & Lists', home)
        self.assertNotIn('Sign Out', home)
        self.assertFalse(any('Jordan' in l for l in home))

    def test_harvest_folder_skips_done_traces(self):
        runs = Path(self.tmp.name) / 'runs' / 'r1'; runs.mkdir(parents=True)
        (runs / 'trace.json').write_text(json.dumps({'actions': [{'step': 1, 'observation': HOME, 'action': {'type': 'done'}}]}))
        self.assertEqual(harvest(self.site, runs.parent, verbose=False)['traces'], 1)
        self.assertEqual(harvest(self.site, runs.parent, verbose=False)['skipped_already_harvested'], 1)

    def test_fair_harvest_skips_task_runs(self):
        for name in ('v3-013-2026-11-05_1', 'chat-task-2026-11-06_1'):
            d = Path(self.tmp.name) / 'runs2' / name; d.mkdir(parents=True)
            (d / 'trace.json').write_text(json.dumps({'actions': [{'step': 1, 'observation': HOME, 'action': {'type': 'done'}}]}))
        result = harvest(self.site, Path(self.tmp.name) / 'runs2', verbose=False, skip_task_runs=True)
        self.assertEqual((result['traces'], result['skipped_task_runs']), (1, 1))

    def test_reveal_recorded_for_same_page_click(self):
        menu = obs('/', [('All', 'javascript:void(0)')])
        opened = obs('/', [('All', 'javascript:void(0)'), ('Home, Garden & Tools', A + '/')])
        trace = {'actions': [{'step': 1, 'observation': menu, 'action': {'type': 'click', 'index': 0}, 'execution': 'succeeded'},
                             {'step': 2, 'observation': opened, 'action': {'type': 'done'}}]}
        harvest_trace(self.site, trace)
        revealed = json.loads(self.site.db.execute('SELECT revealed FROM reveals').fetchone()[0])
        self.assertEqual(revealed, ['Home, Garden & Tools'])


class FakePage:
    def __init__(self, pages):
        self.pages, self.url, self.opened = pages, None, []

    def goto(self, url, **kw):
        self.opened.append(url)
        self.url = url

    def wait_for_timeout(self, ms):
        pass

    def evaluate(self, script):
        key = keys.page_key(self.url)
        return self.pages.get(key, obs(keys.key_path(key), [], 'Other'))

    def evaluate_handle(self, *a):
        raise RuntimeError('no handles in the fake browser')


class ExplorerTests(unittest.TestCase):
    def test_breadth_first_safe_and_bounded(self):
        tmp, site = store(); self.addCleanup(tmp.cleanup); self.addCleanup(site.close)
        products = [(f'Lamp {i}', f'/Lamp-{i}/dp/B0BRCJL4M{i}') for i in range(6)]
        pages = {'/': obs('/', [('Customer Service', '/gp/help/customer/display.html'), ('Sign Out', '/gp/flex/sign-out.html'),
                               ('Ad', '/sspa/click?x=1')] + products, 'Amazon.com')}
        page = FakePage(pages)
        result = Explorer(site, page, max_pages=20, max_depth=1, delay=0, log=lambda *a: None).run(hubs=[A + '/'])
        self.assertFalse(any('sign-out' in u or 'sspa' in u for u in page.opened))
        self.assertEqual(sum('/dp/' in u for u in page.opened), keys.TEMPLATED['product'])   # only a few product pages
        self.assertIn(A + '/gp/help/customer/display.html', page.opened)
        self.assertEqual(result['stopped'], 'nothing left to explore within the depth limit')

    def test_time_limit(self):
        tmp, site = store(); self.addCleanup(tmp.cleanup); self.addCleanup(site.close)
        ticks = iter(range(0, 100000, 1000))
        page = FakePage({'/': obs('/', [(f'Help {i}', f'/gp/help/customer/display.html?nodeId=N{i}') for i in range(20)], 'Amazon.com')})
        result = Explorer(site, page, max_pages=1000, delay=0, log=lambda *a: None, max_hours=1,
                          clock=lambda: next(ticks)).run(hubs=[A + '/'])
        self.assertEqual(result['stopped'], 'time limit reached')
        self.assertLess(result['visited'], 6)

    def test_waits_for_verification_then_continues(self):
        tmp, site = store(); self.addCleanup(tmp.cleanup); self.addCleanup(site.close)
        page = FakePage({'/': obs('/', [], 'Amazon.com')})
        answers = iter([{'url': A + '/', 'title': 'x', 'text': 'Type the characters you see', 'controls': []}] * 2)
        normal = page.evaluate
        page.evaluate = lambda script: next(answers, None) or normal(script)
        waits = []
        result = Explorer(site, page, max_pages=1, delay=0, log=lambda *a: None, verification_wait_minutes=5,
                          sleep=waits.append).run(hubs=[A + '/'])
        self.assertNotIn('verification', str(result['stopped']))

    def test_one_sign_in_page_is_skipped(self):
        tmp, site = store(); self.addCleanup(tmp.cleanup); self.addCleanup(site.close)
        pages = {'/': obs('/', [('Card', '/gp/help/customer/display.html?nodeId=CARD'), ('Help', '/gp/help/customer/display.html?nodeId=OK')], 'Amazon.com'),
                 '/gp/help/customer/display.html?nodeId=CARD': {'url': A + '/x', 'title': 'x', 'text': 'Enter the verification code', 'controls': []}}
        page = FakePage(pages)
        result = Explorer(site, page, max_pages=10, max_depth=1, delay=0, log=lambda *a: None).run(hubs=[A + '/'])
        status = dict(site.db.execute('SELECT page_key, status FROM frontier').fetchall())
        self.assertEqual(status['/gp/help/customer/display.html?nodeId=CARD'], 'needs_sign_in')
        self.assertEqual(status['/gp/help/customer/display.html?nodeId=OK'], 'done')   # exploring went on
        self.assertNotIn('verification', str(result['stopped']))

    def test_stops_when_every_page_asks_for_sign_in(self):
        tmp, site = store(); self.addCleanup(tmp.cleanup); self.addCleanup(site.close)
        page = FakePage({})
        page.evaluate = lambda script: {'url': A + '/', 'title': 'x', 'text': 'Type the characters you see', 'controls': []}
        hubs = [A + f'/gp/help/customer/display.html?nodeId=N{i}' for i in range(5)]
        result = Explorer(site, page, max_pages=10, delay=0, log=lambda *a: None).run(hubs=hubs)
        self.assertIn('verification', result['stopped'])


class PlannerTests(unittest.TestCase):
    def setUp(self):
        self.tmp, self.site = store()
        self.addCleanup(self.tmp.cleanup); self.addCleanup(self.site.close)
        trace = {'actions': [
            {'step': 1, 'observation': HOME, 'action': {'type': 'click', 'index': 0}, 'execution': 'succeeded'},
            {'step': 2, 'observation': ACCOUNT, 'action': {'type': 'click', 'index': 0}, 'execution': 'succeeded'},
            {'step': 3, 'observation': CPC, 'action': {'type': 'done'}}]}
        harvest_trace(self.site, trace)
        self.site.set_summary('/preferences/cpc/homepage/account-shipping', 'Notification preferences for account and shipping emails.')
        self.site.commit()

    def test_plan_finds_goal_page_and_path(self):
        planner = Planner(self.site)
        plan = planner.plan('Go to the notification preferences page.', A + '/')
        self.assertEqual(plan['target'], '/preferences/cpc/homepage/account-shipping')
        self.assertEqual([s['target'] for s in plan['steps']], ['Account & Lists', 'Communication preferences'])
        self.assertEqual(planner.route_steps(ACCOUNT['url'], plan['target'])[0]['page_path'], '/gp/css/homepage.html')

    def test_annotate_and_hint_reach_the_prompt(self):
        planner = Planner(self.site)
        offered = possible_actions(ACCOUNT)
        self.assertGreater(planner.annotate(ACCOUNT, offered), 0)
        comm = next(c for c in offered['controls'] if c['label'] == 'Communication preferences')
        self.assertIn('Notification Preferences', comm['leads_to'])
        current = {**ACCOUNT, 'site_map': planner.hint('Go to the notification preferences page.', ACCOUNT['url'],
                                                       '/preferences/cpc/homepage/account-shipping')}
        self.assertEqual(current['site_map']['route_to_goal'][0]['click'], 'Communication preferences')
        messages = build_browser_prompt('goal', current, [], system_prompt='s', offered_actions=offered)
        last = messages[-1]['content']
        self.assertIn('route_to_goal', last)
        self.assertIn('leads_to', last)

    def test_loop_and_memory_route_hints_reach_the_prompt(self):
        current = {**ACCOUNT, 'loop_feedback': {'looping_between': ['/a', '/b']}, 'memory_route': {'next_step': "click 'X'"}}
        last = build_browser_prompt('goal', current, [], system_prompt='s')[-1]['content']
        self.assertIn('looping_between', last)
        self.assertIn('next_step', last)


class RerankAndSteeringTests(unittest.TestCase):
    def setUp(self):
        self.tmp, self.site = store()
        self.addCleanup(self.tmp.cleanup); self.addCleanup(self.site.close)
        trace = {'actions': [
            {'step': 1, 'observation': HOME, 'action': {'type': 'click', 'index': 0}, 'execution': 'succeeded'},
            {'step': 2, 'observation': ACCOUNT, 'action': {'type': 'click', 'index': 0}, 'execution': 'succeeded'},
            {'step': 3, 'observation': CPC, 'action': {'type': 'done'}}]}
        harvest_trace(self.site, trace)
        self.site.set_summary('/preferences/cpc/homepage/account-shipping', 'Notification preferences for account and shipping emails.')
        self.site.commit()

    def test_model_choice_overrides_keywords_and_errors_fall_back(self):
        goal = 'Go to the notification preferences page.'
        seen = []
        def pick_second(payload):
            seen.append(payload)
            return {'id': 2, 'reason': 'test'}
        plan = Planner(self.site, chooser=pick_second).plan(goal, A + '/', rerank=True)
        self.assertEqual(plan['chosen_by'], 'model')
        self.assertEqual(plan['target'], Planner(self.site).search(goal, 20)[1][1])
        self.assertIn('summary', seen[0]['candidate_pages'][0])
        def broken(payload):
            raise RuntimeError('no network')
        fallback = Planner(self.site, chooser=broken).plan(goal, A + '/', rerank=True)
        self.assertEqual((fallback['chosen_by'], fallback['target']), ('keywords', '/preferences/cpc/homepage/account-shipping'))
        self.assertIn('error', fallback['model_choice'])
        none = Planner(self.site, chooser=lambda p: {'id': None}).plan(goal, A + '/', rerank=True)
        self.assertEqual(none['chosen_by'], 'keywords')

    def test_evaluate_reports_accuracy(self):
        path = Path(self.tmp.name) / 'tasks.json'
        path.write_text(json.dumps({'tasks': [{'id': 't1', 'goal': 'Go to the notification preferences page.',
                                               'gold_page': {'kind': 'fixed', 'path': '^/preferences/cpc'}}]}))
        from browser_agent.sitemap.plan import evaluate
        result = evaluate(self.site, path, rerank=False)
        self.assertEqual((result['tasks'], result['correct_target'], result['correct_and_reachable']), (1, 1, 1))

    def test_explorer_skips_low_value_sections_and_explores_help_first(self):
        self.assertTrue(keys.low_value(A + '/now/browse/explore/category?nodeId=1'))
        self.assertTrue(keys.low_value(A + '/gp/bestsellers/kitchen'))
        self.assertFalse(keys.low_value(A + '/gp/help/customer/display.html?nodeId=1'))
        page = FakePage({'/': obs('/', [('Fresh', '/now/browse/x'), ('Dept', '/b?node=5'), ('Help', '/gp/help/customer/display.html?nodeId=H')], 'Amazon.com')})
        Explorer(self.site, page, max_pages=10, max_depth=1, delay=0, log=lambda *a: None).run(hubs=[A + '/'])
        opened = [u for u in page.opened if u != A + '/']
        self.assertNotIn(A + '/now/browse/x', opened)
        self.assertLess(opened.index(A + '/gp/help/customer/display.html?nodeId=H'), opened.index(A + '/b?node=5'))


class SummaryTests(unittest.TestCase):
    def test_summarize_visited_pages_with_fake_model(self):
        tmp, site = store(); self.addCleanup(tmp.cleanup); self.addCleanup(site.close)
        harvest_trace(site, {'actions': [{'step': 1, 'observation': HOME, 'action': {'type': 'done'}}]})
        seen = []
        result = summarize(site, summarizer=lambda data: seen.append(data) or {'summary': 'The Amazon home page.', 'page_type': 'home'},
                           log=lambda *a: None)
        self.assertEqual(result['summarised'], 1)                  # only the visited page, not pages known from links
        self.assertEqual(site.page('/')['summary'], 'The Amazon home page.')
        self.assertNotIn('Jordan', json.dumps(seen))

    def test_validate(self):
        self.assertEqual(validate({'summary': ' A  page. ', 'page_type': 'nope'}), {'summary': 'A page.', 'page_type': None})
        for bad in ({'summary': ''}, {'summary': 'call 555 123 4567 now'}, {'summary': 'x' * 800}):
            with self.assertRaises(ValueError):
                validate(bad)


if __name__ == '__main__':
    unittest.main()
