"""Gold checks in the judge: answer-based gold (any task) and gold pages (tasks/amazon_goals_v3_gold.json)."""
import json
import unittest
from pathlib import Path

from browser_agent.evaluation.amazon_judge import (compare_page, gold_check_failures, gold_page_verdict,
                                                   validated_verdict)

TASKS = {t['id']: t for t in json.loads((Path(__file__).resolve().parents[1] / 'tasks' / 'amazon_goals_v3_gold.json').read_text())['tasks']}
A = 'https://www.amazon.com'


def page(url, title='', text=''):
    return {'url': url, 'title': title, 'text': text}


def trace(*pages, termination='agent_done', answer=None):
    actions = [{'step': i + 1, 'observation': p, 'action': {'type': 'click'}} for i, p in enumerate(pages)]
    actions[-1]['action'] = {'type': 'done', **({'answer': answer} if answer else {})}
    return {'termination': termination, 'answer': answer, 'actions': actions}


class TaskFileTests(unittest.TestCase):
    def test_fifty_navigation_tasks_with_gold_pages(self):
        self.assertEqual(len(TASKS), 50)
        counts = {d: sum(t['difficulty'] == d for t in TASKS.values()) for d in ('easy', 'medium', 'hard')}
        self.assertEqual(counts, {'easy': 15, 'medium': 20, 'hard': 15})
        for task in TASKS.values():
            self.assertIn('path', task['gold_page'])
            self.assertNotIn('report', task['goal'].lower())


class ComparePageTests(unittest.TestCase):
    def test_same_page_needs_path_title_and_landmarks(self):
        spec = TASKS['v3-001']['gold_page']
        good = page(A + '/a/addresses?ref_=ya_d_c_addr', 'Your Addresses', 'Your Account › Your Addresses\nYour Addresses\nAdd Address')
        self.assertTrue(compare_page(spec, good)['same_page'])
        wrong = page(A + '/gp/css/homepage.html', 'Your Account', 'Your Addresses\nEdit, remove or set default address')
        checks = compare_page(spec, wrong)
        self.assertFalse(checks['same_page'])
        self.assertFalse(checks['path_ok'])

    def test_help_article_identified_by_node_id(self):
        spec = TASKS['v3-009']['gold_page']
        self.assertTrue(compare_page(spec, page(A + '/gp/help/customer/display.html?nodeId=GRPUHK7RCNVRBURD&ref_=x', 'Print an Invoice', 'Print an Invoice'))['same_page'])
        self.assertFalse(compare_page(spec, page(A + '/gp/help/customer/display.html?nodeId=GNW5VKFXMF72FFMR', 'Returns', 'Print an Invoice'))['same_page'])

    def test_numeric_price_bounds(self):
        spec = TASKS['v3-031']['gold_page']
        url = A + '/s?k=USB-C+cables&qid=1&rnid=386442011&low-price={}&high-price='
        self.assertTrue(compare_page(spec, page(url.format(54)))['same_page'])
        self.assertEqual(compare_page(spec, page(url.format(50)))['params_failed'], ['low-price'])
        self.assertEqual(compare_page(spec, page(A + '/s?k=USB-C+cables'))['params_failed'], ['low-price'])

    def test_any_of_landmarks(self):
        spec = {'path': '^/gp/help/', 'landmarks': [['Create Your List', 'Manage Your List']]}
        self.assertTrue(compare_page(spec, page(A + '/gp/help/customer/display.html', text='Manage Your List'))['same_page'])


class GoldPageVerdictTests(unittest.TestCase):
    def test_pass_on_gold_page_without_any_answer(self):
        final = page(A + '/ap/cnep?openid.return_to=x', 'Amazon Change Name, E-mail, Password', 'Login & Security\n2-step verification')
        result = gold_page_verdict(TASKS['v3-002'], trace(page(A + '/'), final), {})
        self.assertEqual(result['verdict'], 'pass')

    def test_fresh_page_can_confirm(self):
        final = page(A + '/s?k=desk+lamp&rh=p_72%3A2661618011')
        result = gold_page_verdict(TASKS['v3-028'], trace(page(A + '/'), page(A + '/a/addresses')), final)
        self.assertEqual(result['verdict'], 'pass')

    def test_wrong_final_page_fails(self):
        result = gold_page_verdict(TASKS['v3-001'], trace(page(A + '/gp/css/homepage.html', 'Your Account')), {})
        self.assertEqual(result['verdict'], 'fail')
        self.assertIn('not the gold page', result['reason'])

    def test_required_route_in_order(self):
        task = TASKS['v3-036']
        cnep = page(A + '/ap/cnep', text='Login & Security')
        account, addresses = page(A + '/gp/css/homepage.html'), page(A + '/a/addresses')
        self.assertEqual(gold_page_verdict(task, trace(account, addresses, account, cnep), {})['verdict'], 'pass')
        skipped = gold_page_verdict(task, trace(account, cnep), {})
        self.assertEqual(skipped['verdict'], 'fail')
        self.assertIn('Your Addresses', skipped['reason'])

    def test_unfinished_run_fails(self):
        result = gold_page_verdict(TASKS['v3-001'], trace(page(A + '/a/addresses'), termination='action_limit'), {})
        self.assertEqual(result['verdict'], 'fail')

    def test_trajectory_landmark_for_cart(self):
        task = TASKS['v3-047']
        empty = page(A + '/gp/cart/view.html', 'Amazon.com Shopping Cart', 'Your Amazon Cart is empty')
        with_item = page(A + '/gp/cart/view.html', 'Amazon.com Shopping Cart', 'Subtotal (1 item): $12.99')
        self.assertEqual(gold_page_verdict(task, trace(with_item, empty), {})['verdict'], 'pass')
        self.assertEqual(gold_page_verdict(task, trace(empty), {})['verdict'], 'fail')


class AnswerGoldTests(unittest.TestCase):
    """Answer-based gold blocks still work for task sets that use them."""
    TASK = {'id': 't', 'goal': 'Find the Login & Security page and report its heading.',
            'gold': {'type': 'exact', 'answer': 'Login & Security', 'must_include': [['Login & Security']],
                     'final_url': {'must_match': ['/ap/cnep']}, 'no_personal_data': True}}

    def test_answer_checks(self):
        cnep = page(A + '/ap/cnep')
        self.assertEqual(gold_check_failures(self.TASK, trace(cnep, answer='Login & Security')), [])
        self.assertTrue(gold_check_failures(self.TASK, trace(cnep, answer='Amazon Change Name, E-mail, Password')))
        self.assertIn('the answer includes personal contact details',
                      gold_check_failures(self.TASK, trace(cnep, answer='Login & Security, +1 805 555 0100')))

    def test_model_pass_is_overruled(self):
        cnep = page(A + '/ap/cnep', 'Amazon Change Name, E-mail, Password', 'x')
        decision = {'verdict': 'pass', 'limitations': 'none', 'evidence': [{'source': 'step:1', 'quote': 'Amazon Change Name'}]}
        result = validated_verdict(self.TASK, trace(cnep, answer='Amazon Change Name'), cnep, decision)
        self.assertEqual(result['verdict'], 'fail')


if __name__ == '__main__':
    unittest.main()
