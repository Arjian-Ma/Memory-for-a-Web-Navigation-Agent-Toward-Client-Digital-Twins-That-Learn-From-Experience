"""SQLite store for the site map: pages, links (where a click leads), reveals (what an expander shows)."""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from browser_agent.paths import ROOT
from browser_agent.sitemap.keys import canonical_url, key_path, norm, page_type, sensitive

# SITE_MAP_DB selects another map (e.g. site_map/site_map_fair.sqlite3 for experiments).
DEFAULT_PATH = Path(os.getenv('SITE_MAP_DB') or ROOT / 'site_map' / 'site_map.sqlite3')
if not DEFAULT_PATH.is_absolute():
    DEFAULT_PATH = ROOT / DEFAULT_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS pages (
  page_key TEXT PRIMARY KEY, path TEXT NOT NULL, example_url TEXT, title TEXT, page_type TEXT,
  sensitive INTEGER NOT NULL DEFAULT 0, outline TEXT, summary TEXT, summary_at TEXT,
  visits INTEGER NOT NULL DEFAULT 0, explored_at TEXT, first_seen TEXT, last_seen TEXT);
CREATE TABLE IF NOT EXISTS links (
  from_page TEXT NOT NULL, label TEXT NOT NULL, label_norm TEXT NOT NULL, kind TEXT NOT NULL,
  to_page TEXT, verified INTEGER NOT NULL DEFAULT 0, times_seen INTEGER NOT NULL DEFAULT 1,
  source TEXT, last_seen TEXT, PRIMARY KEY (from_page, label_norm, kind));
CREATE INDEX IF NOT EXISTS links_to ON links(to_page);
CREATE TABLE IF NOT EXISTS reveals (
  from_page TEXT NOT NULL, control_label TEXT NOT NULL, revealed TEXT NOT NULL, last_seen TEXT,
  PRIMARY KEY (from_page, control_label));
CREATE TABLE IF NOT EXISTS frontier (
  page_key TEXT PRIMARY KEY, url TEXT NOT NULL, depth INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'queued',
  added_at TEXT, note TEXT);
