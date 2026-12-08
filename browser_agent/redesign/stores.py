"""Successful Task DB and Failed Task DB (one SQLite file). The Website DB is the existing site map.

Successful Task DB: one row per judged pass with its trimmed route and final page.
Failed Task DB: one row per judged failure with its route, the judge's reason, the failing step and a reflection.
Rows are written by code after the judge's verdict; only failure reflections come from a model.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from browser_agent.paths import ROOT

DEFAULT_PATH = Path(os.getenv('REDESIGN_MEMORY_DB') or ROOT / 'redesign_memory' / 'tasks.sqlite3')
if not DEFAULT_PATH.is_absolute():
    DEFAULT_PATH = ROOT / DEFAULT_PATH
RETIRE_AFTER = 3   # a route is retired after this many broken replays at the same step

SCHEMA = """
CREATE TABLE IF NOT EXISTS successes (
  run_id TEXT PRIMARY KEY, task_id TEXT, goal TEXT NOT NULL, category TEXT, final_page TEXT, final_title TEXT,
  route TEXT NOT NULL, route_len INTEGER NOT NULL, judge_reason TEXT, source TEXT, created_at TEXT,
  replays INTEGER NOT NULL DEFAULT 0, replays_failed INTEGER NOT NULL DEFAULT 0, broken_step INTEGER,
  broken_count INTEGER NOT NULL DEFAULT 0, retired INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS failures (
  run_id TEXT PRIMARY KEY, task_id TEXT, goal TEXT NOT NULL, category TEXT, final_page TEXT, final_title TEXT,
  route TEXT NOT NULL, judge_reason TEXT, failed_step INTEGER, cause TEXT, reflection TEXT,
  avoid_pages TEXT, keep_steps TEXT, source TEXT, created_at TEXT);
"""

EMAIL = re.compile(r'[\w.+-]+@[\w-]+\.[\w.]+')
PHONE = re.compile(r'\+?\d[\d\s().-]{7,}\d')
ZIP = re.compile(r'\b\d{5}(?:-\d{4})?\b')
URL = re.compile(r'https?://\S+')


SAFE_PARAMS = ('nodeId', 'node', 'k', 's', 'rh', 'low-price', 'high-price', 'i')


def safe_url(url: str) -> str:
    """A URL with only the parameters that say which page it is: sign-in URLs carry account ids and tokens."""
    from urllib.parse import parse_qsl, urlencode, urlsplit
    stripped = url.rstrip('.,);]')
    url, tail = stripped, url[len(stripped):]      # keep the sentence's own punctuation
    try:
        parts = urlsplit(url)
    except ValueError:
        return '[URL removed]'
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k in SAFE_PARAMS])
    return f'{parts.scheme}://{parts.netloc}{parts.path}' + (f'?{query}' if query else '') + tail


def scrub(text, limit: int = 600) -> str:
    """Remove emails, phone numbers and ZIP codes (outside URLs) from stored text; URLs keep only page parameters."""
    text = str(text or '')
    parts = URL.split(text)
    urls = [safe_url(u) for u in URL.findall(text)]
    parts = [ZIP.sub('[number]', PHONE.sub('[number]', EMAIL.sub('[email]', p))) for p in parts]
    out = parts[0] + ''.join(u + p for u, p in zip(urls, parts[1:]))
    out = ' '.join(out.split())
    return out[:limit].rstrip() + ('…' if len(out) > limit else '')


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec='seconds')


class TaskMemory:
    def __init__(self, path=None):
        self.path = Path(path or DEFAULT_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript(SCHEMA)

    def _db(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return closing(db)

    # ------------------------------------------------------------ writes
    def add_success(self, *, run_id, goal, route, final_page, final_title='', task_id=None, category='',
                    judge_reason='', source='run') -> None:
        with self._db() as db, db:
            db.execute("""INSERT INTO successes(run_id, task_id, goal, category, final_page, final_title, route, route_len,
                          judge_reason, source, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)
                          ON CONFLICT(run_id) DO UPDATE SET route=excluded.route, route_len=excluded.route_len,
                          final_page=excluded.final_page, final_title=excluded.final_title, judge_reason=excluded.judge_reason""",
                       (run_id, task_id, goal, category, final_page, final_title, json.dumps(route, ensure_ascii=False),
                        len(route), scrub(judge_reason, 300), source, _now()))
            db.execute('DELETE FROM failures WHERE run_id=?', (run_id,))

    def add_failure(self, *, run_id, goal, route, final_page, final_title='', task_id=None, category='', judge_reason='',
                    failed_step=None, cause='unclear', reflection='', avoid_pages=(), keep_steps=(), source='run') -> None:
        with self._db() as db, db:
            db.execute("""INSERT INTO failures(run_id, task_id, goal, category, final_page, final_title, route, judge_reason,
                          failed_step, cause, reflection, avoid_pages, keep_steps, source, created_at)
                          VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                          ON CONFLICT(run_id) DO UPDATE SET failed_step=excluded.failed_step, cause=excluded.cause,
                          reflection=excluded.reflection, avoid_pages=excluded.avoid_pages, keep_steps=excluded.keep_steps,
                          judge_reason=excluded.judge_reason, route=excluded.route""",
                       (run_id, task_id, goal, category, final_page, final_title, json.dumps(route, ensure_ascii=False),
                        scrub(judge_reason, 300), failed_step, cause, scrub(reflection, 800),
                        json.dumps(list(avoid_pages)), json.dumps(list(keep_steps)), source, _now()))
            db.execute('DELETE FROM successes WHERE run_id=?', (run_id,))

    def mark_replay(self, run_id: str, *, ok: bool, step: int | None = None) -> None:
        """Count a replay of a stored route; retire it after repeated breaks at the same step."""
        with self._db() as db, db:
            row = db.execute('SELECT broken_step, broken_count FROM successes WHERE run_id=?', (run_id,)).fetchone()
            if not row:
                return
            if ok:
                db.execute('UPDATE successes SET replays=replays+1 WHERE run_id=?', (run_id,))
                return
            same = step is not None and row['broken_step'] == step
            count = (row['broken_count'] + 1) if same else 1
            db.execute('UPDATE successes SET replays=replays+1, replays_failed=replays_failed+1, broken_step=?, '
                       'broken_count=?, retired=? WHERE run_id=?', (step, count, int(count >= RETIRE_AFTER), run_id))

    # ------------------------------------------------------------ reads
    @staticmethod
    def _row(row) -> dict:
        data = dict(row)
        for key in ('route', 'avoid_pages', 'keep_steps'):
            if key in data and isinstance(data[key], str):
                try:
                    data[key] = json.loads(data[key])
                except ValueError:
                    data[key] = []
        return data

    def successes(self, include_retired: bool = False) -> list:
        with self._db() as db:
            sql = 'SELECT * FROM successes' + ('' if include_retired else ' WHERE retired=0') + ' ORDER BY route_len, created_at'
            return [self._row(r) for r in db.execute(sql)]

    def failures(self) -> list:
        with self._db() as db:
            return [self._row(r) for r in db.execute('SELECT * FROM failures ORDER BY created_at')]

    def counts(self) -> dict:
        with self._db() as db:
            return {'successes': db.execute('SELECT COUNT(*) FROM successes WHERE retired=0').fetchone()[0],
                    'retired': db.execute('SELECT COUNT(*) FROM successes WHERE retired=1').fetchone()[0],
                    'failures': db.execute('SELECT COUNT(*) FROM failures').fetchone()[0],
                    'goals': db.execute('SELECT COUNT(DISTINCT goal) FROM (SELECT goal FROM successes UNION ALL '
                                        'SELECT goal FROM failures)').fetchone()[0]}

    def tasks(self) -> list:
        """One entry per distinct goal: its passes (shortest route first) and failures."""
        groups = {}
        for row in self.successes():
            groups.setdefault(row['goal'], {'goal': row['goal'], 'category': row['category'], 'task_id': row['task_id'],
                                            'passes': [], 'failures': []})['passes'].append(row)
        for row in self.failures():
            groups.setdefault(row['goal'], {'goal': row['goal'], 'category': row['category'], 'task_id': row['task_id'],
                                            'passes': [], 'failures': []})['failures'].append(row)
        return list(groups.values())


def heldout_ids(*task_sets) -> set:
    """Ids of every task marked "split": "heldout" in these task files (default: the v4 set)."""
    import json
    from pathlib import Path as _P
    ids = set()
    for path in task_sets or (ROOT / 'tasks' / 'amazon_goals_v4_gold.json',):
        path = _P(path)
        if path.exists():
            ids |= {t['id'] for t in json.loads(path.read_text())['tasks'] if t.get('split') == 'heldout'}
    return ids


def copy_without(source, target, task_ids) -> dict:
    """Copy the task memory to target and delete every record of these tasks there (the source is unchanged).
    Used to test held-out tasks: memory keeps their runs, but a held-out test never sees them."""
    import sqlite3
    from contextlib import closing
    from pathlib import Path as _P
    _P(target).parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(f'file:{source}?mode=ro', uri=True)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
        ids = sorted(task_ids)
        marks = ','.join('?' * len(ids))
        removed = {}
        for table in ('successes', 'failures'):
            removed[table] = dst.execute(f'DELETE FROM {table} WHERE task_id IN ({marks})', ids).rowcount if ids else 0
        dst.commit()
    return removed
