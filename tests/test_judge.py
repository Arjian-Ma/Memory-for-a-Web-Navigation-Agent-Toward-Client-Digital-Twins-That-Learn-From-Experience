import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from browser_agent.evaluation.amazon_judge import validated_verdict, binary_verdict, judge, page_identity

class JudgeValidationTests(unittest.TestCase):
    def setUp(self):
        self.citation = {'source':'fresh_page', 'quote':'Shopping Cart page'}
        self.pass_decision = {'verdict':'pass','reason':'Done','evidence':[self.citation],'limitations':'none'}
        self.fresh = {'title':'Shopping Cart page','text':'Shopping Cart page','url':'https://www.amazon.com/'}
        self.trace = {'actions':[]}

    def test_account_settings_is_not_help(self):
        trace={'actions':[{'observation':{'url':'https://www.amazon.com/ap/cnep'},'action':{'type':'done'}}]}
        self.assertEqual(validated_verdict({'id':'goal-041'},trace,self.fresh,self.pass_decision)['verdict'],'fail')

    def test_invoice_search_results_and_product_listing_are_not_help_articles(self):
        for url in ('https://www.amazon.com/s?k=where+can+i+find+my+invoices',
                    'https://www.amazon.com/gp/help/customer/display.html?help_keywords=find%20invoice&ref=hp_search_fshubgw',
                    'https://www.amazon.com/example-ebook/dp/B0F2SQJHGB/ref=x',
                    'https://www.amazon.com/gp/css/order-history?ref_=nav_orders_first'):
            with self.subTest(url=url):
                trace={'termination':'agent_done','actions':[],'answer':{'title':'invoice guide','url':url}}
                outcome=validated_verdict({'id':'goal-043'},trace,self.fresh,self.pass_decision)
                self.assertEqual(outcome['verdict'],'fail')
                self.assertEqual(outcome['evidence'][0]['quote'],url)

    def test_invoice_help_article_with_search_keyword_is_not_rejected_as_search_results(self):
        url='https://www.amazon.com/gp/help/customer/display.html?nodeId=GRPUHK7RCNVRBURD&help_keywords=invoice'
        trace={'termination':'agent_done','actions':[],'answer':{'title':'Print an Invoice','url':url}}
        fresh={**self.fresh,'url':url}
        self.assertEqual(validated_verdict({'id':'goal-043'},trace,fresh,self.pass_decision)['verdict'],'pass')

    def test_unverified_is_binary_fail_without_fabricating_evidence(self):
        result=binary_verdict({'verdict':'unknown','reason':'Page unavailable','evidence':[]})
        self.assertEqual(result['verdict'],'fail')
        self.assertEqual(result['evidence_status'],'not_verified')
        self.assertEqual(result['evidence'],[])
        self.assertIn('not proof',result['limitations'])

    def test_order_history_report_is_fail_even_without_safe_revisit(self):
        task={'id':'goal-043','goal':'Find invoice help','category':'customer_service'}
        url='https://www.amazon.com/gp/css/order-history?ref_=nav_orders_first'
        trace={'goal':task['goal'],'termination':'agent_done','answer':{'title':'Your Orders','url':url},
               'final_page':{'url':url},'actions':[]}
        with tempfile.TemporaryDirectory() as tmp,patch('browser_agent.evaluation.amazon_judge.load_env'):
            path=Path(tmp)/'trace.json';path.write_text(json.dumps(trace))
            result=judge(path,task)
            self.assertEqual(result['verdict'],'fail')
            self.assertIn('order-history page',result['reason'])
            self.assertEqual(json.loads(path.with_name('judge.json').read_text())['verdict'],'fail')

    def test_invoice_reference_does_not_reject_a_different_help_article(self):
        url='https://www.amazon.com/gp/help/customer/display.html?nodeId=OTHERHELP'
        trace={'termination':'agent_done','actions':[],'answer':{'title':'Invoice Help','url':url}}
        fresh={**self.fresh,'url':url}
        self.assertEqual(validated_verdict({'id':'goal-043'},trace,fresh,self.pass_decision)['verdict'],'pass')

    def test_invoice_failed_agent_does_not_become_a_pass(self):
        trace={'termination':'error','actions':[],'answer':{'url':'https://www.amazon.com/s?k=invoice'}}
        self.assertEqual(validated_verdict({'id':'goal-043'},trace,self.fresh,self.pass_decision)['verdict'],'unknown')

    def test_sort_is_not_rating_filter(self):
        trace={'actions':[{'execution':'succeeded','action':{'type':'select','value':'Avg. Customer Review'}}]}
        self.assertEqual(validated_verdict({'id':'goal-066'},trace,self.fresh,self.pass_decision)['verdict'],'fail')

    def test_price_task_does_not_inherit_old_rating_filter_rule(self):
        task={'id':'goal-066','goal':'Apply a price filter strictly above $50.'}
        trace={'actions':[{'execution':'succeeded','action':{'type':'select','value':'Avg. Customer Review'}}]}
        decision={'verdict':'fail','reason':'Price filter not applied.','evidence':[],'limitations':'none'}
        self.assertEqual(validated_verdict(task,trace,self.fresh,decision)['reason'],decision['reason'])

    def test_book_and_sign_are_not_a_mug(self):
        page={**self.fresh,'active_cart':'Shopping Cart\nThe Notebook by Nicholas Sparks\nDecorative quote sign\nQuantity is 1'}
        self.assertEqual(validated_verdict({'id':'goal-076','category':'cart_workflows'},self.trace,page,self.pass_decision)['verdict'],'unknown')

    def test_cart_cannot_be_passed_without_cart_capture(self):
        self.assertEqual(validated_verdict({'category':'cart_workflows'},self.trace,self.fresh,self.pass_decision)['verdict'],'unknown')

    def test_cart_requires_grounded_active_cart_citation(self):
        page={**self.fresh,'active_cart':'Shopping Cart\nBlue ceramic mug\nQuantity is 1'}
        self.assertEqual(validated_verdict({'category':'cart_workflows'},self.trace,page,self.pass_decision)['verdict'],'unknown')
        decision={**self.pass_decision,'evidence':[{'source':'active_cart','quote':'Blue ceramic mug'}]}
        self.assertEqual(validated_verdict({'category':'cart_workflows'},self.trace,page,decision)['verdict'],'pass')

    def test_unsupported_or_made_up_quote_is_unknown(self):
        d={**self.pass_decision,'evidence':[{'source':'fresh_page','quote':'A made-up quote'}]}
        self.assertEqual(validated_verdict({},self.trace,self.fresh,d)['verdict'],'unknown')

    def test_mixed_valid_and_invalid_citations_are_unknown(self):
        d={**self.pass_decision,'evidence':[self.citation, {'source':'fresh_page','quote':'Made up quote'}]}
        self.assertEqual(validated_verdict({},self.trace,self.fresh,d)['verdict'],'unknown')

    def test_equivalent_help_urls_repair_partial_url_citations(self):
        actual='https://www.amazon.com/gp/help/customer/display.html?ref_=example_GRPUHK7RCNVRBURD_suffix&nodeId=GRPUHK7RCNVRBURD&qid=123&sr=1'
        quote='https://www.amazon.com/gp/help/customer/display.html?ref_=example_GRPUHK7RCNVRBURD&qid=123&sr=1'
        trace={'termination':'agent_done','actions':[],'answer':{'title':'Print an Invoice','url':actual}}
        fresh={'title':'Print an Invoice','url':actual,'text':'Print an Invoice'}
        decision={'verdict':'pass','limitations':'none','evidence':[
            {'source':'fresh_page','quote':'Print an Invoice'}, {'source':'fresh_page','quote':quote},
            {'source':'agent_answer','quote':'Print an Invoice'},{'source':'agent_answer','quote':quote}]}
        result=validated_verdict({'id':'goal-043'},trace,fresh,decision)
        self.assertEqual(result['verdict'],'pass')
        self.assertEqual(len(result['evidence_adjustments']),2)
        self.assertEqual(result['evidence'][1]['quote'],actual)

    def test_article_identity_ignores_tracking_but_not_node_or_search(self):
        base='https://www.amazon.com/gp/help/customer/display.html?'
        self.assertEqual(page_identity(base+'nodeId=ABC123&ref_=first'),page_identity(base+'qid=456&nodeid=ABC123'))
        self.assertNotEqual(page_identity(base+'nodeId=ABC123'),page_identity(base+'nodeId=OTHER'))
        self.assertIsNone(page_identity(base+'help_keywords=invoice'))

    def test_cannot_repair_citation_when_reported_and_fresh_pages_differ(self):
        base='https://www.amazon.com/gp/help/customer/display.html?'
        answer=base+'nodeId=ABC123&ref_=long_value_here_suffix'
        trace={'termination':'agent_done','actions':[],'answer':{'title':'Article','url':answer}}
        fresh={'title':'Article','url':base+'nodeId=OTHER','text':'Article'}
        decision={'verdict':'pass','limitations':'none','evidence':[{'source':'fresh_page','quote':'Article'},
                   {'source':'agent_answer','quote':base+'nodeId=ABC123&ref_=long_value_here'}]}
        self.assertEqual(validated_verdict({'id':'goal-043'},trace,fresh,decision)['verdict'],'unknown')

    def test_different_article_citation_is_not_repaired(self):
        base='https://www.amazon.com/gp/help/customer/display.html?'
        actual=base+'nodeId=ABC123&ref_=long_value_here_suffix'
        trace={'termination':'agent_done','actions':[],'answer':{'title':'Article','url':actual}}
        fresh={'title':'Article','url':actual,'text':'Article'}
        decision={'verdict':'pass','limitations':'none','evidence':[{'source':'fresh_page','quote':'Article'},
                  {'source':'agent_answer','quote':base+'nodeId=OTHER'}]}
        self.assertEqual(validated_verdict({'id':'goal-043'},trace,fresh,decision)['verdict'],'unknown')

    def test_agent_answer_cannot_be_only_evidence(self):
        trace={'actions':[], 'answer':'Account settings'}
        d={**self.pass_decision,'evidence':[{'source':'agent_answer','quote':'Account settings'}]}
        self.assertEqual(validated_verdict({},trace,self.fresh,d)['verdict'],'unknown')

    def test_reported_limitations_block_pass(self):
        d={**self.pass_decision,'limitations':'Could not verify the item'}
        self.assertEqual(validated_verdict({},self.trace,self.fresh,d)['verdict'],'unknown')

    def test_judge_failure_preserved(self):
        d={**self.pass_decision,'verdict':'fail'}
        self.assertEqual(validated_verdict({},self.trace,self.fresh,d)['verdict'],'fail')

    def test_failed_agent_cannot_be_passed(self):
        trace={'termination':'error','actions':[]}
        self.assertEqual(validated_verdict({},trace,self.fresh,self.pass_decision)['verdict'],'unknown')

if __name__=='__main__': unittest.main()
