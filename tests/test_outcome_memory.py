import tempfile
import unittest
import json
import sqlite3
from pathlib import Path
from unittest.mock import patch

from browser_agent.memory.outcome_memory import OutcomeStore, canonical_page


class OutcomeMemoryTests(unittest.TestCase):
    def test_client_rejects_outdated_server_instead_of_silently_missing_failures(self):
        from browser_agent.memory import outcome_memory_client as client
        with patch.object(client,'request',return_value={'matches':[]}):
            with self.assertRaisesRegex(RuntimeError,'restart python -m browser_agent.memory.outcome_memory_server'):
                client.OutcomeStore().failed_matches(url='https://amazon.com/')

    def test_client_accepts_current_matcher_version(self):
        from browser_agent.memory import outcome_memory_client as client
        with patch.object(client,'request',return_value={'matches':[], 'matcher_version':client.MATCHER_VERSION}):
            self.assertEqual(client.OutcomeStore().failed_matches(url='https://amazon.com/'),[])

    def test_judged_outcomes_are_persistent_and_profile_scoped(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'outcomes.db'; store=OutcomeStore(path)
            store.save(run_id='a',profile='alice',task_id='goal-043',goal='Find invoice help page',
                       url='https://www.amazon.com/s?k=invoice&ref=abc',verdict='fail',reflection='Use help search')
            matches=OutcomeStore(path).failed_matches(profile='alice',task_id='goal-043',goal='Find invoice help page',
                                                      url='https://www.amazon.com/s?ref=other&k=invoice')
            self.assertEqual(matches[0]['reflection'],'Use help search')
            self.assertFalse(store.failed_matches(profile='bob',task_id='goal-043',goal='Find invoice help page',url='https://www.amazon.com/s?k=invoice'))
            self.assertFalse(store.failed_matches(profile='alice',task_id='goal-043',goal='Find invoice help page',url='https://www.amazon.com/s?k=receipt'))
            self.assertFalse(store.failed_matches(profile='alice',task_id='other',goal='Add coffee mugs to cart',url='https://www.amazon.com/s?k=invoice'))

    def test_pass_and_unknown_page_do_not_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=OutcomeStore(Path(tmp)/'db')
            store.save(run_id='a',profile='p',task_id='a',goal='find invoice',url='https://amazon.com/help',verdict='pass')
            self.assertEqual(store.failed_matches(profile='p',task_id='a',goal='find invoice',url='https://amazon.com/help'),[])
            self.assertIsNone(canonical_page('https://other.example/help'))

    def test_opposite_action_and_different_quantity_are_not_similar(self):
        from browser_agent.memory.outcome_memory import similarity
        self.assertEqual(similarity('add 1 mug to the shopping cart now','remove 1 mug from the shopping cart now'),0)
        self.assertEqual(similarity('add 1 mug to the shopping cart now','add 2 mugs to the shopping cart now'),0)

    def test_outcome_can_be_saved_before_reflection_and_updated(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=OutcomeStore(Path(tmp)/'db'); args=dict(run_id='a',profile='p',task_id='a',goal='find invoice',url='https://amazon.com/help',verdict='fail')
            store.save(**args)
            self.assertIsNone(store.failed_matches(profile='p',task_id='a',goal='find invoice',url='https://amazon.com/help')[0]['reflection'])
            store.save(**args,reflection='Inspect help links')
            self.assertEqual(store.failed_matches(profile='p',task_id='a',goal='find invoice',url='https://amazon.com/help')[0]['reflection'],'Inspect help links')

    def test_search_session_tokens_match_old_records_but_real_filters_remain_distinct(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'db';store=OutcomeStore(path)
            store.save(run_id='a',profile='p',task_id='goal-066',goal='Find usb cable and apply rating filter',
                       url='https://www.amazon.com/s?k=cable&s=review-rank&ds=old',verdict='fail')
            # Simulate a row written by the old server, which retained ds.
            with sqlite3.connect(path) as db:
                db.execute('UPDATE outcomes SET page=? WHERE run_id=?',('https://www.amazon.com/s?ds=old&k=cable&s=review-rank','a'))
            args={'profile':'p','task_id':'goal-066','goal':'Find usb cable and apply rating filter'}
            self.assertEqual(len(store.failed_matches(**args,url='https://www.amazon.com/s?k=cable&s=review-rank&ds=new')),1)
            self.assertEqual(store.failed_matches(**args,url='https://www.amazon.com/s?k=cable&s=review-rank&rh=p_72%3A124'),[])
            self.assertEqual(store.failed_matches(**args,url='https://www.amazon.com/s?k=cable&s=price-asc-rank&ds=new'),[])
            self.assertEqual(store.failed_matches(**args,url='https://www.amazon.com/s?k=other&s=review-rank&ds=new'),[])

    def test_failed_steps_come_from_trace_without_judge_reason(self):
        from browser_agent.agents import agent
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);folder=root/'runs'/'r';folder.mkdir(parents=True)
            (root/'tasks').mkdir()
            task={'id':'goal-066','goal':'Find cable filter','category':'comparison_and_filters'}
            (root/'tasks'/'amazon_goals_v2.json').write_text(json.dumps({'tasks':[task]}))
            trace={'task_id':task['id'],'goal':task['goal'],'actions':[{'step':3,'execution':'succeeded',
                'action':{'type':'select','index':0,'value':'Avg. Customer Review'},
                'observation':{'controls':[{'label':'Featured\nAvg. Customer Review'}]}}]}
            path=folder/'trace.json';path.write_text(json.dumps(trace))
            store=OutcomeStore(root/'outcomes.db')
            store.save(run_id='r',profile='p',task_id=task['id'],goal=task['goal'],
                       url='https://amazon.com/s?k=cable&s=review-rank',verdict='fail',trace_path=str(path))
            with patch.object(agent,'ROOT',root):
                match=store.failed_matches(profile='p',task_id=task['id'],goal=task['goal'],url='https://amazon.com/s?k=cable&s=review-rank&ds=new')[0]
            self.assertEqual(match['failed_steps'][0]['selected_option'],'Avg. Customer Review')
            self.assertEqual(match['failed_steps'][0]['action'],'select')
            self.assertNotIn('judge_reason',json.dumps(match))
