"""One Chrome window kept open across chat tasks (demos and screen recordings).

Playwright's sync API only works on the thread that started it, so this class owns a thread that opens Chrome on the
site's home page when the chat starts and then runs each task on that thread, in the same window. If the window is
closed by hand, the next task opens a new one.
"""
from __future__ import annotations

import queue
import threading

from browser_agent.agents.amazon_agent import browser_options, profile_path


class SharedBrowser:
    def __init__(self, profile: str):
        self.profile = profile
        self.p = self.context = None
        self.error: BaseException | None = None
        self._jobs: queue.Queue = queue.Queue()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._loop, name='shared-browser', daemon=True)

    def start(self) -> None:
        self._thread.start()
        self._ready.wait(90)
        if self.error:
            raise RuntimeError(f'Could not open Chrome: {self.error}')

    def call(self, fn):
        """Run fn() on the browser thread and return its result (raises what it raises)."""
        box, done = {}, threading.Event()
        self._jobs.put((fn, box, done))
        done.wait()
        if 'error' in box:
            raise box['error']
        return box.get('value')

    def close(self) -> None:
        self._jobs.put(None)
        self._thread.join(timeout=15)

    # ---- the methods below run on the browser thread
    def _loop(self) -> None:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            self.p = p
            try:
                self._open()
            except Exception as exc:
                self.error = exc
            self._ready.set()
            while True:
                item = self._jobs.get()
                if item is None:
                    break
                fn, box, done = item
                try:
                    box['value'] = fn()
                except BaseException as exc:
                    box['error'] = exc
                done.set()
            try:
                self.context.close()
            except Exception:
                pass

    def _open(self) -> None:
        from browser_agent.sites import site
        self.context = self.p.chromium.launch_persistent_context(str(profile_path(self.profile)), **browser_options())
        page = self.context.pages[0] if self.context.pages else self.context.new_page()
        page.goto(site()['home'], wait_until='domcontentloaded', timeout=30000)

    def ensure_context(self):
        """The open browser, or a new one if the window was closed since the last task."""
        try:
            alive = self.context is not None and len(self.context.pages) > 0
        except Exception:
            alive = False
        if not alive:
            try:
                self.context.close()
            except Exception:
                pass
            self._open()
        return self.context

    def main_page(self):
        """The window's first tab, with tabs left over from the previous task closed."""
        pages = self.context.pages
        for extra in pages[1:]:
            try:
                extra.close()
            except Exception:
                pass
        page = pages[0]
        page.bring_to_front()
        return page
