import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from browser_agent.memory import build_reflections
from browser_agent.memory.simple_memory import load


class BuildRetryReflectionsTest(unittest.TestCase):
    def test_builds_each_attempt_and_remains_resumable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); paths=[]
            for i in (1,2):
                path=root/f'trace-{i}.json';path.write_text('{}');paths.append(path)
            taskset=root/'tasks.json'
            taskset.write_text(json.dumps({'tasks':[{'id':'goal-043','goal':'Invoice help','category':'customer_service'}]}))
            summary=root/'summary.json'
            summary.write_text(json.dumps({'tasks':[{'id':'goal-043','trace_path':str(paths[-1]),'attempts':[
                {'id':'goal-043','trace_path':str(p)} for p in paths]}]}))
            output=root/'reflections.jsonl'
            def generate(task,trace,judgment,source,*,examples):
                return {'task_id':task['id'],'source_trace':source,'reflection':'test'}
            args=['build_reflections.py','--output',str(output),'--summary',str(summary),'--task-set',str(taskset)]
            with patch.object(sys,'argv',args),patch.object(build_reflections,'generate',side_effect=generate) as gen,contextlib.redirect_stdout(io.StringIO()):
                build_reflections.main()
                build_reflections.main()
            self.assertEqual(gen.call_count,2)
            self.assertEqual([r['source_trace'] for r in load(output)],[str(p) for p in paths])


if __name__ == '__main__': unittest.main()
