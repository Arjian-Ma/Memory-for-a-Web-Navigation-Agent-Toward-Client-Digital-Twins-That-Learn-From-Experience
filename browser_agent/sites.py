"""Which website the agent works on: AGENT_SITE=amazon (default) or ebay.

Amazon is where the agent and its memory were built. eBay is used to test whether memory learned on Amazon transfers
to another shop: there the agent may read the Amazon task memory as guidance, but never replays Amazon clicks, never
uses the Amazon site map and never saves anything.
"""
import os

SITES = {
    'amazon': {'key': 'amazon', 'name': 'Amazon.com', 'home': 'https://www.amazon.com/', 'hosts': ('www.amazon.com',)},
    'ebay': {'key': 'ebay', 'name': 'eBay.com', 'home': 'https://www.ebay.com/', 'hosts': ('www.ebay.com', 'pages.ebay.com')},
}


def key() -> str:
    value = (os.getenv('AGENT_SITE') or 'amazon').strip().lower()
    return value if value in SITES else 'amazon'


def site() -> dict:
    return SITES[key()]


def is_amazon() -> bool:
    return key() == 'amazon'
