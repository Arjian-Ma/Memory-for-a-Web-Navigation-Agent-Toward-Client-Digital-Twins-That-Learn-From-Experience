"""Build resumable LM reflection memories from earlier batch summaries."""
import argparse,json,time
from pathlib import Path
from browser_agent.agents.agent import ROOT
from browser_agent.memory.simple_memory import load,append,retrieve,is_reflection_memory
from browser_agent.memory.reflection import generate

def main():
 p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--summary',type=Path,action='append',required=True);p.add_argument('--task-set',type=Path,default=ROOT/'tasks'/'amazon_goals_v2.json');p.add_argument('--examples-memory',type=Path,help='Optional JSONL memory used to retrieve similar reflection demonstrations');p.add_argument('--gold-verdicts',action='store_true',help='Judge each attempt against the task gold page (also covers attempts without a judge file) and stop at the first passing attempt of each task');a=p.parse_args()
 from browser_agent.evaluation.amazon_judge import gold_page_verdict
 examples=load(a.examples_memory) if a.examples_memory else []
 if any(not is_reflection_memory(x) for x in examples):p.error('Examples must contain model-generated reflection memories.')
 tasks={t['id']:t for t in json.loads(a.task_set.read_text())['tasks']}; existing={x['source_trace'] for x in load(a.output)};failed=[];created=0
 for summary in a.summary:
  task_rows=json.loads(summary.read_text())['tasks']
  passed_tasks=set()
  for row in (attempt for task_row in task_rows for attempt in (task_row.get('attempts') or [task_row])):
   source=row.get('trace_path'); task=tasks.get(row['id'])
   if not source or not task or (a.gold_verdicts and row['id'] in passed_tasks): continue
   if source in existing:
    continue
   try:
    trace=json.loads(Path(source).read_text());jp=row.get('judge_path'); judgment=json.loads(Path(jp).read_text()) if jp and Path(jp).exists() else None
    if a.gold_verdicts and task.get('gold_page'):
     judgment={'verdict':gold_page_verdict(task,trace,(judgment or {}).get('fresh_page') or {})['verdict'],'source':'gold_page'}
     if judgment['verdict']=='pass': passed_tasks.add(row['id'])
    similar=retrieve([r for r in examples if r.get('source_trace') != source],task['goal'],task.get('category',''))
    record=generate(task,trace,judgment,source,examples=similar);append(a.output,record);existing.add(source);created+=1
    print('REFLECTED',task['id'],'created',created,flush=True)
   except Exception as exc:
    print('FAILED',task['id'],type(exc).__name__,str(exc)[:300],flush=True);failed.append(task['id'])
 print('Created',created,'total saved',len(load(a.output)),'failed',failed,flush=True)
 if failed:raise SystemExit(1)
if __name__=='__main__':main()
