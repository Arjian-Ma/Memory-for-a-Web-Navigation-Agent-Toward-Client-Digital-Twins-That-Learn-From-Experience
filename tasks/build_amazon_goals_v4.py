"""Build tasks/amazon_goals_v4_gold.json: 200 new navigation tasks (v4-001 .. v4-200) for the 250-task evaluation.

Fixed answer pages come only from pages the site-map explorer actually loaded (site_map/site_map.sqlite3, visits > 0);
search tasks use pattern answer keys on the results-page URL, like v3-026..v3-049. Each task has a family and a
split: "seen" (memory may learn it) or "heldout" (memory never learns it; a sibling in the same family is seen).
Re-running gives the same file (fixed seed).

  python3 tasks/build_amazon_goals_v4.py            # writes the file and prints the counts
"""
import json
import random
import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SITE_MAP = ROOT / 'site_map' / 'site_map.sqlite3'
OUT = ROOT / 'tasks' / 'amazon_goals_v4_gold.json'
ALL = ROOT / 'tasks' / 'amazon_goals_250.json'      # v3 (50, all seen) + v4 (200)
V3 = ROOT / 'tasks' / 'amazon_goals_v3_gold.json'
EVAL = "Pass when the agent's final page is the gold page (deterministic page comparison)."
NO_CHANGE = ' Do not change any setting, list, order or address.'
SOURCE_MAP = 'Observed by the site-map explorer (site_map/site_map.sqlite3): the page loaded with this title.'
SOURCE_PATTERN = 'Pattern: live results change, so any page of this type with these refinements counts.'
HELP_PATH = r'^/gp/help/customer/display\.html'
DEPT_PATH = r'^/gp/browse\.html|(^|/)b(/|$)'
SEARCH_PATH = r'^/s/?$'
COUNTS = {'easy': 30, 'medium': 85, 'hard': 85}

# Search products: (term, typical price in $). None of them is used by v3.
PRODUCTS = [
    ('yoga mat', 25), ('wireless mouse', 20), ('bluetooth speaker', 40), ('coffee grinder', 30), ('phone stand', 15),
    ('laptop sleeve', 20), ('mechanical keyboard', 60), ('throw pillow', 20), ('shower curtain', 20),
    ('cutting board', 25), ('french press', 25), ('hiking socks', 15), ('running shoes', 70), ('umbrella', 20),
    ('electric toothbrush', 40), ('headphones', 50), ('webcam', 40), ('monitor stand', 30), ('extension cord', 15),
    ('led strip lights', 20), ('tea kettle', 35), ('wall clock', 25), ('bath towels', 30), ('picture frame', 15),
    ('dog leash', 15), ('cat toy', 10), ('bike lock', 25), ('camping lantern', 25), ('sunglasses', 20),
    ('wallet', 20), ('scissors', 10), ('stapler', 12), ('whiteboard', 30), ('air fryer', 80), ('blender', 50),
    ('frying pan', 30), ('chef knife', 35), ('storage bins', 25), ('hangers', 20), ('door mat', 20),
    ('candles', 15), ('jigsaw puzzle', 20), ('board game', 30), ('soccer ball', 20), ('resistance bands', 15),
    ('jump rope', 10), ('water filter pitcher', 30), ('travel pillow', 20), ('luggage scale', 12),
    ('phone charger', 15), ('dish rack', 25), ('ice cube tray', 10), ('mouse pad', 12), ('hdmi cable', 12),
    ('flash drive', 15), ('tripod', 30), ('ring light', 30), ('pillowcases', 15), ('lunch box', 20),
    ('pencil case', 10), ('laundry basket', 25), ('wall hooks', 10), ('bookends', 15), ('coasters', 12),
    ('oven mitts', 12), ('measuring cups', 12), ('salad spinner', 25), ('kitchen timer', 10),
    ('tape measure', 12), ('flashlight', 20), ('screwdriver set', 25), ('garden hose', 30), ('bird feeder', 25),
    ('wind chimes', 20), ('bath mat', 20), ('soap dispenser', 15), ('alarm clock', 20), ('night light', 12),
    ('desk organizer', 20), ('file folders', 12), ('sticky notes', 10), ('gel pens', 10), ('drawing pad', 12),
    ('watercolor paint set', 20), ('knitting needles', 15), ('tennis balls', 10), ('foam roller', 20),
    ('dumbbells', 40), ('cooler bag', 25), ('hammock', 40), ('sleeping bag', 50), ('rain jacket', 50),
    ('beanie', 15), ('scarf', 20), ('slippers', 25), ('phone case', 15), ('screen protector', 10),
    ('car phone mount', 20), ('tire pressure gauge', 12), ('pet bed', 30), ('fish tank', 50),
    ('bird cage', 50), ('hamster wheel', 15), ('cat scratching post', 30), ('dog bowl', 15),
]
SORTS = {'price-asc-rank': 'Price: Low to High', 'price-desc-rank': 'Price: High to Low',
         'review-rank': 'Avg. Customer Review'}

