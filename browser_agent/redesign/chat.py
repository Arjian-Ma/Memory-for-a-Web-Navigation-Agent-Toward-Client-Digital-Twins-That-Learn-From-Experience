"""The chat UI (browser_agent/web) running the redesigned agent. Chat tasks are not judged, so they are not learned.

  python -m browser_agent.redesign chat --memory on --port 8771 --open
"""
from __future__ import annotations

import argparse
import os
from http.server import ThreadingHTTPServer

from browser_agent.web import chat_server
from browser_agent.web.chat_server import ChatState, make_handler


def memory_summary() -> dict:
    """What "Use memory" draws on in the redesign: the task memory and the site map (not last week's reflections)."""
    from browser_agent.redesign.stores import TaskMemory
    try:
        counts = TaskMemory().counts()
    except Exception:
        counts = {'successes': 0, 'failures': 0, 'goals': 0}
    try:
        from browser_agent.sitemap.store import SiteMap
        site = SiteMap.open_existing()
        pages = site.count('pages') if site else 0
        if site:
            site.close()
    except Exception:
        pages = 0
    return {'reflections_pass': counts['successes'], 'reflections_fail': counts['failures'], 'learned_guidance_version': 0,
            'text': f"(task memory: {counts['successes']} passed and {counts['failures']} failed runs of {counts['goals']} tasks"
                    + (f' · site map {pages:,} pages)' if pages else ')')}


chat_server.memory_summary = memory_summary     # the chat page shows the redesign's memory


SHARED = None   # a SharedBrowser when the chat keeps one Chrome window open (--keep-browser)


def run_redesign(job, profile: str) -> dict:
    from browser_agent.redesign.agent import run_task
    def task(browser=None):
        return run_task(job.goal, task_id='chat-task', memory=job.memory, max_actions=job.max_actions, profile=profile,
                        on_event=job.on_event, ask_user=job.ask_user, keep_open=job.keep_open, stop_event=job.stop,
                        browser=browser)
    if SHARED:
        return SHARED.call(lambda: task(SHARED))     # runs on the browser's own thread, in its open window
    return task()


def main(argv=None):
    global SHARED
    parser = argparse.ArgumentParser(description='Chat UI with the redesigned Amazon agent.')
    parser.add_argument('--port', type=int, default=8771)
    parser.add_argument('--profile', default='pilot-new-account')
    parser.add_argument('--open', action='store_true')
    parser.add_argument('--memory', choices=('choice', 'on', 'off'), default='choice')
    parser.add_argument('--window-position')
    parser.add_argument('--window-size', help='Chrome window size as W,H, e.g. 1100,860 for a screen recording')
    parser.add_argument('--keep-browser', action='store_true',
                        help='Open Chrome on Amazon when the chat starts and run every task in that window (demos)')
    args = parser.parse_args(argv)
    if args.window_position:
        os.environ['AGENT_WINDOW_POSITION'] = args.window_position
    if args.window_size:
        os.environ['AGENT_WINDOW_SIZE'] = args.window_size
    if args.keep_browser:
        from browser_agent.redesign.shared_browser import SharedBrowser
        SHARED = SharedBrowser(args.profile)
        SHARED.start()
        print('Chrome is open on Amazon; every task runs in this window.', flush=True)
    server = ThreadingHTTPServer(('127.0.0.1', args.port),
                                 make_handler(ChatState(runner=run_redesign, profile=args.profile, memory_mode=args.memory)))
    url = f'http://127.0.0.1:{args.port}'
    print(f'Redesigned agent chat at {url} (profile {args.profile}, memory {args.memory}). Ctrl+C stops it.', flush=True)
    if args.open:
        import webbrowser
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        if SHARED:
            SHARED.close()


if __name__ == '__main__':
    main()
