"""Build tasks/ebay_goals_gold.json: 50 eBay navigation tasks for the transfer test (memory learned on Amazon, used on
eBay). Same task types as the Amazon v4 set; 8 easy, 21 medium, 21 hard.

Answer keys were taken from pages checked in a browser on 23 Nov 2026:
  search    /sch/i.html?_nkw=<term>; sort _sop (15 = Price + Shipping: lowest first, 16 = highest first,
            10 = Time: newly listed); price _udlo (min) / _udhi (max); filters LH_BIN=1 (Buy It Now), LH_FS=1
            (Free Shipping), LH_Auction=1 (Auction), LH_ItemCondition=3 or 1000 (New)
  category  /b/<name>/<id>/bn_<number>  (keyed by the bn_ number)
  help      /help/...?id=<number>       (keyed by the id; articles do not open without it)

  python3 tasks/build_ebay_tasks.py
"""
import json
import re
from pathlib import Path

OUT = Path(__file__).resolve().parent / 'ebay_goals_gold.json'
EVAL = "Pass when the agent's final page is the gold page (deterministic page comparison)."
HOSTS = ['www.ebay.com']
SEARCH = r'^/sch/i\.html$'
SOURCE_PATTERN = 'Pattern: live results change, so any eBay results page with this search term and these settings counts.'
SOURCE_FIXED = 'Checked in a browser on 23 Nov 2026.'

CATS = {   # name: (address, bn number)
    'Electronics': ('/b/Electronics/bn_7000259124', '7000259124'),
    'Toys & Hobbies': ('/b/Toys-Hobbies/220/bn_1865497', '1865497'),
    'Home & Garden': ('/b/Home-Garden/11700/bn_1853126', '1853126'),
    'Sporting Goods': ('/b/Sporting-Goods/888/bn_1865031', '1865031'),
    'Cameras & Photo': ('/b/Cameras-Photo/625/bn_1865546', '1865546'),
    'Health & Beauty': ('/b/Health-Beauty/26395/bn_1865479', '1865479'),
    'Golf Equipment': ('/b/Golf-Equipment/1513/bn_1849088', '1849088'),
    'Camping & Hiking': ('/b/Camping-Hiking-Equipment/16034/bn_1959887', '1959887'),
    'Headphones': ('/b/Headphones/112529/bn_879608', '879608'),
    'Makeup': ('/b/Makeup-Products/31786/bn_1865570', '1865570'),
    'Home Décor': ('/b/Home-Decor/10033/bn_1849733', '1849733'),
    'Building Toys': ('/b/Building-Toys/183446/bn_1865257', '1865257'),
    'Fishing': ('/b/Fishing-Equipment-Supplies/1492/bn_1851047', '1851047'),
    'Bedding': ('/b/Bedding/20444/bn_1864382', '1864382'),
    'Digital Cameras': ('/b/Digital-Cameras/31388/bn_779', '779'),
    'Fragrances': ('/b/Fragrances/180345/bn_1853074', '1853074'),
    'Board Games': ('/b/Board-Games/2550/bn_1914339', '1914339'),
}
HELP = {   # article: (address, id, help topic)
    'Automatic bidding': ('/help/buying/bidding/automatic-bidding', '4014', 'Buying'),
    'Making a Best Offer': ('/help/buying/buy-now/making-best-offer', '4019', 'Buying'),
    'Saved searches': ('/help/buying/search-tips/saved-searches', '4051', 'Buying'),
    'eBay gift cards': ('/help/buying/paying-items/ebay-gift-cards', '4640', 'Buying'),
    'Tracking your item': ('/help/buying/shipping-delivery/tracking-item', '4027', 'Buying'),
    'Protecting your account': ('/help/account/protecting-account/protecting-account', '4192', 'Account'),
    'Retracting a bid': ('/help/buying/bidding/retracting-bid', '4013', 'Buying'),
    'Your Watchlist': ('/help/buying/search-tips/watchlist', '4046', 'Buying'),
    'Messages': ('/help/account/messages/messages', '4194', 'Account'),
    'Changing your username': ('/help/account/changing-account-settings/changing-username', '4198', 'Account'),
}
TOPICS = {'Buying': r'^/help/buying/?$', 'Account': r'^/help/account/?$'}
SORTS = {'15': 'Price + Shipping: lowest first', '16': 'Price + Shipping: highest first', '10': 'Time: newly listed'}
FILTERS = {   # name: (parameter, rule, wording)
    'bin': ('LH_BIN', '^1$', 'showing Buy It Now listings only'),
    'fs': ('LH_FS', '^1$', 'filtered to Free Shipping'),
    'auction': ('LH_Auction', '^1$', 'showing Auction listings only'),
    'new': ('LH_ItemCondition', r'(^|\|)(3|1000)(\||$)', 'filtered to New condition'),
}