"""


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec='seconds')


class SiteMap:
    def __init__(self, path=None):
        self.path = Path(path or DEFAULT_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path)
        self.db.executescript(SCHEMA)

    @classmethod
    def open_existing(cls, path=None):
        """The site map if it exists and has pages, else None (read by memory-on runs)."""
        path = Path(path or DEFAULT_PATH)
        if not path.exists():
            return None
        site = cls(path)
        return site if site.count('pages') else None

    def close(self):
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.db.commit()
        self.close()

    def commit(self):
        self.db.commit()

    def count(self, table: str) -> int:
        return self.db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]

    # ---------------------------------------------------------------- writes
    def upsert_page(self, key: str, *, url=None, title=None, outline=None, visited=False, explored=False) -> None:
        secret = sensitive(key)
        now = _now()
        example = canonical_url(key) if secret else (url or canonical_url(key))
        self.db.execute(
            """INSERT INTO pages(page_key, path, example_url, title, page_type, sensitive, outline, visits, explored_at, first_seen, last_seen)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(page_key) DO UPDATE SET
                 title=COALESCE(NULLIF(excluded.title,''), pages.title),
                 example_url=COALESCE(pages.example_url, excluded.example_url),
                 outline=COALESCE(NULLIF(excluded.outline,''), pages.outline),
                 visits=pages.visits+excluded.visits,
                 explored_at=COALESCE(excluded.explored_at, pages.explored_at),
                 last_seen=excluded.last_seen""",
            (key, key_path(key), example, title or '', page_type(key), int(secret), '' if secret else (outline or ''),
             int(visited), now if explored else None, now, now))

    def ensure_page(self, key: str) -> None:
        """A page known only from a link: its kind is known from the address, its title not yet."""
        now = _now()
        self.db.execute('INSERT OR IGNORE INTO pages(page_key, path, example_url, title, page_type, sensitive, visits, first_seen, last_seen) '
                        "VALUES(?,?,?,'',?,?,0,?,?)", (key, key_path(key), canonical_url(key), page_type(key), int(sensitive(key)), now, now))

    def add_link(self, from_page: str, label: str, kind: str, to_page: str | None, *, verified: bool, source: str) -> None:
        """Record that `label` on `from_page` leads to `to_page`. A verified destination (an observed click or
        redirect) is never overwritten by an unverified one (taken from the link's address)."""
        if not label:
            return
        if to_page:
            self.ensure_page(to_page)
        self.db.execute(
            """INSERT INTO links(from_page, label, label_norm, kind, to_page, verified, times_seen, source, last_seen)
               VALUES(?,?,?,?,?,?,1,?,?)
               ON CONFLICT(from_page, label_norm, kind) DO UPDATE SET
                 times_seen=links.times_seen+1, last_seen=excluded.last_seen,
                 to_page=CASE WHEN excluded.verified>=links.verified AND excluded.to_page IS NOT NULL THEN excluded.to_page ELSE links.to_page END,
                 source=CASE WHEN excluded.verified>=links.verified THEN excluded.source ELSE links.source END,
                 verified=MAX(links.verified, excluded.verified)""",
            (from_page, label, norm(label), kind, to_page, int(verified), source, _now()))

    def add_reveal(self, from_page: str, control_label: str, revealed: list) -> None:
        self.db.execute('INSERT OR REPLACE INTO reveals VALUES(?,?,?,?)',
                        (from_page, control_label, json.dumps(revealed[:60], ensure_ascii=False), _now()))

    def redirect(self, requested: str, final: str) -> None:
        """A link's address turned out to lead somewhere else: point unverified links at the real page."""
        if requested != final:
            self.db.execute('UPDATE links SET to_page=?, verified=1, source=? WHERE to_page=? AND verified=0',
                            (final, 'redirect', requested))

    def set_summary(self, key: str, summary: str, kind: str | None = None) -> None:
        self.db.execute('UPDATE pages SET summary=?, summary_at=?, page_type=COALESCE(?, page_type) WHERE page_key=?',
                        (summary, _now(), kind, key))

    # ---------------------------------------------------------------- reads
    def page(self, key: str) -> dict | None:
        self.db.row_factory = sqlite3.Row
        try:
            row = self.db.execute('SELECT * FROM pages WHERE page_key=?', (key,)).fetchone()
        finally:
            self.db.row_factory = None
        return dict(row) if row else None

    def pages(self) -> list:
        self.db.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in self.db.execute('SELECT * FROM pages ORDER BY page_key')]
        finally:
            self.db.row_factory = None

    def links_from(self, key: str) -> list:
        rows = self.db.execute("""SELECT l.label, l.kind, l.to_page, l.verified, p.title, p.page_type, p.summary
                                  FROM links l LEFT JOIN pages p ON p.page_key=l.to_page
                                  WHERE l.from_page=? ORDER BY l.verified DESC, l.times_seen DESC""", (key,)).fetchall()
        return [dict(zip(('label', 'kind', 'to_page', 'verified', 'title', 'page_type', 'summary'), r)) for r in rows]

    def edges(self) -> list:
        return self.db.execute('SELECT from_page, label, kind, to_page, verified FROM links WHERE to_page IS NOT NULL '
                               'AND to_page != from_page').fetchall()

    def incoming_labels(self) -> dict:
        """page -> labels of the links that lead to it (strong evidence of what the page is)."""
        result = {}
        for label, to_page in self.db.execute('SELECT label, to_page FROM links WHERE to_page IS NOT NULL'):
            result.setdefault(to_page, set()).add(label)
        return result

    def global_labels(self, share: float = 0.4) -> set:
        """Labels found on a large share of pages (header, footer, menus): not page-specific."""
        total = max(1, self.db.execute('SELECT COUNT(DISTINCT from_page) FROM links').fetchone()[0])
        rows = self.db.execute('SELECT label_norm, COUNT(DISTINCT from_page) FROM links GROUP BY label_norm').fetchall()
        return {label for label, n in rows if n / total >= share and n >= 3}

    def stats(self) -> dict:
        types = dict(self.db.execute('SELECT page_type, COUNT(*) FROM pages GROUP BY page_type').fetchall())
        return {'pages': self.count('pages'), 'links': self.count('links'),
                'verified_links': self.db.execute('SELECT COUNT(*) FROM links WHERE verified=1').fetchone()[0],
                'links_with_destination': self.db.execute('SELECT COUNT(*) FROM links WHERE to_page IS NOT NULL').fetchone()[0],
                'visited_pages': self.db.execute('SELECT COUNT(*) FROM pages WHERE visits>0').fetchone()[0],
                'summarized_pages': self.db.execute("SELECT COUNT(*) FROM pages WHERE summary IS NOT NULL AND summary!=''").fetchone()[0],
                'explored_pages': self.db.execute('SELECT COUNT(*) FROM pages WHERE explored_at IS NOT NULL').fetchone()[0],
                'frontier_queued': self.db.execute("SELECT COUNT(*) FROM frontier WHERE status='queued'").fetchone()[0],
                'page_types': types}
