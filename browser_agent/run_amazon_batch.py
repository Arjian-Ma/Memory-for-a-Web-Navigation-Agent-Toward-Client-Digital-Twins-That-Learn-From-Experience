"""Run Amazon tasks sequentially, preserving each transcript and result."""
import argparse
import contextlib
import json
import sys
import traceback
import time
import shutil
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from browser_agent.agents.agent import ROOT, now, load_env
from browser_agent.agents.amazon_agent import run, profile_path, browser_options
from browser_agent.evaluation.amazon_judge import judge, binary_verdict
from browser_agent.agents.browser_prompt import PROMPT_FORMAT
from browser_agent.memory import simple_memory
from browser_agent.memory import guidance
from browser_agent.memory import reflection
from browser_agent.memory import outcome_memory_client as outcome_memory
from browser_agent.memory import reflection_memory_client
class Tee:
    def __init__(self, *streams): self.streams = streams
    def write(self, text):
        for stream in self.streams: stream.write(text); stream.flush()
        return len(text)
    def flush(self):
        for stream in self.streams: stream.flush()

def reset_cart(profile):
    """Clear only the active cart; stop unless an empty-cart message is visible."""
    from playwright.sync_api import sync_playwright
    load_env()
    removed = 0
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(str(profile_path(profile)), **browser_options())
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto('https://www.amazon.com/gp/cart/view.html', wait_until='domcontentloaded', timeout=30000)
            page.locator('body').wait_for(state='visible', timeout=15000)
            missing_control_checks = 0
            for _ in range(51):
                page.wait_for_timeout(1000)
                if not page.url.startswith('https://www.amazon.com/'):
                    raise RuntimeError('Cart reset encountered sign-in or navigation away from Amazon. Complete verification manually and retry.')
                # Limit deletions to the active-cart container, never saved-for-later items.
                active = page.locator('#sc-active-cart')
                if active.count() and active.first.is_visible() and 'your amazon cart is empty' in active.first.inner_text().lower():
                    return removed
                if not active.count():
                    raise RuntimeError('Could not identify the active cart or verify that it is empty.')
                delete = active.locator('input[value="Delete"], input[name*="submit.delete"], button[aria-label^="Delete"], input[aria-label^="Delete"]')
                visible = [delete.nth(i) for i in range(delete.count()) if delete.nth(i).is_visible()]
                if not visible:
                    # Amazon can briefly show neither a delete control nor the empty-cart
                    # message while it processes the previous deletion.
                    missing_control_checks += 1
                    if missing_control_checks < 12:
                        if missing_control_checks % 3 == 0:
                            # Some cart versions do not replace the stale item container
                            # after deletion until the page is refreshed.
                            page.reload(wait_until='domcontentloaded', timeout=30000)
                        continue
                    raise RuntimeError('Could not find a visible delete control or verify that the cart is empty after waiting.')
                missing_control_checks = 0
                if removed >= 50:
                    raise RuntimeError('Cart reset stopped after 50 deletions; the cart is not verified empty.')
                visible[0].click(timeout=10000)
                removed += 1
            raise RuntimeError('Cart reset did not finish.')
        finally:
            try: context.close()
            except Exception as exc: print(f'Browser cleanup after cart reset failed: {exc}', flush=True)

