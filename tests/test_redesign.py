"""The redesigned memory architecture: routes, stores, filter agent, planners, plan tracking, decision checks,
reflection. The model is replaced by a fake that returns scripted replies."""
import json
import tempfile
import unittest
from pathlib import Path

from browser_agent.redesign import llm
from browser_agent.redesign.routes import label_line, route_from_trace, trim, product_choice_task
from browser_agent.redesign.stores import TaskMemory, scrub

A = 'https://www.amazon.com'


class FakeModel:
    """Replies in order; each reply is a dict (valid JSON) or an Exception to raise."""
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def __call__(self, messages, timeout):
        self.calls.append(messages)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply, json.dumps(reply), {'prompt_tokens': 10, 'completion_tokens': 2, 'total_tokens': 12}


class WithModel(unittest.TestCase):
    def use(self, *replies):
        fake = FakeModel(*replies)
        old = llm.CALLER
        llm.CALLER = fake
        self.addCleanup(setattr, llm, 'CALLER', old)
        return fake


def obs(path, labels, title='', hrefs=None):
    controls = [{'index': i, 'type': 'a', 'label': l, 'href': (hrefs or {}).get(l)} for i, l in enumerate(labels)]
    return {'url': A + path, 'title': title, 'text': '', 'controls': controls}


def entry(step, observation, index, kind='click', value=None, execution='succeeded'):
    action = {'type': kind, 'index': index}
    if value is not None:
        action['value'] = value
    return {'step': step, 'observation': observation, 'action': action, 'execution': execution}


def offered_of(observation):
    return {'controls': [{'index': c['index'], 'label': c['label'], 'actions': ['click']} for c in observation['controls']],
            'global': [{'type': 'done'}]}


HOME = obs('/', ['Hello, Jordan\nAccount & Lists', "Today's Deals", 'Customer Service'], 'Amazon.com')
ACCOUNT = obs('/gp/css/homepage.html', ['Your Orders', 'Communication preferences', 'Login & security'], 'Your Account')
PREFS = obs('/preferences/cpc/homepage/account-shipping', ['Account and shipping'], 'Notification Preferences')


class RouteTests(unittest.TestCase):
    def test_greeting_line_is_not_the_label(self):
        self.assertEqual(label_line('Hello, Jordan\nAccount & Lists'), 'Account & Lists')

    def test_route_from_trace_keeps_navigation_labels_only(self):
        trace = {'actions': [entry(1, HOME, 0), entry(2, ACCOUNT, 1), {'step': 3, 'observation': PREFS, 'action': {'type': 'done'}}],
                 'final_page': {'url': PREFS['url'], 'title': PREFS['title']}}
        steps = route_from_trace(trace)
        self.assertEqual([(s['on'], s['label'], s['to']) for s in steps],
                         [('/', 'Account & Lists', '/gp/css/homepage.html'),
                          ('/gp/css/homepage.html', 'Communication preferences', '/preferences/cpc/homepage/account-shipping')])
        self.assertNotIn('Jordan', json.dumps(steps))

    def test_trim_cuts_loops_but_not_same_page_steps(self):
        help_page = obs('/gp/help/customer/display.html', ['Returns'], 'Help')
        trace = {'actions': [entry(1, HOME, 2), entry(2, help_page, 0), entry(3, HOME, 0), entry(4, ACCOUNT, 1),
                             {'step': 5, 'observation': PREFS, 'action': {'type': 'done'}}]}
        steps = trim(route_from_trace(trace), trace)
        self.assertEqual([s['label'] for s in steps], ['Account & Lists', 'Communication preferences'])
        self.assertEqual([s['n'] for s in steps], [1, 2])

    def test_trim_skips_a_click_that_was_already_available(self):
        hub = obs('/gp/help/customer', ['Returns', 'Late Deliveries'], 'Help', {'Late Deliveries': A + '/gp/help/x?nodeId=L'})
        mid = obs('/gp/help/customer/returns', ['Late Deliveries'], 'Returns', {'Late Deliveries': A + '/gp/help/x?nodeId=L'})
        final = obs('/gp/help/x?nodeId=L', [], 'Late')
        trace = {'actions': [entry(1, hub, 0), entry(2, mid, 0), {'step': 3, 'observation': final, 'action': {'type': 'done'}}]}
        steps = trim(route_from_trace(trace), trace)
        self.assertEqual([(s['on'], s['label']) for s in steps], [('/gp/help/customer', 'Late Deliveries')])

    def test_tasks_that_name_their_route_keep_it(self):
        from browser_agent.redesign.routes import keeps_detours
        goal = ('Starting on the Amazon home page: go to Your Account, then Your Addresses, back to Your Account, '
                'and finish on Login & Security.')
        addresses = obs('/a/addresses', ['Account & Lists'], 'Your Addresses')
        account = obs('/gp/css/homepage.html', ['Your Addresses', 'Login & security'], 'Your Account')
        security = obs('/ap/cnep', [], 'Login & Security')
        trace = {'actions': [entry(1, HOME, 0), entry(2, account, 0), entry(3, addresses, 0), entry(4, account, 1),
                             {'step': 5, 'observation': security, 'action': {'type': 'done'}}]}
        self.assertTrue(keeps_detours(goal))
        self.assertFalse(keeps_detours('Go to the Login & Security page. Do not change any setting.'))
        full = trim(route_from_trace(trace), trace, keep_detours=True)
        self.assertEqual([s['label'] for s in full], ['Account & Lists', 'Your Addresses', 'Account & Lists', 'Login & security'])
        self.assertEqual(len(trim(route_from_trace(trace), trace)), 2)

    def test_repeated_identical_clicks_are_merged_but_not_pagination(self):
        menu = obs('/', ['Expand to Change Language or Country', 'Next'], 'Amazon.com')
        trace = {'actions': [entry(1, menu, 0), entry(2, menu, 0), entry(3, menu, 1), entry(4, menu, 1)]}
        self.assertEqual([s['label'] for s in trim(route_from_trace(trace), keep_detours=True)],
                         ['Expand to Change Language or Country', 'Next', 'Next'])

    def test_product_choice_tasks(self):
        self.assertTrue(product_choice_task('Search for "ceramic mug", add one mug to the cart.'))
        self.assertTrue(product_choice_task('anything', 'cart_workflows'))
        self.assertFalse(product_choice_task('Go to the notification preferences page.'))


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.store = TaskMemory(Path(self.dir.name) / 't.sqlite3')

    def test_pass_replaces_failure_and_groups_by_goal(self):
        route = [{'n': 1, 'on': '/', 'do': 'click', 'label': 'X', 'to': '/x'}]
        self.store.add_failure(run_id='r1', goal='Go to X.', route=route, final_page='/y', reflection='call 215-555-0100 at 19104')
        self.store.add_success(run_id='r2', goal='Go to X.', route=route, final_page='/x')
        self.store.add_success(run_id='r1', goal='Go to X.', route=route, final_page='/x')
        groups = self.store.tasks()
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0]['passes']), 2)
        self.assertEqual(groups[0]['failures'], [])

    def test_scrub_keeps_urls(self):
        text = scrub('Mail a@b.com or 215-555-0100, ZIP 19104, see https://www.amazon.com/x?nodeId=19104')
        self.assertNotIn('a@b.com', text)
        self.assertNotIn('555', text)
        self.assertIn('nodeId=19104', text)
        self.assertIn('ZIP [number]', text)
        signin = scrub('Finished on (https://www.amazon.com/ap/cnep?ie=UTF8&openid.claimed_id=amzn1.account.ABC&openid.sig=xyz).')
        self.assertEqual(signin, 'Finished on (https://www.amazon.com/ap/cnep).')

    def test_route_retired_after_three_breaks_at_the_same_step(self):
        self.store.add_success(run_id='r', goal='g', route=[], final_page='/x')
        for _ in range(2):
            self.store.mark_replay('r', ok=False, step=2)
        self.assertEqual(len(self.store.successes()), 1)
        self.store.mark_replay('r', ok=False, step=2)
        self.assertEqual(self.store.successes(), [])
        self.assertEqual(self.store.counts()['retired'], 1)


