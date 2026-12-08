"""Build tasks/amazon_goals_v3_gold.json: 50 navigation tasks whose gold answer is a target page.

A task passes when the page the agent finishes on is the gold page. The judge compares pages
deterministically (browser_agent/evaluation/amazon_judge.py: compare_page, gold_page_verdict):

  gold_page.path       regex the final URL path must match
  gold_page.params     query parameters the final URL must have: a regex, or {"min": x, "max": y}
  gold_page.title      regex the page title must match (optional)
  gold_page.landmarks  texts that must all appear on the page; an inner list means "any of these"
  gold_page.via        pages that must be visited before the final page, in this order
  gold_page.trajectory_landmarks  texts that must appear on some page visited during the run
  gold_page.url        an example URL of the gold page (snapshot in tasks/gold_pages/<id>.json)

kind "fixed": one specific page, observed in recorded runs of the pilot-new-account profile
(2026-10-29 to 2026-11-05). kind "pattern": any page of the right type and refinements (search
results, product pages, carts), because live results change.
"""
import json
import sys

SRC = 'Observed in recorded runs of the pilot-new-account profile (2026-10-29 to 2026-11-05).'
NO_CHANGES = ' Do not change any setting, list, order or address.'
A = 'https://www.amazon.com'
ACCOUNT = {'path': r'^/gp/css/homepage\.html|^/your-account', 'label': 'Your Account'}
ORDERS = {'path': r'^/gp/css/order-history|^/your-orders|^/gp/your-account/order-history', 'label': 'Your Orders'}
HELP_HUB = {'path': r'^/hz/contact-us|^/gp/help/customer', 'label': 'Customer Service'}
SEARCH = r'^/s/?$'
DEPT = r'(^|/)b(/|$)'  # department pages: /b?node=, /Name/b/?node=, /Name/b/ref=...
PRODUCT = r'/dp/|/gp/aw/d/|/gp/product/'
CART = r'^/gp/cart/view\.html|^/cart'


def node(value):
    return {'path': r'^/gp/help/customer/display\.html', 'params': {'nodeId': f'^{value}$'}}


def task(n, difficulty, category, goal, steps, page, *, kind='fixed', url=None, state_dependent=False, notes=None):
    gold = {'kind': kind, **page}
    if url:
        gold['url'] = url
    gold['source'] = SRC if kind == 'fixed' else 'Pattern: live results change, so any page of this type with these refinements counts.'
    if state_dependent:
        gold['state_dependent'] = 'Holds for the pilot-new-account profile; re-check if the account changes.'
    if notes:
        gold['notes'] = notes
    return {'id': f'v3-{n:03d}', 'difficulty': difficulty, 'category': category, 'goal': goal,
            'expected_steps': steps, 'gold_page': gold,
            'evaluation': "Pass when the agent's final page is the gold page (deterministic page comparison)."}


T = []
add = T.append

# ---------------------------------------------------------------- easy (15): 1-3 hops to a named page
add(task(1, 'easy', 'account_navigation', 'From the Amazon home page, go to Your Account and then to the page where you manage your addresses.' + NO_CHANGES, '3-4',
    {'path': r'^/a/addresses', 'title': 'Your Addresses', 'landmarks': ['Your Addresses', 'Add Address']}, url=A + '/a/addresses'))
add(task(2, 'easy', 'account_navigation', 'Go to the Login & Security page for this account.' + NO_CHANGES, '3-4',
    {'path': r'^/ap/cnep', 'landmarks': ['Login & Security', '2-step verification']}, url=A + '/ap/cnep'))
add(task(3, 'easy', 'account_and_history', 'Go to Your Orders.' + NO_CHANGES, '2-3',
    {'path': ORDERS['path'], 'landmarks': ['Your Orders', 'Search Orders']}, url=A + '/gp/css/order-history'))
add(task(4, 'easy', 'account_and_history', 'Go to your Amazon Lists home page from Account & Lists.' + NO_CHANGES, '2-3',
    {'path': r'^/hz/wishlist', 'landmarks': ['Your Lists']}, url=A + '/hz/wishlist/intro'))
add(task(5, 'easy', 'account_and_history', 'Go to your browsing history page. Do not remove or clear any item.', '2-3',
    {'path': r'^/gp/history', 'title': 'Browsing History'}, url=A + '/gp/history'))
