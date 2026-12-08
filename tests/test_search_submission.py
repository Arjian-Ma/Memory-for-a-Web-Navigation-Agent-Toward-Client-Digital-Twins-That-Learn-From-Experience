import json
import unittest
from browser_agent.agents.browser_prompt import pending_search_submission, recently_clicked_text_field, build_browser_prompt, possible_actions


class SearchSubmissionTests(unittest.TestCase):
    def setUp(self):
        self.prior={'url':'https://www.amazon.com/help','controls':[
            {'index':0,'type':'input','input_type':'text','label':'Search Amazon'},
            {'index':1,'type':'input','input_type':'text','label':'Search our help content'}]}
        self.history=[{'step':2,'action':{'type':'fill','index':1,'value':'invoice'},'execution':'succeeded','observation':self.prior}]
        self.current={'url':self.prior['url'],'text':'Help', 'controls':[
            {'index':0,'type':'input','input_type':'text','label':'Search Amazon'},
            {'index':4,'type':'input','input_type':'text','label':'Search our help content'}]}

    def test_reidentifies_same_search_field_without_exposing_value(self):
        hint=pending_search_submission(self.history,self.current)
        self.assertEqual(hint['suggested_action'],{'type':'press','index':4,'key':'Enter'})
        self.assertEqual(hint['field_label'],'Search our help content')
        self.assertNotIn('invoice',json.dumps(hint))
        prompt=build_browser_prompt('Find invoice',self.current,self.history,system_prompt='agent')
        self.assertEqual(json.loads(prompt[-1]['content'])['pending_search_submission'],hint)

    def test_no_hint_if_navigated_ambiguous_or_failed(self):
        self.assertIsNone(pending_search_submission(self.history,{**self.current,'url':'https://www.amazon.com/results'}))
        self.assertIsNone(pending_search_submission(self.history,{**self.current,'controls':self.current['controls']+[self.current['controls'][1]]}))
        self.assertIsNone(pending_search_submission([{**self.history[0],'execution':'failed'}],self.current))
        self.assertIsNone(pending_search_submission(self.history+[{'action':{'type':'press'}}],self.current))

    def test_click_hint_identifies_help_field_with_changed_index(self):
        clicked=[{**self.history[0],'action':{'type':'click','index':1}}]
        hint=recently_clicked_text_field(clicked,self.current)
        self.assertEqual(hint['field_label'],'Search our help content')
        self.assertEqual(hint['current_index'],4)
        prompt=build_browser_prompt('Find invoice',self.current,clicked,system_prompt='agent')
        self.assertEqual(json.loads(prompt[-1]['content'])['recently_clicked_text_field'],hint)

    def test_click_hint_is_suppressed_when_unsafe_to_identify(self):
        clicked=[{**self.history[0],'action':{'type':'click','index':1}}]
        self.assertIsNone(recently_clicked_text_field(clicked,{**self.current,'url':'https://www.amazon.com/results'}))
        self.assertIsNone(recently_clicked_text_field(clicked,{**self.current,'controls':self.current['controls']+[self.current['controls'][1]]}))
        self.assertIsNone(recently_clicked_text_field([{**clicked[0],'execution':'failed'}],self.current))
        self.assertIsNone(recently_clicked_text_field([{**clicked[0],'observation':{**self.prior,'active_tab':'tab-0'}}],{**self.current,'active_tab':'tab-1'}))
        self.assertIsNone(recently_clicked_text_field(self.history,self.current))

    def test_general_textarea_field_and_intervening_scroll(self):
        prior={'url':'https://www.amazon.com/form','controls':[{'index':0,'type':'textarea','input_type':'textarea','label':'Delivery instructions'}]}
        clicked={'step':1,'action':{'type':'click','index':0},'execution':'succeeded','observation':prior}
        current={'url':prior['url'],'text':'Form','controls':[{'index':5,'type':'textarea','input_type':'textarea','label':'Delivery instructions'}]}
        scroll={'step':2,'action':{'type':'scroll','direction':'down'},'execution':'succeeded','observation':prior}
        hint=recently_clicked_text_field([clicked,scroll],current)
        self.assertEqual(hint['field_label'],'Delivery instructions')
        self.assertEqual(hint['current_index'],5)
        self.assertIn('fill',possible_actions(current)['controls'][0]['actions'])
        self.assertNotIn('press',possible_actions(current)['controls'][0]['actions'])
        self.assertIsNone(recently_clicked_text_field([clicked,{**scroll,'observation':{**prior,'url':'https://www.amazon.com/other'}}],current))

    def test_hint_clears_after_intervening_non_scroll_action(self):
        clicked={**self.history[0],'action':{'type':'click','index':1}}
        other={'action':{'type':'click','index':0},'execution':'succeeded','observation':self.prior}
        self.assertEqual(recently_clicked_text_field([clicked,other],self.current)['field_label'],'Search Amazon')
