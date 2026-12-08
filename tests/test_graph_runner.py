"""Offline orchestration tests: no browser, account, API key or network calls."""
import contextlib
import io
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from browser_agent.agents import amazon_agent
from test_action_graph import observation, review
from test_browser_prompt import mock_ranker
from browser_agent.agents.browser_prompt import rank_actions


class BrowserTimeout(Exception):
    pass


class RunnerTests(unittest.TestCase):
    def simulate(self, actions, reviews, execute_effect=None, limit=None, enabled=True, observation_override=None,
                 ranking_error=None, popup_url=None, action_memory_enabled=False, outcome_matches=None, close_error=None):
        page = MagicMock()
        page.url = 'https://www.amazon.com/'
        page.is_closed.return_value = False
        page.close.side_effect = lambda: setattr(page.is_closed, 'return_value', True)
        page.locator.return_value.inner_text.return_value = 'Search for mugs'
        def evaluate(script):
            if script == amazon_agent.OBSERVE:
                return observation_override or observation()
            return {'form_state': [{'index': 0, 'value': ''}], 'scroll': {'x': 0, 'y': 0}}
        page.evaluate.side_effect = evaluate
        pw = MagicMock()
        browser_context = pw.chromium.launch_persistent_context.return_value
        browser_context.pages = [page]
        if close_error:
            browser_context.close.side_effect = close_error
        if popup_url:
            popup = MagicMock()
            popup.url = popup_url
            popup.is_closed.return_value = False
            popup.close.side_effect = lambda: setattr(popup.is_closed, 'return_value', True)
            popup.locator.return_value.inner_text.return_value = 'Content from the new tab'
            popup_observation = {'url':popup_url,'title':'New tab','text':'Content from the new tab',
                                 'controls':[{'index':0,'type':'a','label':'New tab link'}]}
            popup.evaluate.side_effect = lambda script: popup_observation if script == amazon_agent.OBSERVE else {'form_state':[],'scroll':{'x':0,'y':0}}
            callbacks=[]
            created=[]
            browser_context.on.side_effect = lambda event, callback: callbacks.append(callback)
            def create_popup(ms):
                if callbacks and not created:
                    callbacks[-1](popup)
                    created.append(True)
            page.wait_for_timeout.side_effect = create_popup
        manager = MagicMock()
        manager.__enter__.return_value = pw
        fake = types.ModuleType('playwright.sync_api')
        fake.sync_playwright = lambda: manager
        fake.TimeoutError = BrowserTimeout
        captured = []
        replies = iter(actions)
        def choose(task, obs, *args, **kwargs):
            captured.append({**obs, '_prompt_messages':kwargs['prompt_messages']})
            action = next(replies)
            if isinstance(action, BaseException):
                raise action
            action.setdefault('reason','This action advances the task based on the current page.')
            return action, json.dumps(action), {'total_tokens': 5}
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            stack.enter_context(patch.dict(sys.modules, {'playwright.sync_api': fake}))
            stack.enter_context(patch.object(amazon_agent, 'ROOT', Path(tmp)))
            stack.enter_context(patch.object(amazon_agent, 'load_env'))
            stack.enter_context(patch.object(amazon_agent.action_memory_client, 'health', return_value={'ok':True}))
            stack.enter_context(patch.object(amazon_agent.action_memory_client, 'put', return_value={'ok':True}))
            stack.enter_context(patch.object(amazon_agent.action_memory_client, 'history', return_value=[]))
            store=stack.enter_context(patch.object(amazon_agent.outcome_memory,'OutcomeStore')).return_value
            if callable(outcome_matches):
                store.failed_matches.side_effect=outcome_matches
            else:
                store.failed_matches.return_value=outcome_matches or []
            search = stack.enter_context(patch.object(amazon_agent.action_memory_client, 'search', return_value=[{'target':'Customer Service','after_summary':'Help page'}]))
            stack.enter_context(patch.object(amazon_agent.action_review, 'review', return_value={'step':1,'assessment':'uncertain','evidence':'unknown','what_went_wrong':'unknown','next_step':'observe','seconds':0,'usage':{},'raw_model_response':'{}'}))
            stack.enter_context(patch.object(amazon_agent, 'model_action', side_effect=choose))
            execute = stack.enter_context(patch.object(amazon_agent, 'execute_action', side_effect=execute_effect))
            critic = stack.enter_context(patch('browser_agent.agents.action_graph.model_action', side_effect=reviews))
            manual = stack.enter_context(patch('builtins.input', return_value='q'))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            result = amazon_agent.run('Find a mug', max_actions=limit or len(actions), graph_reflection=enabled, action_memory_enabled=action_memory_enabled)
            self.assertEqual(bool(search.call_count), action_memory_enabled)
            graph = json.loads(Path(result['action_graph_path']).read_text()) if enabled else None
            return result, graph, captured, execute.call_count, critic.call_count, manual.call_count

    def test_dead_driver_on_close_keeps_user_stop_and_writes_trace(self):
        # Ctrl+C also kills the Playwright driver, so context.close() then raises.
        # Regression: that error used to escape run(), hiding the stop and losing trace.json.
        driver_gone = Exception('BrowserContext.close: Connection closed while reading from the driver')
        result, _, _, _, _, _ = self.simulate([KeyboardInterrupt()], [], enabled=False, close_error=driver_gone)
        self.assertEqual(result['termination'], 'user_stopped')
        self.assertIn('Connection closed', result['cleanup_error'])
        self.assertTrue(Path(result['trace_path']).name == 'trace.json')

    def test_dead_driver_on_close_keeps_original_error(self):
        driver_gone = Exception('BrowserContext.close: Connection closed while reading from the driver')
        result, _, _, _, _, _ = self.simulate([RuntimeError('model request failed')], [], enabled=False, close_error=driver_gone)
        self.assertEqual(result['termination'], 'error')
        self.assertEqual(result['error'], 'model request failed')
        self.assertIn('Connection closed', result['cleanup_error'])

    def test_repeated_unchanged_scrolls_are_withheld_in_run(self):
        actions = [{'type':'scroll','direction':'down'}, {'type':'scroll','direction':'down'}, {'type':'done','answer':'none'}]
        result, _, captured, _, _, _ = self.simulate(actions, [], enabled=False)
        third = json.loads(captured[2]['_prompt_messages'][-1]['content'])
        self.assertNotIn('scroll', [a['type'] for a in third['possible_actions']['global']])
        self.assertEqual(third['scroll_stall']['consecutive_scrolls'], 2)
        self.assertEqual(result['termination'], 'agent_done')

    def test_slider_set_result_is_recorded_and_shown_next_turn(self):
        slider = {'url':'https://www.amazon.com/s?k=cable','title':'Results','text':'Price $0 - $2,900+',
                  'controls':[{'index':0,'type':'input','input_type':'range','label':'Minimum price'}],
                  'form_state':[],'scroll':{'x':0,'y':0}}
        detail = {'value_text':'$55','reached_target':True}
        actions = [{'type':'set','index':0,'value':'50.01'}, {'type':'done','answer':'set'}]
        result, _, captured, _, _, _ = self.simulate(actions, [], enabled=False, observation_override=slider,
                                                    execute_effect=lambda *args: detail)
        self.assertEqual(result['actions'][0]['execution_detail'], detail)
        second = json.loads(captured[1]['_prompt_messages'][-1]['content'])
        self.assertEqual(second['previous_action_result']['execution_detail'], detail)

    def test_feedback_reaches_actor_and_early_done_is_reviewed(self):
        actions = [{'type':'fill','index':0,'value':'mug'}, {'type':'done'},
                   {'type':'press','index':0,'key':'Enter'}, {'type':'done','answer':'Mug found'}]
        reviews = [(review(i, 'finish' if i == 4 else 'continue'), '{}', {'total_tokens':10}) for i in range(1,5)]
        result, graph, captured, executions, critiques, _ = self.simulate(actions, reviews)
        self.assertEqual(result['termination'], 'agent_done')
        self.assertEqual(result['decisions'], 4)
        self.assertEqual(result['action_ranking_calls'], 0)
        self.assertNotIn('ranking_attempts',captured[0]['_prompt_messages'][-1]['content'])
        self.assertEqual(result['browser_actions'], 2)
        self.assertIn('offered_actions', result['actions'][0])
        self.assertEqual(result['actions'][0]['decision_reason'], actions[0]['reason'])
        self.assertEqual(result['actions'][0]['offered_actions']['selection'],'all_unranked')
        self.assertEqual(executions, 2)
        self.assertEqual(critiques, 4)
        self.assertEqual(result['graph_reflection_usage']['total_tokens'], 40)
        self.assertEqual(captured[1]['graph_feedback']['reflection']['improvement'], 'Press Enter on the search input.')
        self.assertEqual(result['actions'][1]['execution'], 'done_rejected')
        self.assertEqual(len(graph['edges']), 4)
        messages = captured[1]['_prompt_messages']
        self.assertEqual([m['role'] for m in messages], ['system','user','assistant','user'])
        self.assertEqual(json.loads(messages[2]['content']), actions[0])
        self.assertIn('possible_actions', json.loads(messages[-1]['content']))
        # Memory off: no website knowledge in the prompt.
        self.assertNotIn('[GENERAL AMAZON NAVIGATION GUIDANCE]', messages[0]['content'])
        self.assertIn('On Amazon, setting the slider', messages[0]['content'])  # price-slider hint is in both modes
        self.assertNotIn('retry_reflection', messages[0]['content'])
        self.assertIsNone(result['navigation_guidance_sha256'])

    def test_recovery_records_failed_click_and_new_decision(self):
        actions = [{'type':'click','index':0}, {'type':'done','answer':'Blocked'}]
        result, graph, *_ = self.simulate(actions, [(review(1),'{}',{}),(review(2,'stop'),'{}',{})],
                                         execute_effect=[BrowserTimeout('outside viewport')])
        self.assertEqual(result['termination'], 'agent_done')
        self.assertEqual(result['browser_actions'], 0)
        self.assertEqual(graph['edges'][0]['execution'], 'failed')
        self.assertIn('outside viewport', graph['edges'][0]['error'])

    def test_repeated_recoverable_failures_continue_until_action_limit(self):
        actions = [{'type':'click','index':999}]*5
        result, graph, *_ = self.simulate(actions, [(review(i),'{}',{}) for i in range(1,6)],
                                         execute_effect=ValueError('Invalid control index.'))
        self.assertEqual(result['termination'], 'action_limit')
        self.assertEqual(result['decisions'], 5)

    def test_timeout_recovery_without_graph_passes_error_to_next_decision(self):
        actions = [{'type':'click','index':0}, {'type':'done','answer':'Could not find it'}]
        result, graph, captured, *_ = self.simulate(actions, [], enabled=False,
                                                    execute_effect=[BrowserTimeout('outside viewport')])
        self.assertEqual(result['termination'], 'agent_done')
        self.assertIsNone(graph)
        self.assertEqual(result['actions'][0]['execution'], 'failed')
        previous = json.loads(captured[1]['_prompt_messages'][-1]['content'])['previous_action_result']
        self.assertEqual(previous['execution'], 'failed')
        self.assertIn('outside viewport', previous['error'])
        self.assertEqual(captured[1]['action_progress_feedback']['assessment'], 'uncertain')
        self.assertIn('action_progress_review', result['actions'][0])
        self.assertEqual(result['action_progress_review_calls'], 1)

    def test_repeated_control_failure_warning_reaches_next_decision(self):
        actions=[{'type':'click','index':0},{'type':'click','index':0},{'type':'done','answer':'blocked'}]
        result, _, captured, *_=self.simulate(actions, [], enabled=False,
            execute_effect=[BrowserTimeout('outside viewport'),BrowserTimeout('outside viewport')])
        warning=json.loads(captured[2]['_prompt_messages'][-1]['content'])['repeated_control_failures']
        self.assertEqual(warning[0]['failure_count'],2)
        self.assertEqual(result['actions'][2]['observation']['repeated_control_failures'],warning)
        self.assertEqual(result['termination'],'agent_done')

    def test_repeated_failure_cooldown_prevents_reexecution(self):
        actions=[{'type':'click','index':0},{'type':'click','index':0},
                 {'type':'click','index':0},{'type':'done','answer':'blocked'}]
        result, _, captured, executions, *_=self.simulate(actions, [], enabled=False,
            execute_effect=[BrowserTimeout('outside viewport'),BrowserTimeout('outside viewport')])
        self.assertEqual(executions,2)
        self.assertEqual(result['actions'][2]['execution'],'failed')
        self.assertIn('not among the offered',result['actions'][2]['error'])
        prompt=json.loads(captured[2]['_prompt_messages'][-1]['content'])
        self.assertEqual(prompt['temporary_control_cooldowns'][0]['current_index'],0)
        self.assertNotIn('click',next(c for c in prompt['possible_actions']['controls'] if c['index']==0)['actions'])

    def test_blocked_action_stops_even_without_graph(self):
        actions = [{'type':'click','index':0}, {'type':'done'}]
        result, _, _, count, *_ = self.simulate(actions, [], enabled=False,
                                               execute_effect=amazon_agent.ActionBlocked('Blocked checkout'))
        self.assertEqual(result['termination'], 'error')
        self.assertEqual(result['decisions'], 1)
        self.assertEqual(count, 1)

    def test_step_limit_includes_rejected_done(self):
        actions = [{'type':'done'}]*2
        result, graph, *_ = self.simulate(actions, [(review(i),'{}',{}) for i in (1,2)])
        self.assertEqual(result['termination'], 'action_limit')
        self.assertEqual(len(graph['edges']), 2)

    def test_reflection_failure_stops_and_preserves_raw_response(self):
        error = ValueError('Model returned invalid JSON')
        error.raw_model_response = 'oops'
        result, graph, *_ = self.simulate([{'type':'done'}], [error])
        self.assertEqual(result['termination'], 'graph_reflection_error')
        self.assertEqual(graph['edges'][0]['raw_reflection_response'], 'oops')

    def test_decision_made_without_action_ranker(self):
        result, _, captured, *_ = self.simulate([{'type':'done'}], [], enabled=False)
        self.assertEqual(result['termination'],'agent_done')
        self.assertEqual(result['action_ranking_calls'],0)
        self.assertEqual(len(captured),1)

    def test_memory_on_supplies_similar_past_actions(self):
        result, _, captured, *_ = self.simulate([{'type':'done'}], [], enabled=False, action_memory_enabled=True)
        self.assertEqual(result['termination'],'agent_done')
        prompt=json.loads(captured[0]['_prompt_messages'][-1]['content'])
        self.assertEqual(prompt['similar_action_memories'][0]['target'],'Customer Service')

    def test_prior_failed_page_rejects_done_and_sends_reflection(self):
        match={'run_id':'old','goal':'Find a mug','verdict':'fail','reflection':'Inspect product details','similarity':1}
        result, _, captured, *_ = self.simulate([{'type':'done'},{'type':'click','index':0}], [], limit=2,
            enabled=False,action_memory_enabled=True,outcome_matches=[match])
        self.assertEqual(result['actions'][0]['execution'],'done_rejected')
        first_prompt=json.loads(captured[0]['_prompt_messages'][-1]['content'])
        self.assertIn('completion_guard_feedback',first_prompt)
        self.assertFalse(any(a['type']=='done' for a in first_prompt['possible_actions']['global']))
        prompt=json.loads(captured[1]['_prompt_messages'][-1]['content'])
        self.assertEqual(prompt['completion_guard_feedback']['previous_failures'][0]['reflection'],'Inspect product details')
        self.assertEqual(result['termination'],'action_limit')

    def test_failed_page_warning_clears_after_navigation_to_different_page(self):
        destination='https://www.amazon.com/gp/help/new-page'
        match={'run_id':'old','goal':'Find a mug','verdict':'fail','reflection':'Inspect details','similarity':1}
        def matches(**kwargs):
            return [] if kwargs['url']==destination else [match]
        result, _, captured, *_ = self.simulate(
            [{'type':'click','index':0},{'type':'done','answer':'Found details'}],[],
            enabled=False,action_memory_enabled=True,outcome_matches=matches,popup_url=destination)
        self.assertIn('completion_guard_feedback',captured[0])
        self.assertNotIn('completion_guard_feedback',captured[1])
        offered=json.loads(captured[1]['_prompt_messages'][-1]['content'])['possible_actions']
        self.assertTrue(any(a['type']=='done' for a in offered['global']))
        self.assertEqual(result['termination'],'agent_done')

    def test_memory_off_does_not_block_on_past_failures(self):
        result, _, captured, *_ = self.simulate([{'type':'done'}],[],enabled=False,
            outcome_matches=[{'run_id':'old','verdict':'fail'}])
        self.assertNotIn('completion_guard_feedback',captured[0])
        self.assertEqual(result['termination'],'agent_done')

    def test_new_tab_is_observed_by_actor_and_used_as_final_page(self):
        actions=[{'type':'click','index':0}, {'type':'done','answer':'New tab'}]
        result, graph, captured, *_ = self.simulate(actions, [], enabled=False,
            popup_url='https://www.amazon.com/gp/help/new-page?ref=private')
        self.assertEqual(result['termination'],'agent_done')
        self.assertEqual(captured[1]['text'],'Content from the new tab')
        self.assertEqual(result['final_page']['url'],'https://www.amazon.com/gp/help/new-page?ref=private')
        self.assertEqual(result['tab_events'][0]['step'],1)
        self.assertEqual(result['tab_events'][0]['to_path'],'/gp/help/new-page')
        self.assertEqual(result['tab_events'][0]['status'],'switched')

    def test_graph_records_new_tab_as_action_outcome(self):
        actions=[{'type':'click','index':0}, {'type':'done','answer':'New tab'}]
        result, graph, captured, *_ = self.simulate(actions,
            [(review(1),'{}',{}),(review(2,'finish'),'{}',{})],
            popup_url='https://www.amazon.com/gp/help/new-page')
        self.assertEqual(result['termination'],'agent_done')
        target=next(n for n in graph['nodes'] if n['id']==graph['edges'][0]['to'])
        self.assertEqual(target['title'],'New tab')

    def test_new_verification_tab_pauses_before_sending_to_model(self):
        actions=[{'type':'click','index':0}, {'type':'done'}]
        result, _, captured, _, _, pauses = self.simulate(actions, [], enabled=False,
            popup_url='https://www.amazon.com/ap/cvf?secret=hidden')
        self.assertEqual(result['termination'],'user_stopped')
        self.assertEqual(len(captured),1)
        self.assertEqual(pauses,1)
        self.assertIsNone(result['final_page'])
        self.assertNotIn('secret',json.dumps(result['tab_events']))

    def test_new_external_tab_stops_before_actor_observes_it(self):
        actions=[{'type':'click','index':0}, {'type':'done'}]
        result, _, captured, _, _, _ = self.simulate(actions, [], enabled=False,
            popup_url='https://example.com/not-allowed')
        self.assertEqual(result['termination'],'error')
        self.assertEqual(len(captured),1)
        self.assertEqual(result['tab_events'][0]['status'],'not_switched')

    def test_close_new_tab_returns_to_old_tab_and_preserves_choices(self):
        actions=[{'type':'click','index':0}, {'type':'close_tab','tab_id':'tab-1'}, {'type':'done'}]
        result, _, captured, _, _, _ = self.simulate(actions, [], enabled=False,
            popup_url='https://www.amazon.com/gp/help/new-page')
        self.assertEqual(result['termination'],'agent_done')
        self.assertEqual(captured[1]['active_tab'],'tab-1')
        self.assertEqual(captured[2]['active_tab'],'tab-0')
        self.assertEqual(captured[2]['text'],'Search for mugs')
        self.assertEqual(result['tab_events'][-1]['active_tab'],'tab-0')
        offered=result['actions'][1]['offered_actions']['global']
        self.assertIn({'type':'close_tab','tab_id':'tab-1'},offered)
        self.assertIn({'type':'switch_tab','tab_id':'tab-0'},offered)

    def test_close_old_tab_keeps_new_tab_active(self):
        actions=[{'type':'click','index':0}, {'type':'close_tab','tab_id':'tab-0'}, {'type':'done'}]
        result, _, captured, *_ = self.simulate(actions, [], enabled=False,
            popup_url='https://www.amazon.com/gp/help/new-page')
        self.assertEqual(result['termination'],'agent_done')
        self.assertEqual(captured[2]['active_tab'],'tab-1')
        self.assertEqual([t['id'] for t in captured[2]['tabs']],['tab-1'])

    def test_agent_can_switch_back_without_closing_new_tab(self):
        actions=[{'type':'click','index':0}, {'type':'switch_tab','tab_id':'tab-0'}, {'type':'done'}]
        result, _, captured, *_ = self.simulate(actions, [], enabled=False,
            popup_url='https://www.amazon.com/gp/help/new-page')
        self.assertEqual(result['termination'],'agent_done')
        self.assertEqual(captured[2]['active_tab'],'tab-0')
        self.assertEqual(len(captured[2]['tabs']),2)
        self.assertEqual(result['tab_events'][-1]['type'],'switch_tab')

    def test_graph_records_tab_closure_and_return_to_original_page(self):
        actions=[{'type':'click','index':0}, {'type':'close_tab','tab_id':'tab-1'}, {'type':'done'}]
        reviews=[(review(1),'{}',{}),(review(2),'{}',{}),(review(3,'finish'),'{}',{})]
        result, graph, captured, *_ = self.simulate(actions,reviews,
            popup_url='https://www.amazon.com/gp/help/new-page')
        self.assertEqual(result['termination'],'agent_done')
        edge=graph['edges'][1]
        self.assertEqual(edge['action']['type'],'close_tab')
        target=next(n for n in graph['nodes'] if n['id']==edge['to'])
        self.assertEqual(target['current_prompt_view']['page_summary']['active_tab'],'tab-0')
        self.assertEqual(captured[2]['active_tab'],'tab-0')

    def test_registry_prevents_closing_only_tab(self):
        page=MagicMock(); page.url='https://www.amazon.com/'; page.is_closed.return_value=False
        registry=amazon_agent.TabRegistry(page)
        with self.assertRaisesRegex(ValueError,'last open'):
            registry.act(page,{'type':'close_tab','tab_id':'tab-0'},1,{})
        page.close.assert_not_called()

    def test_blocked_action_cannot_be_overridden_by_reviewer(self):
        result, graph, _, count, *_ = self.simulate([{'type':'click','index':0}],
            [(review(),'{}',{})], execute_effect=amazon_agent.ActionBlocked('Blocked checkout'))
        self.assertEqual(result['termination'], 'error')
        self.assertEqual(graph['edges'][0]['execution'], 'rejected')
        self.assertEqual(count, 1)

    def test_baseline_does_not_call_graph_reviewer(self):
        result, graph, captured, _, critiques, _ = self.simulate([{'type':'done'}], [], enabled=False)
        self.assertEqual(result['termination'], 'agent_done')
        self.assertIsNone(graph)
        self.assertEqual(critiques, 0)
        self.assertNotIn('[GENERAL AMAZON NAVIGATION GUIDANCE]', captured[0]['_prompt_messages'][0]['content'])

    def test_memory_on_prompt_has_website_knowledge(self):
        result, _, captured, *_ = self.simulate([{'type':'done'}], [], enabled=False, action_memory_enabled=True)
        content = captured[0]['_prompt_messages'][0]['content']
        for text in ('[GENERAL AMAZON NAVIGATION GUIDANCE]', 'submit it', 'On Amazon, setting the slider', 'retry_reflection',
                     'previously_explored_pages', 'completion_guard_feedback'):
            self.assertIn(text, content)
        self.assertEqual(len(result['navigation_guidance_sha256']), 64)
        self.assertTrue(result['website_knowledge_in_prompt'])

    def test_verification_is_not_sent_to_models_or_graph(self):
        checkpoint = {'url':'https://www.amazon.com/ap/cvf', 'text':'verification required SECRET'}
        result, graph, captured, _, critiques, pauses = self.simulate([], [], limit=2, observation_override=checkpoint)
        self.assertEqual(result['termination'], 'user_stopped')
        self.assertEqual(captured, [])
        self.assertEqual(critiques, 0)
        self.assertEqual(pauses, 1)
        self.assertNotIn('SECRET', json.dumps(graph))

    def test_execution_guard_rejects_checkout_before_touching_browser(self):
        page = MagicMock()
        with self.assertRaises(amazon_agent.ActionBlocked):
            amazon_agent.execute_action(page, {'controls':[{'type':'button','label':'Proceed to checkout'}]},
                                        {'type':'click','index':0})
        page.evaluate_handle.assert_not_called()


if __name__ == '__main__':
    unittest.main()