class FilterTests(WithModel):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.store = TaskMemory(Path(self.dir.name) / 't.sqlite3')

    def test_pattern_split(self):
        from browser_agent.redesign.filter_agent import pattern_split, constraints_of
        subs = pattern_split('From the Amazon home page, go to Your Account and then to the page where you manage '
                             'your addresses. Do not change any setting.')
        self.assertEqual([(s['page'], s['kind']) for s in subs],
                         [('Your Account', 'required'), ('the page where you manage your addresses', 'final')])
        self.assertEqual(len(pattern_split('Go to the notification preferences page.')), 1)
        self.assertIsNone(pattern_split('Search for "ceramic mug", add one mug to the cart, and finish on the cart page.'))
        self.assertEqual(constraints_of('Search for "desk lamp", set the maximum price to at most $30 and sorted by Newest Arrivals.'),
                         ['at most $30', 'sorted by Newest Arrivals.'[:-1], 'Search for "desk lamp"'])

    def test_scenarios(self):
        from browser_agent.redesign.filter_agent import classify
        self.assertEqual(classify('Go to the notification preferences page.', self.store)['scenario'], 2)  # empty memory: no call
        self.store.add_success(run_id='p', goal='Open the notification preferences page.', route=[], final_page='/prefs')
        self.use({'labels': [{'id': 1, 'label': 'same', 'reason': 'same page'}]})
        self.assertEqual(classify('Go to the notification preferences page.', self.store)['scenario'], 1)
        self.store.add_failure(run_id='f', goal='Go to the Advertising preferences page.', route=[], final_page='/x')
        self.use({'labels': [{'id': 1, 'label': 'same'}, {'id': 2, 'label': 'similar'}]})
        info = classify('Open the Advertising preferences page.', self.store)
        self.assertEqual(info['scenario'], 3)

    def test_cart_tasks_are_never_same(self):
        from browser_agent.redesign.filter_agent import classify
        self.store.add_success(run_id='p', goal='Search for "ceramic mug", add one mug to the cart.', route=[], final_page='/cart')
        self.use({'subgoals': [{'n': 1, 'page': 'cart page', 'kind': 'final'}], 'constraints': []},
                 {'labels': [{'id': 1, 'label': 'same'}]})
        info = classify('Search for "ceramic mug", add one mug to the cart, and finish on the cart page.', self.store)
        self.assertEqual(info['scenario'], 4)
        self.assertEqual(info['candidates'][0]['label'], 'similar')

    def test_judge_must_label_every_candidate(self):
        from browser_agent.redesign.filter_agent import classify
        self.store.add_success(run_id='p', goal='Open the notification preferences page.', route=[], final_page='/prefs')
        fake = self.use({'labels': []}, {'labels': [{'id': 1, 'label': 'unrelated'}]})
        info = classify('Go to the notification preferences page.', self.store)
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(info['scenario'], 2)


class FakePlanner:
    def __init__(self, pages, edges):
        self.pages = {k: {'title': t, 'page_type': 'other', 'visits': 1, 'example_url': A + k} for k, t in pages.items()}
        self.incoming, self.edges = {}, edges

    def search(self, query, limit):
        words = set(query.lower().split())
        scored = [(len(words & set(p['title'].lower().split())), k) for k, p in self.pages.items()]
        return [(s, k) for s, k in sorted(scored, reverse=True) if s][:limit]

    def path(self, start, target):
        if start == target:
            return []
        frontier, seen = [(start, [])], {start}
        while frontier:
            page, route = frontier.pop(0)
            for a, label, b in self.edges:
                if a == page and b not in seen:
                    if b == target:
                        return route + [(a, label, b, True)]
                    seen.add(b)
                    frontier.append((b, route + [(a, label, b, True)]))
        return None

    def annotate(self, observation, offered):
        return 0


