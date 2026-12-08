import json
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from browser_agent.memory import revision
from browser_agent import run_amazon_batch as batch
from browser_agent.memory.simple_memory import active_memories, retrieve


TEXT='Operational evidence:\n- Step 1 opened Help.\n\nInterpretation and reusable strategies:\n- Explore support.\n\nUse-case guidance:\n- Use when seeking a help article.'


class RevisionTests(unittest.TestCase):
    def test_requires_exact_schema_and_all_sections(self):
        self.assertEqual(revision.validate_revision({'revised_reflection':TEXT}),TEXT)
        for value in ({'revised_reflection':TEXT,'guidance':'x'}, {'revised_reflection':'bad'}, {'reflection':TEXT}):
            with self.assertRaises(ValueError): revision.validate_revision(value)

    def test_separate_call_only_includes_binary_feedback_and_saves_revision(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); source=root/'source.json'; later=root/'later.json'
            source.write_text(json.dumps({'task_id':'one','goal':'help','actions':[]})); later.write_text('{}')
            memory={'memory_id':'old','task_id':'one','goal':'help','category':'support',
                    'source_trace':str(source),'judge_verdict':'fail','judge_feedback_policy':'verdict_only_v1',
                    'reflection':'old reflection','reflection_model':'model','reflection_format':'evidence_strategy_v2'}
            task={'id':'two','goal':'help again','category':'support'}
            trace={'trace_path':str(later),'actions':[]}
            calls=[]
            def model(*args,**kwargs):
                calls.append(kwargs['prompt_messages'])
                return {'revised_reflection':TEXT},json.dumps({'revised_reflection':TEXT}),{'total_tokens':10}
            with patch.object(revision,'model_action',side_effect=model), patch.object(revision,'load_env'):
                result=revision.revise(memory,task,trace,'pass')
            self.assertEqual(result['supersedes_memory_id'],'old')
            self.assertEqual(result['source_trace'],str(source))
            self.assertEqual(result['revision_source_trace'],str(later))
            self.assertEqual(result['revision_usage']['total_tokens'],10)
            messages=json.dumps(calls)
            self.assertIn('[TARGET MEMORY\'S ORIGINAL TRAJECTORY]',messages)
            self.assertIn('[LATEST OBSERVED USE]',messages)
            self.assertNotIn('judge_reason',messages)
            self.assertTrue(Path(result['revision_diagnostics_path']).exists())
            self.assertEqual(active_memories([memory,result]),[result])
            self.assertEqual(retrieve([memory,result],'help')[0]['memory_id'],result['memory_id'])

    def test_disallows_unknown_provenance(self):
        with self.assertRaises(ValueError): revision.revise({'judge_feedback_policy':'legacy'}, {}, {}, 'fail')

    def test_retries_invalid_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/'source.json'; source.write_text('{}')
            memory={'memory_id':'old','task_id':'one','goal':'help','source_trace':str(source),'judge_verdict':'fail',
                    'judge_feedback_policy':'verdict_only_v1','reflection':'x'}
            task={'id':'two','goal':'help'}; trace={'trace_path':str(Path(tmp)/'trace.json'),'actions':[]}
            with patch.object(revision,'load_env'), patch.object(revision,'model_action',side_effect=[({'bad':1},'{}',{}),({'revised_reflection':TEXT},'valid',{})]) as model:
                result=revision.revise(memory,task,trace,'fail')
            self.assertEqual(model.call_count,2)
            self.assertEqual(len(json.loads(Path(result['revision_diagnostics_path']).read_text())['attempts']),2)

    def test_batch_does_not_call_revision_agent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); source=root/'old.json'; source.write_text('{}')
            seed=root/'seed.jsonl'
            old={'memory_id':'old','task_id':'one','goal':'help','category':'support','judge_verdict':'fail',
                 'judge_feedback_policy':'verdict_only_v1','reflection':'old','reflection_model':'model',
                 'reflection_format':'evidence_strategy_v2','source_trace':str(source)}
            seed.write_text(json.dumps(old)+'\n')
            tasks=root/'tasks.json'; tasks.write_text(json.dumps({'tasks':[{'id':'one','goal':'help','category':'support'}]}))
            trace=root/'trace.json'; trace.write_text('{}')
            result={'termination':'agent_done','trace_path':str(trace),'actions':[]}
            new={**old,'memory_id':'new','source_trace':str(trace),'reflection_seconds':0.1}
            revised={**old,'memory_id':'revised','supersedes_memory_id':'old','revision_diagnostics_path':'diagnostics',
                     'revision_seconds':0.1,'revision_usage':{}}
            argv=['--auto','--task-set',str(tasks),'--start','1','--end','1','--memory-mode','on','--seed-memory',str(seed),'--reset-cart','never']
            with patch.object(batch,'ROOT',root), patch.object(batch,'run',return_value=result), \
                 patch.object(batch,'judge',return_value={'verdict':'pass'}), \
                 patch.object(batch.outcome_memory,'health',return_value={'ok':True}), \
                 patch.object(batch.outcome_memory,'OutcomeStore'), \
                 patch.object(batch.reflection_memory_client,'load',return_value=[old]), \
                 patch.object(batch.reflection_memory_client,'put'), \
                 patch.object(batch.reflection_memory_client,'generate',return_value=new), \
                 patch.object(revision,'revise',return_value=revised) as call, \
                 contextlib.redirect_stdout(io.StringIO()):
                summary=batch.main(argv)
            call.assert_not_called()
            records=[json.loads(line) for line in Path(summary['memory_path']).read_text().splitlines()]
            self.assertEqual({r['memory_id'] for r in active_memories(records)},{'new','old'})