def main(argv=None, *, tasks_override=None):
    parser = argparse.ArgumentParser(description='Run Amazon tasks in order with a manual reset before each task.')
    parser.add_argument('--max-actions', type=int, default=100)
    parser.add_argument('--max-attempts', type=int, default=20, help='Maximum attempts per task (default: 20)')
    parser.add_argument('--reset-cart', choices=('always','cart','never'), default='always', help='When to reset the active cart before an attempt')
    parser.add_argument('--profile', default='default', help='Dedicated browser profile name')
    parser.add_argument('--task-set', type=Path, default=ROOT / 'tasks' / 'amazon_goals_v2.json', help='Path to the task-set JSON file')
    parser.add_argument('--auto', action='store_true', help='Run tasks without pausing for manual resets')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--memory-mode', choices=('on', 'off'), default='off', help='Use cross-task reflection memory (default: off)')
    mode.add_argument('--memory', dest='memory_mode', action='store_const', const='on', help='Alias for --memory-mode on')
    parser.add_argument('--graph-reflection', action='store_true', help='Review the action graph after every agent decision')
    parser.add_argument('--seed-memory', type=Path, help='JSONL file of model-generated reflection memories')
    parser.add_argument('--start', type=int, default=1, help='First task number, inclusive')
    parser.add_argument('--end', type=int, default=100, help='Last task number, inclusive')
    parser.add_argument('--site-map', action='store_true',
                        help='Memory on: use the site map (site_map/site_map.sqlite3): link destinations, page summaries, planned path')
    parser.add_argument('--site-map-replay', action='store_true',
                        help='With --site-map: take the planned path\'s next click without asking the model')
    parser.add_argument('--learned-guidance', action='store_true',
                        help='Memory on: add the learned guidance in action_memory/ to the agent prompt and revise it after each reflection')
    parser.add_argument('--continue-on-failure', action='store_true',
                        help='Experiment mode: count action-limit and agent-error attempts as failed attempts, and after the '
                             'attempt limit record the task as failed and continue with the next task instead of stopping')
    args = parser.parse_args(argv)
    args.memory = args.memory_mode == 'on'
    try: profile_path(args.profile)
    except ValueError as exc: parser.error(str(exc))
    tasks = tasks_override if tasks_override is not None else json.loads(args.task_set.read_text())['tasks']
    if not 1 <= args.start <= args.end <= len(tasks): parser.error('Select a valid inclusive task range.')
    if args.max_actions < 1: parser.error('--max-actions must be positive.')
    if args.max_attempts is not None and args.max_attempts < 1: parser.error('--max-attempts must be positive.')
    if args.seed_memory and not args.memory: parser.error('--seed-memory requires --memory.')
    if args.learned_guidance and not args.memory: parser.error('--learned-guidance requires memory mode on.')
    if (args.site_map or args.site_map_replay) and not args.memory: parser.error('--site-map requires memory mode on.')
    if args.site_map_replay and not args.site_map: parser.error('--site-map-replay requires --site-map.')
    if args.seed_memory and not args.seed_memory.is_file(): parser.error('--seed-memory file does not exist.')
    try:
        outcome_memory.health()
        if args.memory: reflection_memory_client.load()
    except Exception as exc:
        raise RuntimeError('Required local memory services are unavailable. Start python -m browser_agent.memory.action_memory_server and python -m browser_agent.memory.outcome_memory_server in separate terminals.') from exc
    batch = ROOT / 'runs' / ('batch-' + datetime.now().astimezone().strftime('%Y-%m-%d_%H-%M-%S') + '-' + uuid4().hex[:5])
    batch.mkdir(parents=True)
    memory_path = batch / 'memory.jsonl'
    seeded = 0
    if args.seed_memory:
        records = simple_memory.load(args.seed_memory)
        if any(not simple_memory.is_reflection_memory(x) or x.get('judge_verdict') not in ('pass','fail') for x in records):
            parser.error('Seed memory must contain model-generated reflections with pass or fail verdicts.')
        shutil.copyfile(args.seed_memory, memory_path)
        for record in records: reflection_memory_client.put(record)
        seeded = len(records)
    summary = {'started_at': now(), 'profile': args.profile, 'task_set': str(args.task_set.resolve()), 'automatic': args.auto, 'memory_enabled':args.memory, 'seeded_memories':seeded, 'memory_path':str(memory_path) if args.memory else None, 'tasks': [], 'status': 'in_progress', 'note': f'Cart reset policy: {args.reset_cart}. Agent completion is not an independent evaluation.'}
    summary['max_attempts'] = args.max_attempts
    summary['cart_reset_policy'] = args.reset_cart
    summary['graph_reflection_enabled'] = args.graph_reflection
    summary['memory_mode'] = args.memory_mode
    summary['continue_on_failure'] = args.continue_on_failure
    summary['learned_guidance_enabled'] = args.learned_guidance
    guidance_dir = ROOT / 'action_memory'
    if args.learned_guidance:
        summary['learned_guidance_version_at_start'] = guidance.read(guidance_dir)[1]
    summary['prompt_format'] = PROMPT_FORMAT
    summary['reflection_format'] = reflection.REFLECTION_FORMAT if args.memory else None
    summary_path = batch / 'summary.json'
    def save(): summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + '\n')
    save()
    print(f'Batch output: {batch}', flush=True)
    print(f'Cart reset policy: {args.reset_cart}. Unverified results count as fail and are retried.', flush=True)
    try:
        selected_tasks = tasks[args.start-1:args.end]
        task_index = 0
        attempt_number = 1
        previous_memory = None
        while task_index < len(selected_tasks):
            task = selected_tasks[task_index]
            print(f'\n{task["id"]} (attempt {attempt_number}): {task["goal"]}', flush=True)
            if not args.auto and attempt_number == 1:
                response = input('When the starting state is ready, press Enter to run; type q and Enter to stop: ').strip().lower()
                if response == 'q':
                    summary['status'] = 'stopped_by_user'
                    break
            log_path = batch / (task['id'] + '.log')
            result = None
            judgment = None
            judge_error = None
            judge_stopped = False
            reflection_error = None
            reflection_seconds = None
            reflection_diagnostics_path = None
            outcome_error = None
            outcome_saved = False
            error = None
            reset_error = None
            removed = None
            retrieved = []
            retrieval_seconds = 0.0
            try:
                with log_path.open('a' if attempt_number > 1 else 'w', encoding='utf-8') as log:
                    with contextlib.redirect_stdout(Tee(sys.stdout, log)), contextlib.redirect_stderr(Tee(sys.stderr, log)):
                        print(f'Task ID: {task["id"]}\nGoal: {task["goal"]}', flush=True)
                        try:
                            should_reset = args.reset_cart == 'always' or (args.reset_cart == 'cart' and task.get('category') == 'cart_workflows')
                            if should_reset:
                                print('Resetting the active cart...', flush=True)
                                try:
                                    removed = reset_cart(args.profile)
                                except Exception as exc:
                                    reset_error = str(exc)
                                    raise
                                print(f'Cart verified empty; removed {removed} item(s).', flush=True)
                            failed_routes = []
                            if args.memory:
                                retrieval_start = time.monotonic()
                                records = reflection_memory_client.load()
                                failed_routes = simple_memory.task_failed_routes(records, task)
                                success_matches = simple_memory.prefer_short_routes(simple_memory.retrieve(
                                    [r for r in records if r.get('judge_verdict')=='pass'], task['goal'], task.get('category',''), limit=6))
                                failure_matches = simple_memory.retrieve([r for r in records if r.get('judge_verdict')=='fail'], task['goal'], task.get('category',''))
                                if previous_memory is not None:
                                    # Ensure the just-judged attempt is visible on its retry.
                                    group = success_matches if previous_memory.get('judge_verdict')=='pass' else failure_matches
                                    group[:] = ([previous_memory] + [m for m in group if m['memory_id'] != previous_memory['memory_id']])[:3]
                                matches = success_matches + failure_matches
                                retrieval_seconds = round(time.monotonic() - retrieval_start, 6)
                                retrieved = [simple_memory.for_prompt(m) for m in matches]
                                print(f'Retrieved {len(success_matches)} successful and {len(failure_matches)} failed memories in {retrieval_seconds}s.', flush=True)
                            explored = None
                            guidance_update = None
                            learned_version = 0
                            if args.memory:
                                earlier = []
                                sources = [r.get('source_trace') for r in records
                                           if r.get('task_id') == task['id'] and r.get('goal') == task['goal'] and r.get('judge_verdict') == 'fail']
                                if attempt_number > 1:
                                    sources += [p.get('trace_path') for p in summary['tasks'][-1].get('attempts', [])]
                                for source in dict.fromkeys(s for s in sources if s):
                                    try: earlier.append(json.loads(Path(source).read_text()))
                                    except (OSError, TypeError, ValueError): pass
                                explored = simple_memory.explored_pages(earlier) or None
                            learned_text, learned_version = guidance.read(guidance_dir) if args.learned_guidance else ('', 0)
                            result = run(task['goal'], args.max_actions, args.profile, task['id'], retrieved, retrieval_seconds,
                                         graph_reflection=args.graph_reflection, retry_reflection=previous_memory if args.memory else None,
                                         failed_routes=failed_routes, action_memory_enabled=args.memory, explored_pages=explored,
                                         learned_guidance=learned_text or None, site_map=args.site_map,
                                         site_map_replay=args.site_map_replay)
                            page_url=(result.get('final_page') or {}).get('url')
                            try:
                                outcome_memory.OutcomeStore().save(run_id=Path(result['trace_path']).parent.name,
                                    profile=args.profile,task_id=task['id'],goal=task['goal'],url=page_url,
                                    verdict='unjudged',trace_path=result['trace_path'])
                                outcome_saved=True
                            except Exception as exc:
                                outcome_error=str(exc)
                                print(f'Could not save task outcome: {exc}',flush=True)
                            if result.get('termination') == 'agent_done':
                                print('Running independent judge before the next cart reset...', flush=True)
                                try:
                                    judgment = binary_verdict(judge(Path(result['trace_path']), task, args.profile))
                                    judge_stopped = judgment.get('reason') == 'Judge verification stopped by user.'
                                    judge_error = judgment.get('judge_execution_error')
                                except Exception as exc:
                                    judge_error = str(exc)
                                    print(f'Judge could not complete: {judge_error}', flush=True)
                            if judgment is not None and not judge_stopped and not judge_error and not outcome_memory.canonical_page(page_url):
                                print('Outcome memory: no eligible Amazon final-page URL was captured.',flush=True)
                            if judgment is not None and not judge_stopped and not judge_error:
                                try:
                                    outcome_memory.OutcomeStore().save(run_id=Path(result['trace_path']).parent.name,
                                        profile=args.profile,task_id=task['id'],goal=task['goal'],url=page_url,
                                        verdict=judgment['verdict'],trace_path=result['trace_path'])
                                    outcome_saved=True
                                except Exception as exc:
                                    outcome_error=str(exc)
                                    print(f'Could not save judged outcome: {exc}',flush=True)
                            if args.memory and result.get('termination') != 'user_stopped' and judgment is not None and not judge_stopped and not judge_error:
                                print('Generating a model-based reflection...', flush=True)
                                try:
                                    memory = reflection_memory_client.generate(task, result['trace_path'], judgment['verdict'], matches)
                                    simple_memory.append(memory_path, memory)
                                    if args.learned_guidance:
                                        # Let the new reflection revise the guidance; a failed update keeps the old version.
                                        try:
                                            current, _ = guidance.read(guidance_dir)
                                            revised = guidance.update(current, [memory])
                                            version = guidance.save(guidance_dir, revised, trigger=f"{task['id']} attempt {attempt_number} ({judgment['verdict']})")
                                            guidance_update = {'version': version, 'changes': revised['changes'], 'seconds': revised['seconds'], 'usage': revised['usage']}
                                            print(f"Learned guidance updated to v{version} ({len(revised['changes'])} changes).", flush=True)
                                        except Exception as exc:
                                            guidance_update = {'error': str(exc)}
                                            print(f'Learned guidance was not updated: {exc}', flush=True)
                                    previous_memory = memory
                                    reflection_seconds = memory['reflection_seconds']
                                    reflection_diagnostics_path = memory.get('reflection_diagnostics_path')
                                    if outcome_saved:
                                        try:
                                            outcome_memory.OutcomeStore().save(run_id=Path(result['trace_path']).parent.name,
                                                profile=args.profile,task_id=task['id'],goal=task['goal'],url=page_url,
                                                verdict=judgment['verdict'],reflection=memory['reflection'],trace_path=result['trace_path'])
                                        except Exception as exc:
                                            outcome_error=str(exc)
                                            print(f'Could not save outcome reflection: {exc}',flush=True)
                                    print('Reflection saved to memory.', flush=True)
                                except Exception as exc:
                                    reflection_error = str(exc)
                                    reflection_diagnostics_path = getattr(exc,'reflection_diagnostics_path',None)
                                    print(f'Reflection failed; stopping batch: {reflection_error}', flush=True)
                        except Exception:
                            traceback.print_exc()
                            raise
            except Exception as exc:
                error = str(exc)
            screenshot = Path(result['trace_path']).with_name('final.png') if result else None
            attempt_row = {'id': task['id'], 'goal': task['goal'], 'attempt_number':attempt_number, 'log_path': str(log_path),
                'trace_path': result.get('trace_path') if result else None,
                'screenshot_path': str(screenshot) if screenshot and screenshot.exists() else None,
                'termination': result.get('termination') if result else 'runner_error',
                'error': result.get('error') if result else error,
                'cart_reset_removed': removed,
                'cart_reset_error': reset_error,
                'browser_actions': result.get('browser_actions') if result else None,
                'decisions': result.get('decisions') if result else None,
                'prompt_path': result.get('prompt_path') if result else None,
                'navigation_guidance_sha256': result.get('navigation_guidance_sha256') if result else None,
                'action_ranking_calls': result.get('action_ranking_calls') if result else None,
                'action_ranking_seconds': result.get('action_ranking_seconds') if result else None,
                'action_ranking_usage': result.get('action_ranking_usage') if result else None,
                'action_progress_review_calls': result.get('action_progress_review_calls') if result else None,
                'action_progress_review_seconds': result.get('action_progress_review_seconds') if result else None,
                'action_progress_review_usage': result.get('action_progress_review_usage') if result else None,
                'action_graph_path': result.get('action_graph_path') if result else None,
                'graph_reflection_calls': result.get('graph_reflection_calls') if result else None,
                'graph_reflection_seconds': result.get('graph_reflection_seconds') if result else None,
                'graph_reflection_usage': result.get('graph_reflection_usage') if result else None,
                'elapsed_seconds': result.get('elapsed_seconds') if result else None,
                'retrieval_seconds': retrieval_seconds if args.memory else None,
                'reflection_seconds': reflection_seconds,
                'reflection_error': reflection_error,
                'reflection_diagnostics_path': reflection_diagnostics_path,
                'outcome_memory_saved':outcome_saved, 'outcome_memory_error':outcome_error,
                'retrieved_memory_ids': [m['memory_id'] for m in retrieved],
                'evaluation': judgment.get('verdict') if judgment else None,
                'evidence_status': judgment.get('evidence_status') if judgment else None,
                'judge_path': str(Path(result['trace_path']).with_name('judge.json')) if result and judgment else None,
                'judge_error': judge_error,
                'learned_guidance_version': learned_version if args.learned_guidance else None,
                'learned_guidance_update': guidance_update if args.learned_guidance else None}
            if attempt_number == 1:
                summary['tasks'].append({**attempt_row, 'attempts':[attempt_row]})
            else:
                summary['tasks'][-1].update(attempt_row)
                summary['tasks'][-1]['attempts'].append(attempt_row)
            save()
            if reset_error:
                summary['status'] = 'cart_reset_failed'
                print('Batch stopped because the active cart could not be reset and verified.', flush=True)
                break
            if reflection_error and not args.continue_on_failure:
                summary['status'] = 'reflection_failed'
                break
            if reflection_error:
                print('Reflection failed; continuing without a reflection for this attempt (experiment mode).', flush=True)
            if outcome_error:
                summary['status'] = 'outcome_memory_failed'
                break
            if result and result.get('termination') == 'graph_reflection_error':
                summary['status'] = 'graph_reflection_failed'
                break
            if result and result.get('termination') == 'action_ranking_error':
                summary['status'] = 'action_ranking_failed'
                break
            if result and result.get('termination') == 'user_stopped':
                summary['status'] = 'stopped_by_user'
                break
            if judge_stopped:
                summary['status'] = 'stopped_by_user'
                break
            if judge_error:
                summary['status'] = 'judge_failed'
                break
            if not result or result.get('termination') != 'agent_done':
                # In experiment mode an attempt that ran out of actions or hit an agent error is a failed attempt.
                if not (args.continue_on_failure and result and result.get('termination') in ('action_limit', 'error')):
                    summary['status'] = 'agent_failed'
                    break
                verdict = 'fail'
                print(f"Attempt ended with {result.get('termination')}; counting it as a failed attempt.", flush=True)
            else:
                verdict = judgment.get('verdict') if judgment else None
            if verdict not in ('pass','fail'):
                summary['status'] = 'judge_failed'
                print('Judge did not return a result; stopping for inspection.', flush=True)
                break
            if verdict == 'fail':
                if args.max_attempts is not None and attempt_number >= args.max_attempts:
                    if args.continue_on_failure:
                        summary['tasks'][-1]['outcome'] = 'failed'
                        save()
                        print('Attempt limit reached without a judge pass; recording the task as failed and continuing.', flush=True)
                        task_index += 1
                        attempt_number = 1
                        previous_memory = None
                        continue
                    summary['status'] = 'attempt_limit'
                    print('Attempt limit reached without a judge pass.', flush=True)
                    break
                print('Judge marked this attempt as failed; retrying the task.', flush=True)
                attempt_number += 1
                continue
            summary['tasks'][-1]['outcome'] = 'passed'
            save()
            task_index += 1
            attempt_number = 1
            previous_memory = None
        else:
            summary['status'] = 'finished'
    except (KeyboardInterrupt, EOFError):
        summary['status'] = 'interrupted'
        print('\nBatch interrupted.', flush=True)
    finally:
        summary['ended_at'] = now()
        save()
        print(f'Batch summary: {summary_path}', flush=True)
    return summary

if __name__ == '__main__': main()
