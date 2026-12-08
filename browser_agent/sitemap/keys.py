"""Page identity, page types, privacy and safety rules for the site map."""
from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlsplit

AMAZON_HOSTS = ('www.amazon.com', 'amazon.com', 'smile.amazon.com')
# Pages that show the account holder's data (names, addresses, orders, payments, history). Only titles and
# navigation-vocabulary link labels are stored for them; never page text. The home page is personalised too.
SENSITIVE_PREFIXES = ('/gp/css/', '/a/addresses', '/gp/your-account', '/your-orders', '/gp/legacy/order-history',
                      '/cpe/', '/ap/', '/hz/mycd', '/gp/message', '/preferences', '/gp/cpc', '/slc/hub', '/gp/history',
                      '/hz/wishlist', '/gp/buyagain', '/gp/primecentral', '/gp/cart', '/cart', '/hp/wlp',
                      '/gp/video/settings', '/adprefs', '/gp/subscribe-and-save', '/auto-deliveries', '/spr/returns',
                      '/gp/orc', '/returns', '/gp/digital/your-account', '/hz/contact-us/foresight/hubgateway-issues')
# Never visited or clicked by the explorer: sign-in, sign-out, buying, ads, and anything that changes state.
UNSAFE_PATH = re.compile(r'^/(ap/|iss/credit|gp/cobrandcard|gp/payment|cpe/yourpayments|gp/css/order-details|gp/buy|checkout|gp/checkout|sspa/|gp/flex/sign-out|gp/sign-out|gp/cart/(?:add|aws)|'
                         r'gp/aws/cart|gp/item-dispatch|gp/product/handle-buy-box|hz/wishlist/(?:add|create|delete)|'
                         r'a/addresses/(?:add|edit|delete)|gp/css/account/cards|cpe/yourpayments/(?:add|edit))', re.I)
UNSAFE_WORDS = re.compile(r'\b(sign[ -]?out|log[ -]?out|not \w+\? sign out|buy now|add to (?:cart|list|registry)|'
                          r'place (?:your )?order|checkout|subscribe|unsubscribe|cancel|delete|remove|save|submit|'
                          r'apply|confirm|pay|redeem|reorder|return items|start (?:a |your )?(?:free )?trial|'
                          r'join prime|try prime|sign up|register|create)\b', re.I)
UNSAFE_QUERY = ('orderid', 'orderId', 'paymentmethod', 'addressid', 'token')
TEMPLATED = {'product': 3, 'search': 3, 'store': 3, 'reviews': 2}
# Sections that rarely matter for navigation tasks and multiply into hundreds of pages; the explorer skips them.
LOW_VALUE = re.compile(r'^/(now/|portal/customer-reviews|prime-video|gp/video|music|kindle-dbs|live/|gp/bestsellers|'
                       r'gp/new-releases|gp/movers-and-shakers|gp/most-wished-for|gp/most-gifted|zgbs|Best-Sellers|'
                       r'fmc/m/|comics-manga|vdp/|gp/offer-listing|ask/|product-reviews|stores/page|events/|hz/audible|'
                       r'Amazon-Video|alexa-skills|spotlight|gp/dmusic)', re.I)
# Explored first at each depth: help, customer service and account sections, then departments.
PRIORITY_SQL = ("CASE WHEN page_key LIKE '/gp/help/%' OR page_key LIKE '/hz/contact-us%' OR page_key LIKE '/gp/css/%' "
                "OR page_key LIKE '/a/%' OR page_key LIKE '/preferences%' OR page_key LIKE '/gp/your-account%' THEN 0 "
                "WHEN page_key LIKE '/b?node=%' THEN 1 ELSE 2 END")


def low_value(url) -> bool:
    return bool(LOW_VALUE.search(_path(url)))


def is_amazon(url) -> bool:
    try:
        return (urlsplit(str(url or '')).hostname or '') in AMAZON_HOSTS
    except ValueError:
        return False


def _path(url) -> str:
    path = re.sub(r'/ref=[^/]*', '', urlsplit(str(url or '')).path) or '/'
    return path.rstrip('/') or '/'