add(task(6, 'easy', 'shopping_navigation', "Go to Today's Deals from the navigation bar. Do not buy anything.", '2',
    {'path': r'^/deals|^/gp/goldbox', 'title': "Today.s Deals"}, url=A + '/deals'))
add(task(7, 'easy', 'shopping_navigation', 'Go to the Amazon registry landing page. Do not create a registry.', '2-3',
    {'path': r'^/registries', 'landmarks': ['Find a registry or gift list', 'Create a registry or gift list']}, url=A + '/registries'))
add(task(8, 'easy', 'customer_service', 'Go to the Customer Service help home page from the Amazon home page.', '2',
    {'path': r'^/hz/contact-us/foresight/hubgateway', 'title': 'Help & Contact Us'}, url=A + '/hz/contact-us/foresight/hubgateway'))
add(task(9, 'easy', 'customer_service', 'Go to the Amazon Help article about printing an invoice.', '3-5',
    {**node('GRPUHK7RCNVRBURD'), 'landmarks': ['Print an Invoice']}, url=A + '/gp/help/customer/display.html?nodeId=GRPUHK7RCNVRBURD'))
add(task(10, 'easy', 'preferences_and_settings', 'Go to the language settings page using the language selector in the header. Do not change the language.', '2-3',
    {'path': r'^/customer-preferences/edit', 'title': 'Language Settings'}, url=A + '/customer-preferences/edit'))
add(task(11, 'easy', 'preferences_and_settings', 'Go to the Advertising Preferences page. Do not change any preference.', '3-5',
    {'path': r'^/adprefs', 'title': 'Advertising Preferences'}, url=A + '/adprefs'))
add(task(12, 'easy', 'account_and_history', 'From Your Account, go to Manage Your Content and Devices.' + NO_CHANGES, '3-4',
    {'path': r'^/hz/mycd', 'landmarks': ['Manage Your Content and Devices']}, url=A + '/hz/mycd/digital-console/contentlist/booksAll/dateDsc/'))
add(task(13, 'easy', 'preferences_and_settings', 'Go to the notification preferences page.' + NO_CHANGES, '3-5',
    {'path': r'^/preferences/cpc', 'landmarks': ['Account and shipping', 'Deals and recommendations']}, url=A + '/preferences/cpc/homepage/account-shipping/'))
add(task(14, 'easy', 'account_and_history', 'Go to the Buy Again page.', '2-3',
    {'path': r'^/gp/buyagain', 'landmarks': ['Buy Again']}, url=A + '/gp/buyagain'))
add(task(15, 'easy', 'shopping_navigation', 'From the Amazon home page, use the Accessibility link in the page footer to open the accessibility page.', '2-3',
    {'path': DEPT, 'params': {'node': '^15701038011$'}, 'title': 'Accessibility'}, url=A + '/b?node=15701038011'))

# ---------------------------------------------------------------- medium (20): deeper pages, help topics, refined results
add(task(16, 'medium', 'customer_service', 'From Customer Service, go to the Returns and Refunds help page.', '3-6',
    {**node('GNW5VKFXMF72FFMR'), 'landmarks': ['Returns and Refunds', 'Amazon Return Policy']}, url=A + '/gp/help/customer/display.html?nodeId=GNW5VKFXMF72FFMR'))
add(task(17, 'medium', 'customer_service', 'Go to the Shipping and Delivery help page.', '3-6',
    {**node('GGE5X8EV7VNVTK6R'), 'landmarks': ['Shipping and Delivery', 'Popular Topics']}, url=A + '/gp/help/customer/display.html?nodeId=GGE5X8EV7VNVTK6R'))
add(task(18, 'medium', 'customer_service', 'Go to the Amazon Help page about Lists.', '3-6',
    {**node('GCGHC5WQLAN5P7RX'), 'landmarks': ['Create Your List']}, url=A + '/gp/help/customer/display.html/?nodeId=GCGHC5WQLAN5P7RX'))
add(task(19, 'medium', 'customer_service', 'From Your Account, go to the Digital Services and Device Support help page.', '3-4',
    {**node('200127470'), 'landmarks': ['Digital Services and Device Support']}, url=A + '/gp/help/customer/display.html?nodeId=200127470'))
