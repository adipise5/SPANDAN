"""v3: a reply that loops on one token is asked for once more with a repeat penalty and a second fixed seed."""

import json
import unittest

import httpx
from pydantic import BaseModel

from spandan import models as model_module


class Answer(BaseModel):
    english: str


class RepetitionRetryTests(unittest.TestCase):
    def client(self, first):
        seen = []

        def handler(request):
            body = json.loads(request.content)
            seen.append(body['options'])
            if len(seen) == 1:
                return first
            return httpx.Response(200, json={'done': True, 'done_reason': 'stop',
                                             'message': {'content': '{"english": "I submit a copy of the RC book."}'}})
        return httpx.Client(base_url='http://ollama', transport=httpx.MockTransport(handler)), seen

    def run_chat(self, first):
        models = model_module.LocalModels.__new__(model_module.LocalModels)
        models.client, seen = self.client(first)
        models.cache = None
        trace = []
        result = models.chat('gemma3:4b', 'Translation A', 'Translate.', {'source': 'x'}, Answer, trace,
                             {'gemma3:4b': 'v1'})
        return result, seen, trace

    def test_aborted_repetition_is_retried_with_a_penalty(self):
        result, seen, trace = self.run_chat(httpx.Response(500, json={'error': 'prediction aborted, token repeat limit reached'}))
        self.assertEqual(result.english, 'I submit a copy of the RC book.')
        self.assertEqual(seen[1]['repeat_penalty'], 1.3)
        self.assertNotEqual(seen[0]['seed'], seen[1]['seed'])
        self.assertEqual(trace[0]['retried'], 'repetition')

    def test_reply_cut_at_the_budget_is_retried(self):
        looping = httpx.Response(200, json={'done': True, 'done_reason': 'length', 'message': {'content': '⟦TAG1⟧ ' * 50}})
        result, seen, _ = self.run_chat(looping)
        self.assertEqual(len(seen), 2)
        self.assertEqual(result.english, 'I submit a copy of the RC book.')


if __name__ == '__main__':
    unittest.main()
