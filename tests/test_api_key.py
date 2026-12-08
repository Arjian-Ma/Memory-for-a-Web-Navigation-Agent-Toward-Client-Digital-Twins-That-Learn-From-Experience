"""Memory-off runs use OPENAI_API_KEY_NO_MEMORY; memory-on runs and an empty field use OPENAI_API_KEY."""
import inspect
import os
import unittest
from unittest.mock import patch

from browser_agent.agents import agent, amazon_agent


class ApiKeyTests(unittest.TestCase):
    def test_choice_of_key(self):
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'main', 'OPENAI_API_KEY_NO_MEMORY': 'second'}), patch.object(agent, 'load_env'):
            self.assertEqual(agent.api_key_env_for(False), 'OPENAI_API_KEY_NO_MEMORY')
            self.assertEqual(agent.api_key_env_for(True), 'OPENAI_API_KEY')
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'main', 'OPENAI_API_KEY_NO_MEMORY': ' '}), patch.object(agent, 'load_env'):
            self.assertEqual(agent.api_key_env_for(False), 'OPENAI_API_KEY')

    def test_model_calls_send_the_selected_key(self):
        sent = []

        class Response:
            def __enter__(self): return self
            def __exit__(self, *a): return False

        def fake_urlopen(request, timeout):
            sent.append(request.get_header('Authorization'))
            raise agent.urllib.error.HTTPError(request.full_url, 500, 'x', {}, None)

        env = {'OPENAI_API_KEY': 'main', 'OPENAI_API_KEY_NO_MEMORY': 'second', 'OPENAI_MODEL': 'm'}
        with patch.dict(os.environ, env), patch.object(agent.urllib.request, 'urlopen', fake_urlopen):
            for name in ('OPENAI_API_KEY_NO_MEMORY', 'OPENAI_API_KEY'):
                with agent.using_api_key(name), self.assertRaises(RuntimeError):
                    agent.model_action('t', {}, [], 1)
            with self.assertRaises(RuntimeError):
                agent.model_action('t', {}, [], 1)   # outside a run: main key
        self.assertEqual(sent, ['Bearer second', 'Bearer main', 'Bearer main'])

    def test_run_wraps_with_key_and_keeps_signature(self):
        params = inspect.signature(amazon_agent.run).parameters
        self.assertIn('action_memory_enabled', params)
        seen = []
        with patch.object(amazon_agent, '_run', side_effect=lambda *a, **k: seen.append(agent._API_KEY_ENV.get()) or {}), \
             patch.object(amazon_agent, 'api_key_env_for', side_effect=lambda m: 'OPENAI_API_KEY' if m else 'OPENAI_API_KEY_NO_MEMORY'):
            off = amazon_agent.run('goal', action_memory_enabled=False)
            on = amazon_agent.run('goal', 5, 'default', None, None, 0, action_memory_enabled=True)
        self.assertEqual(seen, ['OPENAI_API_KEY_NO_MEMORY', 'OPENAI_API_KEY'])
        self.assertEqual((off['api_key_env'], on['api_key_env']), ('OPENAI_API_KEY_NO_MEMORY', 'OPENAI_API_KEY'))


if __name__ == '__main__':
    unittest.main()
