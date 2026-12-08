import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from browser_agent.agents import amazon_agent
from browser_agent import run_amazon_batch as batch
from browser_agent.memory.simple_memory import load


class RetryTests(unittest.TestCase):
    def setUp(self):
        self.server_memories=[]
        for target, attr, kwargs in [(batch.outcome_memory,'health',{'return_value':{'ok':True}}),
                                     (batch.outcome_memory,'OutcomeStore',{}),
                                     (batch.reflection_memory_client,'load',{'side_effect':lambda:list(self.server_memories)})]:
            p=patch.object(target,attr,**kwargs);p.start();self.addCleanup(p.stop)
    def exercise(self, verdicts, *, memory=False, max_attempts=None, termination='agent_done', reflection_error=None):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            tasks=[{'id':'goal-043','goal':'Find invoice help','category':'customer_service'}]
            args=['--auto','--start','1','--end','1','--memory-mode','on' if memory else 'off']
            if max_attempts is not None: args += ['--max-attempts',str(max_attempts)]
            events=[]; captured=[]; verdict_iter=iter(verdicts)
            def run(goal,max_actions,profile,task_id,memories,retrieval_seconds,**kwargs):
                events.append('run');captured.append(memories)
                if memory and len(captured)>1:
                    self.assertEqual(kwargs['retry_reflection']['memory_id'],f'memory-{len(captured)-1}')
                else:
                    self.assertIsNone(kwargs.get('retry_reflection'))
                trace=root/f'trace-{len(captured)}.json';trace.write_text('{}')
                return {'termination':termination,'trace_path':str(trace),'browser_actions':2,'decisions':3,'elapsed_seconds':1}
            def judge(trace,task,profile):
                events.append('judge')
                return {'verdict':next(verdict_iter)}
            def reflect(task,source,verdict,examples):
                events.append('reflect')
                if reflection_error: raise ValueError('Reflection unavailable')
                record={'memory_id':f'memory-{len(captured)}','task_id':task['id'],'goal':task['goal'],
                        'category':task['category'],'reflection':'retry lesson','reflection_format':'evidence_strategy_v2',
                        'reflection_model':'test','source_trace':source,'reflection_seconds':1}
                self.server_memories.append(record)
                return record
            with patch.object(batch,'ROOT',root), patch.object(batch,'reset_cart',side_effect=lambda p: events.append('reset') or 0), \
                 patch.object(batch,'run',side_effect=run),patch.object(batch,'judge',side_effect=judge), \
                 patch.object(batch.reflection_memory_client,'generate',side_effect=reflect),contextlib.redirect_stdout(io.StringIO()):
                result=batch.main(args,tasks_override=tasks)
            memories=load(result['memory_path']) if memory else []
            return result,events,captured,memories

    def test_failure_retries_then_passes_without_cross_task_memory(self):
        result,events,captured,_=self.exercise(['fail','pass'])
        self.assertEqual(result['status'],'finished')
        self.assertEqual(events,['reset','run','judge','reset','run','judge'])
        self.assertEqual(captured,[[],[]])
        self.assertEqual(len(result['tasks']),1)
        attempts=result['tasks'][0]['attempts']
        self.assertEqual([a['evaluation'] for a in attempts],['fail','pass'])
        self.assertEqual(result['tasks'][0]['evaluation'],'pass')
        self.assertNotEqual(attempts[0]['trace_path'],attempts[1]['trace_path'])

    def test_reflection_after_each_judge_and_available_on_retry(self):
        result,events,captured,memories=self.exercise(['fail','pass'],memory=True)
        self.assertEqual(result['status'],'finished')
        self.assertEqual(events,['reset','run','judge','reflect','reset','run','judge','reflect'])
        self.assertEqual(captured[0],[])
        self.assertEqual(captured[1][0]['memory_id'],'memory-1')
        self.assertEqual([r['memory_id'] for r in memories],['memory-1','memory-2'])

    def test_unverified_result_is_fail_and_retried(self):
        result,events,_,_=self.exercise(['unknown','pass'],memory=True)
        self.assertEqual(result['status'],'finished')
        self.assertEqual(events,['reset','run','judge','reflect','reset','run','judge','reflect'])
        self.assertEqual(result['tasks'][0]['attempts'][0]['evaluation'],'fail')
        self.assertEqual(result['tasks'][0]['attempts'][0]['evidence_status'],'not_verified')

    def test_judge_execution_error_stops_instead_of_repeating(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);task={'id':'goal-043','goal':'Find invoice help','category':'customer_service'}
            result={'termination':'agent_done','trace_path':str(root/'trace.json')}
            judgment={'verdict':'fail','reason':'HTTP 401','judge_execution_error':'HTTP 401'}
            with patch.object(batch,'ROOT',root),patch.object(batch,'reset_cart',return_value=0), \
                 patch.object(batch,'run',return_value=result) as runner,patch.object(batch,'judge',return_value=judgment), \
                 patch.object(batch.reflection_memory_client,'generate') as reflect,contextlib.redirect_stdout(io.StringIO()):
                summary=batch.main(['--auto','--start','1','--end','1','--memory-mode','on'],tasks_override=[task])
            self.assertEqual(summary['status'],'judge_failed')
            self.assertEqual(runner.call_count,1)
            reflect.assert_not_called()

    def test_max_attempts_stops_on_failed_verdict(self):
        result,events,_,_=self.exercise(['fail','fail'],max_attempts=2)
        self.assertEqual(result['status'],'attempt_limit')
        self.assertEqual(events.count('run'),2)
        self.assertEqual(len(result['tasks'][0]['attempts']),2)

    def test_default_attempt_limit_is_twenty(self):
        result,events,_,_=self.exercise(['fail']*20)
        self.assertEqual(result['status'],'attempt_limit')
        self.assertEqual(result['max_attempts'],20)
        self.assertEqual(events.count('run'),20)
        self.assertEqual(len(result['tasks'][0]['attempts']),20)

    def test_execution_error_does_not_loop_or_judge(self):
        result,events,_,_=self.exercise([],memory=True,termination='action_ranking_error')
        self.assertEqual(result['status'],'action_ranking_failed')
        self.assertEqual(events,['reset','run'])

    def test_reflection_error_stops_before_retry(self):
        result,events,_,_=self.exercise(['fail'],memory=True,reflection_error=True)
        self.assertEqual(result['status'],'reflection_failed')
        self.assertEqual(events,['reset','run','judge','reflect'])

    def test_judge_verification_stop_does_not_generate_reflection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            task={'id':'goal-043','goal':'Find invoice help','category':'customer_service'}
            result={'termination':'agent_done','trace_path':str(root/'trace.json')}
            stopped={'verdict':'unknown','reason':'Judge verification stopped by user.'}
            with patch.object(batch,'ROOT',root),patch.object(batch,'reset_cart',return_value=0), \
                 patch.object(batch,'run',return_value=result),patch.object(batch,'judge',return_value=stopped), \
                 patch.object(batch.reflection_memory_client,'generate') as reflect,contextlib.redirect_stdout(io.StringIO()):
                summary=batch.main(['--auto','--start','1','--end','1','--memory-mode','on'],tasks_override=[task])
            self.assertEqual(summary['status'],'stopped_by_user')
            reflect.assert_not_called()

    def test_single_task_cli_uses_judged_workflow(self):
        argv=['amazon_agent.py','--benchmark-task','goal-043','--profile','test','--max-attempts','2','--memory-mode','on']
        with patch.object(sys,'argv',argv), patch('browser_agent.run_amazon_batch.main',return_value={'status':'finished'}) as main:
            amazon_agent.main()
        argv2=main.call_args.args[0]; task=main.call_args.kwargs['tasks_override'][0]
        self.assertEqual(task['id'],'goal-043')
        self.assertIn('--max-attempts',argv2)
        self.assertEqual(argv2[argv2.index('--reset-cart')+1],'cart')
        self.assertEqual(argv2[argv2.index('--memory-mode')+1],'on')


if __name__ == '__main__': unittest.main()
