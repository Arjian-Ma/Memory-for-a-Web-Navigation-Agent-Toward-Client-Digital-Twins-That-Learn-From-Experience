import unittest

from browser_agent.agents.browser_prompt import apply_failed_page_guard, possible_actions, validate_offered_action


class FailedPageGuardTests(unittest.TestCase):
    def setUp(self):
        self.offered = possible_actions({'controls':[
            {'index':9,'type':'select','label':'Sort by','options':['Featured','Avg. Customer Review']},
            {'index':10,'type':'a','label':'4 Stars & Up'}]})
        self.matches = [{'failed_steps':[
            {'action':'fill','target':'Search'},
            {'action':'select','execution':'succeeded','target':'Sort by','selected_option':'Avg. Customer Review'},
            {'action':'done'}]}]

    def test_repeated_selection_is_rejected_but_alternatives_remain(self):
        offered, suppressed = apply_failed_page_guard(self.offered,self.matches)
        self.assertEqual(len(suppressed),1)
        with self.assertRaisesRegex(ValueError,'not currently offered'):
            validate_offered_action({'type':'select','index':9,'value':'Avg. Customer Review'},offered)
        validate_offered_action({'type':'select','index':9,'value':'Featured'},offered)
        validate_offered_action({'type':'click','index':10},offered)
        self.assertIn('Avg. Customer Review',self.offered['controls'][0]['options'])

    def test_different_destination_does_not_suppress_selection(self):
        offered, suppressed = apply_failed_page_guard(self.offered,[])
        self.assertEqual(suppressed,[])
        validate_offered_action({'type':'select','index':9,'value':'Avg. Customer Review'},offered)

    def test_does_not_blacklist_earlier_selection_or_ambiguous_control(self):
        self.matches[0]['failed_steps'].insert(-1,{'action':'click','execution':'succeeded','target':'Details'})
        offered, suppressed = apply_failed_page_guard(self.offered,self.matches)
        self.assertEqual(suppressed,[])
        self.matches[0]['failed_steps'].pop(-2)
        self.offered['controls'].append({**self.offered['controls'][0],'index':11})
        self.assertEqual(apply_failed_page_guard(self.offered,self.matches)[1],[])