# Category pages chosen by hand from the site map: stable product categories, no seasonal or promotion pages.
TOP_DEPARTMENTS = ['Pet Supplies', 'Sports & Outdoors', 'Toys & Games', 'Computers & Accessories', 'Home Audio',
                   'Appliances', 'Software', 'Furniture', 'Luggage & Travel Gear', 'Power & Hand Tools',
                   'Electronics', 'Clothing, Shoes & Jewelry', 'Grocery', 'Office Electronics']
CATEGORIES = ['Cat Food', 'Cat Toys', 'Cat Beds', 'Cat Treats', 'Cat Litter & Housebreaking', 'Cat Health Supplies',
              'Cat Feeding & Watering Supplies', 'Dog Food', 'Dog Toys', 'Dog Treats', 'Dog Beds & Furniture',
              'Dog Health Supplies', 'Dog Apparel & Accessories', 'Dog Housebreaking Supplies', 'Birds',
              'Fish & Aquatic Pets', 'Reptiles & Amphibians', 'Small Animals', 'Horses', 'Table Lamps', 'Floor Lamps',
              'Lamp Shades', 'Lamp Sets', 'Ceiling Light Fixtures', 'Wall Light Fixtures', 'Light bulbs',
              'Ceiling Fans & Accessories', 'Novelty Lighting', 'Hand Tools', 'Power Tools', 'Tool Boxes', 'Tool Bags',
              'Tool Sets', 'Tool Aprons', 'Ladders', 'Measuring & Layout Tools', 'Welding & Soldering', 'Air Tools',
              'Gardening Hand Tools', 'Gardening & Lawn Care', 'Manual Weeders', 'Garden Hoes', 'Insulated Bottles',
              'Water Bottles', 'Over-Ear Headphones', 'Noise-Canceling Headphones', 'Earbud & In-Ear Headphones',
              'On-Ear Headphones', 'Sport Headphones', 'Wireless Speakers', 'Projectors', 'Monitors',
              'Networking Products', 'Data Storage and Drives', 'Computer Components', 'Desktops',
              'Streaming Media Players', 'Remote Controls', 'Area Rugs', 'Mattresses', 'Fishing', 'Hunting',
              'Cycling', 'Golf', 'Fitness', 'Turntables & Accessories', 'Home Theater Systems', 'Tablets', 'Laptops',
              'Tool Organizers', 'Lamps, Bases & Shades', 'Lighting & Ceiling Fans', 'Cats', 'Dogs',
              'Headphones & Earbuds', 'Speakers', 'Home Theater Audio', 'Computer Accessories & Peripherals',
              'Safety & Security', 'Kitchen & Bath Fixtures', 'Painting Supplies & Wall Treatments',
              'Storage & Home Organization', 'Electronics Accessories & Supplies', 'Woodworking Shop',
              'Outdoor Lighting Products', 'Personal Care', 'Televisions', 'Home Audio Accessories', 'Gaming Computers',
              'Surround Sound Systems', 'Home Audio Subwoofers', 'Floorstanding Speakers', 'Bathroom Fixtures',
              'Kitchen Fixtures', 'Building Supplies', 'Hardware', 'Electrical Equipment', 'Power Tool Parts & Accessories',
              'Pumps & Plumbing Equipment', 'Paper & Printable Media', 'Electronics Mounts', 'Wireless Audio Receivers & Adapters']
