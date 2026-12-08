"""Run one task with the redesigned agent.

Memory on: the task filter agent picks a scenario, that scenario's planner builds one plan, and the decision agent
follows it (replaying steps the plan allows, otherwise deciding with the plan as its main input).
Memory off: the same decision loop with the base prompt only: no plan and no knowledge of Amazon.
The browser layer, safety checks and in-run guards are the current agent's.
"""
from __future__ import annotations

import json
import os
import sys
import re
import time
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from browser_agent.agents.agent import ROOT, api_key_env_for, load_env, now, using_api_key
from browser_agent.agents.amazon_agent import (OBSERVE, ActionBlocked, TabRegistry, browser_options, execute_action,
                                               follow_opened_tabs, profile_path, safe_amazon_page, verification_page)
from browser_agent.agents.browser_prompt import (BLOCKED_LABEL_TERMS, apply_control_cooldowns, apply_loop_guard,
                                                 apply_noop_guard, apply_scroll_stall, build_browser_prompt, loop_feedback,
                                                 possible_actions, repeated_control_failures, repeated_noop_action,
                                                 scroll_stall, validate_offered_action)
from browser_agent.redesign import llm, prompts
from browser_agent.redesign.done_check import MAX_DONE_REJECTIONS, check_done
from browser_agent.redesign.routes import first_line, label_line
from browser_agent.redesign.tracker import PlanTracker

PROMPT_FORMAT = 'redesign_v1'
REPORT_TASK = re.compile(r'\breport\b', re.I)
INDEXED = ('click', 'fill', 'press', 'select', 'set')
_SITE = {}


def site_routes():
    """The Website DB, loaded once per process (None without a site map, and on any site other than Amazon)."""
    from browser_agent.sites import is_amazon
    if not is_amazon():
        return None
    if 'site' not in _SITE:
        from browser_agent.redesign.planners import SiteRoutes
        _SITE['site'] = SiteRoutes.open()
    return _SITE['site']


TRANSFER_PLAN = """plan was borrowed from similar tasks that passed on Amazon.com; this task is on {site}. Labels, menus and
addresses on {site} differ, so the plan is an approach, not a route.

- Use plan.steps for what to do and in which order (for example: search first, then each filter, then the sort).
  For each step, find the {site} control that does the same job; its label may differ.
- next_step.available_here is a number only when a control with the same label is on this page; otherwise choose
  the matching {site} control yourself. Never look for an Amazon page or address.
- plan.finish_when describes what the final page must show; check every condition of the task before done."""


def system_prompt(memory: bool) -> str:
    from browser_agent.sites import is_amazon, site
    if is_amazon():
        return prompts.DECISION_BASE + ('\n\n' + prompts.DECISION_PLAN if memory else '')
    # Another site: the same base prompt, without its Amazon-only price-slider and Go-button notes.
    base = prompts.DECISION_BASE.replace('Amazon.com', site()['name'])
    base = re.sub(r'- To filter by price, use the price filter links.*?removes filters\.\n', '', base, flags=re.S)
    return base + ('\n\n' + TRANSFER_PLAN.format(site=site()['name']) if memory else '')


def build_plan(goal: str, *, category: str = '', store=None, site=None) -> tuple[dict, dict]:
    """(filter result without the raw task groups, plan). Model calls are listed in both under 'calls'."""
    from browser_agent.redesign.filter_agent import classify
    from browser_agent.redesign.planners import plan_for
    from browser_agent.redesign.stores import TaskMemory
    store = store or TaskMemory()
    info = classify(goal, store, category)
    from browser_agent.sites import is_amazon, site as current_site
    if not is_amazon():
        return _transfer_plan(info, goal)
    plan = plan_for(info, goal, site)
    summary = {k: info[k] for k in ('scenario', 'scenario_name', 'subgoals', 'constraints', 'candidates', 'judge_error', 'calls')}
    return summary, plan