def site():
    from browser_agent.redesign.planners import SiteRoutes
    return SiteRoutes(FakePlanner({'/': 'Amazon home', '/gp/css/homepage.html': 'Your Account',
                                   '/preferences/cpc': 'Notification Preferences', '/adprefs': 'Advertising Preferences'},
                                  [('/', 'Account & Lists', '/gp/css/homepage.html'),
                                   ('/gp/css/homepage.html', 'Communication preferences', '/preferences/cpc'),
                                   ('/gp/css/homepage.html', 'Advertising preferences', '/adprefs')]))


INFO = {'subgoals': [{'n': 1, 'page': 'Notification Preferences', 'kind': 'final'}], 'constraints': []}


class PlannerTests(WithModel):
    def test_exploration_routes_through_the_picked_page(self):
        from browser_agent.redesign.planners import exploration
        self.use({'picks': [{'subgoal': 1, 'id': 1, 'reason': 'it is the page'}]})
        plan = exploration({**INFO, 'scenario': 2}, 'Go to the notification preferences page.', site())
        self.assertEqual(plan['scenario'], 'explore')
        self.assertEqual(plan['mode'], 'replay')       # every link was seen clicked
        self.assertEqual([s['label'] for s in plan['steps']], ['Account & Lists', 'Communication preferences'])
        self.assertEqual(plan['goal_pages'], ['/preferences/cpc'])

    def test_exploration_rejects_an_unknown_candidate_id(self):
        from browser_agent.redesign.planners import exploration
        fake = self.use({'picks': [{'subgoal': 1, 'id': 99}]}, {'picks': [{'subgoal': 1, 'id': None}]})
        plan = exploration({**INFO, 'scenario': 2}, 'Go to the notification preferences page.', site())
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(plan['steps'][0]['do'], 'explore')

    def test_product_search_starts_with_the_search_box(self):
        from browser_agent.redesign.planners import exploration, product_search
        self.assertEqual(product_search('Search for "desk lamp" and set the maximum price to $30.'), 'desk lamp')
        self.assertIsNone(product_search('Open the Help page and search for "returns" in the help search box.'))
        self.use({'picks': [{'subgoal': 1, 'id': None}]})
        info = {'subgoals': [{'n': 1, 'page': 'search results for desk lamp under $30', 'kind': 'final'}],
                'constraints': ['at most $30'], 'scenario': 2}
        plan = exploration(info, 'Search for "desk lamp", set the maximum price to at most $30, and finish on those results.', site())
        self.assertEqual([(s['do'], s['label'], s.get('value')) for s in plan['steps']],
                         [('fill', 'Search Amazon', 'desk lamp'), ('press', 'Search Amazon', 'Enter')])
        self.assertEqual(plan['goal_pages'], ['search:/s'])
        self.assertIn('at most $30', plan['finish_when'])

    def test_same_task_copies_the_shortest_route(self):
        from browser_agent.redesign.planners import same_task
        short = {'run_id': 's', 'goal': 'g', 'route_len': 1, 'final_page': '/gp/orc/returns/homepage.html',
                 'route': [{'n': 1, 'on': '/', 'do': 'click', 'label': 'Returns & Orders', 'to': '/gp/orc/returns/homepage.html'}]}
        long = {**short, 'run_id': 'l', 'route_len': 3, 'route': short['route'] * 3}
        plan = same_task({**INFO, 'same': [{'passes': [long, short], 'failures': []}]})
        self.assertEqual((plan['mode'], plan['source_run'], len(plan['steps'])), ('replay', 's', 1))
        self.assertEqual(plan['goal_pages'], ['/gp/orc/returns/homepage.html', '/returns'])

    def test_same_task_replays_the_exact_task_not_a_shorter_one(self):
        from browser_agent.redesign.planners import same_task
        own = {'run_id': 'own', 'goal': 'Go to Your Addresses, back to Your Account, and finish on Login & Security.',
               'route_len': 4, 'final_page': '/ap/cnep', 'route': [{'n': 1, 'on': '/', 'do': 'click', 'label': 'x', 'to': '/ap/cnep'}] * 4}
        other = {'run_id': 'other', 'goal': 'Go to Your Account and then to Your Addresses.', 'route_len': 2,
                 'final_page': '/a/addresses', 'route': own['route'][:2]}
        info = {**INFO, 'same': [{'goal': other['goal'], 'passes': [other], 'failures': []},
                                 {'goal': own['goal'], 'passes': [own], 'failures': []}]}
        self.assertEqual(same_task(info, goal=own['goal'] + ' Do not change anything.')['source_run'], 'own')
        self.assertEqual(same_task(info, goal='Something else.')['source_run'], 'other')   # highest-ranked same task

    def test_similar_never_keeps_an_invented_label(self):
        from browser_agent.redesign.planners import similar
        route = [{'n': 1, 'on': '/', 'do': 'click', 'label': 'Account & Lists', 'to': '/gp/css/homepage.html'}]
        self.use({'steps': [{'on': '/ (home)', 'do': 'click', 'label': 'Account & Lists', 'to': '/gp/css/homepage.html (Your Account)', 'status': 'follow'},
                            {'on': '/gp/css/homepage.html', 'do': 'click', 'label': 'Made-up link', 'to': '/adprefs', 'status': 'follow'}],
                  'finish_when': 'Advertising Preferences page'})
        plan = similar({**INFO, 'similar': [{'passes': [{'run_id': 'p', 'goal': 'g', 'route_len': 1, 'route': route}]}]},
                       'Go to the advertising preferences page.', site())
        self.assertEqual(plan['steps'][0]['label'], 'Account & Lists')
        # the made-up step became an explore point, which the site map turned into a known route
        self.assertEqual(plan['steps'][1]['label'], 'Advertising preferences')
        self.assertEqual(plan['finish_when'], 'Advertising Preferences page')

    def test_failure_planner_only_avoids_pages_of_failed_routes(self):
        from browser_agent.redesign.planners import failure
        failed = {'run_id': 'f', 'final_page': '/adprefs', 'final_title': 'Advertising', 'judge_reason': 'its URL path differs',
                  'route': [{'n': 1, 'on': '/gp/css/homepage.html', 'do': 'click', 'label': 'Advertising preferences', 'to': '/adprefs'}]}
        self.use({'picks': [{'subgoal': 1, 'id': 1}],
                  'avoid': [{'page': '/adprefs (Advertising)', 'why': 'wrong page'}, {'page': '/', 'why': 'x'}, {'page': '/nowhere'}],
                  'borrow': [], 'diagnosis': 'went to advertising instead of notifications'})
        plan = failure({**INFO, 'same': [{'passes': [], 'failures': [failed]}], 'similar': []},
                       'Go to the notification preferences page.', site())
        self.assertEqual(plan['avoid'], [{'page': '/adprefs', 'why': 'wrong page'}])
        self.assertEqual(plan['targets'], ['/preferences/cpc'])