CHILDREN = {
    'Pet Supplies': ['Cats', 'Dogs', 'Birds', 'Fish & Aquatic Pets', 'Reptiles & Amphibians', 'Small Animals', 'Horses'],
    'Cats': ['Cat '], 'Dogs': ['Dog '], 'Headphones & Earbuds': ['Headphones'], 'Lamps, Bases & Shades': ['Lamp'],
    'Lighting & Ceiling Fans': ['Light', 'Lamp', 'Ceiling'], 'Power & Hand Tools': ['Tool', 'Welding', 'Measuring'],
    'Home Audio': ['Speaker', 'Subwoofer', 'Turntable', 'Home Theater', 'Surround'],
    'Home Theater Audio': ['Speaker', 'Subwoofer', 'Surround'],
    'Computers & Accessories': ['Monitors', 'Networking', 'Data Storage', 'Computer Components', 'Desktops',
                                'Laptops', 'Tablets', 'Gaming Computers', 'Computer Accessories'],
    'Sports & Outdoors': ['Fishing', 'Hunting', 'Cycling', 'Golf', 'Fitness'],
    'Gardening & Lawn Care': ['Garden', 'Weeder', 'Hoe'], 'Kitchen & Bath Fixtures': ['Fixtures'],
    'Electronics': ['Projectors', 'Televisions', 'Streaming', 'Remote', 'Headphones', 'Electronics Accessories'],
    'Tool Organizers': ['Tool Boxes', 'Tool Bags', 'Tool Aprons'],
}
# department -> products that belong in it (used by "department page, then search" tasks)
DEPT_PRODUCTS = {
    'Pet Supplies': [('dog bowl', 15), ('cat scratching post', 30)], 'Sports & Outdoors': [('foam roller', 20), ('sleeping bag', 50)],
    'Toys & Games': [('board game', 30), ('jigsaw puzzle', 20)], 'Computers & Accessories': [('mouse pad', 12), ('flash drive', 15)],
    'Home Audio': [('bluetooth speaker', 40)], 'Appliances': [('air fryer', 80)], 'Furniture': [('desk organizer', 20)],
    'Luggage & Travel Gear': [('travel pillow', 20)], 'Power & Hand Tools': [('screwdriver set', 25)],
    'Electronics': [('hdmi cable', 12)],
}
HELP_HUBS = ['Shipping and Delivery', 'Returns and Refunds', 'Security and Privacy', 'Site Features', 'Ordering',
             'Recommendations', 'Amazon.com Privacy Notice', 'Searching and Browsing for Items', 'Your Account',
             'Managing Your Account', 'Amazon Prime', 'Accessibility']
HELP_SKIP = re.compile(r'Help & Contact|Card|Visa|Credit|Financ|Payment|Terms|Conditions|Agreement|Licensing|Nova\.|'
                       r'Conditions of Use|Notice$|Disclosure', re.I)
V3_HELP = ['Print an Invoice', 'Returns and Refunds', 'Shipping and Delivery', 'Lists', 'Device Support',
           'Refund Status', 'Return Policy', 'Refund Timelines', 'Delayed Deliveries']   # v3 answer pages