def _transfer_plan(info: dict, goal: str) -> tuple[dict, dict]:
    """Another site with Amazon memory: earlier Amazon tasks labelled same or similar become examples for the
    similar-task planner, told that they ran on Amazon. No replay, no Amazon pages as targets, no site map."""
    from browser_agent.redesign import planners
    from browser_agent.sites import site
    groups = [g for g in (info.get('same') or []) + (info.get('similar') or []) if g.get('passes')]
    summary = {k: info[k] for k in ('scenario', 'scenario_name', 'subgoals', 'constraints', 'candidates', 'judge_error', 'calls')}
    summary['transfer'] = True
    if not groups:
        plan = {'scenario': 'transfer-none', 'mode': 'guide', 'subgoals': info['subgoals'], 'targets': [], 'goal_pages': [],
                'steps': [], 'avoid': [], 'finish_when': None, 'calls': [],
                'note': 'No similar Amazon task passed; the agent decides every step.'}
        return summary, plan
    original = prompts.SIMILAR_PLANNER
    prompts.SIMILAR_PLANNER = (original.replace('A browser agent on Amazon.com has a new task.',
                               f"A browser agent has a new task on {site()['name']}. The earlier tasks below passed on "
                               f"Amazon.com, so their labels and pages differ from {site()['name']}: keep their approach "
                               f"(what to do and in which order), write labels as {site()['name']} is likely to show "
                               f"them, and mark a step explore when you cannot guess its label."))
    try:
        plan = planners.similar({**info, 'similar': groups}, goal, None)
    finally:
        prompts.SIMILAR_PLANNER = original
    for step in plan.get('steps') or []:
        step.pop('replay', None)
        step.pop('to', None)
        step.pop('to_title', None)
    plan.update(scenario='transfer-similar', mode='guide', goal_pages=[], avoid=[],
                targets=[None] * len(plan.get('targets') or [None]), note='Approach borrowed from similar Amazon tasks.')
    return summary, plan


def _norm(text) -> str:
    return ' '.join(str(text or '').split()).casefold()


def check_label(action: dict, observation: dict, offered: dict) -> str | None:
    """None when the action's label names the control at its index; else the reason to ask again."""
    if not isinstance(action, dict) or action.get('type') not in INDEXED or type(action.get('index')) is not int:
        return None
    control = next((c for c in observation.get('controls') or [] if c.get('index') == action['index']), None)
    if control is None:
        return None
    given, full, first = _norm(action.get('label')), _norm(control.get('label')), _norm(label_line(control.get('label')))
    if not given:
        return f"Add \"label\": the exact label of the control at index {action['index']} ('{first_line(control.get('label'))[:80]}')."
    if given in (first, full) or (len(given) > 3 and (given in full or first in given)):
        return None
    return (f"Index {action['index']} is the control labeled '{first_line(control.get('label'))[:80]}', but your label is "
            f"'{action.get('label')}'. Choose the index of the control you mean, or a listed control that leads to it.")


def remap(action: dict, observation: dict, offered: dict) -> dict | None:
    """The same action on the one offered control whose label matches the given label, if exactly one does."""
    given = _norm(action.get('label'))
    labels = {c.get('index'): c.get('label') for c in observation.get('controls') or []}
    hits = [e for e in offered.get('controls') or [] if action.get('type') in e.get('actions', [])
            and given in (_norm(label_line(labels.get(e['index']))), _norm(labels.get(e['index'])))]
    return {**action, 'index': hits[0]['index']} if len(hits) == 1 else None