def term_rule(term):
    words = term.lower().replace('-', ' ').split()
    last = re.escape(words[-1][:-1] if words[-1].endswith('s') and len(words[-1]) > 3 else words[-1]) + 's?'
    return r'\W*'.join([re.escape(w) for w in words[:-1]] + [last])


def cat_gold(name, via=None):
    path, bn = CATS[name]
    g = {'kind': 'fixed', 'hosts': HOSTS, 'path': rf'/bn_{bn}(/|$)', 'url': 'https://www.ebay.com' + path, 'source': SOURCE_FIXED}
    if via:
        g['via'] = [{'label': via, 'hosts': HOSTS, 'path': rf'/bn_{CATS[via][1]}(/|$)'}]
    return g


def help_gold(name, via=None):
    path, hid, _ = HELP[name]
    g = {'kind': 'fixed', 'hosts': HOSTS, 'path': r'^/help/', 'params': {'id': f'^{hid}$'},
         'url': f'https://www.ebay.com{path}?id={hid}', 'source': SOURCE_FIXED + ' Keyed by the article id.'}
    if via:
        g['via'] = [{'label': f'{via} help topic', 'hosts': HOSTS, 'path': TOPICS[via]}]
    return g


def search(term, settings):
    """settings: list of ('sort', code) / ('max', $) / ('min', $) / ('filter', name). Returns (gold, wording list)."""
    params, words = {'_nkw': term_rule(term)}, []
    for kind, value in settings:
        if kind == 'sort':
            params['_sop'] = f'^{value}$'
            words.append(f'sorted by "{SORTS[value]}"')
        elif kind == 'max':
            params['_udhi'] = {'max': value}
            words.append(f'with the maximum price set to ${value}')
        elif kind == 'min':
            params['_udlo'] = {'min': value}
            words.append(f'with the minimum price set to ${value}')
        else:
            param, rule, text = FILTERS[value]
            params[param] = rule
            words.append(text)
    return {'kind': 'pattern', 'hosts': HOSTS, 'path': SEARCH, 'params': params, 'source': SOURCE_PATTERN}, words


def join(words):
    return words[0] if len(words) == 1 else ', '.join(words[:-1]) + ' and ' + words[-1]


