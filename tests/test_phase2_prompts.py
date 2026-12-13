"""Phase 2: a prompt cannot change without a new PROMPT_VERSION; model calls record the prompt they sent."""
import hashlib
import unittest

from spandan import prompts
from spandan.models import PROMPT_VERSION, SYSTEM_SUFFIX


class PromptLockTests(unittest.TestCase):
    def test_every_registered_prompt_matches_the_lock(self):
        self.assertEqual(prompts.changed(), [], 'A prompt changed: bump PROMPT_VERSION, then python -m spandan.prompts --write')
        self.assertEqual(prompts.lock()['prompt_version'], PROMPT_VERSION)
        self.assertEqual(prompts.lock()['digest'], prompts.digest(prompts.current()))

    def test_write_refuses_a_changed_prompt_under_the_same_version(self):
        from spandan import validation
        original = validation.REVIEW_PROMPT
        saved = prompts.LOCK.read_text(encoding='utf-8')
        try:
            validation.REVIEW_PROMPT = original + ' Extra.'
            self.assertIn('spandan.validation.REVIEW_PROMPT', prompts.changed())
            with self.assertRaises(SystemExit):
                prompts.write()
        finally:
            validation.REVIEW_PROMPT = original
            prompts.LOCK.write_text(saved, encoding='utf-8')

    def test_model_calls_record_the_system_prompt_hash(self):
        import json
        import httpx
        from pydantic import BaseModel
        from spandan.models import LocalModels

        class Out(BaseModel):
            ok: bool

        def handler(request):
            return httpx.Response(200, json={'message': {'content': json.dumps({'ok': True})}, 'done': True,
                                             'done_reason': 'stop'})
        models = LocalModels()
        models.client = httpx.Client(base_url='http://127.0.0.1:11434', transport=httpx.MockTransport(handler))
        trace = []
        models.chat('m:1', 'test', 'Say ok.', {}, Out, trace, {'m:1': 'sha256:x'}, budget=10)
        self.assertEqual(trace[0]['prompt_sha256'], hashlib.sha256(('Say ok.' + SYSTEM_SUFFIX).encode()).hexdigest())
        self.assertEqual(len(trace[0]['cache_key']), len(trace[0]['request_hash']))
        models.close()

    def test_passage_results_carry_the_prompt_digest(self):
        from spandan.validation import _prompt_digest
        self.assertEqual(_prompt_digest(), prompts.digest(prompts.current()))


if __name__ == '__main__':
    unittest.main()
