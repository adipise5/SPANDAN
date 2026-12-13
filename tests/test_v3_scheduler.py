"""v3: the model worker gives a waiting case a turn between bounded batches instead of finishing a long case first."""

import tempfile
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import spandan.pipeline as pipeline
from spandan.app import create_app
from test_claims import WorkflowModels

LONG = ' '.join(f'I saw car number {n} near the gate.' for n in range(1, 13)).encode()


class SchedulerTests(unittest.TestCase):
    def wait(self, client, case_id):
        for _ in range(600):
            status = client.get(f'/api/cases/{case_id}/pipeline').json()
            if status['waiting']:
                return status
            time.sleep(.03)
        self.fail('case did not reach an officer gate')

    def test_short_case_reaches_its_gate_before_a_long_case_finishes(self):
        with patch.object(pipeline, 'TRANSLATE_BATCH', 1), tempfile.TemporaryDirectory() as folder, \
                TestClient(create_app(folder, WorkflowModels)) as client:
            long_case = client.post('/api/cases', files={'file': ('long.txt', LONG)}).json()['id']
            short_case = client.post('/api/cases', files={'file': ('short.txt', b'I saw a red car.')}).json()['id']
            short = self.wait(client, short_case)
            long = self.wait(client, long_case)
            # Order by the log's sequence number, not wall-clock seconds: on a fast machine both cases finish in one second.
            finished = lambda status: max(e['seq'] for e in status['log'] if e['node'] == 'extract_claims')
            self.assertLess(finished(short), finished(long))
            # the long case ran in several bounded passes rather than one
            self.assertGreater(sum(e['node'] == 'translate' for e in long['log']), 1)

    def test_two_long_cases_both_finish(self):
        # Each run does a batch before it may yield, so two cases that both want the model cannot hand the worker
        # back and forth forever without doing work.
        with patch.object(pipeline, 'TRANSLATE_BATCH', 1), tempfile.TemporaryDirectory() as folder,                 TestClient(create_app(folder, WorkflowModels)) as client:
            first = client.post('/api/cases', files={'file': ('a.txt', LONG)}).json()['id']
            second = client.post('/api/cases', files={'file': ('b.txt', LONG)}).json()['id']
            for case_id in (first, second):
                self.assertTrue(self.wait(client, case_id)['waiting'])


class YieldRuleTests(unittest.TestCase):
    def runner(self, **state):
        import threading
        from types import SimpleNamespace
        from collections import defaultdict
        base = dict(guard=threading.Lock(), batched=set(), no_yield=set(), wanted=defaultdict(int), queued=set())
        return SimpleNamespace(**{**base, **state})

    def test_no_yield_before_a_batch(self):
        self.assertFalse(pipeline.Pipeline._should_yield(self.runner(queued={'b'}), 'a'))

    def test_yield_after_a_batch_when_another_case_waits(self):
        self.assertTrue(pipeline.Pipeline._should_yield(self.runner(batched={'a'}, queued={'b'}), 'a'))
        self.assertFalse(pipeline.Pipeline._should_yield(self.runner(batched={'a'}, queued={'a'}), 'a'))

    def test_officer_action_runs_to_the_gate(self):
        self.assertFalse(pipeline.Pipeline._should_yield(self.runner(batched={'a'}, queued={'b'}, no_yield={'a'}), 'a'))


if __name__ == '__main__':
    unittest.main()
