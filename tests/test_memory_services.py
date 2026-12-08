import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from browser_agent.memory import action_memory_server
from browser_agent.agents import agent
from browser_agent.memory import outcome_memory_server
from browser_agent.memory import reflection
from browser_agent.memory import reflection_memory_client
from browser_agent.memory.action_memory_server import Store
from browser_agent.memory.outcome_memory import OutcomeStore
from browser_agent.memory.reflection_store import ReflectionStore


def post(handler_class,path,payload):
    obj=object.__new__(handler_class); data=json.dumps(payload).encode()
    obj.path=path; obj.headers={'Content-Type':'application/json','Content-Length':str(len(data))};obj.rfile=io.BytesIO(data)
    result=[];obj.respond=lambda status,body:result.append((status,body));obj.do_POST()
    return result[0]


class MemoryServiceTests(unittest.TestCase):
    def test_reflection_persistence_and_service_generation_binary_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); directory=root/'runs'/'run';directory.mkdir(parents=True)
            source=directory/'trace.json'; source.write_text(json.dumps({'task_id':'t','goal':'find help','actions':[]}))
            task={'id':'t','goal':'find help','category':'support'}
            memory={'memory_id':'m','task_id':'t','goal':'find help','reflection':'lesson',
                    'reflection_model':'test','reflection_format':'evidence_strategy_v2','judge_verdict':'fail'}
            store=ReflectionStore(root/'reflection.db'); h=action_memory_server.handler(Store(root/'actions.db'),store)
            with patch.object(agent,'ROOT',root), patch.object(reflection,'generate',return_value=memory) as gen:
                status,body=post(h,'/reflection/generate',{'task':task,'trace_path':str(source),'verdict':'fail','examples':[]})
            self.assertEqual(status,200);self.assertEqual(body['memory']['memory_id'],'m')
            self.assertEqual(gen.call_args.args[2],{'verdict':'fail'})
            self.assertEqual(ReflectionStore(root/'reflection.db').load(),[memory])
            status,_=post(h,'/reflection/generate',{'task':task,'trace_path':'/tmp/other.json','verdict':'fail'})
            self.assertEqual(status,400)

    def test_outcome_service_stores_unjudged_and_then_judged(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=OutcomeStore(Path(tmp)/'outcomes.db');h=outcome_memory_server.handler(store)
            data={'run_id':'r','profile':'p','task_id':'t','goal':'find invoice','url':'https://amazon.com/help','verdict':'unjudged'}
            self.assertEqual(post(h,'/outcome/save',data)[0],200)
            self.assertEqual(post(h,'/outcome/save',{**data,'verdict':'fail','reflection':'try help'})[0],200)
            status,body=post(h,'/outcome/failed-matches',{'profile':'p','task_id':'t','goal':'find invoice','url':'https://amazon.com/help'})
            self.assertEqual(status,200);self.assertEqual(body['matches'][0]['reflection'],'try help')
            missing={**data,'run_id':'missing','url':None}
            self.assertEqual(post(h,'/outcome/save',missing)[0],200)

    def test_reflection_client_omits_gold_task_fields(self):
        task={'id':'t','goal':'find','category':'help','gold_url':'SECRET'}
        with patch.object(reflection_memory_client,'request',return_value={'memory':{}}) as request:
            reflection_memory_client.generate(task,'/trace','fail',[])
        self.assertNotIn('gold_url',request.call_args.args[1]['task'])