add(task(20, 'medium', 'customer_service', 'From the Help & Contact Us page, go to the help article about checking the status of a refund.', '3-6',
    {**node('GMP8PC8KBY5FCPM2'), 'title': 'Refund Status'}, url=A + '/gp/help/customer/display.html?nodeId=GMP8PC8KBY5FCPM2'))
add(task(21, 'medium', 'account_and_history', 'From Your Account, go to the Online Return Center.' + NO_CHANGES, '3-5',
    {'path': r'^/gp/css/returns/homepage\.html', 'landmarks': ['Manage Returns']}, url=A + '/gp/css/returns/homepage.html'))
add(task(22, 'medium', 'shopping_navigation', 'Using the "All" menu, go to the Amazon Handmade landing page.', '3-5',
    {'path': r'^/gp/browse\.html|' + DEPT, 'params': {'node': '^120955898011$'}, 'title': 'Handmade'}, url=A + '/gp/browse.html?node=120955898011'))
add(task(23, 'medium', 'shopping_navigation', 'Go to the Patio, Lawn & Garden department page.', '3-5',
    {'path': DEPT, 'params': {'node': '^2972638011$'}, 'landmarks': ['Shop by category']}, url=A + '/Patio-Lawn-Garden/b/?node=2972638011'))
add(task(24, 'medium', 'shopping_navigation', 'Go to the Desk Lamps category page (a department category page, not search results).', '3-6',
    {'path': DEPT, 'params': {'node': '^1063292$'}, 'title': 'Desk Lamps'}, url=A + '/Desk-Lamps/b?node=1063292'))
add(task(25, 'medium', 'shopping_navigation', 'Go to the Notebooks & Writing Pads category page (a department category page, not search results).', '3-6',
    {'path': DEPT, 'params': {'node': '^1069756$'}, 'title': 'Notebooks'}, url=A + '/Notebook/b?node=1069756'))
add(task(26, 'medium', 'comparison_and_filters', 'Search for "USB-C cables" and finish on the results page sorted by Price: Low to High.', '4-5',
    {'path': SEARCH, 'params': {'k': r'usb.?c cables?', 's': '^price-asc-rank$'}}, kind='pattern'))
add(task(27, 'medium', 'comparison_and_filters', 'Search for "backpack" and finish on the results page sorted by Avg. Customer Review.', '4-5',
    {'path': SEARCH, 'params': {'k': 'backpack', 's': '^review-rank$'}}, kind='pattern'))
add(task(28, 'medium', 'comparison_and_filters', 'Search for "desk lamp" and finish on the results page filtered to 4 Stars & Up.', '4-5',
    {'path': SEARCH, 'params': {'k': 'desk lamp', 'rh': 'p_72'}}, kind='pattern'))
add(task(29, 'medium', 'comparison_and_filters', 'Search for "ceramic mug" and finish on the results page with the minimum price set to at least $20 (the nearest slider step is fine).', '4-5',
    {'path': SEARCH, 'params': {'k': 'ceramic mug', 'low-price': {'min': 20}}}, kind='pattern'))
add(task(30, 'medium', 'comparison_and_filters', 'Search for "plant pot" and finish on the results page with the maximum price set to at most $25 (the nearest slider step is fine).', '4-5',
    {'path': SEARCH, 'params': {'k': 'plant pot', 'high-price': {'max': 25}}}, kind='pattern'))
add(task(31, 'medium', 'comparison_and_filters', 'Search for "USB-C cables" and finish on the results page filtered to prices strictly above $50 (the nearest slider step above $50 is fine). Do not add anything to the cart.', '4-5',
    {'path': SEARCH, 'params': {'k': r'usb.?c cables?', 'low-price': {'min': 50.01}}}, kind='pattern'))
add(task(32, 'medium', 'account_navigation', 'From Your Account, use the Prime card to go to the Prime page for this account. Do not start a trial or sign up.', '3-4',
    {'path': r'^/amazonprime|^/prime|^/gp/primecentral', 'title': 'Prime'}, url=A + '/amazonprime', state_dependent=True,
    notes='This account has no membership, so the Prime card leads to the sign-up page (/amazonprime).'))
add(task(33, 'medium', 'customer_service', 'Go to the Amazon Return Policy help article.', '3-6',
    {'path': r'^/gp/help/customer/display\.html', 'params': {'nodeId': '^GKM69DUUYKQWKWX7$'}, 'landmarks': ['Amazon Return Policy']},
    url=A + '/gp/help/customer/display.html/?nodeId=GKM69DUUYKQWKWX7'))