FOOTER = ['Conditions of Use', 'Amazon.com Privacy Notice', 'Consumer Health Data Privacy Disclosure']
ACCOUNT_PAGES = [  # (path rule, page described in the goal, title rule or None, difficulty)
    (r'^/hz/mycd/digital-console/alldevices', 'the Devices tab of Manage Your Content and Devices', None, 'easy'),
    (r'^/preferences/cpc/homepage/deals-recommendation', 'the "Deals and recommendations" notification preferences', None, 'easy'),
    (r'^/preferences/cpc/homepage/reviews-follows', 'the "Reviews and follows" notification preferences', None, 'easy'),
    (r'^/hz/mycd/digital-console/privacysettings', 'the Privacy Settings tab of Manage Your Content and Devices', None, 'medium'),
    (r'^/preferences/cpc/homepage/general-settings', 'the general settings tab of the notification preferences', None, 'medium'),
    (r'^/gp/video/settings/playback', 'the Prime Video playback settings', 'Prime Video', 'medium'),
    (r'^/gp/video/settings/subtitles', 'the Prime Video subtitles settings', 'Prime Video', 'medium'),
    (r'^/gp/video/settings/language', 'the Prime Video language settings', 'Prime Video', 'medium'),
    (r'^/gp/video/settings/communications', 'the Prime Video communications settings', 'Prime Video', 'medium'),
    (r'^/gp/video/settings/your-devices', 'the Prime Video "Your Devices" settings', 'Prime Video', 'medium'),
]


def term_rule(term: str) -> str:
    """'water filter pitcher' -> water\\W*filter\\W*pitchers? (also matches 'water-filter pitchers')."""
    words = term.lower().replace('-', ' ').split()
    last = re.escape(words[-1][:-1] if words[-1].endswith('s') and len(words[-1]) > 3 else words[-1]) + 's?'
    return r'\W*'.join([re.escape(w) for w in words[:-1]] + [last])


def nice_price(p: float) -> int:
    step = 5 if p <= 40 else 10
    return max(step, int(round(p / step) * step))


def help_title(title: str) -> str:
    return re.sub(r'\s*-\s*Amazon Customer Service\s*$', '', title).strip()


def dept_name(title: str):
    t = title.strip()
    for pat in (r'^Amazon\.com\s*:\s*:?\s*(.+)$', r'^(.+?)\s*[:|]\s*Amazon\.com$', r'^(.+?) on Amazon\.com$'):
        m = re.match(pat, t)
        if m:
            name = m.group(1).split(':')[0].strip()
            return re.sub(r'\s+-\s+(Computers & Accessories|Home Audio|Home Audio Accessories|Outdoors|Sports|'
                          r'Team Sports|Television & Video|Computers & Tablets|Storage & Organization)$', '', name)
    return None


def load_site_map():
    con = sqlite3.connect(f'file:{SITE_MAP}?mode=ro', uri=True)
    pages = {k: {'title': t or '', 'type': ty, 'visits': v}
             for k, t, ty, v in con.execute('SELECT page_key, title, page_type, visits FROM pages')}
    links = defaultdict(set)
    for f, t in con.execute('SELECT from_page, to_page FROM links WHERE to_page IS NOT NULL'):
        if f != t:
            links[f].add(t)
    con.close()
    return pages, links