def choose(goal: str, observation: dict, offered: dict, messages: list) -> tuple[dict, list]:
    """Ask the decision model; one corrective retry for a bad label, a missing reason or a report without answer."""
    def validate(action):
        if not isinstance(action, dict) or not action.get('type'):
            raise ValueError('Return one action object with a "type".')
        reason = str(action.get('reason') or '').strip()
        if not reason or len(reason) > 300:
            raise ValueError('Add a "reason" of one sentence, at most 300 characters.')
        if action['type'] == 'done' and REPORT_TASK.search(goal) and not str(action.get('answer') or '').strip():
            raise ValueError('This task asks for a report: put it in an "answer" field on done.')
        if action['type'] == 'press':
            action.setdefault('key', 'Enter')
        problem = check_label(action, observation, offered)
        if problem:
            raise ValueError(problem)
        return {**action, 'reason': reason}
    try:
        return llm.call_json('decision', '', None, validate=validate, timeout=30, messages=messages)
    except llm.ModelError as exc:
        last = (exc.calls or [{}])[-1]
        try:
            action = json.loads(str(last.get('raw') or '').strip().strip('`').removeprefix('json').strip())
        except ValueError:
            raise exc
        if isinstance(action, dict) and check_label(action, observation, offered):
            fixed = remap(action, observation, offered)
            if fixed:
                fixed['label_remapped_from'] = action.get('index')
                fixed.setdefault('reason', 'Remapped to the control with the given label.')
                return fixed, exc.calls
        raise


MAX_SAME_CLICK = 3


def repeated_clicks(history: list, observation: dict, offered: dict) -> tuple[dict, list]:
    """Withhold controls this run already clicked MAX_SAME_CLICK times on this page (same label): a loop that
    keeps returning to the same page with different tracking parameters is not caught by the address alone."""
    from browser_agent.sitemap.keys import page_key
    here = page_key(observation.get('url'))
    counts = {}
    for item in history:
        action, obs = item.get('action') or {}, item.get('observation') or {}
        if action.get('type') != 'click' or item.get('execution') != 'succeeded' or page_key(obs.get('url')) != here:
            continue
        control = next((c for c in obs.get('controls') or [] if c.get('index') == action.get('index')), {})
        label = _norm(label_line(control.get('label')))
        counts[label] = counts.get(label, 0) + 1
    worn = {label for label, n in counts.items() if n >= MAX_SAME_CLICK}
    if not worn:
        return offered, []
    labels = {c.get('index'): _norm(label_line(c.get('label'))) for c in observation.get('controls') or []}
    # Only links and buttons are withheld: a text box that shares a button's label ("Search our help content")
    # is the thing that button opens.
    kept = [c for c in offered.get('controls') or [] if labels.get(c.get('index')) not in worn
            or {'fill', 'press'} & set(c.get('actions', []))]
    return {**offered, 'controls': kept}, sorted(worn)


def keep_text_fields(offered: dict, full: dict, cooldowns: list) -> dict:
    """Put back text boxes that the loop guard withheld because they share a label with a link clicked during the
    loop. Typing is not a loop; boxes on a repeated-failure cooldown stay withheld."""
    present = {c.get('index') for c in offered.get('controls') or []}
    cooling = {c.get('current_index') for c in cooldowns or []}
    back = [c for c in full.get('controls') or [] if 'fill' in c.get('actions', []) and c.get('index') not in present
            and c.get('index') not in cooling]
    return {**offered, 'controls': (offered.get('controls') or []) + back} if back else offered


def submit_filled_field(action: dict, history: list, observation: dict, offered: dict) -> tuple[dict, dict | None]:
    """Right after typing into a search box, submit that box (Enter in it), never another box's search button:
    Amazon pages can show the product search and the help search at once, and the product "Go" would search
    products (or reload the page) instead. Returns (action, the replaced action or None)."""
    from browser_agent.sitemap.keys import page_key
    if not history or not isinstance(action, dict) or action.get('type') not in ('press', 'click'):
        return action, None
    last = history[-1]
    last_action = last.get('action') or {}
    if last_action.get('type') != 'fill' or last.get('execution') != 'succeeded' or \
            page_key((last.get('observation') or {}).get('url')) != page_key(observation.get('url')):
        return action, None
    filled = next((c for c in (last.get('observation') or {}).get('controls') or [] if c.get('index') == last_action.get('index')), {})
    label = _norm(label_line(filled.get('label')))
    controls = {c.get('index'): c for c in observation.get('controls') or []}
    field = next((e for e in offered.get('controls') or [] if 'press' in e.get('actions', [])
                  and _norm(label_line((controls.get(e['index']) or {}).get('label'))) == label
                  and (controls.get(e['index']) or {}).get('type') in ('input', 'textarea')), None)
    if not field or action.get('index') == field['index']:
        return action, None
    target = controls.get(action.get('index')) or {}
    other_box = target.get('type') in ('input', 'textarea') and target.get('input_type') in ('text', 'search', None, '')
    submit = target.get('submits_search') or (target.get('type') == 'input' and target.get('input_type') in ('submit', 'image'))
    if not (submit or other_box):
        return action, None              # a different kind of control: the agent may have a reason
    replaced = {'type': 'press', 'index': field['index'], 'key': 'Enter', 'label': label_line(controls[field['index']].get('label')),
                'reason': f"Submits the search box just filled ('{label_line(filled.get('label'))}') instead of another box's search button."}
    return replaced, action