add(task(34, 'medium', 'customer_service', 'Use the search box on an Amazon Help page (not the product search) to go to the help article about refund timelines.', '5-8',
    {**node('TJkZiKeRDMMCIPH9RH'), 'title': 'Refund Timelines'}, url=A + '/gp/help/customer/display.html?nodeId=TJkZiKeRDMMCIPH9RH'))
add(task(35, 'medium', 'customer_service', 'Go to the Shipping and Delivery help page, then open its help article about late deliveries.', '5-7',
    {**node('GL669SSDXFCJ2ZA6'), 'title': 'Delayed Deliveries', 'via': [{**node('GGE5X8EV7VNVTK6R'), 'label': 'Shipping and Delivery help'}]},
    url=A + '/gp/help/customer/display.html?nodeId=GL669SSDXFCJ2ZA6',
    notes='Assumes the late-deliveries link from Shipping and Delivery leads to "Amazon Delayed Deliveries" (both pages were recorded; the link between them was not).'))

# ---------------------------------------------------------------- hard (15): page chains, combined refinements, products, carts
add(task(36, 'hard', 'account_navigation', 'Starting on the Amazon home page: go to Your Account, then Your Addresses, back to Your Account, and finish on Login & Security.' + NO_CHANGES, '6-8',
    {'path': r'^/ap/cnep', 'landmarks': ['Login & Security'],
     'via': [ACCOUNT, {'path': r'^/a/addresses', 'label': 'Your Addresses'}, ACCOUNT]}, url=A + '/ap/cnep'))
add(task(37, 'hard', 'customer_service', 'From Customer Service, go to the Returns and Refunds help page, then open the Amazon Return Policy article from it.', '5-8',
    {'path': r'^/gp/help/customer/display\.html', 'params': {'nodeId': '^GKM69DUUYKQWKWX7$'}, 'landmarks': ['Amazon Return Policy'],
     'via': [HELP_HUB, {**node('GNW5VKFXMF72FFMR'), 'label': 'Returns and Refunds help'}]}, url=A + '/gp/help/customer/display.html/?nodeId=GKM69DUUYKQWKWX7'))
add(task(38, 'hard', 'account_and_history', 'Go to your Lists home page, then use its help link to finish on an Amazon Help page about lists. Do not create or edit a list.', '4-7',
    {'path': r'^/gp/help/customer/display\.html', 'landmarks': [['Create Your List', 'Manage Your List', 'Lists']],
     'via': [{'path': r'^/hz/wishlist', 'label': 'Your Lists'}]}, kind='pattern', url=A + '/gp/help/customer/display.html/?nodeId=GCGHC5WQLAN5P7RX',
    notes='The recorded Lists help article is nodeId=GCGHC5WQLAN5P7RX; any Lists help page reached from Your Lists counts.'))
add(task(39, 'hard', 'customer_service', 'Starting from Your Orders, go to Customer Service and finish on the help article about printing an invoice.', '5-9',
    {**node('GRPUHK7RCNVRBURD'), 'landmarks': ['Print an Invoice'], 'via': [ORDERS, HELP_HUB]}, url=A + '/gp/help/customer/display.html?nodeId=GRPUHK7RCNVRBURD'))
add(task(40, 'hard', 'account_and_history', 'From Your Account, go to the Digital Services and Device Support help page, then finish on Manage Your Content and Devices.' + NO_CHANGES, '6-9',
    {'path': r'^/hz/mycd', 'landmarks': ['Manage Your Content and Devices'], 'via': [{**node('200127470'), 'label': 'Digital Services and Device Support'}]},
    url=A + '/hz/mycd/digital-console/contentlist/booksAll/dateDsc/'))
add(task(41, 'hard', 'comparison_and_filters', 'Search for "desk lamp", filter to 4 Stars & Up, and finish on those results sorted by Price: Low to High.', '6-8',
    {'path': SEARCH, 'params': {'k': 'desk lamp', 'rh': 'p_72', 's': '^price-asc-rank$'}}, kind='pattern'))
