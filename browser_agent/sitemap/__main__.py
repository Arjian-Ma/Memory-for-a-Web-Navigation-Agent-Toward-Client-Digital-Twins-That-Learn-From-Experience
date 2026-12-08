"""Command line for the site map. See browser_agent/sitemap/__init__.py."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from browser_agent.sitemap.store import DEFAULT_PATH, SiteMap


def main(argv=None):
    parser = argparse.ArgumentParser(prog='python -m browser_agent.sitemap', description='Build and inspect the Amazon site map.')
    parser.add_argument('--db', type=Path, default=DEFAULT_PATH, help=f'Site map database (default: {DEFAULT_PATH})')
    sub = parser.add_subparsers(dest='command', required=True)
    h = sub.add_parser('harvest', help='Add pages and clicks from recorded runs (runs/*/trace.json); no browsing')
    h.add_argument('--runs', type=Path)
    h.add_argument('--skip-task-runs', action='store_true',
                   help='Leave out runs of benchmark tasks (v3-*, goal-*) for a site map that does not know task answers')
    e = sub.add_parser('explore', help='Explore Amazon from hub pages in Chrome (safe clicks only)')
    e.add_argument('--profile', default='pilot-new-account')
    e.add_argument('--max-pages', type=int, default=200)
    e.add_argument('--max-depth', type=int, default=3)
    e.add_argument('--delay', type=float, default=2.5, help='Seconds between pages')
    e.add_argument('--expanders', type=int, default=3, help='Menus / "See all" controls opened per page')
    e.add_argument('--max-hours', type=float, help='Stop after this many hours (pages still queued are kept for later)')
    e.add_argument('--wait-verification', type=float, default=0,
                   help='Minutes to wait for you to complete a sign-in or verification page before stopping')
    s = sub.add_parser('summarize', help='Write a model summary for each visited page without one')
    s.add_argument('--limit', type=int)
    s.add_argument('--force', action='store_true', help='Re-summarise pages that already have a summary')
    sub.add_parser('stats', help='Show what the site map holds')
    p = sub.add_parser('plan', help='Show the page and click path the site map suggests for a goal')
    p.add_argument('goal')
    p.add_argument('--from-url', default='https://www.amazon.com/')
    sub.add_parser('export', help='Print the whole site map as JSON (pages and links)')
    v = sub.add_parser('evaluate', help='How often the planner picks the gold page of the fixed-target test tasks')
    v.add_argument('--tasks', type=Path, default=Path('tasks/amazon_goals_v3_gold.json'))
    v.add_argument('--no-model', action='store_true', help='Keyword ranking only (no model calls)')
    e.add_argument('--include-low-value', action='store_true',
                   help='Also explore Amazon Now, review pages, Prime Video, best-seller lists and similar sections')
    args = parser.parse_args(argv)

    with SiteMap(args.db) as site:
        if args.command == 'harvest':
            from browser_agent.sitemap.harvest import harvest
            print(json.dumps(harvest(site, args.runs, skip_task_runs=args.skip_task_runs), indent=2))
            print(json.dumps(site.stats(), indent=2))
        elif args.command == 'explore':
            from browser_agent.sitemap.explore import explore
            result = explore(site, profile=args.profile, max_pages=args.max_pages, max_depth=args.max_depth,
                             delay=args.delay, expanders_per_page=args.expanders, max_hours=args.max_hours,
                             verification_wait_minutes=args.wait_verification, skip_low_value=not args.include_low_value)
            print(json.dumps(result, indent=2))
        elif args.command == 'summarize':
            from browser_agent.sitemap.summarize import summarize
            print(json.dumps(summarize(site, limit=args.limit, force=args.force), indent=2))
        elif args.command == 'stats':
            print(json.dumps(site.stats(), indent=2))
        elif args.command == 'plan':
            from browser_agent.sitemap.plan import Planner
            planner = Planner(site)
            print('Best-matching pages:', json.dumps(planner.search(args.goal), indent=1))
            print(json.dumps(planner.plan(args.goal, args.from_url), indent=2, ensure_ascii=False))
        elif args.command == 'evaluate':
            from browser_agent.sitemap.plan import evaluate
            print(json.dumps(evaluate(site, args.tasks, rerank=not args.no_model), indent=2, ensure_ascii=False))
        elif args.command == 'export':
            links = [dict(zip(('from_page', 'label', 'kind', 'to_page', 'verified'), row)) for row in site.edges()]
            print(json.dumps({'pages': site.pages(), 'links': links}, indent=1, ensure_ascii=False))


if __name__ == '__main__':
    main()
