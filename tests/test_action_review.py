import unittest
from unittest.mock import patch
from browser_agent.agents import action_review
from browser_agent.memory import reflection
class ActionReviewTests(unittest.TestCase):
    def test_reviews_transition_and_hides_typed_value(self):
        entry={'step':2,'action':{'type':'fill','index':0,'value':'secret'},'execution':'succeeded',
               'observation':{'text':'Before','controls':[{'label':'Search Amazon'}]}}
        after={'text':'Product results','controls':[]}
        output={'assessment':'further','purpose':'Search for help','evidence':'Product results appeared','what_went_wrong':'Product search','next_step':'Try Help'}
        with patch.object(action_review,'model_action',return_value=(output,'{}',{'total_tokens':12})) as call:
            review=action_review.review('Find a help article',entry,after)
        context=call.call_args.args[1]
        self.assertEqual(context['target'],'Search Amazon')
        self.assertNotIn('value',context['action'])
        self.assertEqual(review['assessment'],'further')
        self.assertEqual(review['usage']['total_tokens'],12)
        entry['action_progress_review']=review
        trajectory=reflection.trajectory({'goal':'Find a help article'}, {'actions':[entry]}, {'verdict':'fail'})
        self.assertEqual(trajectory['steps'][0]['action_progress_review']['assessment'],'further')
        self.assertNotIn('raw_model_response',trajectory['steps'][0]['action_progress_review'])

    def test_rejects_invalid_assessment(self):
        with patch.object(action_review,'model_action',return_value=({'assessment':'yes'},'{}',{})):
            with self.assertRaises(ValueError): action_review.review('goal',{'action':{},'observation':{}},None)