class TrackerTests(unittest.TestCase):
    def plan(self, replay=True):
        steps = [{'n': 1, 'on': '/', 'do': 'click', 'label': 'Account & Lists', 'to': '/gp/css/homepage.html', 'replay': replay, 'status': 'follow'},
                 {'n': 2, 'on': '/gp/css/homepage.html', 'do': 'click', 'label': 'Communication preferences', 'to': '/preferences/cpc', 'replay': replay, 'status': 'follow'}]
        return {'scenario': 'same', 'mode': 'replay' if replay else 'guide', 'steps': steps, 'targets': ['/preferences/cpc'],
                'goal_pages': ['/preferences/cpc'], 'subgoals': INFO['subgoals']}

    def test_replay_follows_the_route_with_a_greeting_label(self):
        from browser_agent.redesign.tracker import PlanTracker
        t = PlanTracker(self.plan())
        nxt = t.next_step(HOME, offered_of(HOME))
        self.assertEqual((nxt['n'], nxt['available_here'], nxt['on_route']), (1, 0, True))
        action = t.replay_action(HOME, offered_of(HOME))
        self.assertEqual((action['type'], action['index'], action['label']), ('click', 0, 'Account & Lists'))
        t.observe(action, replayed=True)
        nxt = t.next_step(ACCOUNT, offered_of(ACCOUNT))
        self.assertEqual(nxt['available_here'], 1)
        t.observe(t.replay_action(ACCOUNT, offered_of(ACCOUNT)), replayed=True)
        self.assertTrue(t.completed)
        self.assertEqual(t.next_step(PREFS, offered_of(PREFS))['status'], 'route_completed')
        self.assertEqual(t.summary()['replayed'], 2)

    def test_guide_mode_does_not_replay_and_notes_leaving_the_plan(self):
        from browser_agent.redesign.tracker import PlanTracker
        t = PlanTracker(self.plan(replay=False))
        t.next_step(HOME, offered_of(HOME))
        self.assertIsNone(t.replay_action(HOME, offered_of(HOME)))
        t.observe({'type': 'click', 'index': 2})
        self.assertEqual(t.left_at_step, 1)

    def test_off_route_page_and_broken_replay(self):
        from browser_agent.redesign.tracker import PlanTracker
        t = PlanTracker(self.plan())
        other = obs('/gp/help/customer', ['Returns'])
        self.assertFalse(t.next_step(other, offered_of(other))['on_route'])
        changed_home = obs('/', ['Your Account'])
        for _ in range(2):                                   # the control may still be loading: look twice more
            self.assertTrue(t.should_wait(t.next_step(changed_home, offered_of(changed_home)), changed_home))
            self.assertIsNone(t.broken_at)
        view = t.next_step(changed_home, offered_of(changed_home))
        self.assertIsNone(view['available_here'])
        self.assertFalse(t.should_wait(view, changed_home))
        self.assertEqual(t.broken_at, 1)

    def test_replan_from_the_current_page(self):
        from browser_agent.redesign.tracker import PlanTracker
        plan = self.plan()
        plan['steps'] = [{'n': 1, 'on': '/', 'do': 'explore', 'label': '', 'to': 'somewhere', 'replay': False}]
        t = PlanTracker(plan, site())
        self.assertTrue(t.replan(A + '/gp/css/homepage.html'))
        self.assertEqual([s['label'] for s in t.steps], ['Communication preferences'])


class DecisionTests(WithModel):
    def test_label_check_and_remap(self):
        from browser_agent.redesign.agent import check_label, remap
        offered = offered_of(HOME)
        self.assertIsNone(check_label({'type': 'click', 'index': 0, 'label': 'Account & Lists'}, HOME, offered))
        self.assertIn('labeled', check_label({'type': 'click', 'index': 1, 'label': 'Customer Service'}, HOME, offered))
        self.assertIn('Add "label"', check_label({'type': 'click', 'index': 1}, HOME, offered))
        self.assertEqual(remap({'type': 'click', 'index': 1, 'label': 'Customer Service'}, HOME, offered)['index'], 2)

    def test_choose_asks_again_then_remaps(self):
        from browser_agent.redesign.agent import choose
        wrong = {'type': 'click', 'index': 1, 'label': 'Customer Service', 'reason': 'Opens Customer Service.'}
        fake = self.use(wrong, wrong)
        action, calls = choose('Go to Customer Service.', HOME, offered_of(HOME), [{'role': 'system', 'content': 's'}, {'role': 'user', 'content': '{}'}])
        self.assertEqual((action['index'], action['label_remapped_from']), (2, 1))
        self.assertIn('rejected', fake.calls[1][-1]['content'])

    def test_plan_is_added_to_the_current_page_message(self):
        from browser_agent.redesign.agent import _with_plan, system_prompt
        messages = _with_plan([{'role': 'user', 'content': json.dumps({'goal': 'g', 'instruction': 'x'})}], {'scenario': 'same'})
        self.assertEqual(json.loads(messages[-1]['content'])['plan'], {'scenario': 'same'})
        self.assertNotIn('plan.next_step', system_prompt(False))
        self.assertNotIn('Help search', system_prompt(False))      # memory off: no Amazon knowledge beyond the slider rule
        self.assertIn('price filter', system_prompt(False))
        self.assertIn('plan.next_step', system_prompt(True))