def page_key(url) -> str | None:
    """One key per kind of page: product pages, search results and stores collapse to a template."""
    if not is_amazon(url):
        return None
    parts = urlsplit(str(url))
    path = _path(url)
    params = dict(parse_qsl(parts.query))
    if re.search(r'/(?:dp|gp/product|gp/aw/d)/[A-Z0-9]{10}', path):
        return 'product:/dp/*'
    if path == '/s':
        return 'search:/s'
    if path.startswith('/stores/'):
        return 'store:/stores/*'
    if path.startswith('/product-reviews/'):
        return 'reviews:/product-reviews/*'
    if path.endswith('/b') or path == '/b' or path == '/gp/browse.html':
        node = params.get('node')
        return f'/b?node={node}' if node else path
    if params.get('nodeId'):
        return f'{path}?nodeId={params["nodeId"]}'
    return path


def template(key: str | None) -> str | None:
    return key.split(':', 1)[0] if key and ':' in key else None


def key_path(key: str) -> str:
    """The URL path of a page key (what the agent compares with the current page)."""
    if template(key) == 'product':
        return '/dp/*'
    if template(key):
        return key.split(':', 1)[1]
    return key.split('?', 1)[0]


def canonical_url(key: str) -> str | None:
    if template(key):
        return None
    if key.startswith('/b?node='):
        return 'https://www.amazon.com/b/?node=' + key.split('=', 1)[1]
    return 'https://www.amazon.com' + key


def sensitive(key: str | None) -> bool:
    path = key_path(key or '') if key else ''
    return path == '/' or any(path.startswith(p) for p in SENSITIVE_PREFIXES)


def strict_labels(key: str | None) -> bool:
    """Account pages keep only navigation-vocabulary labels. The home page keeps its (mostly generic) links but,
    like account pages, never its text."""
    return sensitive(key) and key_path(key or '') != '/'


PERSONAL_LABEL = re.compile(r'\b(deliver(?:y|ing|s)? to|ship(?:ping)? to|hello|hi,|your location)\b|\b\d{5}(?:-\d{4})?\b', re.I)


def page_type(key: str | None) -> str:
    if not key:
        return 'unknown'
    t = template(key)
    if t:
        return {'product': 'product_page', 'search': 'search_results', 'store': 'brand_store', 'reviews': 'reviews'}[t]
    path = key_path(key)
    if path == '/':
        return 'home'
    if key.startswith('/b?node='):
        return 'department_or_category'
    if path.startswith(('/gp/help/customer/', '/hz/help/')):
        return 'help_article' if 'nodeId=' in key else 'help_home'
    if path.startswith('/hz/contact-us'):
        return 'customer_service'
    if path.startswith(('/gp/cart', '/cart')):
        return 'cart'
    if path.startswith(('/deals', '/gp/goldbox')):
        return 'deals'
    if sensitive(key):
        return 'account'
    return 'other'


def safe_url(url) -> bool:
    """May the explorer open this address?"""
    if not is_amazon(url):
        return False
    parts = urlsplit(str(url))
    if UNSAFE_PATH.search(parts.path) or any(k.lower() in parts.query.lower() for k in UNSAFE_QUERY):
        return False
    # Links that change settings through their address (language, currency), leave the site, or sign out.
    return not re.search(r'(sign-?out|logout|delete|remove|cancel|checkout|/buy/|language=|currency=|^/-/|redirect|'
                         r'/gp/r\.html|/gp/f\.html|switch-?account|/a/c/r/)', parts.path + '?' + parts.query, re.I)


def safe_to_click(label) -> bool:
    from browser_agent.agents.browser_prompt import BLOCKED_LABEL_TERMS
    text = ' '.join(str(label or '').split())
    return bool(text) and not UNSAFE_WORDS.search(text) and not any(t in text.lower() for t in BLOCKED_LABEL_TERMS)


def clean_label(label, *, on_sensitive_page: bool) -> str:
    """A link label safe to store: no greetings (account name), emails or long numbers; on account pages only
    navigation vocabulary. Returns '' when the label should not be stored."""
    from browser_agent.memory.simple_memory import navigation_label, safe_label
    if on_sensitive_page:
        return navigation_label(label, 80)
    text = safe_label(label, 80)
    return '' if '[redacted]' in text or PERSONAL_LABEL.search(text) else text


def norm(label) -> str:
    return ' '.join(str(label or '').split()).casefold()
