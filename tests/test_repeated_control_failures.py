import json
import unittest
from browser_agent.agents.browser_prompt import repeated_control_failures, build_browser_prompt, possible_actions, apply_control_cooldowns, validate_offered_action


def entry(step, index, label='Filters', execution='failed', url='https://www.amazon.com/s?k=cable', tab='tab-0'):
    controls=[{'index':i,'type':'a','label':'Other '+str(i)} for i in range(index)]
    controls.append({'index':index,'type':'a','label':label})
    return {'step':step,'observation':{'url':url,'active_tab':tab,'controls':controls},
            'action':{'type':'click','index':index},'execution':execution,'error':'outside viewport'}


class RepeatedControlFailureTests(unittest.TestCase):
    def setUp(self):
        self.obs={'url':'https://www.amazon.com/s?k=cable','active_tab':'tab-0','text':'Results',
                  'controls':[{'index':7,'type':'a','label':'Filters'}]}

    def test_warns_after_two_failures_even_if_index_changes(self):
        history=[entry(1,2),entry(3,4)]
        warning=repeated_control_failures(history,self.obs)
        self.assertEqual(warning[0]['failure_count'],2)
        self.assertEqual(warning[0]['failed_steps'],[1,3])
        self.assertEqual(warning[0]['current_index'],7)
        self.assertIn('outside viewport',warning[0]['last_error'])
        prompt=build_browser_prompt('filter', {**self.obs,'repeated_control_failures':warning}, [], system_prompt='actor')
        self.assertEqual(json.loads(prompt[-1]['content'])['repeated_control_failures'],warning)

    def test_does_not_warn_for_different_page_tab_or_ambiguous_label(self):
        self.assertEqual(repeated_control_failures([entry(1,2),entry(2,2,url='https://www.amazon.com/s?k=other')],self.obs),[])
        self.assertEqual(repeated_control_failures([entry(1,2),entry(2,2,tab='tab-1')],self.obs),[])
        ambiguous={**self.obs,'controls':self.obs['controls']+[{'index':8,'type':'a','label':'Filters'}]}
        self.assertEqual(repeated_control_failures([entry(1,2),entry(2,2)],ambiguous),[])

    def test_success_resets_previous_failure_count(self):
        history=[entry(1,2),entry(2,2),entry(3,2,execution='succeeded'),entry(4,2)]
        self.assertEqual(repeated_control_failures(history,self.obs),[])
        self.assertEqual(repeated_control_failures(history+[entry(5,2)],self.obs)[0]['failed_steps'],[4,5])

    def test_cooldown_removes_failing_action_but_keeps_alternatives(self):
        obs={**self.obs,'controls':self.obs['controls']+[{'index':8,'type':'a','label':'4 Stars & Up'}]}
        original=possible_actions(obs)
        filtered,warnings=apply_control_cooldowns([entry(1,2),entry(2,4)],obs,original)
        self.assertEqual(warnings[0]['failure_count'],2)
        self.assertEqual([c['index'] for c in filtered['controls']],[8])
        self.assertEqual([c['index'] for c in original['controls']],[7,8])
        with self.assertRaises(ValueError): validate_offered_action({'type':'click','index':7},filtered)
        validate_offered_action({'type':'click','index':8},filtered)

    def test_scrolling_does_not_reset_but_other_success_or_navigation_does(self):
        failed=[entry(1,2),entry(2,2)]
        scroll={'step':3,'action':{'type':'scroll','direction':'down'},'execution':'succeeded','observation':self.obs}
        self.assertEqual(len(apply_control_cooldowns(failed+[scroll],self.obs,possible_actions(self.obs))[1]),1)
        recovery=entry(4,0,label='4 Stars & Up',execution='succeeded')
        self.assertEqual(apply_control_cooldowns(failed+[recovery],self.obs,possible_actions(self.obs))[1],[])
        other_page={**self.obs,'url':'https://www.amazon.com/other'}
        self.assertEqual(apply_control_cooldowns(failed,other_page,possible_actions(other_page))[1],[])

    def test_cooldown_only_removes_failing_action_kind(self):
        input_control={'index':0,'type':'input','input_type':'search','label':'Search'}
        obs={'url':'https://www.amazon.com/','controls':[input_control]}
        history=[{'step':i,'observation':obs,'action':{'type':'click','index':0},'execution':'failed'} for i in (1,2)]
        filtered,_=apply_control_cooldowns(history,obs,possible_actions(obs))
        self.assertEqual(filtered['controls'][0]['actions'],['fill','press'])
