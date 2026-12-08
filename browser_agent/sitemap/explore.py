"""Explore Amazon safely to fill the site map: breadth-first from hub pages, opening link addresses and
clicking menus such as "All" or "See all" to record what they reveal.

Safety: only amazon.com; never signs in or out, buys, adds to cart, submits forms, changes settings, or opens
ad redirects (keys.safe_url / keys.safe_to_click); at most a few pages of each repeated kind (product pages,
search results); a pause between pages; stops at a sign-in or verification page. Resumable: the frontier is
stored in the site map database.
"""
from __future__ import annotations

import time

from browser_agent.sitemap.harvest import record_page, revealed_labels
from browser_agent.sitemap.keys import PRIORITY_SQL, TEMPLATED, clean_label, low_value, page_key, safe_to_click, safe_url, strict_labels, template

HUBS = ('https://www.amazon.com/', 'https://www.amazon.com/gp/css/homepage.html',
        'https://www.amazon.com/gp/help/customer/display.html', 'https://www.amazon.com/hz/contact-us/foresight/hubgateway',
        'https://www.amazon.com/gp/site-directory', 'https://www.amazon.com/gp/goldbox')


class StopExploring(Exception):
    pass


class NeedsSignIn(Exception):
    """This page asks for sign-in or verification (e.g. a credit card page); other pages may not."""


