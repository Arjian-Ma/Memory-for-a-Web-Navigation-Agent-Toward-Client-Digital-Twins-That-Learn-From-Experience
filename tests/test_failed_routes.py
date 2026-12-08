import json
import tempfile
import unittest
from pathlib import Path

from browser_agent.agents.browser_prompt import build_browser_prompt
from browser_agent.memory.simple_memory import failed_route, repeated_routes, task_failed_routes


def entry(step, url, action, label, execution='succeeded'):
    return {'step':step, 'observation':{'url':url, 'controls':[{'label':label}]},
            'action':{'type':action, 'index':0, 'value':'private input'}, 'execution':execution}


class FailedRouteTests(unittest.TestCase):
    def setUp(self):
        self.first=entry(1,'https://www.amazon.com/','click','Customer Service')
        self.second=entry(2,'https://www.amazon.com/hz/contact-us/foresight/hubgateway','fill','Search Amazon')
        self.result=entry(3,'https://www.amazon.com/s?k=private','click','a product')
        self.trace={'actions':[self.first,self.second,self.result]}

    def test_records_observed_route_without_query_or_judge_details(self):
        route=failed_route(self.trace,'fail')
        self.assertEqual(route['steps'][1]['next_page'],'product_search_results')
        self.assertNotIn('private',json.dumps(route))
        self.assertIsNone(failed_route(self.trace,'pass'))

    def test_repeated_prefix_is_advisory_and_reaches_prompt(self):
        route=failed_route(self.trace,'fail')
        warning=repeated_routes([self.first],[route])
        self.assertEqual(warning[0]['next_failed_action']['control'],'search amazon')
        self.assertIn('does not prove', warning[0]['note'])
        obs={'text':'service','controls':[], 'repeated_failed_routes':warning}
        prompt=build_browser_prompt('find help',obs,[],system_prompt='DecisionAgent')
        self.assertIn('repeated_failed_routes',prompt[-1]['content'])
        self.assertEqual(repeated_routes([], [route]),[])
        self.assertEqual(repeated_routes([self.first,self.second],[route]),[])

    def test_only_same_task_failures_and_legacy_trace_are_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'trace.json'; path.write_text(json.dumps(self.trace))
            task={'id':'one','goal':'find help'}
            base={'task_id':'one','goal':'find help','judge_verdict':'fail','source_trace':str(path)}
            self.assertEqual(len(task_failed_routes([base,{**base,'task_id':'other'},{**base,'judge_verdict':'pass'}],task)),1)

    def test_failed_action_is_not_treated_as_executed(self):
        bad={**self.first,'execution':'failed'}
        self.assertEqual(repeated_routes([bad],[failed_route(self.trace,'fail')]),[])