class ReflectionTests(WithModel):
    def test_recorded_slider_result_reaches_the_model(self):
        from browser_agent.redesign.reflect import reflect_failure, reflection_steps
        results = obs('/s?k=desk+lamp', ['Maximum price'], 'Amazon.com : desk lamp')
        results['controls'][0].update(type='input', input_type='range')
        after = obs('/s?k=desk+lamp&high-price=40', [], 'Desk Lamp - Up To $40')
        trace = {'actions': [{**entry(1, results, 0, 'set', '30'), 'execution_detail': {'target': 30, 'amount': 40, 'reached_target': False}},
                             {'step': 2, 'observation': after, 'action': {'type': 'done', 'reason': 'Filter set.'}}],
                 'final_page': {'url': after['url']}, 'termination': 'agent_done'}
        steps = reflection_steps(trace)
        self.assertEqual(steps[0]['execution_detail']['amount'], 40)
        self.assertEqual(steps[0]['page_change']['url_query']['added'], {'high-price': '40'})
        fake = self.use({'failed_step': 9, 'cause': 'missing_constraint', 'reflection': 'x'},
                        {'failed_step': 1, 'cause': 'missing_constraint', 'reflection': 'The slider landed on $40, not $30.',
                         'avoid_pages': ['/', '/s?x (results)'], 'keep_steps': [1]})
        out = reflect_failure({'goal': 'Set the maximum price to $30.'}, trace, {'reason': 'high-price does not match'})
        self.assertEqual((out['failed_step'], out['cause']), (1, 'missing_constraint'))
        self.assertEqual(out['avoid_pages'], ['/s?x'])
        self.assertIn('"amount": 40', fake.calls[0][1]['content'])


class LearnTests(WithModel):
    def test_pass_and_failure_are_written_by_code_with_one_reflection_call(self):
        from browser_agent.redesign.learn import learn
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = TaskMemory(Path(tmp.name) / 't.sqlite3')
        store.add_success(run_id='src', goal='Go to the notification preferences page.', route=[], final_page='/x')
        trace_dir = Path(tmp.name) / 'run-1'
        trace_dir.mkdir()
        trace = {'trace_path': str(trace_dir / 'trace.json'), 'goal': 'Go to the notification preferences page.',
                 'actions': [entry(1, HOME, 0), entry(2, ACCOUNT, 1), {'step': 3, 'observation': PREFS, 'action': {'type': 'done'}}],
                 'final_page': {'url': PREFS['url'], 'title': PREFS['title']},
                 'plan': {'scenario': 'same', 'source_run': 'src'}, 'plan_progress': {'broken_at': None}}
        task = {'id': 'v3-013', 'goal': trace['goal'], 'category': 'preferences_and_settings'}
        report = learn(trace, task, {'verdict': 'pass', 'reason': 'gold page'}, store, harvest=False)
        self.assertEqual((report['saved'], report['route_steps']), ('pass', 2))
        self.assertEqual(next(r for r in store.successes() if r['run_id'] == 'src')['replays'], 1)
        fake = self.use({'failed_step': 2, 'cause': 'wrong_page', 'reflection': 'Opened the wrong preferences page.'})
        trace['trace_path'] = str(Path(tmp.name) / 'run-2' / 'trace.json')
        report = learn(trace, task, {'verdict': 'fail', 'reason': 'its URL path differs'}, store, harvest=False)
        self.assertEqual((report['saved'], report['failed_step']), ('fail', 2))
        failure = store.failures()[0]
        self.assertEqual((failure['run_id'], failure['cause'], failure['judge_reason']), ('run-2', 'wrong_page', 'its URL path differs'))
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(next(r for r in store.successes() if r['run_id'] == 'src')['replays_failed'], 1)


class LoopFixTests(unittest.TestCase):
    def test_site_routes_avoid_and_never_replay_generic_labels(self):
        from browser_agent.redesign.planners import SiteRoutes
        planner = FakePlanner({'/': 'Home', '/m': 'Office Products', '/t': 'Notebooks'}, [])
        planner.graph = {'/': [(1.0, 'See more', '/t', True), (1.0, 'Office Products', '/m', True)],
                         '/m': [(1.0, 'Notebooks & Writing Pads', '/t', True)]}
        routes = SiteRoutes(planner)
        self.assertEqual([s['label'] for s in routes.route('/', '/t')], ['Office Products', 'Notebooks & Writing Pads'])
        planner.graph = {'/': [(1.0, 'See more', '/t', True)]}
        only = routes.route('/', '/t')
        self.assertEqual((only[0]['label'], only[0]['replay']), ('See more', False))
        self.assertIn('leads to Notebooks', only[0]['note'])

    def test_off_route_twice_replans_by_itself(self):
        from browser_agent.redesign.tracker import PlanTracker
        plan = {'scenario': 'failure', 'mode': 'guide', 'targets': ['/preferences/cpc'], 'goal_pages': ['/preferences/cpc'],
                'subgoals': INFO['subgoals'],
                'steps': [{'n': 1, 'on': '/x', 'do': 'click', 'label': 'Gone', 'to': '/preferences/cpc', 'replay': False}]}
        t = PlanTracker(plan, site())
        account = obs('/gp/css/homepage.html', ['Communication preferences'])
        self.assertFalse(t.next_step(account, offered_of(account))['on_route'])
        view = t.next_step(account, offered_of(account))
        self.assertIn('replanned', view)
        self.assertEqual((view['available_here'], view['step']['label']), (0, 'Communication preferences'))
        self.assertEqual(t.summary()['auto_replans'], 1)

    def test_the_same_click_on_the_same_page_is_withheld_after_three(self):
        from browser_agent.redesign.agent import repeated_clicks
        office = obs('/Office-Products/b/?node=1064954&pf_rd_r=A', ['Notebooks & Notepads', 'Pens'])
        again = obs('/Office-Products/b/?node=1064954&pf_rd_r=B', ['Pens', 'Notebooks & Notepads'])
        history = [entry(n, office, 0) for n in (1, 3, 5)]
        offered, worn = repeated_clicks(history, again, offered_of(again))
        self.assertEqual(worn, ['notebooks & notepads'])
        self.assertEqual([c['label'] for c in offered['controls']], ['Pens'])
        self.assertEqual(repeated_clicks(history[:2], again, offered_of(again))[1], [])


