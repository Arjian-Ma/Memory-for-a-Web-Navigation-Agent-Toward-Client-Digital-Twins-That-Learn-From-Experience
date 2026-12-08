import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from browser_agent import run_amazon_batch as batch
from browser_agent.agents.browser_prompt import build_browser_prompt
from browser_agent.memory.simple_memory import load


class MemoryModeTests(unittest.TestCase):
    def setUp(self):
        self.server_memories=[]
        for target, attr, kwargs in [(batch.outcome_memory,'health',{'return_value':{'ok':True}}),
                                     (batch.outcome_memory,'OutcomeStore',{}),
                                     (batch.reflection_memory_client,'load',{'side_effect':lambda:list(self.server_memories)}),
                                     (batch.reflection_memory_client,'put',{'side_effect':lambda r:self.server_memories.append(r)})]:
            p=patch.object(target,attr,**kwargs);p.start();self.addCleanup(p.stop)
    def run_batch(self, mode, include_failure=False):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            taskset = root / 'tasks.json'
            tasks = [{'id':'goal-001','goal':'Find a ceramic mug','category':'research'},
                     {'id':'goal-002','goal':'Find a ceramic mug','category':'research'}]
            taskset.write_text(json.dumps({'tasks':tasks}))
            seed = root / 'seed.jsonl'
            seed_record = {'memory_id':'seed','task_id':'old','goal':'Find a ceramic mug',
                           'category':'research','reflection':'Check the mug capacity.',
                           'judge_verdict':'pass',
                           'reflection_model':'test','reflection_format':'evidence_strategy_v2',
                           'source_trace':'old-trace'}
            failure_record={**seed_record,'memory_id':'failed-seed','judge_verdict':'fail'}
            seed.write_text(json.dumps(seed_record)+'\n'+(json.dumps(failure_record)+'\n' if include_failure else ''))
            captured = []
            def run(goal, max_actions, profile, task_id, memories, retrieval_seconds, **kwargs):
                obs = {'text':'Mug page','controls':[], 'retrieved_memories':memories}
                prompt = build_browser_prompt(goal, obs, [], system_prompt='DecisionAgent')
                captured.append((memories, prompt))
                trace = root / (task_id + '.json')
                trace.write_text('{}')
                return {'termination':'agent_done','trace_path':str(trace),'browser_actions':1,
                        'decisions':2,'elapsed_seconds':1}
            def reflect(task, source, verdict, examples):
                record={**seed_record,'memory_id':'new-'+task['id'],'task_id':task['id'],'judge_verdict':verdict,
                        'source_trace':source,'reflection_seconds':0.1}
                self.server_memories.append(record)
                return record
            args = ['run_amazon_batch.py','--auto','--task-set',str(taskset),
                    '--start','1','--end','2','--memory-mode',mode]
            if mode == 'on': args += ['--seed-memory',str(seed)]
            with patch.object(batch,'ROOT',root), patch('sys.argv',args), \
                 patch.object(batch,'reset_cart',return_value=0), patch.object(batch,'run',side_effect=run), \
                 patch.object(batch,'judge',return_value={'verdict':'pass'}), \
                 patch.object(batch.reflection_memory_client,'generate',side_effect=reflect) as generator, \
                 patch.object(batch.simple_memory,'retrieve',wraps=batch.simple_memory.retrieve) as retrieval, \
                 contextlib.redirect_stdout(io.StringIO()):
                batch.main()
            summary_path = next((root/'runs').glob('batch-*/summary.json'))
            summary = json.loads(summary_path.read_text())
            records = load(Path(summary['memory_path'])) if mode == 'on' else []
            self.assertEqual(summary['status'], 'finished')
            self.assertEqual(summary['memory_mode'], mode)
            self.assertEqual(retrieval.call_count, 4 if mode == 'on' else 0)
            self.assertEqual(generator.call_count, 2 if mode == 'on' else 0)
            return captured, summary, records, json.loads(seed.read_text().splitlines()[0])

    def test_off_has_no_retrieval_or_cross_task_reflections(self):
        captured, summary, records, _ = self.run_batch('off')
        self.assertIsNone(summary['memory_path'])
        for memories, prompt in captured:
            self.assertEqual(memories, [])
            self.assertNotIn('[RANKED REFLECTIONS]', json.dumps(prompt))
        self.assertEqual([row['retrieved_memory_ids'] for row in summary['tasks']], [[],[]])

    def test_on_retrieves_seed_and_appends_new_reflections(self):
        captured, summary, records, seed = self.run_batch('on')
        self.assertEqual(captured[0][0][0]['memory_id'], 'seed')
        self.assertIn('[RANKED REFLECTIONS]', json.dumps(captured[0][1]))
        self.assertEqual(len(records), 3)
        self.assertEqual(records[0], seed)
        self.assertIn('new-goal-001', summary['tasks'][1]['retrieved_memory_ids'])

    def test_seed_file_rejected_when_memory_off(self):
        with patch('sys.argv',['run_amazon_batch.py','--memory-mode','off','--seed-memory','x']), \
             patch.object(batch, 'ROOT', Path(__file__).resolve().parent.parent), \
             contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit): batch.main()

    def test_memory_on_retrieves_pass_and_fail_groups(self):
        captured, _, records, _ = self.run_batch('on', include_failure=True)
        self.assertEqual({record['judge_verdict'] for record in captured[0][0]}, {'pass','fail'})
        self.assertEqual(len(records),4)


if __name__ == '__main__':
    unittest.main()