class Explorer:
    def __init__(self, site, page, *, max_pages=200, max_depth=3, delay=2.5, expanders_per_page=3, log=print, sleep=time.sleep,
                 max_hours=None, verification_wait_minutes=0, clock=time.monotonic, skip_low_value=True):
        self.site, self.page = site, page
        self.clock = clock
        self.deadline = clock() + max_hours * 3600 if max_hours else None
        self.verification_wait = verification_wait_minutes * 60
        self.sign_in_streak = 0    # consecutive pages that asked for sign-in
        self.skip_low_value = skip_low_value
        self.max_pages, self.max_depth, self.delay, self.expanders = max_pages, max_depth, delay, expanders_per_page
        self.log, self.sleep = log, sleep
        self.visited = 0

    # ------------------------------------------------------------ frontier
    def enqueue(self, key, url, depth) -> bool:
        if not key or depth > self.max_depth or not safe_url(url) or (self.skip_low_value and low_value(url)):
            return False
        kind = template(key)
        if kind:
            # Product pages, search results and stores: only a few examples of each kind.
            used = self.site.db.execute('SELECT COUNT(*) FROM frontier WHERE page_key LIKE ?', (kind + ':%',)).fetchone()[0]
            if used >= TEMPLATED.get(kind, 2):
                return False
            key = f'{key}#{used + 1}'   # several examples of the same template
        cur = self.site.db.execute("INSERT OR IGNORE INTO frontier VALUES (?,?,?,'queued',datetime('now'),NULL)", (key, url, depth))
        return cur.rowcount > 0

    def seed(self, hubs=HUBS):
        for url in hubs:
            self.enqueue(page_key(url), url, 0)
        if self.skip_low_value:
            # Pages queued by earlier runs in sections the explorer now skips.
            rows = self.site.db.execute("SELECT page_key, url FROM frontier WHERE status='queued'").fetchall()
            self.site.db.executemany("UPDATE frontier SET status='skipped', note='low-value section' WHERE page_key=?",
                                     [(k,) for k, u in rows if low_value(u)])
        self.site.commit()

    def next_item(self):
        return self.site.db.execute("SELECT page_key, url, depth FROM frontier WHERE status='queued' "
                                    f"ORDER BY depth, {PRIORITY_SQL}, rowid LIMIT 1").fetchone()

    def mark(self, key, status, note=None):
        self.site.db.execute('UPDATE frontier SET status=?, note=? WHERE page_key=?', (status, note, key))

    # ------------------------------------------------------------ browser
    def observe(self) -> dict:
        from browser_agent.agents.amazon_agent import OBSERVE, verification_page
        observation = self.page.evaluate(OBSERVE)
        if verification_page(observation) and self.sign_in_streak < 2:
            # One page asking for sign-in (often a payment or card page) does not block exploring: skip it.
            self.sign_in_streak += 1
            raise NeedsSignIn()
        if verification_page(observation) and self.verification_wait:
            # Unattended runs: wait for the user to complete it in the Chrome window, checking every 20 s.
            self.log(f'Amazon is asking for sign-in or verification. Complete it in the Chrome window; '
                     f'waiting up to {self.verification_wait // 60:.0f} minutes...')
            waited = 0
            while verification_page(observation) and waited < self.verification_wait:
                self.sleep(20)
                waited += 20
                observation = self.page.evaluate(OBSERVE)
        if verification_page(observation):
            raise StopExploring('Amazon is asking for sign-in or verification. Complete it in the Chrome window, then run explore again.')
        self.sign_in_streak = 0
        return observation

    def open(self, url):
        self.page.goto(url, wait_until='domcontentloaded', timeout=30000)
        self.page.wait_for_timeout(1500)

    def visit(self, key, url, depth) -> None:
        self.open(url)
        final_url = self.page.url
        if not safe_url(final_url):
            self.mark(key, 'skipped', 'redirected to an address the explorer does not open')
            return
        observation = self.observe()
        here = record_page(self.site, observation, visited=True, explored=True, source='explore_href')
        requested = key.split('#', 1)[0]
        if here and here != requested and not template(requested):
            self.site.redirect(requested, here)    # the link's address leads to another page
        for control in observation.get('controls') or []:
            href = control.get('href')
            if control.get('type') == 'a' and href and safe_to_click(control.get('label')):
                self.enqueue(page_key(href), href, depth + 1)
        self.expand(here, observation, final_url, depth)
        self.mark(key, 'done')

    def expand(self, here, observation, url, depth) -> None:
        """Click menus and "See all"-style controls on this page and record what they reveal."""
        from browser_agent.agents.browser_prompt import expandable_controls
        for item in expandable_controls(observation, [])[:self.expanders]:
            if not safe_to_click(item['label']):
                continue
            try:
                handle = self.page.evaluate_handle('(i) => window.__agentControls[i]', item['index']).as_element()
                if not handle:
                    continue
                handle.click(timeout=5000)
                self.page.wait_for_timeout(1200)
                after = self.observe()
            except (StopExploring, NeedsSignIn):
                raise
            except Exception as exc:    # the control moved or the click failed: try the next one
                self.log(f"  could not open '{item['label']}': {str(exc).splitlines()[0][:120]}")
                continue
            secret = strict_labels(here)
            label = clean_label(item['label'], on_sensitive_page=secret)
            moved = page_key(after.get('url'))
            if template(here):
                pass    # a product or search page stands for many pages: do not record its menus as the template's
            elif moved and moved != here:
                if label:
                    self.site.add_link(here, label, 'link', moved, verified=True, source='explore_click')
                record_page(self.site, after, visited=True, source='explore_href')
            else:
                shown = revealed_labels(observation, after, on_sensitive_page=secret)
                if label and shown:
                    self.site.add_reveal(here, label, shown)
                    self.site.add_link(here, label, 'expander', here, verified=True, source='explore_click')
                record_page(self.site, after, visited=False, source='explore_reveal')
            for control in after.get('controls') or []:
                href = control.get('href')
                if control.get('type') == 'a' and href and safe_to_click(control.get('label')):
                    self.enqueue(page_key(href), href, depth + 1)
            self.open(url)    # back to the page for the next control
            observation = self.observe()

    def run(self, hubs=HUBS) -> dict:
        self.seed(hubs)
        stopped = None
        while self.visited < self.max_pages:
            if self.deadline and self.clock() >= self.deadline:
                stopped = 'time limit reached'
                self.log(stopped)
                break
            item = self.next_item()
            if not item:
                stopped = 'nothing left to explore within the depth limit'
                break
            key, url, depth = item
            self.log(f'{time.strftime("%H:%M:%S")} [{self.visited + 1}] depth {depth}: {key}')
            try:
                self.visit(key, url, depth)
            except NeedsSignIn:
                self.mark(key, 'needs_sign_in', 'the page asked for sign-in or verification; skipped')
                self.log('  skipped: this page asks for sign-in')
            except StopExploring as exc:
                stopped = str(exc)
                self.log(stopped)
                break
            except Exception as exc:
                self.mark(key, 'failed', str(exc).splitlines()[0][:300])
                self.log(f'  failed: {str(exc).splitlines()[0][:160]}')
            self.visited += 1
            self.site.commit()
            self.sleep(self.delay)
        self.site.commit()
        return {'visited': self.visited, 'stopped': stopped, **self.site.stats()}


def explore(site, *, profile='pilot-new-account', **options) -> dict:
    """Open the agent's Chrome profile and explore (run on the computer with the signed-in profile)."""
    from playwright.sync_api import sync_playwright
    from browser_agent.agents.amazon_agent import browser_options, load_env, profile_path
    load_env()
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(str(profile_path(profile)), **browser_options())
        try:
            page = context.pages[0] if context.pages else context.new_page()
            return Explorer(site, page, **options).run()
        finally:
            try:
                context.close()
            except Exception:
                pass
