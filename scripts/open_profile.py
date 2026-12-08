"""Open one of the agent's Chrome profiles in a visible window so you can sign in to a site.

  .venv/bin/python scripts/open_profile.py --profile temu --url https://www.temu.com/

Sign in in the window, then come back here and press Enter. Nothing is recorded.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--profile', required=True)
    parser.add_argument('--url', required=True)
    args = parser.parse_args()
    from playwright.sync_api import sync_playwright
    from browser_agent.agents.amazon_agent import browser_options, profile_path
    path = profile_path(args.profile)
    path.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(str(path), **dict(browser_options(), headless=False))
        page = context.pages[0] if context.pages else context.new_page()
        page.goto(args.url, wait_until='domcontentloaded', timeout=30000)
        print(f'Profile "{args.profile}" is open at {args.url}. Sign in in that window, then press Enter here.', flush=True)
        input()
        print(f'Last page: {page.url}', flush=True)
        context.close()


if __name__ == '__main__':
    main()