def _with_fields(messages: list, plan_view: dict | None, extra: dict | None = None) -> list:
    if not plan_view and not extra:
        return messages
    current = json.loads(messages[-1]['content'])
    current.update(extra or {})
    if plan_view:
        current['plan'] = plan_view
        current['instruction'] = ('Choose one action from this page, following plan.next_step when it is available here. '
                                  'Return only the JSON action object with its "label" and "reason".')
    return messages[:-1] + [{'role': 'user', 'content': json.dumps(current, ensure_ascii=False)}]


_with_plan = _with_fields


SIGN_IN_WAIT_MINUTES = 5


def _foreground_terminal() -> bool:
    """True when this process can read Enter from the terminal (started in the foreground, not with & or nohup)."""
    try:
        return sys.stdin.isatty() and os.tcgetpgrp(sys.stdin.fileno()) == os.getpgrp()
    except OSError:
        return False


def _tell_person(message: str) -> None:
    print(message, flush=True)
    if _foreground_terminal():
        try:
            with open('/dev/tty', 'w') as tty:      # the log may be a file; the terminal still sees this
                tty.write(message + '\n')
        except OSError:
            pass
    if sys.platform == 'darwin':
        import subprocess
        subprocess.run(['osascript', '-e', 'display notification "Amazon asks you to sign in. A Chrome window is open; '
                        'sign in, then press Enter in Terminal." with title "Browser agent" sound name "Glass"'],
                       capture_output=True, timeout=10)


def sign_in_by_hand(p, context, page, profile):
    """Amazon wants a sign-in while the agent runs without a window: close the hidden browser, open a visible Chrome on
    the sign-in page for the person, wait until they press Enter (foreground terminal) or the sign-in page is gone,
    then reopen the hidden browser where the visible one ended. Returns (context, page, signed_in)."""
    import select
    url = page.url
    context.close()
    visible = p.chromium.launch_persistent_context(str(profile_path(profile)), **dict(browser_options(), headless=False))
    vpage = visible.pages[0] if visible.pages else visible.new_page()
    vpage.goto(url, wait_until='domcontentloaded', timeout=30000)
    _tell_person('\n*** Amazon is asking for sign-in. A Chrome window is open: sign in there, then press Enter in this '
                 f'Terminal (or just finish signing in; it continues on its own). Waiting up to {SIGN_IN_WAIT_MINUTES} min. ***')
    deadline, signed_in, destination = time.time() + SIGN_IN_WAIT_MINUTES * 60, False, url
    while time.time() < deadline:
        if _foreground_terminal() and select.select([sys.stdin], [], [], 0)[0]:
            sys.stdin.readline()
            signed_in = True
        try:
            if vpage.is_closed():
                vpage = visible.pages[-1] if visible.pages else None
            if vpage is not None:
                now_page = {'url': vpage.url, 'title': vpage.title(), 'text': vpage.locator('body').inner_text(timeout=5000)[:5000]}
                if not verification_page(now_page):
                    destination, signed_in = vpage.url, True
        except Exception:
            pass
        if signed_in:
            break
        time.sleep(2)
    if signed_in and vpage is not None and not vpage.is_closed():
        destination = vpage.url if safe_amazon_page(vpage.url) else destination
    try:
        visible.close()
    except Exception:
        pass
    context = p.chromium.launch_persistent_context(str(profile_path(profile)), **browser_options())
    page = context.pages[0] if context.pages else context.new_page()
    page.goto(destination if signed_in else url, wait_until='domcontentloaded', timeout=30000)
    print('Signed in; the task continues.' if signed_in else 'No sign-in within the time limit.', flush=True)
    return context, page, signed_in