class AssembleTests(unittest.TestCase):
    def test_required_pages_first_then_borrowed_steps_where_they_fit(self):
        from browser_agent.redesign.planners import SiteRoutes, assemble
        planner = FakePlanner({'/': 'Home', '/gp/css/order-history': 'Your Orders', '/hz/cs': 'Customer Service',
                               '/gp/help/x': 'Print an Invoice'}, [])
        planner.graph = {'/': [(1.0, 'Your Orders', '/gp/css/order-history', True), (1.0, 'Customer Service', '/hz/cs', True)],
                         '/gp/css/order-history': [(1.0, 'Customer Service', '/hz/cs', True)]}
        borrowed = [{'n': 1, 'on': '/', 'do': 'click', 'label': 'Customer Service', 'to': '/hz/cs'},
                    {'n': 2, 'on': '/hz/cs', 'do': 'fill', 'label': 'Search our help content', 'value': 'invoice', 'to': '/hz/cs'},
                    {'n': 3, 'on': '/hz/cs', 'do': 'press', 'label': 'Search our help content', 'value': 'Enter', 'to': '/gp/help/s'},
                    {'n': 4, 'on': '/gp/help/s', 'do': 'click', 'label': 'Print an Invoice', 'to': '/gp/help/x'}]
        subgoals = [{'n': 1, 'page': 'Your Orders', 'kind': 'required'}, {'n': 2, 'page': 'invoice article', 'kind': 'final'}]
        steps = assemble(SiteRoutes(planner), '/', ['/gp/css/order-history', '/gp/help/x'], subgoals, [], borrowed)
        self.assertEqual([(s['on'], s['label']) for s in steps],
                         [('/', 'Your Orders'), ('/gp/css/order-history', 'Customer Service'), ('/hz/cs', 'Search our help content'),
                          ('/hz/cs', 'Search our help content'), ('/gp/help/s', 'Print an Invoice')])

    def test_a_route_to_a_required_page_never_passes_the_final_page(self):
        from browser_agent.redesign.planners import SiteRoutes, assemble
        planner = FakePlanner({'/': 'Home', '/acct': 'Your Account', '/orders': 'Your Orders', '/article': 'Print an Invoice'}, [])
        planner.graph = {'/': [(1.0, 'Print an Invoice', '/article', True), (1.0, 'Account & Lists', '/acct', True)],
                         '/article': [(1.0, 'Your Orders', '/orders', True)],
                         '/acct': [(1.2, 'Your Orders', '/orders', True)], '/orders': [(1.0, 'Print an Invoice', '/article', True)]}
        subgoals = [{'n': 1, 'page': 'Your Orders', 'kind': 'required'}, {'n': 2, 'page': 'invoice article', 'kind': 'final'}]
        steps = assemble(SiteRoutes(planner), '/', ['/orders', '/article'], subgoals, [], [])
        self.assertEqual([s['label'] for s in steps], ['Account & Lists', 'Your Orders', 'Print an Invoice'])

    def test_borrowed_steps_that_do_not_fit_are_reached_by_a_route(self):
        from browser_agent.redesign.planners import SiteRoutes, assemble
        planner = FakePlanner({'/': 'Home', '/a': 'A', '/b': 'B', '/t': 'T'}, [])
        planner.graph = {'/': [(1.0, 'A', '/a', True)], '/a': [(1.0, 'B', '/b', True)]}
        borrowed = [{'n': 1, 'on': '/b', 'do': 'click', 'label': 'T', 'to': '/t'}]
        subgoals = [{'n': 1, 'page': 'A', 'kind': 'required'}, {'n': 2, 'page': 'T', 'kind': 'final'}]
        steps = assemble(SiteRoutes(planner), '/', ['/a', '/t'], subgoals, [], borrowed)
        self.assertEqual([s['label'] for s in steps], ['A', 'B', 'T'])


class HiddenSearchBoxTests(unittest.TestCase):
    def plan(self, replay):
        return {'scenario': 'failure', 'mode': 'guide', 'targets': [None], 'goal_pages': [], 'subgoals': INFO['subgoals'],
                'steps': [{'n': 1, 'on': '/hz/cs', 'do': 'fill', 'label': 'Search our help content', 'value': 'invoice',
                           'to': '/hz/cs', 'replay': replay}]}

    def pages(self):
        closed = obs('/hz/cs', ['Search Amazon', 'Search our help content'])
        closed['controls'][0].update(type='input', input_type='text')
        open_ = obs('/hz/cs', ['Search Amazon', 'Search our help content', 'Search our help content'])
        open_['controls'][0].update(type='input', input_type='text')
        open_['controls'][2].update(type='input', input_type='text')
        def offered(o):
            return {'controls': [{'index': c['index'], 'label': c['label'],
                                  'actions': ['click', 'fill', 'press'] if c['type'] == 'input' else ['click']} for c in o['controls']],
                    'global': []}
        return closed, offered(closed), open_, offered(open_)

    def test_replay_opens_the_box_then_types_into_it(self):
        from browser_agent.redesign.tracker import PlanTracker
        closed, offered_closed, open_, offered_open = self.pages()
        t = PlanTracker(self.plan(replay=True))
        view = t.next_step(closed, offered_closed)
        self.assertEqual((view['available_here'], view['open_first'], view['on_route']), (1, True, True))
        click = t.replay_action(closed, offered_closed)
        self.assertEqual((click['type'], click['index']), ('click', 1))
        t.observe(click, replayed=True)
        self.assertEqual(t.position, 0)                    # the typing step is still next
        self.assertNotIn('open_first', t.next_step(open_, offered_open))
        fill = t.replay_action(open_, offered_open)
        self.assertEqual((fill['type'], fill['index'], fill['value']), ('fill', 2, 'invoice'))
        self.assertIsNone(t.broken_at)

    def test_guide_mode_tells_the_model_and_stops_after_two_tries(self):
        from browser_agent.redesign.tracker import PlanTracker
        closed, offered_closed, _, _ = self.pages()
        t = PlanTracker(self.plan(replay=False))
        view = t.next_step(closed, offered_closed)
        self.assertIsNone(t.replay_action(closed, offered_closed))
        self.assertIn('Do not use another search box', view['note'])
        for _ in range(2):
            t.next_step(closed, offered_closed)
            t.observe({'type': 'click', 'index': 1})
        self.assertNotIn('open_first', t.next_step(closed, offered_closed))


