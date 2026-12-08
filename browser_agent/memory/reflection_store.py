"""Separate persistent stores for reflections on passes and failures."""
from browser_agent.paths import ROOT as PROJECT_ROOT
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from browser_agent.memory.simple_memory import is_reflection_memory

DIRECTORY=PROJECT_ROOT/'action_memory'
SUCCESS_DB=DIRECTORY/'reflections_success.sqlite3'
FAILURE_DB=DIRECTORY/'reflections_failure.sqlite3'
LEGACY_DB=DIRECTORY/'reflections.sqlite3'


class ReflectionStore:
    def __init__(self,success_path=None,failure_path=None,*,legacy_path=None):
        self.success_path=Path(success_path or SUCCESS_DB)
        self.failure_path=Path(failure_path or (self.success_path.with_name(self.success_path.stem+'_failure.sqlite3') if success_path else FAILURE_DB))
        self.legacy_path=Path(legacy_path) if legacy_path else (LEGACY_DB if success_path is None else None)
        if self.success_path.resolve()==self.failure_path.resolve(): raise ValueError('Reflection databases must be distinct.')
        for path in (self.success_path,self.failure_path):
            path.parent.mkdir(parents=True,exist_ok=True)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute('CREATE TABLE IF NOT EXISTS memories (memory_id TEXT PRIMARY KEY, data TEXT NOT NULL)')
        with closing(sqlite3.connect(self.success_path)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
            migrated=db.execute("SELECT value FROM metadata WHERE key='legacy_migrated'").fetchone()
        # Copy recognized legacy records without deleting or modifying the original.
        if not migrated and self.legacy_path and self.legacy_path.exists():
            with closing(sqlite3.connect(self.legacy_path)) as db:
                for (data,) in db.execute('SELECT data FROM memories'):
                    record=json.loads(data)
                    if is_reflection_memory(record) and record.get('judge_verdict') in ('pass','fail'):
                        self._insert(self._with_success_route(record),replace=False)
            with closing(sqlite3.connect(self.success_path)) as db, db:
                db.execute("INSERT OR REPLACE INTO metadata VALUES ('legacy_migrated','1')")

    def _insert(self,record,*,replace):
        path=self.success_path if record['judge_verdict']=='pass' else self.failure_path
        statement=('INSERT INTO memories(memory_id,data) VALUES(?,?) ON CONFLICT(memory_id) DO UPDATE SET data=excluded.data'
                   if replace else 'INSERT OR IGNORE INTO memories(memory_id,data) VALUES(?,?)')
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(statement,(record['memory_id'],json.dumps(record,ensure_ascii=False)))

    @staticmethod
    def _with_success_route(record):
        if record.get('judge_verdict') != 'pass' or record.get('successful_route') or not record.get('source_trace'):
            return record
        try:
            from browser_agent.agents.agent import ROOT
            from browser_agent.memory.reflection import trajectory, successful_route
            path=Path(record['source_trace']).resolve()
            if not path.is_relative_to((ROOT/'runs').resolve()) or path.name != 'trace.json': return record
            trace=json.loads(path.read_text())
            if trace.get('task_id') != record.get('task_id') or trace.get('goal') != record.get('goal'): return record
            task={'id':record['task_id'],'goal':record['goal'],'category':record.get('category','')}
            return {**record,'successful_route':successful_route(trajectory(task,trace,{'verdict':'pass'}))}
        except (OSError,ValueError,TypeError,KeyError):
            return record

    def put(self,record):
        if not is_reflection_memory(record) or record.get('judge_verdict') not in ('pass','fail'):
            raise ValueError('A model-generated reflection with a pass or fail verdict is required.')
        record=self._with_success_route(record)
        other=self.failure_path if record['judge_verdict']=='pass' else self.success_path
        self._insert(record,replace=True)
        with closing(sqlite3.connect(other)) as db, db:
            db.execute('DELETE FROM memories WHERE memory_id=?',(record['memory_id'],))

    def load(self,verdict=None):
        if verdict not in (None,'pass','fail'): raise ValueError('Verdict must be pass or fail.')
        paths=(self.success_path,self.failure_path) if verdict is None else ((self.success_path,) if verdict=='pass' else (self.failure_path,))
        records=[]
        for path in paths:
            with closing(sqlite3.connect(path)) as db:
                records.extend(json.loads(row[0]) for row in db.execute('SELECT data FROM memories ORDER BY rowid'))
        return records