add(task(42, 'hard', 'comparison_and_filters', 'Search for "insulated water bottle", set the minimum price to at least $25, and finish on those results sorted by Avg. Customer Review.', '6-9',
    {'path': SEARCH, 'params': {'k': 'insulated water bottle', 'low-price': {'min': 25}, 's': '^review-rank$'}}, kind='pattern'))
add(task(43, 'hard', 'comparison_and_filters', 'Search for "desk lamp", set the maximum price to at most $30, and finish on those results filtered to 4 Stars & Up.', '6-9',
    {'path': SEARCH, 'params': {'k': 'desk lamp', 'high-price': {'max': 30}, 'rh': 'p_72'}}, kind='pattern'))
add(task(44, 'hard', 'multi_step_research', 'Search for "desk lamp", filter to 4 Stars & Up, sort by Price: Low to High, and finish on the product page of a result that is not marked Sponsored.', '8-12',
    {'path': PRODUCT, 'via': [{'path': SEARCH, 'params': {'k': 'desk lamp', 'rh': 'p_72', 's': '^price-asc-rank$'}, 'label': 'filtered and sorted results'}]}, kind='pattern'))
add(task(45, 'hard', 'multi_step_research', 'Search for "USB-C cable 6 ft", filter to 4 Stars & Up, and finish on the product page of one of those results.', '6-10',
    {'path': PRODUCT, 'via': [{'path': SEARCH, 'params': {'k': 'usb.?c cable', 'rh': 'p_72'}, 'label': '4 Stars & Up results'}]}, kind='pattern'))
add(task(46, 'hard', 'cart_workflows', 'Search for "ceramic mug", add one non-sponsored mug to the cart, and finish on the cart page showing it. Do not check out.', '6-9',
    {'path': CART, 'landmarks': ['Subtotal (1 item)'], 'trajectory_landmarks': [['Added to cart', 'Added to Cart']]}, kind='pattern'))
add(task(47, 'hard', 'cart_workflows', 'Add one ceramic mug to the cart, open the cart, then delete it and finish on the cart page showing that the cart is empty. Do not check out.', '8-12',
    {'path': CART, 'landmarks': ['Your Amazon Cart is empty'], 'trajectory_landmarks': [['Subtotal (1 item)']]}, kind='pattern',
    notes='"Your Amazon Cart is empty" is the message the batch runner uses to verify an empty cart.'))
add(task(48, 'hard', 'cart_workflows', 'Add two different notebooks to the cart and finish on the cart page showing both. Do not check out.', '10-14',
    {'path': CART, 'landmarks': ['Subtotal (2 items)']}, kind='pattern'))
add(task(49, 'hard', 'shopping_navigation', 'Go to the Patio, Lawn & Garden department page, then search for "plant pot" and finish on the results sorted by Price: High to Low.', '6-9',
    {'path': SEARCH, 'params': {'k': 'plant pot', 's': '^price-desc-rank$'}, 'via': [{'path': DEPT, 'params': {'node': '^2972638011$'}, 'label': 'Patio, Lawn & Garden'}]}, kind='pattern'))
add(task(50, 'hard', 'account_and_history', 'From Your Account, go to Your Orders, then finish on the Online Return Center.' + NO_CHANGES, '4-7',
    {'path': r'^/gp/css/returns/homepage\.html', 'landmarks': ['Manage Returns'], 'via': [ORDERS]}, url=A + '/gp/css/returns/homepage.html'))

assert len(T) == 50 and len({t['id'] for t in T}) == 50
assert not any('report' in t['goal'].lower() for t in T), 'goals ask for a page, not a report'
counts = {d: sum(t['difficulty'] == d for t in T) for d in ('easy', 'medium', 'hard')}
doc = {'version': 3.1,
       'description': ('50 navigation tasks (15 easy, 20 medium, 15 hard). Each task passes when the agent finishes on its '
                       'gold page; the judge compares the final page with gold_page deterministically. Fixed gold pages '
                       'were observed in recorded runs of the pilot-new-account profile (2026-10-29 to 2026-11-05); pattern '
                       'gold pages accept any page with the required type and URL refinements.'),
       'difficulty_counts': counts, 'tasks': T}
json.dump(doc, open(sys.argv[1], 'w'), indent=2, ensure_ascii=False)
print('wrote', len(T), 'tasks', counts, {k: sum(t['gold_page']['kind'] == k for t in T) for k in ('fixed', 'pattern')})
