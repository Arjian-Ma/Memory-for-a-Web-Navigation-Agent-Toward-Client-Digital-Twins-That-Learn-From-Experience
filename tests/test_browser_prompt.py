import copy
import io
import json
import unittest
from unittest.mock import patch

from browser_agent.agents import agent
from browser_agent.agents.browser_prompt import build_browser_prompt, possible_actions, summarize_page, rank_actions


def mock_ranker(goal, context, history, timeout, **kwargs):
    candidates=context['candidate_actions']
    required=context['required_global_ids']
    others=[c['id'] for c in candidates if c['id'] not in required]
    ids=others[:context['number_to_select']-len(required)]+required
    return {'ranked_ids':ids}, json.dumps({'ranked_ids':ids}), {'total_tokens':10}


class BrowserPromptTests(unittest.TestCase):
    def setUp(self):
        self.search = {'url':'https://www.amazon.com/', 'title':'Home', 'text':'Search Amazon',
                       'controls':[{'index':7,'type':'input','input_type':'search','label':'Search Amazon'}]}
        self.results = {'url':'https://www.amazon.com/s?k=mug', 'title':'Mugs', 'text':'Blue mug\n12 oz\n$18',
                        'controls':[{'index':7,'type':'a','label':'Blue mug'}]}
        self.product = {'url':'https://www.amazon.com/dp/example', 'title':'Blue mug', 'text':'Blue mug\nAdd to Cart',
                        'controls':[{'index':9,'type':'button','label':'Add to Cart'}]}
        self.history = [
            {'step':1,'observation':self.search,'action':{'type':'fill','index':7,'value':'mug'},'execution':'succeeded'},
            {'step':2,'observation':self.results,'action':{'type':'click','index':7},'execution':'succeeded'}]

    def test_alternating_history_ends_with_current_page_and_current_indices(self):
        messages = build_browser_prompt('Find a mug', self.product, self.history, system_prompt='Actor')
        self.assertEqual([m['role'] for m in messages], ['system','user','assistant','user','assistant','user'])
        first, second, current = [json.loads(messages[i]['content']) for i in (1,3,5)]
        self.assertNotIn('possible_actions', first)
        self.assertNotIn('possible_actions', second)
        self.assertEqual(current['possible_actions']['controls'][0]['index'], 9)
        self.assertTrue(current['current_page'])
        self.assertEqual(json.loads(messages[2]['content']), self.history[0]['action'])

    def test_failed_action_status_and_rejected_done_are_preserved(self):
        self.history[0].update(execution='failed', error='Click timed out')
        self.history[1].update(execution='done_rejected', action={'type':'done'},
                               graph_reflection={'improvement':'Check the cart'})
        messages = build_browser_prompt('Find a mug', self.product, self.history, system_prompt='Actor')
        second = json.loads(messages[3]['content'])
        current = json.loads(messages[-1]['content'])
        self.assertEqual(second['previous_action_result']['error'], 'Click timed out')
        self.assertEqual(current['previous_action_result']['execution'], 'done_rejected')
        self.assertEqual(current['previous_action_result']['graph_reflection']['improvement'], 'Check the cart')

    def test_first_decision_and_memory_only_in_current_message(self):
        self.search['retrieved_memories'] = ['old memory']
        self.product['retrieved_memories'] = ['current memory']
        self.product['graph_feedback'] = {'step':2,'reflection':{'improvement':'Check cart'}}
        original = copy.deepcopy((self.product, self.history))
        messages = build_browser_prompt('Find a mug', self.product, self.history, system_prompt='Actor')
        self.assertNotIn('old memory', json.dumps(messages))
        self.assertIn('[RANKED REFLECTIONS]', messages[1]['content'])
        self.assertIn('[RANK 1 OF 1 REFLECTION]', messages[1]['content'])
        self.assertIn('current memory', messages[1]['content'])
        self.assertNotIn('current memory', messages[-1]['content'])
        self.assertEqual((self.product, self.history), original)
        first = build_browser_prompt('Find a mug', self.product, [], system_prompt='Actor')
        self.assertEqual([m['role'] for m in first], ['system','user','user'])
        self.assertNotIn('previous_action_result', json.loads(first[-1]['content']))

    def test_reflections_are_ranked_before_task_without_metadata(self):
        self.product['retrieved_memories'] = [
            {'reflection':'First lesson','score':3,'memory_id':'one'},
            {'reflection':'Second lesson','score':2,'memory_id':'two'}]
        messages = build_browser_prompt('Find a mug', self.product, self.history, system_prompt='Actor')
        ranked = messages[1]['content']
        self.assertLess(ranked.index('[RANK 1 OF 2 REFLECTION]'), ranked.index('[RANK 2 OF 2 REFLECTION]'))
        self.assertIn('First lesson', ranked)
        self.assertIn('Second lesson', ranked)
        self.assertNotIn('memory_id', ranked)
        self.assertEqual(json.loads(messages[2]['content'])['goal'], 'Find a mug')
        self.assertIn('Do not include private reasoning', messages[0]['content'])

    def test_summary_preserves_goal_related_evidence_with_explicit_omissions(self):
        obs = {'title':'Mug', 'text':'Heading\n'+'\n'.join('Unrelated navigation '+str(i) for i in range(100))+
               '\nMug capacity: 12 oz\nMaterial: ceramic\nEnd'}
        summary = summarize_page(obs, 'Find mug capacity and material', max_chars=250)
        self.assertIn('Mug capacity: 12 oz', summary['visible_text_excerpt'])
        self.assertIn('Material: ceramic', summary['visible_text_excerpt'])
        self.assertLessEqual(len(summary['visible_text_excerpt']), 250)
        self.assertTrue(summary['text_omitted'])
        self.assertEqual(summary['summary_method'], 'extractive')

    def test_old_page_excerpt_is_under_50_words_current_page_is_complete(self):
        old = {**self.search, 'text':' '.join('word'+str(i) for i in range(200))}
        current = {**self.product, 'text':' '.join('current'+str(i) for i in range(4000)),
                   'controls':[{'index':i,'type':'button','label':'Control '+str(i)} for i in range(250)]}
        history = [{'step':1,'observation':old,'action':{'type':'fill','index':7,'value':'mug'},'execution':'succeeded'}]
        offered,_,_=rank_actions(current,'Find a mug',mock_ranker)
        messages = build_browser_prompt('Find a mug',current,history,system_prompt='Actor',offered_actions=offered)
        past, now = json.loads(messages[1]['content']), json.loads(messages[-1]['content'])
        self.assertLess(len(past['page_summary']['visible_text_excerpt'].split()),50)
        self.assertTrue(past['page_summary']['text_omitted'])
        self.assertEqual(now['page_summary']['visible_text_excerpt'],current['text'])
        self.assertFalse(now['page_summary']['text_omitted'])
        offered=now['possible_actions']
        self.assertEqual(offered['offered_count'],20)
        self.assertEqual(len(offered['controls']),17)
        self.assertEqual(offered['omitted_count'],233)

    def test_llm_ranking_selects_targets_and_preserves_original_indices(self):
        from browser_agent.agents.browser_prompt import validate_offered_action
        controls=[{'index':i,'type':'button','label':'Unrelated '+str(i)} for i in range(40)]
        controls += [{'index':40,'type':'button','label':'Customer Service'},
                     {'index':41,'type':'input','input_type':'search','label':'Search our help content'},
                     {'index':42,'type':'button','label':'Invoice help'},
                     {'index':43,'type':'button','label':'Proceed to checkout'}]
        def ranker(goal,context,history,timeout,**kwargs):
            candidates=context['candidate_actions']; required=context['required_global_ids']
            priority=[c['id'] for c in candidates if c.get('index') in (40,41,42)]
            rest=[c['id'] for c in candidates if c['id'] not in priority+required]
            ids=(priority+rest)[:context['number_to_select']-len(required)]+required
            return {'ranked_ids':ids},json.dumps({'ranked_ids':ids}),{'total_tokens':7}
        selected,raw,usage=rank_actions({'controls':controls},'Find invoice help',ranker)
        ids={c['index'] for c in selected['controls']}
        self.assertTrue({40,41,42}.issubset(ids))
        self.assertNotIn(43,ids)
        self.assertEqual(selected['offered_count'],20)
        search=next(c for c in selected['controls'] if c['index']==41)
        self.assertTrue({'fill','press'}.issubset(set(search['actions'])))
        validate_offered_action({'type':'fill','index':41,'value':'invoice'},selected)
        with self.assertRaises(ValueError):validate_offered_action({'type':'click','index':43},selected)
        self.assertEqual(selected['selection'],'llm')
        self.assertEqual(usage['total_tokens'],7)

    def test_invalid_ranker_ids_fail_without_keyword_fallback(self):
        obs={'text':'Search','controls':[{'index':0,'type':'a','label':'Help'}]}
        def ranker(goal,context,history,timeout,**kwargs):
            return {'ranked_ids':['unknown']},'bad ranking',{'total_tokens':11}
        with self.assertRaises(ValueError) as caught: rank_actions(obs,'Find help',ranker)
        self.assertEqual(caught.exception.raw_model_response,'bad ranking')
        self.assertEqual(caught.exception.model_usage['total_tokens'],33)
        self.assertEqual(len(caught.exception.ranking_attempts),3)

    def test_global_actions_added_if_ranker_omits_them(self):
        obs={'controls':[{'index':i,'type':'a','label':str(i)} for i in range(25)]}
        def ranker(goal,context,history,timeout,**kwargs):
            return {'ranked_ids':[c['id'] for c in context['candidate_actions'][:20]]},'{}',{}
        offered,_,_=rank_actions(obs,'Find help',ranker)
        self.assertEqual(offered['offered_count'],20)
        self.assertEqual(len(offered['automatically_added_global_actions']),3)
        self.assertEqual(len(offered['ranked_actions']),17)
        self.assertEqual([x['type'] for x in offered['global']],['scroll','scroll','done'])

    def test_saved_short_ranking_is_accepted_and_global_actions_added(self):
        obs={'controls':[{'index':i,'type':'a','label':'Link '+str(i)} for i in range(150)]}
        ids=['a9','a10','a11','a12','a29','a135','a138','a142','a4','a18']
        def ranker(goal,context,history,timeout,**kwargs):
            return {'ranked_ids':ids},json.dumps({'ranked_ids':ids}),{'total_tokens':10}
        offered,_,_=rank_actions(obs,'Find invoice help',ranker)
        self.assertEqual([a['id'] for a in offered['ranked_actions']],ids)
        self.assertEqual(offered['offered_count'],13)
        self.assertEqual(len(offered['automatically_added_global_actions']),3)

    def test_invalid_response_is_retried_and_usage_accumulates(self):
        obs={'controls':[{'index':0,'type':'a','label':'Help'}]}
        calls=[]
        def ranker(goal,context,history,timeout,**kwargs):
            calls.append(dict(context))
            if len(calls)==1: return {'ranked_ids':['bogus']},'bad',{'total_tokens':10}
            return {'ranked_ids':['a0']},'good',{'total_tokens':12}
        offered,raw,usage=rank_actions(obs,'Find help',ranker)
        self.assertEqual(raw,'good')
        self.assertEqual(usage['total_tokens'],22)
        self.assertEqual([x['status'] for x in offered['ranking_attempts']],['invalid','succeeded'])
        self.assertIn('previous_ranking_error',calls[1])
        self.assertEqual(offered['ranked_actions'][0]['id'],'a0')

    def test_unknown_and_duplicate_ids_are_excluded_from_partial_ranking(self):
        obs={'controls':[{'index':0,'type':'a','label':'Help'}]}
        def ranker(goal,context,history,timeout,**kwargs):
            return {'ranked_ids':['a0','a0','fake']},'partial',{}
        offered,_,_=rank_actions(obs,'Find help',ranker)
        self.assertEqual([a['id'] for a in offered['ranked_actions']],['a0'])
        self.assertEqual(offered['ranking_attempts'][0]['ignored_ids'],['a0','fake'])

    def test_ranker_offers_tab_actions_with_stable_ids(self):
        from browser_agent.agents.browser_prompt import validate_offered_action
        obs={'text':'Help page','controls':[], 'active_tab':'tab-1', 'tabs':[
            {'id':'tab-0','active':False,'safe':True,'path':'/'},
            {'id':'tab-1','active':True,'safe':True,'path':'/help'}]}
        offered,_,_=rank_actions(obs,'Find help',mock_ranker)
        self.assertIn({'type':'switch_tab','tab_id':'tab-0'},offered['global'])
        self.assertIn({'type':'close_tab','tab_id':'tab-0'},offered['global'])
        self.assertIn({'type':'close_tab','tab_id':'tab-1'},offered['global'])
        validate_offered_action({'type':'close_tab','tab_id':'tab-1'},offered)
        with self.assertRaises(ValueError):
            validate_offered_action({'type':'switch_tab','tab_id':'tab-99'},offered)
        messages=build_browser_prompt('Find help',obs,[],system_prompt='Actor',offered_actions=offered)
        self.assertEqual(json.loads(messages[-1]['content'])['page_summary']['active_tab'],'tab-1')

    def test_latest_retry_reflection_reaches_ranker_and_actor(self):
        retry={'memory_id':'last','reflection':'Try Help search as an idea to test.'}
        obs={**self.product,'retry_reflection':retry}
        seen={}
        def ranker(goal,context,history,timeout,**kwargs):
            seen.update(context)
            self.assertIn('retry_reflection',kwargs['system_prompt'])
            return mock_ranker(goal,context,history,timeout,**kwargs)
        offered,_,_=rank_actions(obs,'Find a Help article',ranker)
        self.assertEqual(seen['retry_reflection'],retry)
        messages=build_browser_prompt('Find a Help article',obs,[],system_prompt='Actor',offered_actions=offered)
        self.assertEqual(json.loads(messages[-1]['content'])['retry_reflection'],retry)
        self.assertIn('try a different feasible approach',messages[0]['content'])

    def test_local_controls_without_explicit_indices_and_select_options(self):
        obs = {'page':'#product','text':'Mug','controls':[
            {'type':'a','label':'Shop'}, {'type':'select','label':'Size','options':['12 oz','16 oz']}]}
        actions = possible_actions(obs, site='local')
        self.assertEqual(actions['controls'][1], {'index':1,'label':'Size','control_type':'select',
                                                'actions':['select'],'options':['12 oz','16 oz']})
        self.assertEqual(actions['global'], [{'type':'done'}])

    def test_blocked_controls_do_not_renumber_other_actions(self):
        obs = {'controls':[{'index':0,'type':'button','label':'Buy now'},
                           {'index':1,'type':'input','input_type':'search','label':'Search'}]}
        controls = possible_actions(obs)['controls']
        self.assertEqual(len(controls), 1)
        self.assertEqual(controls[0]['index'], 1)
        self.assertEqual(controls[0]['allowed_keys'], ['Enter'])

    def test_bare_action_history_is_rejected_instead_of_inventing_old_pages(self):
        with self.assertRaises(ValueError):
            build_browser_prompt('Find a mug', self.product, [{'type':'click','index':0}], system_prompt='Actor')

    def test_exact_message_sequence_is_sent_to_provider_and_judge_default_is_unchanged(self):
        messages = build_browser_prompt('Find a mug', self.product, self.history, system_prompt='Actor')
        response = json.dumps({'choices':[{'message':{'content':'{"type":"done"}'}}], 'usage':{}}).encode()
        with patch.dict('os.environ', {'OPENAI_API_KEY':'offline-test', 'OPENAI_MODEL':'offline-test',
                                      'OPENAI_BASE_URL':'https://example.invalid/v1'}):
            with patch('browser_agent.agents.agent.urllib.request.urlopen', return_value=io.BytesIO(response)) as send:
                agent.model_action('Find a mug', self.product, [], 1, prompt_messages=messages)
                payload = json.loads(send.call_args.args[0].data)
                self.assertEqual(payload['messages'], messages)
            with patch('browser_agent.agents.agent.urllib.request.urlopen', return_value=io.BytesIO(response)) as send:
                agent.model_action('Judge a mug', {'evidence':'cart'}, [], 1, system_prompt='Judge')
                payload = json.loads(send.call_args.args[0].data)
                self.assertEqual(payload['messages'][0]['content'], 'Judge')
                self.assertEqual(json.loads(payload['messages'][1]['content'])['observation'], {'evidence':'cart'})


if __name__ == '__main__':
    unittest.main()