def run_task(goal: str, *, task_id: str | None = None, category: str = '', memory: bool = True, max_actions: int = 60,
             profile: str = 'default', store=None, plan: dict | None = None, filter_info: dict | None = None,
             on_event=None, ask_user=None, keep_open=None, stop_event=None, setup_context=None, browser=None) -> dict:
    """setup_context(context) is called after the browser starts (tests serve fake pages through it). browser is a
    SharedBrowser (the chat's --keep-browser): the task runs in its open window, which stays open afterwards."""
    env_name = api_key_env_for(memory)
    with using_api_key(env_name):
        result = _run(goal, task_id=task_id, category=category, memory=memory, max_actions=max_actions, profile=profile,
                      store=store, plan=plan, filter_info=filter_info, on_event=on_event, ask_user=ask_user,
                      keep_open=keep_open, stop_event=stop_event, setup_context=setup_context, browser=browser)
    result['api_key_env'] = env_name
    Path(result['trace_path']).write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
    return result


def _run(goal, *, task_id, category, memory, max_actions, profile, store, plan, filter_info, on_event, ask_user,
         keep_open, stop_event, setup_context=None, browser=None) -> dict:
    def emit(kind, **data):
        if on_event:
            try:
                on_event(kind, data)
            except Exception:
                pass
    load_env()
    label = task_id or 'custom-task'
    run_dir = ROOT / 'runs' / ('redesign-' + label + '-' + datetime.now().astimezone().strftime('%Y-%m-%d_%H-%M-%S') + '-' + uuid4().hex[:5])
    run_dir.mkdir(parents=True)
    from browser_agent.sites import site as current_site
    result = {'agent': 'redesign', 'prompt_format': PROMPT_FORMAT, 'site': current_site()['name'].lower(), 'profile': profile, 'task_id': task_id,
              'goal': goal, 'category': category, 'memory': memory, 'started_at': now(), 'actions': [], 'termination': None,
              'error': None, 'final_page': None, 'max_actions': max_actions, 'model_calls': []}
    start = time.monotonic()
    site = None
    tracker = None
    if memory:
        site = site_routes()
        if plan is None:
            emit('planning')
            filter_info, plan = build_plan(goal, category=category, store=store, site=site)
        result['filter'] = filter_info
        result['plan'] = json.loads(json.dumps(plan))
        result['model_calls'] += (filter_info or {}).get('calls', []) + plan.get('calls', [])
        tracker = PlanTracker(plan, site)
        emit('plan', scenario=plan.get('scenario'), mode=plan.get('mode'), steps=len(plan.get('steps') or []))
        print(f"Plan: scenario {plan.get('scenario')}, mode {plan.get('mode')}, {len(plan.get('steps') or [])} steps", flush=True)
    system = system_prompt(memory)
    from playwright.sync_api import Error as PlaywrightError, sync_playwright, TimeoutError as BrowserTimeout
    from contextlib import nullcontext
    with (nullcontext(browser.p) if browser else sync_playwright()) as p:
        context = page = None
        try:
            if browser:     # the chat's Chrome window, kept open across tasks; this runs on the browser's thread
                context = browser.ensure_context()
                page = browser.main_page()
            else:
                context = p.chromium.launch_persistent_context(str(profile_path(profile)), **browser_options())
                if setup_context:
                    setup_context(context)
                page = context.pages[0] if context.pages else context.new_page()
            tabs = TabRegistry(page)
            if not (browser and page.url.rstrip('/') == current_site()['home'].rstrip('/')):   # no reload if already home
                page.goto(current_site()['home'], wait_until='domcontentloaded', timeout=30000)
            step = 0
            done_rejections, done_feedback = 0, None
            while step < max_actions:
                if stop_event is not None and stop_event.is_set():
                    result['termination'] = 'user_stopped'
                    break
                try:
                    page.wait_for_function('() => document.body && document.body.innerText.trim().length > 0', timeout=15000)
                except Exception as exc:
                    raise RuntimeError('The page did not load within 15 seconds.') from exc
                obs = page.evaluate(OBSERVE)
                if verification_page(obs) and not ask_user and (browser_options().get('headless') or not _foreground_terminal()):
                    # No window or no terminal: open a visible Chrome for the person to sign in, then carry on. The
                    # wait does not count as steps. If nobody signs in, the run ends as sign_in_required and is left
                    # out of the results (it measures Amazon's session, not the agent).
                    emit('verification', url=page.url)
                    signed_url = page.url
                    context, page, signed_in = sign_in_by_hand(p, context, page, profile)
                    result.setdefault('sign_ins', []).append({'step': step, 'url': signed_url, 'signed_in': signed_in})
                    if not signed_in:
                        result['termination'] = 'sign_in_required'
                        result['sign_in_url'] = signed_url
                        break
                    tabs = TabRegistry(page)
                    continue
                if verification_page(obs):
                    print('\nAmazon is asking for sign-in or verification. Complete it in the browser, then press Enter '
                          '(or type q and Enter to stop).', flush=True)
                    emit('verification', url=page.url)
                    answer = (ask_user('verification') if ask_user else input()).strip().lower()
                    if answer == 'q':
                        result['termination'] = 'user_stopped'
                        break
                    continue
                obs['tabs'] = tabs.describe(page)
                obs['active_tab'] = tabs.register(page)
                emit('page', step=step + 1, url=obs.get('url'), title=obs.get('title', ''))
                # In-run guards (both conditions).
                looping = loop_feedback(result['actions'], obs)
                if looping:
                    obs['loop_feedback'] = looping
                warnings = repeated_control_failures(result['actions'], obs)
                if warnings:
                    obs['repeated_control_failures'] = warnings
                offered, cooldowns = apply_control_cooldowns(result['actions'], obs, possible_actions(obs))
                offered = apply_loop_guard(offered, looping)
                noop = repeated_noop_action(result['actions'], obs)
                if noop:
                    offered = apply_noop_guard(offered, noop)
                    obs['repeated_action_without_change'] = noop
                stall = scroll_stall(result['actions'], obs)
                if stall:
                    offered = apply_scroll_stall(offered, stall)
                    obs['scroll_stall'] = stall
                if cooldowns:
                    obs['temporary_control_cooldowns'] = cooldowns
                offered, worn = repeated_clicks(result['actions'], obs, offered)
                offered = keep_text_fields(offered, possible_actions(obs), cooldowns)
                extra = {'withheld_repeated_clicks': {
                    'labels': worn, 'note': f'Clicked {MAX_SAME_CLICK} times on this page already without reaching the goal; '
                                            'not offered again. Try a different link or page.'}} if worn else None
                plan_view = None
                if tracker:
                    if site:
                        site.planner.annotate(obs, offered)
                    nxt = tracker.next_step(obs, offered)
                    if tracker.should_wait(nxt, obs):
                        print(f"Plan step {nxt['n']}'s control is not on the page yet; looking again in 1.5 s.", flush=True)
                        page.wait_for_timeout(1500)
                        continue          # observe again; this is not a decision
                    plan_view = tracker.view(nxt)
                step += 1
                print(f'\n--- Decision {step} --- {obs.get("url")}', flush=True)
                action = tracker.replay_action(obs, offered) if tracker else None
                calls = []
                if action:
                    attempts = [{'status': 'plan_replay'}]
                    print('Replaying plan step (no model call):', json.dumps(action, ensure_ascii=False), flush=True)
                else:
                    messages = build_browser_prompt(goal, obs, result['actions'], system_prompt=system,
                                                    offered_actions=offered, memory=False)
                    if done_feedback:
                        extra = {**(extra or {}), 'done_check': done_feedback}
                        done_feedback = None
                    messages = _with_fields(messages, plan_view, extra)
                    (run_dir / 'llm_prompt.json').write_text(json.dumps(messages, indent=2, ensure_ascii=False) + '\n')
                    try:
                        action, calls = choose(goal, obs, offered, messages)
                    except llm.ModelError as exc:
                        result['model_calls'] += exc.calls
                        raise
                    attempts = calls
                    result['model_calls'] += calls
                action, redirected = submit_filled_field(action, result['actions'], obs, offered)
                if tracker and not redirected:
                    action, redirected = tracker.enforce_field(action, obs, offered)
                if redirected:
                    print('Redirected to the planned search box:', json.dumps(action, ensure_ascii=False), flush=True)
                item = {'step': step, 'at': now(), 'observation': obs, 'offered_actions': offered, 'action': action,
                        'decision_reason': action.get('reason'), 'decision_attempts': [{k: v for k, v in c.items() if k != 'raw'} for c in attempts],
                        'raw_model_response': (calls[-1].get('raw') if calls else json.dumps(action)), 'execution': 'not_executed',
                        'plan_next_step': (plan_view or {}).get('next_step'),
                        **({'search_submit_redirected_from': redirected} if redirected else {})}
                result['actions'].append(item)
                print('Chosen action:', json.dumps(action, ensure_ascii=False), flush=True)
                emit('decision', step=step, action={k: v for k, v in action.items() if k != 'reason'}, reason=action.get('reason', ''),
                     target=first_line(action.get('label'))[:120], replayed=bool(not calls))
                kind = action.get('type')
                if tracker and action.get('plan_status') == 'replan':
                    item['execution'] = 'replan'
                    changed = tracker.replan(obs.get('url'))
                    item['replan'] = {'new_route': changed, 'steps': len(tracker.steps)}
                    print(f'Re-planned from this page: {"new route" if changed else "no known route; the model explores"}.', flush=True)
                    if changed:
                        continue          # decide again with the new route; otherwise the chosen action runs
                if tracker:
                    tracker.observe(action, replayed=not calls)
                if kind == 'done' and done_rejections < MAX_DONE_REJECTIONS:
                    verdict = check_done(goal, obs, result['actions'][:-1], memory=memory,
                                         finish_when=(tracker.plan.get('finish_when') if tracker else None))
                    result['model_calls'] += verdict.pop('calls', [])
                    item['done_check'] = verdict
                    if not verdict['all_met']:
                        done_rejections += 1
                        item['execution'] = 'done_rejected'
                        done_feedback = {'missing': verdict['missing'], 'next_step': verdict['next_step'],
                                         'note': 'Your done was rejected: these conditions of the task are not met yet. '
                                                 'Do the next step, check the page, then finish.'}
                        print('Done rejected, not met yet: ' + '; '.join(verdict['missing']), flush=True)
                        emit('review', step=step, assessment='further', next_step=verdict['next_step'])
                        continue
                if kind == 'done':
                    item['execution'] = 'done'
                    result['termination'] = 'agent_done'
                    result['answer'] = action.get('answer')
                    break
                action_error = None
                try:
                    index = action.get('index')
                    if type(index) is int and 0 <= index < len(obs['controls']):
                        chosen = obs['controls'][index]
                        text = (str(action.get('value') or '') if chosen.get('type') == 'select' else chosen.get('label', '')).lower()
                        if any(term in text for term in BLOCKED_LABEL_TERMS):
                            raise ActionBlocked('Blocked login, payment, checkout, or purchase action; manual review needed.')
                    validate_offered_action(action, offered)
                    if kind in ('switch_tab', 'close_tab'):
                        page = tabs.act(page, action, step, result)
                        item['execution'] = 'succeeded'
                    else:
                        opened = []

                        def record_opened_tab(new_page):
                            opened.append(new_page)
                        context.on('page', record_opened_tab)
                        try:
                            detail = execute_action(page, obs, action)
                            item['execution'] = 'succeeded'
                            if isinstance(detail, dict):
                                item['execution_detail'] = detail
                            page.wait_for_timeout(800)
                            if isinstance(item.get('execution_detail'), dict):
                                item['execution_detail']['page_reloaded'] = page.url.split('#')[0] != obs['url'].split('#')[0]
                        finally:
                            context.remove_listener('page', record_opened_tab)
                        page = follow_opened_tabs(page, opened, step, result, tabs)
                    if not safe_amazon_page(page.url):
                        raise ActionBlocked(f"Browser navigated away from {current_site()['name']}; stopping.")
                except Exception as exc:
                    action_error = exc
                    item['error'] = str(exc)
                    if item['execution'] != 'succeeded':
                        item['execution'] = 'rejected' if isinstance(exc, ActionBlocked) else 'failed'
                if action_error:
                    page_moved = isinstance(action_error, PlaywrightError) and re.search(
                        r'not attached to the DOM|context was destroyed|detached|navigat', str(action_error), re.I)
                    if isinstance(action_error, ActionBlocked) or not (isinstance(action_error, (ValueError, BrowserTimeout)) or page_moved):
                        raise action_error
                    print(f'Action failed ({action_error}); choosing again.', flush=True)
            else:
                result['termination'] = 'action_limit'
        except (KeyboardInterrupt, EOFError):
            result['termination'] = 'user_stopped'
        except Exception as exc:
            result['termination'] = result['termination'] or 'error'
            result['error'] = str(exc)
        finally:
            if page:
                try:
                    if not safe_amazon_page(page.url):
                        raise ActionBlocked(f"Final capture omitted for a page outside {current_site()['name']}.")
                    final = {'url': page.url, 'title': page.title(), 'text': page.locator('body').inner_text(timeout=5000)[:30000]}
                    if verification_page(final):
                        result['capture_error'] = 'Final capture omitted for a sign-in or verification page.'
                    else:
                        result['final_page'] = final
                        page.screenshot(path=str(run_dir / 'final.png'), full_page=True, timeout=10000)
                except Exception as exc:
                    result['capture_error'] = str(exc)
            if browser and page:
                result['browser_kept_open'] = True
                emit('final', url=page.url, termination=result.get('termination'), error=result.get('error'),
                     answer=result.get('answer'), trace=result, shared_browser=True)
            elif keep_open and page:
                emit('final', url=page.url, termination=result.get('termination'), error=result.get('error'),
                     answer=result.get('answer'), trace=result)
                try:
                    keep_open(page)
                except Exception as exc:
                    result['keep_open_error'] = str(exc)
            if context and not browser:
                try:
                    context.close()
                except Exception as exc:
                    result['cleanup_error'] = str(exc)
    result['plan_progress'] = tracker.summary() if tracker else None
    result['decisions'] = len(result['actions'])
    result['decision_model_calls'] = sum(1 for c in result['model_calls'] if c.get('call') == 'decision')
    result['planning_model_calls'] = sum(1 for c in result['model_calls'] if c.get('call') not in ('decision', 'done_check'))
    result['check_model_calls'] = sum(1 for c in result['model_calls'] if c.get('call') == 'done_check')
    result['done_rejections'] = sum(1 for a in result['actions'] if a.get('execution') == 'done_rejected')
    result['usage'] = llm.tokens(result['model_calls'])
    result['browser_actions'] = sum(a['execution'] == 'succeeded' for a in result['actions'])
    result['elapsed_seconds'] = round(time.monotonic() - start, 3)
    result['ended_at'] = now()
    path = run_dir / 'trace.json'
    result['trace_path'] = str(path)
    path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
    print('\nResult:', json.dumps({k: result.get(k) for k in ('termination', 'error', 'answer', 'browser_actions',
                                                              'decision_model_calls', 'elapsed_seconds', 'trace_path')}, indent=2))
    return result
