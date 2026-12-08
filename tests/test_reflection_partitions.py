import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from browser_agent.agents.browser_prompt import build_browser_prompt
from browser_agent.memory.reflection import successful_route, observed_route, trajectory
from browser_agent.memory.reflection_store import ReflectionStore
from browser_agent.memory.simple_memory import retrieve, for_prompt


def memory(identifier,verdict,goal='Find invoice help'):
    return {'memory_id':identifier,'task_id':'task','goal':goal,'judge_verdict':verdict,
            'reflection':'Use customer service', 'reflection_model':'test','reflection_format':'evidence_strategy_v2'}


class ReflectionPartitionTests(unittest.TestCase):
    def test_independent_databases_and_both_retrievals(self):
        with tempfile.TemporaryDirectory() as tmp:
            s=Path(tmp)/'success.db';f=Path(tmp)/'failure.db';store=ReflectionStore(s,f)
            store.put(memory('success','pass'));store.put(memory('failure','fail'))
            self.assertEqual([x['memory_id'] for x in store.load('pass')],['success'])
            self.assertEqual([x['memory_id'] for x in store.load('fail')],['failure'])
            for path, expected in ((s,'success'),(f,'failure')):
                with sqlite3.connect(path) as db:
                    self.assertEqual([r[0] for r in db.execute('SELECT memory_id FROM memories')],[expected])
            matches=retrieve(store.load('pass'),'Find invoice help')+retrieve(store.load('fail'),'Find invoice help')
            self.assertEqual({x['judge_verdict'] for x in matches},{'pass','fail'})
            store.put(memory('success','fail'))
            self.assertEqual(store.load('pass'),[])
            self.assertEqual(len(store.load('fail')),2)

    def test_legacy_migration_does_not_repopulate_deleted_records_on_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);legacy=p/'old.db';s=p/'success.db';f=p/'failure.db'
            with sqlite3.connect(legacy) as db:
                db.execute('CREATE TABLE memories (memory_id TEXT PRIMARY KEY,data TEXT)')
                for r in (memory('pass','pass'),memory('fail','fail')):
                    db.execute('INSERT INTO memories VALUES (?,?)',(r['memory_id'],json.dumps(r)))
            store=ReflectionStore(s,f,legacy_path=legacy)
            self.assertEqual(len(store.load()),2)
            with sqlite3.connect(s) as db: db.execute('DELETE FROM memories')
            self.assertEqual(ReflectionStore(s,f,legacy_path=legacy).load('pass'),[])

    def test_success_route_is_observed_and_reaches_decision_prompt(self):
        task={'id':'task','goal':'Find invoice help','category':'customer_service'}
        trace={'actions':[{'step':1,'action':{'type':'click','index':0,'value':'secret'},'execution':'succeeded',
                           'observation':{'url':'https://amazon.com/','controls':[{'label':'Customer Service'}], 'text':'Help'}},
                          {'step':2,'action':{'type':'done'},'execution':'done',
                           'observation':{'url':'https://amazon.com/hz/contact-us/','controls':[],'text':'Help'}}]}
        evidence=trajectory(task,trace,{'verdict':'pass'});route=successful_route(evidence)
        self.assertEqual(route['steps'][0]['target'],'Customer Service')
        self.assertNotIn('secret',json.dumps(route))
        record={**memory('pass','pass'),'successful_route':route}
        obs={'text':'Help','controls':[],'retrieved_memories':[for_prompt(record)]}
        messages=build_browser_prompt(task['goal'],obs,[],system_prompt='DecisionAgent')
        self.assertIn('Customer Service',messages[1]['content'])
        self.assertIn('successful_route',messages[1]['content'])
        self.assertIsNone(successful_route({**evidence,'judge_verdict':'fail'}))

    def test_failure_route_in_decision_prompt_contains_selected_option(self):
        evidence={'judge_verdict':'fail','steps':[{'step':3,'action':'select','target':'Sort by',
                  'execution':'succeeded','selected_option':'Avg. Customer Review'}]}
        route=observed_route(evidence)
        record={**memory('failed','fail'),'failed_trajectory':route}
        obs={'text':'Search results','controls':[],'retrieved_memories':[for_prompt(record)]}
        prompt=build_browser_prompt('Find invoice help',obs,[],system_prompt='DecisionAgent')
        self.assertIn('failed_trajectory',prompt[1]['content'])
        self.assertIn('Avg. Customer Review',prompt[1]['content'])