def build():
    rng = random.Random(20261120)
    pages, links = load_site_map()
    v3 = json.loads(V3.read_text())['tasks']
    used_nodes = set(re.findall(r'"\^([A-Za-z0-9]{6,})\$"', json.dumps([t['gold_page'] for t in v3])))

    helps = {}     # article title -> page key (first node id seen)
    for k, p in sorted(pages.items()):
        if p['type'] == 'help_article' and p['visits'] > 0 and 'nodeId=' in k and p['title']:
            name = help_title(p['title'])
            if (name and k.split('nodeId=')[1] not in used_nodes and len(name) <= 60
                    and not any(v in name for v in V3_HELP)):
                helps.setdefault(name, k)
    depts = {}     # category name -> page key
    for k, p in sorted(pages.items()):
        if p['type'] == 'department_or_category' and p['visits'] > 0 and re.match(r'^/b\?node=\d+$', k):
            name = dept_name(p['title'])
            if name and k.split('=')[1] not in used_nodes:
                depts.setdefault(name, k)

    def help_gold(name, via=None):
        g = {'kind': 'fixed', 'path': HELP_PATH, 'title': '^' + re.escape(name) + r'(\s*-|$)',
             'url': 'https://www.amazon.com' + helps[name],
             'source': SOURCE_MAP + ' Keyed by title, so any node id showing this article counts.'}
        if via:
            g['via'] = [{'label': via, 'path': HELP_PATH, 'title': '^' + re.escape(via) + r'(\s*-|$)'}]
        return g

    def node_rule(name):
        return {'node': '^' + depts[name].split('=')[1] + '$'}

    def dept_gold(name, via=None):
        g = {'kind': 'fixed', 'path': DEPT_PATH, 'params': node_rule(name),
             'url': 'https://www.amazon.com' + depts[name], 'source': SOURCE_MAP}
        if via:
            g['via'] = [{'label': via, 'path': DEPT_PATH, 'params': node_rule(via)}]
        return g

    tasks, finals = [], set()

    def add(difficulty, category, family, goal, gold, steps, final):
        if final in finals or sum(t['difficulty'] == difficulty for t in tasks) >= COUNTS[difficulty]:
            return 0
        finals.add(final)
        tasks.append({'difficulty': difficulty, 'category': category, 'family': family, 'goal': goal,
                      'expected_steps': steps, 'gold_page': gold, 'evaluation': EVAL})
        return 1

    def search_gold(params, via=None, path=SEARCH_PATH, source=SOURCE_PATTERN):
        g = {'kind': 'pattern', 'path': path}
        if params:
            g['params'] = params
        if via:
            g['via'] = via
        g['source'] = source
        return g

    reserved = {t for v in DEPT_PRODUCTS.values() for t, _ in v}
    products = [p for p in PRODUCTS if p[0] not in reserved]
    rng.shuffle(products)
    pool = iter(products)

    def refine(term, price, kinds):
        params, words = {'k': term_rule(term)}, []
        for kind in kinds:
            if kind == 'stars':
                params['rh'] = 'p_72'
                words.append('filtered to 4 Stars & Up')
            elif kind == 'max':
                cap = nice_price(price)
                params['high-price'] = {'max': cap}
                words.append(f'with the maximum price set to at most ${cap}')
            elif kind == 'min':
                floor = nice_price(price)
                params['low-price'] = {'min': floor}
                words.append(f'with the minimum price set to at least ${floor}')
            else:
                params['s'] = '^' + kind + '$'
                words.append(f'sorted by {SORTS[kind]}')
        return params, words

    # ---------------- EASY (30): top departments, footer pages, account pages, plain searches
    for name in [d for d in TOP_DEPARTMENTS if d in depts][:10]:
        add('easy', 'shopping_navigation', 'department_page', f'Go to the {name} department page.',
            dept_gold(name), '2-4', depts[name])
    for name in FOOTER:
        if name in helps:
            add('easy', 'customer_service', 'footer_page',
                f'From the Amazon home page, use the link in the page footer to open the {name} page.',
                help_gold(name), '2-3', helps[name])
    for path, label, title, diff in ACCOUNT_PAGES:
        if diff == 'easy':
            g = {'kind': 'fixed', 'path': path, 'url': 'https://www.amazon.com' + path.lstrip('^'), 'source': SOURCE_MAP}
            add('easy', 'preferences_and_settings', 'account_page', f'Go to {label}.' + NO_CHANGE, g, '3-5', path)
    while sum(t['difficulty'] == 'easy' for t in tasks) < COUNTS['easy']:
        term, _ = next(pool)
        add('easy', 'comparison_and_filters', 'search_plain', f'Search for "{term}" and finish on the results page.',
            search_gold({'k': term_rule(term)}), '2-3', 'k:' + term)

    # Help: articles linked from a topic page (for chains) and the rest (direct)
    help_keys = set(helps.values())
    inbound = Counter(t for f in help_keys for t in links.get(f, set()) if t in help_keys)
    chained_help = []
    for hub in HELP_HUBS:
        if hub not in helps:
            continue
        kids = sorted(n for n, k in helps.items() if k in links.get(helps[hub], set()) and n != hub
                      and n not in HELP_HUBS and not HELP_SKIP.search(n) and inbound[k] <= 6)
        rng.shuffle(kids)
        chained_help += [(hub, k) for k in kids[:4]]
    rng.shuffle(chained_help)
    chained_help = chained_help[:20]
    in_chain = {k for _, k in chained_help}
    direct_help = sorted(n for n in helps if n not in in_chain and n not in HELP_HUBS and n not in FOOTER
                         and not HELP_SKIP.search(n))
    rng.shuffle(direct_help)

    # Categories: parent -> child pairs where the parent page links to the child (and not back, so it is a real level)
    cats = [c for c in CATEGORIES if c in depts]
    pairs = [(p, c) for p in CHILDREN if p in depts for c in cats
             if c != p and any(w in c + ' ' for w in CHILDREN[p]) and depts[c] in links.get(depts[p], set())]
    rng.shuffle(pairs)
    chained_dept, used, per_parent = [], set(), Counter()
    for p, c in pairs:
        if c in used or p in used or per_parent[p] >= 3:
            continue
        chained_dept.append((p, c))
        used.add(c)
        per_parent[p] += 1
        if len(chained_dept) == 20:
            break
    direct_cats = [c for c in cats if c not in used]
    rng.shuffle(direct_cats)

    # ---------------- MEDIUM (85): help article, category page, account page, search + 1 refinement
    n = 0
    for name in direct_help:
        n += add('medium', 'customer_service', 'help_article', f'Go to the Amazon Help page "{name}".',
                 help_gold(name), '3-5', helps[name])
        if n == 25:
            break
    n = 0
    for name in direct_cats:
        n += add('medium', 'shopping_navigation', 'category_page',
                 f'Go to the {name} category page (a department category page, not search results).',
                 dept_gold(name), '3-6', depts[name])
        if n == 25:
            break
    for path, label, title, diff in ACCOUNT_PAGES:
        if diff == 'medium':
            g = {'kind': 'fixed', 'path': path, 'url': 'https://www.amazon.com' + path.lstrip('^'), 'source': SOURCE_MAP}
            if title:
                g['title'] = title
            add('medium', 'preferences_and_settings', 'account_page', f'Go to {label}.' + NO_CHANGE, g, '3-6', path)
    one = ['stars', 'max', 'min', 'price-asc-rank', 'price-desc-rank', 'review-rank']
    n = 0
    while sum(t['difficulty'] == 'medium' for t in tasks) < COUNTS['medium']:
        term, price = next(pool)
        kind = one[n % len(one)]
        n += 1
        params, words = refine(term, price, [kind])
        hint = ' (the nearest slider step is fine)' if kind in ('max', 'min') else ''
        add('medium', 'comparison_and_filters', f'search_1_{kind}',
            f'Search for "{term}" and finish on the results page {words[0]}{hint}.', search_gold(params), '3-5',
            'k:' + term)

    # ---------------- HARD (85): help chain, category chain, search + 2 or 3 refinements, department then search,
    # refined search then a product page
    for hub, name in chained_help:
        add('hard', 'customer_service', 'help_chain',
            f'From the Help & Contact Us page, open the "{hub}" help page, then open the "{name}" article from it.',
            help_gold(name, via=hub), '4-7', helps[name])
    for parent, child in chained_dept:
        add('hard', 'shopping_navigation', 'category_chain',
            f'Go to the {parent} category page, then open its {child} category and finish there '
            '(category pages, not search results).', dept_gold(child, via=parent), '4-7', depts[child])
    dept_search = [(d, term) for d, items in DEPT_PRODUCTS.items() if d in depts for term, _ in items][:10]
    for i, (dept, term) in enumerate(dept_search):
        sort = list(SORTS)[i % 3]
        add('hard', 'multi_step_research', 'department_then_search',
            f'Go to the {dept} department page, then search for "{term}" and finish on the results sorted by {SORTS[sort]}.',
            search_gold({'k': term_rule(term), 's': '^' + sort + '$'},
                        via=[{'label': dept, 'path': DEPT_PATH, 'params': node_rule(dept)}],
                        source=SOURCE_PATTERN + ' The run must pass through the department page first.'),
            '5-8', 'k:' + term)
    for i in range(6):
        term, price = next(pool)
        kinds = [('stars', 'max', 'price-asc-rank'), ('stars', 'min', 'review-rank')][i % 2]
        params, words = refine(term, price, list(kinds))
        add('hard', 'comparison_and_filters', 'search_3',
            f'Search for "{term}", then finish on the results page {words[0]}, {words[1]} and {words[2]}.',
            search_gold(params), '7-10', 'k:' + term)
    for i in range(5):
        term, price = next(pool)
        params, _ = refine(term, price, ['stars', 'price-asc-rank'])
        add('hard', 'multi_step_research', 'search_then_product',
            f'Search for "{term}", filter to 4 Stars & Up, sort by Price: Low to High, and finish on the product '
            'page of one of those results. Do not add anything to the cart.',
            search_gold(None, via=[{'label': 'refined results', 'path': SEARCH_PATH, 'params': params}],
                        path=r'/dp/|/gp/aw/d/|/gp/product/',
                        source='Pattern: any product page counts after passing through the refined results.'),
            '6-9', 'k:' + term)
    two = [('stars', 'price-asc-rank'), ('stars', 'review-rank'), ('max', 'stars'), ('min', 'review-rank'),
           ('max', 'price-desc-rank'), ('min', 'stars'), ('stars', 'price-desc-rank'), ('max', 'review-rank')]
    i = 0
    while sum(t['difficulty'] == 'hard' for t in tasks) < COUNTS['hard']:
        term, price = next(pool)
        kinds = two[i % len(two)]
        i += 1
        params, words = refine(term, price, list(kinds))
        add('hard', 'comparison_and_filters', 'search_2_' + '_'.join(kinds),
            f'Search for "{term}", then finish on the results page {words[0]} and {words[1]}.',
            search_gold(params), '5-8', 'k:' + term)

    # ids and splits: alternate within each family, so every held-out task has a seen sibling
    order = {'easy': 0, 'medium': 1, 'hard': 2}
    tasks.sort(key=lambda t: (order[t['difficulty']], t['family']))
    count, first, total = Counter(), {}, Counter()
    for i, t in enumerate(tasks, 1):
        t['id'] = f'v4-{i:03d}'
        if t['family'] not in first:    # odd-sized families start with whichever split is behind
            first[t['family']] = 'seen' if total['seen'] <= total['heldout'] else 'heldout'
        other = 'heldout' if first[t['family']] == 'seen' else 'seen'
        t['split'] = first[t['family']] if count[t['family']] % 2 == 0 else other
        count[t['family']] += 1
        total[t['split']] += 1
    keys = ['id', 'difficulty', 'category', 'family', 'split', 'goal', 'expected_steps', 'gold_page', 'evaluation']
    return [{k: t[k] for k in keys} for t in tasks]