def build():
    t = []

    def add(diff, category, family, goal, gold, steps):
        t.append({'difficulty': diff, 'category': category, 'family': family, 'goal': goal, 'expected_steps': steps,
                  'gold_page': gold, 'evaluation': EVAL})

    # ---------------- easy (8)
    for name in ('Electronics', 'Toys & Hobbies', 'Home & Garden'):
        add('easy', 'shopping_navigation', 'department_page', f'Go to the {name} category page on eBay.', cat_gold(name), '2-3')
    add('easy', 'customer_service', 'help_home', "From the eBay home page, open the Help & Contact page.",
        {'kind': 'fixed', 'hosts': HOSTS, 'path': r'^/help/home/?$', 'url': 'https://www.ebay.com/help/home', 'source': SOURCE_FIXED}, '2-3')
    add('easy', 'shopping_navigation', 'all_categories', "Open eBay's Shop by Category page that lists all categories.",
        {'kind': 'fixed', 'hosts': HOSTS, 'path': r'^/n/all-categories', 'url': 'https://www.ebay.com/n/all-categories', 'source': SOURCE_FIXED}, '2-3')
    for term in ('desk lamp', 'yoga mat', 'bluetooth speaker'):
        gold, _ = search(term, [])
        add('easy', 'comparison_and_filters', 'search_plain', f'Search eBay for "{term}" and finish on the results page.', gold, '2-3')

    # ---------------- medium (21)
    for name in ('Automatic bidding', 'Making a Best Offer', 'Saved searches', 'eBay gift cards', 'Tracking your item',
                 'Protecting your account'):
        add('medium', 'customer_service', 'help_article', f'Go to the eBay Help page "{name}".', help_gold(name), '3-5')
    for name in ('Golf Equipment', 'Camping & Hiking', 'Headphones', 'Makeup', 'Home Décor', 'Building Toys'):
        add('medium', 'shopping_navigation', 'category_page',
            f'Go to the eBay {name} category page (a category page, not search results).', cat_gold(name), '3-5')
    one = [('ceramic mug', [('sort', '15')]), ('backpack', [('sort', '16')]), ('wireless mouse', [('sort', '10')]),
           ('water bottle', [('max', 20)]), ('mechanical keyboard', [('min', 50)]), ('phone case', [('filter', 'bin')]),
           ('hdmi cable', [('filter', 'fs')]), ('tripod', [('filter', 'new')]), ('wall clock', [('filter', 'auction')])]
    for term, settings in one:
        gold, words = search(term, settings)
        add('medium', 'comparison_and_filters', 'search_1_' + settings[0][0], f'Search eBay for "{term}" and finish on the results page {words[0]}.', gold, '3-5')

    # ---------------- hard (21)
    for parent, child in (('Sporting Goods', 'Fishing'), ('Home & Garden', 'Bedding'), ('Cameras & Photo', 'Digital Cameras'),
                          ('Health & Beauty', 'Fragrances'), ('Toys & Hobbies', 'Board Games')):
        add('hard', 'shopping_navigation', 'category_chain',
            f'Go to the eBay {parent} category page, then open its {child} category and finish there (category pages, not search results).',
            cat_gold(child, via=parent), '4-6')
    for name in ('Retracting a bid', 'Your Watchlist', 'Messages', 'Changing your username'):
        topic = HELP[name][2]
        add('hard', 'customer_service', 'help_chain',
            f'From eBay\'s Help & Contact page, open the "{topic}" help topic, then open the "{name}" article from it.',
            help_gold(name, via=topic), '4-6')
    two = [('desk lamp', [('max', 30), ('sort', '15')]), ('headphones', [('filter', 'new'), ('sort', '16')]),
           ('coffee grinder', [('filter', 'bin'), ('sort', '15')]), ('camping lantern', [('filter', 'fs'), ('max', 25)]),
           ('bike lock', [('min', 20), ('sort', '10')]), ('board game', [('filter', 'new'), ('max', 40)]),
           ('laptop sleeve', [('filter', 'fs'), ('sort', '15')]), ('flash drive', [('filter', 'bin'), ('min', 15)])]
    for term, settings in two:
        gold, words = search(term, settings)
        add('hard', 'comparison_and_filters', 'search_2', f'Search eBay for "{term}", then finish on the results page {join(words)}.', gold, '5-8')
    three = [('plant pot', [('filter', 'new'), ('max', 25), ('sort', '15')]),
             ('sunglasses', [('filter', 'fs'), ('filter', 'bin'), ('sort', '16')]),
             ('french press', [('filter', 'new'), ('min', 20), ('sort', '15')]),
             ('dumbbells', [('filter', 'bin'), ('max', 60), ('sort', '10')])]
    for term, settings in three:
        gold, words = search(term, settings)
        add('hard', 'comparison_and_filters', 'search_3', f'Search eBay for "{term}", then finish on the results page {join(words)}.', gold, '7-10')

    order = {'easy': 0, 'medium': 1, 'hard': 2}
    t.sort(key=lambda x: order[x['difficulty']])
    for i, task in enumerate(t, 1):
        task['id'] = f'e-{i:03d}'
        task['site'] = 'ebay'
    keys = ['id', 'site', 'difficulty', 'category', 'family', 'goal', 'expected_steps', 'gold_page', 'evaluation']
    return [{k: x[k] for k in keys} for x in t]


def main():
    tasks = build()
    from collections import Counter
    data = {'version': 1.0, 'site': 'ebay',
            'description': '50 eBay navigation tasks for the transfer test: does memory learned on Amazon help on eBay? '
                           'Answer keys from pages checked in a browser on 23 Nov 2026.',
            'difficulty_counts': dict(Counter(x['difficulty'] for x in tasks)), 'tasks': tasks}
    OUT.write_text(json.dumps(data, indent=1, ensure_ascii=False) + '\n')
    print(OUT, len(tasks), data['difficulty_counts'])


if __name__ == '__main__':
    main()
