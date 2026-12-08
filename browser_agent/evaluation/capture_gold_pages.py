"""Save the live HTML of each fixed gold page and check that it still matches its gold spec.

  python -m browser_agent.evaluation.capture_gold_pages [--profile pilot-new-account] [--only v3-001,v3-009]

For every task in the task set whose gold_page has kind "fixed" and a url, this opens the url with
the agent's browser profile, saves tasks/gold_pages/<task id>.html, and writes
tasks/gold_pages/index.json with the comparison result. Account pages contain personal details:
the HTML files stay on this computer and are git-ignored. Sign-in or verification pages pause for
manual completion, as in agent runs.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from browser_agent.agents.amazon_agent import browser_options, profile_path, verification_page
from browser_agent.agents.agent import load_env, now
from browser_agent.evaluation.amazon_judge import compare_page
from browser_agent.paths import ROOT


def main(argv=None):
    parser = argparse.ArgumentParser(description='Capture live HTML for fixed gold pages.')
    parser.add_argument('--task-set', type=Path, default=ROOT / 'tasks' / 'amazon_goals_v3_gold.json')
    parser.add_argument('--profile', default='pilot-new-account')
    parser.add_argument('--only', help='Comma-separated task IDs')
    args = parser.parse_args(argv)
    load_env()
    wanted = set(args.only.split(',')) if args.only else None
    tasks = [t for t in json.loads(args.task_set.read_text())['tasks']
             if t.get('gold_page', {}).get('kind') == 'fixed' and t['gold_page'].get('url') and (not wanted or t['id'] in wanted)]
    folder = ROOT / 'tasks' / 'gold_pages'
    folder.mkdir(parents=True, exist_ok=True)
    index_path = folder / 'index.json'
    index = json.loads(index_path.read_text()) if index_path.exists() else {}
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(str(profile_path(args.profile)), **browser_options())
        try:
            page = context.pages[0] if context.pages else context.new_page()
            for task in tasks:
                gold = task['gold_page']
                page.goto(gold['url'], wait_until='domcontentloaded', timeout=30000)
                page.wait_for_timeout(1500)
                while True:
                    observed = {'url': page.url, 'title': page.title(), 'text': page.locator('body').inner_text(timeout=10000)}
                    if not verification_page(observed):
                        break
                    input('Complete the sign-in or verification in the browser, then press Enter: ')
                (folder / f"{task['id']}.html").write_text(page.content())
                checks = compare_page(gold, observed)
                index[task['id']] = {'captured_at': now(), 'url': page.url, 'title': observed['title'],
                                     'matches_gold': checks['same_page'], 'checks': checks, 'html': f"{task['id']}.html"}
                print(f"{task['id']}: {'matches' if checks['same_page'] else 'DOES NOT MATCH'} {page.url}", flush=True)
                index_path.write_text(json.dumps(index, indent=2, ensure_ascii=False) + '\n')
        finally:
            try:
                context.close()
            except Exception as exc:
                print(f'Browser cleanup failed: {exc}', flush=True)
    mismatched = [k for k, v in index.items() if not v['matches_gold']]
    print(f'\nSaved {len(tasks)} gold pages to {folder}. Not matching their gold spec: {", ".join(mismatched) or "none"}.')


if __name__ == '__main__':
    main()
