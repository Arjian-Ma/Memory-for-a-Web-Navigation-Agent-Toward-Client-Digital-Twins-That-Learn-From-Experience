import tempfile
import unittest
from pathlib import Path
from browser_agent.memory.simple_memory import retrieve, append, load, is_reflection_memory, for_prompt

class MemoryTests(unittest.TestCase):
 def test_retrieval_prioritizes_related_task(self):
  records=[{'memory_id':'a','goal':'Find ceramic mug and inspect cart','category':'cart','facts':['click on add to cart']}, {'memory_id':'b','goal':'Find language settings','category':'settings','facts':['click on page control']}]
  self.assertEqual(retrieve(records,'Add a ceramic mug to cart','cart')[0]['memory_id'],'a')
 def test_unrelated_query_returns_no_memory(self):
  self.assertEqual(retrieve([{'memory_id':'a','goal':'mug','category':'cart','facts':[]}],'volcano','geology'),[])
 def test_persistence(self):
  with tempfile.TemporaryDirectory() as tmp:
   path=Path(tmp)/'memory.jsonl';append(path,{'memory_id':'1'});self.assertEqual(load(path),[{'memory_id':'1'}])
 def test_retrieval_searches_new_reflection_text(self):
  records=[{'memory_id':'a','goal':'Browse products','category':'research',
            'reflection':'Operational evidence:\n- Click timed out outside viewport.\n\nInterpretation and reusable strategies:\n- Scroll to the target.'},
           {'memory_id':'b','goal':'Browse products','category':'research','facts':['Read price']}]
  matches=retrieve(records,'viewport timeout')
  self.assertEqual([r['memory_id'] for r in matches],['a'])
 def test_both_schemas_accepted_and_new_record_can_be_passed_to_actor(self):
  base={'memory_id':'a','task_id':'goal-001','goal':'Find a mug','reflection_model':'model',
        'reflection':'Operational evidence:\n- Found a mug.\n\nInterpretation and reusable strategies:\n- Check capacity.'}
  new={**base,'reflection_format':'evidence_strategy_v2'}
  old={**base,'reflection_fields':{'what_worked':'Found a mug'},'facts':['Found mug']}
  self.assertTrue(is_reflection_memory(new))
  self.assertTrue(is_reflection_memory(old))
  self.assertFalse(is_reflection_memory({'memory_id':'template','reflection':'Generic advice'}))
  self.assertNotIn('facts',for_prompt(new))
  self.assertEqual(for_prompt(old)['facts'],['Found mug'])
  with tempfile.TemporaryDirectory() as tmp:
   path=Path(tmp)/'memory.jsonl'
   append(path,old);append(path,new)
   self.assertEqual(load(path),[old,new])
 def test_retrieval_replaces_old_query_score(self):
  record={'memory_id':'a','goal':'mug','score':999,'reflection':'Inspect mug capacity'}
  self.assertNotEqual(retrieve([record],'mug')[0]['score'],999)
if __name__=='__main__':unittest.main()
