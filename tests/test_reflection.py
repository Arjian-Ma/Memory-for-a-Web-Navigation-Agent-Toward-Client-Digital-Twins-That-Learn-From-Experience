import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from browser_agent.memory import reflection
TEXT = ('Operational evidence:\n'
        '- Step 1 executed a selection on the sort menu.\n\n'
        'Interpretation and reusable strategies:\n'
        '- The agent sorted instead of filtering. Select a rating filter next time.\n'
        '- The evidence does not show whether other filters were available.')


class ReflectionTests(unittest.TestCase):
    def setUp(self):
        self.task = {'id':'goal-066','goal':'Apply customer rating filter','category':'comparison_and_filters'}
        self.trace = {'termination':'agent_done','actions':[{'step':1,
            'action':{'type':'select','index':0,'reason':'Sort by rating'},'execution':'succeeded',
            'observation':{'url':'https://www.amazon.com/s?secret=x','title':'Search',
                           'text':'Sort by\nCustomer reviews','controls':[{'label':'Sort by'}]}}]}

    def test_single_reflection_field_and_metadata(self):
        with patch.object(reflection,'load_env'), patch.object(reflection,'model_action',
                return_value=({'reflection':TEXT},json.dumps({'reflection':TEXT}),{'total_tokens':10})), \
                patch.dict('os.environ',{'OPENAI_MODEL':'test'}):
            record = reflection.generate(self.task,self.trace,{'verdict':'fail','reason':'Sort is not filter'},'trace')
        self.assertEqual(record['reflection'], TEXT)
        self.assertEqual(record['judge_verdict'], 'fail')
        self.assertEqual(record['reflection_model'], 'test')
        self.assertEqual(record['reflection_format'], 'evidence_strategy_v2')
        self.assertEqual(record['reflection_usage']['total_tokens'], 10)
        self.assertNotIn('facts', record)
        self.assertNotIn('reflection_fields', record)

    def test_sort_selection_value_available_without_judge_reason(self):
        evidence=reflection.trajectory(self.task,self.trace,{'verdict':'fail','reason':'SECRET'})
        self.assertEqual(evidence['steps'][0]['selected_option'],'')
        trace={**self.trace,'actions':[{**self.trace['actions'][0],
               'action':{'type':'select','index':0,'value':'Avg. Customer Review'}}]}
        evidence=reflection.trajectory(self.task,trace,{'verdict':'fail','reason':'SECRET'})
        self.assertEqual(evidence['steps'][0]['selected_option'],'Avg. Customer Review')
        self.assertNotIn('SECRET',json.dumps(evidence))
        self.assertIn('Distinguish sorting from filtering',reflection.REFLECTION_PROMPT)

    def test_failed_reflection_sees_page_transitions_without_judge_reason(self):
        trace={'actions':[
            {'step':1,'action':{'type':'click','index':0},'execution':'succeeded',
             'observation':{'url':'https://www.amazon.com/','text':'Customer Service','controls':[{'label':'Customer Service'}]}},
            {'step':2,'action':{'type':'done'},'execution':'done',
             'observation':{'url':'https://www.amazon.com/s?k=invoice','title':'Results','text':'Product results','controls':[]}}],
            'final_page':{'url':'https://www.amazon.com/s?k=invoice','text':'Product results'}}
        evidence=reflection.trajectory(self.task,trace,{'verdict':'fail','reason':'SECRET GOLD'})
        transition=evidence['steps'][0]['next_observed_page']
        self.assertEqual(transition['page_type'],'product_search_results')
        self.assertEqual(transition['source'],'next_decision')
        self.assertEqual(evidence['steps'][1]['next_observed_page']['source'],'final_capture')
        self.assertNotIn('SECRET GOLD',json.dumps(evidence))
        self.assertNotIn('k=invoice',json.dumps(evidence))
        self.assertIn('going past a page',reflection.REFLECTION_PROMPT)
        self.assertIn('stopping before opening',reflection.REFLECTION_PROMPT)

    def test_invalid_schema_or_sections_rejected_with_raw_response(self):
        invalid = [None, {'facts':[]}, {'reflection':''},
                   {'reflection':42}, {'reflection':'Everything went well.'},
                   {'reflection':'Operational evidence:\n- A\n\nInterpretation and reusable strategies:\nNo bullet'},
                   {'reflection':TEXT+'x'*16001}]
        for response in invalid:
            with self.subTest(response=str(response)[:70]), patch.object(reflection,'load_env'), \
                    patch.object(reflection,'model_action',return_value=(response,'RAW',{})):
                with self.assertRaises(ValueError) as caught:
                    reflection.generate(self.task,self.trace,{'verdict':'fail'},'trace')
                self.assertEqual(caught.exception.raw_model_response, 'RAW')

    def test_extra_fields_are_ignored_and_only_reflection_is_stored(self):
        response={'reflection':TEXT,'unexpected':'ignore this field'}
        with patch.object(reflection,'load_env'),patch.object(reflection,'model_action',return_value=(response,'raw',{'total_tokens':4})):
            record=reflection.generate(self.task,self.trace,{'verdict':'fail'},'trace')
        self.assertEqual(record['reflection'],TEXT)
        self.assertNotIn('unexpected',record)
        self.assertEqual(record['reflection_attempt_count'],1)

    def test_invalid_response_retries_and_saves_raw_diagnostics(self):
        invalid=({'wrong':'shape'},'{"wrong":"shape"}',{'total_tokens':4})
        valid=({'reflection':TEXT},json.dumps({'reflection':TEXT}),{'total_tokens':7})
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/'trace.json';source.write_text('{}')
            with patch.object(reflection,'load_env'),patch.object(reflection,'model_action',side_effect=[invalid,valid]) as model:
                record=reflection.generate(self.task,self.trace,{'verdict':'fail','reason':'SECRET GOLD'},str(source))
            diag=json.loads(Path(record['reflection_diagnostics_path']).read_text())
            self.assertEqual([a['status'] for a in diag['attempts']],['invalid','succeeded'])
            self.assertEqual(diag['attempts'][0]['raw_model_response'],invalid[1])
            self.assertEqual(record['reflection_usage']['total_tokens'],11)
            self.assertEqual(record['reflection_attempt_count'],2)
            retry_messages=model.call_args.kwargs['prompt_messages']
            self.assertIn('previous response did not meet',retry_messages[-1]['content'])
            self.assertNotIn('SECRET GOLD',json.dumps(retry_messages))

    def test_invalid_json_exception_is_retried_and_usage_preserved(self):
        error=ValueError('Model returned invalid JSON')
        error.raw_model_response='not json'
        error.model_usage={'total_tokens':5}
        with patch.object(reflection,'load_env'),patch.object(reflection,'model_action',
                side_effect=[error,({'reflection':TEXT},'valid',{'total_tokens':6})]):
            record=reflection.generate(self.task,self.trace,{'verdict':'fail'},'trace')
        self.assertEqual(record['reflection_attempt_count'],2)
        self.assertEqual(record['reflection_usage']['total_tokens'],11)

    def test_all_failed_attempts_are_saved(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/'trace.json';source.write_text('{}')
            with patch.object(reflection,'load_env'),patch.object(reflection,'model_action',return_value=({'bad':'shape'},'RAW',{})):
                with self.assertRaises(ValueError) as caught:
                    reflection.generate(self.task,self.trace,{'verdict':'fail'},str(source))
            self.assertEqual(len(caught.exception.reflection_attempts),3)
            self.assertEqual(len(json.loads(Path(caught.exception.reflection_diagnostics_path).read_text())['attempts']),3)

    def test_reflection_diagnostics_preserve_earlier_invocations(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/'trace.json';source.write_text('{}')
            with patch.object(reflection,'load_env'),patch.object(reflection,'model_action',return_value=({'reflection':TEXT},'raw',{})):
                first=reflection.generate(self.task,self.trace,{'verdict':'fail'},str(source))
                second=reflection.generate(self.task,self.trace,{'verdict':'fail'},str(source))
            self.assertNotEqual(first['reflection_diagnostics_path'],second['reflection_diagnostics_path'])
            self.assertTrue(Path(first['reflection_diagnostics_path']).is_file())
            self.assertTrue(Path(second['reflection_diagnostics_path']).is_file())

    def test_demonstrations_are_separate_and_current_trace_is_excluded(self):
        examples = [{'memory_id':'self','source_trace':'trace','reflection':'Do not copy current attempt','judge_feedback_policy':'verdict_only_v1'},
                    {'memory_id':'other','source_trace':'older-trace','reflection':TEXT,'judge_feedback_policy':'verdict_only_v1'},
                    {'memory_id':'legacy','source_trace':'old','reflection':'GOLD ANSWER FROM OLD JUDGE'}]
        with patch.object(reflection,'load_env'), patch.object(reflection,'model_action',
                return_value=({'reflection':TEXT},'{}',{})) as model:
            record = reflection.generate(self.task,self.trace,{'verdict':'fail'},'trace',examples=examples)
        messages = model.call_args.kwargs['prompt_messages']
        content = messages[1]['content']
        self.assertEqual(record['demonstration_memory_ids'], ['other'])
        self.assertNotIn('Do not copy current attempt', content)
        self.assertNotIn('GOLD ANSWER FROM OLD JUDGE', content)
        self.assertLess(content.index('[DEMONSTRATION 1]'), content.index('[CURRENT TASK, TRAJECTORY, AND OUTCOME]'))
        self.assertIn('not evidence about this attempt', messages[0]['content'])
        current = json.loads(content.split('[CURRENT TASK, TRAJECTORY, AND OUTCOME]\n')[1])
        self.assertEqual(current['task']['goal'], self.task['goal'])
        self.assertEqual(current['completed_trajectory']['steps'][0]['execution'], 'succeeded')
        self.assertIn('Customer reviews', current['completed_trajectory']['steps'][0]['observed_page_excerpt'])

    def test_reflection_sees_only_verdict_not_judge_details_or_gold_target(self):
        task = {**self.task,'goal':'Report dishwasher safety, or state not specified.',
                'reference_target':{'url':'https://example.com/GOLD-TARGET','title':'SECRET GOLD ANSWER'}}
        judgment = {'verdict':'fail','reason':'SECRET JUDGE REASON',
                    'limitations':'SECRET LIMITATION','evidence_status':'SECRET STATUS',
                    'reference_target':'SECRET JUDGE TARGET',
                    'evidence':[{'source':'fresh_page','quote':'SECRET EVIDENCE'}]}
        messages = reflection.build_reflection_prompt(task,reflection.trajectory(task,self.trace,judgment))
        self.assertNotIn('[DEMONSTRATION 1]', messages[1]['content'])
        self.assertIn('Report dishwasher safety, or state not specified.',messages[1]['content'])
        self.assertNotIn('SECRET',json.dumps(messages))
        self.assertNotIn('GOLD-TARGET',json.dumps(messages))
        current=json.loads(messages[1]['content'].split('[CURRENT TASK, TRAJECTORY, AND OUTCOME]\n')[1])
        evidence=current['completed_trajectory']
        self.assertEqual(evidence['judge_verdict'],'fail')
        self.assertFalse(any(key in evidence for key in ('judge_reason','judge_evidence','judge_limitations','judge_evidence_status')))
        self.assertIn('verdict is provisional',messages[0]['content'])
        self.assertIn('explicitly permitted fallback',messages[0]['content'])

    def test_missing_or_nonbinary_verdict_never_calls_reflector(self):
        with patch.object(reflection,'load_env'),patch.object(reflection,'model_action') as model:
            for judgment in (None,{}, {'verdict':'unknown'}):
                with self.assertRaisesRegex(ValueError,'binary judge verdict'):
                    reflection.generate(self.task,self.trace,judgment,'trace')
            model.assert_not_called()

    def test_exploration_evidence_distinguishes_observed_and_offered_controls(self):
        trace={'termination':'agent_done','actions':[{'step':1,
            'action':{'type':'click','index':0},'execution':'succeeded',
            'observation':{'url':'https://www.amazon.com/help','title':'Customer Service',
                'text':'Customer Service', 'controls':[
                    {'index':0,'type':'a','label':'Your Orders'},
                    {'index':1,'type':'input','label':'Search Amazon'}]},
            'offered_actions':{'controls':[{'index':0,'label':'Your Orders'}]}}]}
        evidence=reflection.trajectory(self.task,trace,{'verdict':'fail','reason':'SECRET JUDGE DETAIL'})
        controls=evidence['steps'][0]['available_control_evidence']['controls']
        by_label={item['label']:item for item in controls}
        self.assertFalse(by_label['Search Amazon']['offered'])
        self.assertTrue(by_label['Your Orders']['offered'])
        self.assertNotIn('SECRET JUDGE DETAIL',json.dumps(evidence))
        self.assertIn('concrete, different next exploration steps',reflection.REFLECTION_PROMPT)
        self.assertIn('requested outcome and page type',reflection.REFLECTION_PROMPT)

    def test_missing_offered_actions_stay_unknown(self):
        controls=reflection.control_evidence(self.task,self.trace['actions'][0])['controls']
        self.assertIsNone(controls[0]['offered'])

    def test_reflection_prompt_requests_unproven_alternatives_as_hypotheses(self):
        self.assertIn('You do not need proof',reflection.REFLECTION_PROMPT)
        self.assertIn('label it as an idea to test',reflection.REFLECTION_PROMPT)
        self.assertIn('second distinct exploration',reflection.REFLECTION_PROMPT)

    def test_product_search_is_distinguished_from_help_and_reported_url_is_not_missing(self):
        trace={'termination':'agent_done','answer':{'title':'search results',
                'url':'https://www.amazon.com/s?k=invoice'},'actions':[
            {'step':1,'action':{'type':'fill','index':0,'value':'invoice'},'execution':'succeeded',
             'observation':{'url':'https://www.amazon.com/','controls':[
                 {'index':0,'type':'input','label':'Search Amazon'}]}},
            {'step':2,'action':{'type':'done'},'execution':'done',
             'observation':{'url':'https://www.amazon.com/s?k=invoice','controls':[]}}]}
        judgment={'verdict':'fail','reason':'SECRET JUDGE REASON','reference_target':'SECRET GOLD'}
        evidence=reflection.trajectory(self.task,trace,judgment)
        self.assertEqual(evidence['steps'][1]['observed_page_type'],'product_search_results')
        self.assertTrue(evidence['reported_answer_metadata']['url_provided'])
        self.assertEqual(evidence['reported_answer_metadata']['reported_url_page_type'],'product_search_results')
        self.assertNotIn('SECRET',json.dumps(evidence))
        self.assertNotIn('https://www.amazon.com/s?k=invoice',json.dumps(evidence))
        self.assertIn('distinguish the main product-catalog search',reflection.REFLECTION_PROMPT)

    def test_page_type_distinguishes_observed_help_and_ebook(self):
        self.assertEqual(reflection.observed_page_type('https://www.amazon.com/gp/help/customer/display.html?nodeId=X'),'help_page')
        self.assertEqual(reflection.observed_page_type('https://www.amazon.com/book/dp/B0123'),'product_listing')
        self.assertEqual(reflection.observed_page_type('https://example.com/s'),'unclassified')

    def test_sensitive_account_observation_is_not_copied(self):
        task = {'category':'address_navigation'}
        trace = {'actions':[{'action':{'type':'click','index':0,'reason':'Jane Doe 123 Main Street'},
                  'observation':{'url':'https://www.amazon.com/a/addresses?token=secret',
                      'title':'Jane Doe','text':'Jane Doe 123 Main Street',
                      'controls':[{'label':'Jane Doe 123 Main Street'}]}}],
                 'final_page':{'text':'Jane Doe 123 Main Street'},'answer':'Jane Doe'}
        evidence = reflection.trajectory(task,trace,{'reason':'Jane Doe',
                               'evidence':[{'source':'fresh_page','quote':'Jane Doe'}]})
        self.assertNotIn('Jane Doe',str(evidence))
        self.assertNotIn('secret',str(evidence))


if __name__ == '__main__':
    unittest.main()