class SearchBoxTests(unittest.TestCase):
    def page(self):
        hub = obs('/hz/contact-us/foresight/hubgateway', ['Search Amazon', 'Go', 'Search our help content', 'Customer Service'])
        hub['controls'][0].update(type='input', input_type='text')
        hub['controls'][1].update(type='input', input_type='submit', submits_search=True)
        hub['controls'][2].update(type='input', input_type='text')
        offered = {'controls': [{'index': 0, 'label': 'Search Amazon', 'actions': ['click', 'fill', 'press']},
                                {'index': 1, 'label': 'Go (search box submit)', 'actions': ['click', 'press']},
                                {'index': 2, 'label': 'Search our help content', 'actions': ['click', 'fill', 'press']},
                                {'index': 3, 'label': 'Customer Service', 'actions': ['click']}], 'global': []}
        return hub, offered

    def test_the_box_just_filled_is_submitted_not_the_product_go_button(self):
        from browser_agent.redesign.agent import submit_filled_field
        hub, offered = self.page()
        history = [entry(1, hub, 2, 'fill', 'invoice')]
        action, replaced = submit_filled_field({'type': 'press', 'index': 1, 'key': 'Enter', 'label': 'Go'}, history, hub, offered)
        self.assertEqual((action['type'], action['index'], replaced['index']), ('press', 2, 1))
        action, replaced = submit_filled_field({'type': 'click', 'index': 3, 'label': 'Customer Service'}, history, hub, offered)
        self.assertIsNone(replaced)                       # not a search control: left alone
        action, replaced = submit_filled_field({'type': 'press', 'index': 2, 'key': 'Enter'}, history, hub, offered)
        self.assertIsNone(replaced)

    def test_text_boxes_are_never_withheld_with_a_same_label_link(self):
        from browser_agent.redesign.agent import keep_text_fields, repeated_clicks
        hub, offered = self.page()
        withheld = {**offered, 'controls': [c for c in offered['controls'] if c['index'] != 2]}   # what the loop guard did
        self.assertIn(2, [c['index'] for c in keep_text_fields(withheld, offered, [])['controls']])
        self.assertNotIn(2, [c['index'] for c in keep_text_fields(withheld, offered, [{'current_index': 2}])['controls']])
        history = [entry(n, hub, 2) for n in (1, 2, 3)]
        kept, worn = repeated_clicks(history, hub, offered)
        self.assertEqual(worn, ['search our help content'])
        self.assertIn(2, [c['index'] for c in kept['controls']])


class LongPassTests(WithModel):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.store = TaskMemory(Path(self.dir.name) / 't.sqlite3')
        self.goal = 'Go to the notification preferences page.'
        self.long = [{'n': i, 'on': '/', 'do': 'click', 'label': f'L{i}', 'to': '/x'} for i in range(1, 27)]

    def test_a_wandering_pass_is_borrowed_from_not_replayed(self):
        from browser_agent.redesign.filter_agent import classify
        self.store.add_success(run_id='long', goal=self.goal, route=self.long, final_page='/prefs')
        self.use({'labels': [{'id': 1, 'label': 'same'}]})
        info = classify(self.goal, self.store)
        self.assertEqual(info['scenario'], 4)
        self.assertEqual(info['similar'][0]['passes'][0]['run_id'], 'long')
        self.store.add_failure(run_id='f', goal=self.goal, route=[], final_page='/y')
        self.use({'labels': [{'id': 1, 'label': 'same'}]})
        self.assertEqual(classify(self.goal, self.store)['scenario'], 3)
        self.store.add_success(run_id='short', goal=self.goal, route=self.long[:2], final_page='/prefs')
        self.use({'labels': [{'id': 1, 'label': 'same'}]})
        info = classify(self.goal, self.store)
        self.assertEqual(info['scenario'], 1)