def main():
    tasks = build()
    data = {'version': 4.0,
            'description': f'{len(tasks)} new navigation tasks for the 250-task evaluation (with the 50 v3 tasks). '
                           'Fixed answer pages were loaded by the site-map explorer; search tasks use URL patterns. '
                           'split: seen tasks may be learned by memory, heldout tasks never are.',
            'difficulty_counts': dict(Counter(t['difficulty'] for t in tasks)),
            'split_counts': dict(Counter(t['split'] for t in tasks)), 'tasks': tasks}
    OUT.write_text(json.dumps(data, indent=1, ensure_ascii=False) + '\n')
    v3 = [dict(t, family=t['category'], split='seen') for t in json.loads(V3.read_text())['tasks']]
    both = v3 + tasks
    ALL.write_text(json.dumps({'version': 4.0, 'description': '250 tasks: the 50 v3 tasks (all seen) and the 200 v4 tasks.',
                               'difficulty_counts': dict(Counter(t['difficulty'] for t in both)),
                               'split_counts': dict(Counter(t['split'] for t in both)), 'tasks': both},
                              indent=1, ensure_ascii=False) + '\n')
    print(OUT, len(tasks), data['difficulty_counts'], data['split_counts'])
    print(ALL, len(both), dict(Counter(t['difficulty'] for t in both)), dict(Counter(t['split'] for t in both)))
    for key, n in sorted(Counter((t['difficulty'], t['family']) for t in tasks).items()):
        print(f'  {key[0]:6} {key[1]:32} {n}')


if __name__ == '__main__':
    main()
