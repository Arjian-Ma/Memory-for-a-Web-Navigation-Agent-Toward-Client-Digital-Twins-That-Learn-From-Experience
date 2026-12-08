import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from browser_agent.memory import action_memory_client as client
from browser_agent.memory.action_memory_server import Store, handler


class ActionMemoryServerTests(unittest.TestCase):
    def test_http_store_history_search_and_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'actions.sqlite3'; store=Store(path)
            try: server=ThreadingHTTPServer(('127.0.0.1',0),handler(store))
            except PermissionError: self.skipTest('Sandbox does not allow loopback sockets.')
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                with patch.object(client,'BASE',f'http://127.0.0.1:{server.server_port}'):
                    self.assertTrue(client.health()['ok'])
                    first={'run_id':'a','step':1,'goal':'Find invoice help','action':{'type':'click'},
                           'target':'Customer Service','execution':'succeeded','after_summary':'Help page'}
                    client.put(first)
                    client.put({**first,'review':{'purpose':'Find help','evidence':'Help page'}})
                    client.put({'run_id':'b','step':1,'goal':'Find coffee mug','target':'Search Amazon','after_summary':'Mug results'})
                    self.assertEqual(len(client.history('a')),1)
                    self.assertEqual(client.history('a')[0]['review']['purpose'],'Find help')
                    self.assertEqual(client.search('invoice help','b')[0]['run_id'],'a')
                    self.assertEqual(client.search('invoice help','a'),[])
                self.assertEqual(len(Store(path).history('a')),1)
            finally:
                server.shutdown();server.server_close();thread.join()

    def test_action_result_does_not_require_review_to_be_stored(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=Store(Path(tmp)/'db')
            store.put({'run_id':'r','step':1,'execution':'failed','after_summary':'unchanged'})
            self.assertEqual(store.history('r')[0]['execution'],'failed')

    def test_search_persistence_and_current_run_exclusion(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'db'; store=Store(path)
            store.put({'run_id':'a','step':1,'goal':'Find invoice','target':'Customer Service','after_summary':'invoice page'})
            store.put({'run_id':'b','step':1,'goal':'Find coffee mug','after_summary':'mug results'})
            self.assertEqual(Store(path).search('invoice',exclude_run='b')[0]['run_id'],'a')
            self.assertEqual(store.search('invoice',exclude_run='a'),[])