class PlannedBoxTests(unittest.TestCase):
    """v3-039: Your Orders reached at another address, then the help search box the plan names."""
    def plan(self):
        hub = '/hz/contact-us/foresight/hubgateway'
        return {'scenario': 'failure', 'mode': 'guide', 'subgoals': INFO['subgoals'], 'goal_pages': ['/gp/help/x'],
                'targets': ['/gp/css/your-orders-access', '/gp/help/x'],
                'steps': [{'n': 1, 'on': '/', 'do': 'explore', 'label': '', 'to': '/gp/css/your-orders-access (Your Orders)'},
                          {'n': 2, 'on': '/gp/css/your-orders-access', 'do': 'click', 'label': 'Customer Service', 'to': hub},
                          {'n': 3, 'on': hub, 'do': 'fill', 'label': 'Search our help content', 'value': 'printing an invoice', 'to': hub},
                          {'n': 4, 'on': hub, 'do': 'press', 'label': 'Search our help content', 'value': 'Enter', 'to': '/gp/help/s'},
                          {'n': 5, 'on': '/gp/help/s', 'do': 'click', 'label': 'Print an Invoice', 'to': '/gp/help/x'}]}

    def hub(self, box_shown):
        labels = ['Search Amazon', 'Search our help content'] + (['Search our help content'] if box_shown else [])
        page = obs('/hz/contact-us/foresight/hubgateway', labels, 'Customer Service')
        page['controls'][0].update(type='input', input_type='text')
        if box_shown:
            page['controls'][2].update(type='input', input_type='text')
        offered = {'controls': [{'index': c['index'], 'label': c['label'],
                                 'actions': ['click', 'fill', 'press'] if c['type'] == 'input' else ['click']} for c in page['controls']],
                   'global': []}
        return page, offered

    def test_your_orders_at_another_address_counts_and_later_steps_follow_it(self):
        from browser_agent.redesign.tracker import PlanTracker
        t = PlanTracker(self.plan())
        orders = obs('/gp/css/order-history', ['Customer Service'], 'Your Orders')
        view = t.next_step(orders, offered_of(orders))
        self.assertEqual((view['n'], view['available_here'], view['on_route']), (2, 0, True))
        self.assertEqual(t.plan['targets'][0], '/gp/css/order-history')

    def test_the_hidden_help_box_is_the_next_step_on_the_hub(self):
        from browser_agent.redesign.tracker import PlanTracker
        t = PlanTracker(self.plan())
        orders = obs('/gp/css/order-history', ['Customer Service'], 'Your Orders')
        t.next_step(orders, offered_of(orders))
        t.observe({'type': 'click', 'index': 0})
        page, offered = self.hub(box_shown=False)
        view = t.next_step(page, offered)
        self.assertEqual((view['n'], view['available_here'], view.get('open_first')), (3, 1, True))
        fixed, model = t.enforce_field({'type': 'fill', 'index': 0, 'label': 'Search Amazon', 'value': 'invoice'}, page, offered)
        self.assertEqual((fixed['type'], fixed['index'], model['index']), ('click', 1, 0))

    def test_typing_into_the_product_box_goes_to_the_planned_help_box(self):
        from browser_agent.redesign.tracker import PlanTracker
        t = PlanTracker(self.plan())
        page, offered = self.hub(box_shown=True)
        view = t.next_step(page, offered)
        self.assertEqual((view['n'], view['available_here']), (3, 2))
        fixed, model = t.enforce_field({'type': 'fill', 'index': 0, 'label': 'Search Amazon', 'value': 'invoice'}, page, offered)
        self.assertEqual((fixed['type'], fixed['index'], fixed['value']), ('fill', 2, 'invoice'))
        same, none = t.enforce_field({'type': 'fill', 'index': 2, 'value': 'invoice'}, page, offered)
        self.assertIsNone(none)


class DoneCheckTests(WithModel):
    GOAL = 'Search for "water bottle", set the maximum price to at most $25, and finish on those results filtered to 4 Stars & Up.'

    def test_the_address_shows_which_conditions_are_missing(self):
        from browser_agent.redesign.done_check import address_missing
        stars_only = 'https://www.amazon.com/s?k=water+bottle&rh=p_72%3A2661618011'
        self.assertEqual(address_missing(self.GOAL, stars_only), ['the maximum price is not set to at most $25'])
        both = 'https://www.amazon.com/s?k=Water+Bottles&rh=p_72%3A2661618011&high-price=24'
        self.assertEqual(address_missing(self.GOAL, both), [])
        link = 'https://www.amazon.com/s?k=water+bottle&rh=p_36%3A-2500%2Cp_72%3A1'
        self.assertEqual(address_missing(self.GOAL, link), [])
        self.assertEqual(address_missing('Search for "plant pot" and finish on the results page with the minimum price set '
                                         'to at least $20.', 'https://www.amazon.com/s?k=plant+pot&low-price=15'),
                         ['the minimum price is not set to at least $20'])
        self.assertEqual(address_missing('Search for "backpack" and finish on the results page sorted by Avg. Customer Review.',
                                         'https://www.amazon.com/s?k=backpack&s=price-asc-rank'),
                         ['the results are not sorted by Avg. Customer Review'])
        self.assertEqual(address_missing('Go to the notification preferences page.', 'https://www.amazon.com/'), [])

    def test_memory_on_checks_the_address_without_a_model_call(self):
        from browser_agent.redesign.done_check import check_done
        page = {'url': 'https://www.amazon.com/s?k=water+bottle&rh=p_72%3A1', 'title': 'Water Bottle - 4 Stars & Up', 'text': ''}
        fake = self.use()
        verdict = check_done(self.GOAL, page, [], memory=True)
        self.assertEqual((verdict['all_met'], verdict['source'], len(fake.calls)), (False, 'address', 0))
        self.assertIn('maximum price', verdict['next_step'])

    def test_memory_off_asks_the_model_and_unmet_conditions_reject_done(self):
        from browser_agent.redesign.done_check import check_done
        page = {'url': 'https://www.amazon.com/s?k=water+bottle&rh=p_72%3A1', 'title': 'Water Bottle', 'text': 'results'}
        self.use({'conditions': [{'condition': 'search water bottle', 'met': True, 'evidence': 'k=water bottle'},
                                 {'condition': 'max price $25', 'met': False, 'evidence': 'no price parameter'}],
                  'all_met': True, 'next_step': 'Set the Maximum price slider to 25.'})
        verdict = check_done(self.GOAL, page, [], memory=False)
        self.assertEqual((verdict['all_met'], verdict['missing'], verdict['source']), (False, ['max price $25'], 'model'))
        self.use(RuntimeError('API down'))
        self.assertTrue(check_done(self.GOAL, page, [], memory=False)['all_met'])     # no check: the done stands


if __name__ == '__main__':
    unittest.main()
