"""v7.8: exemplar memory (de-identified examples for model A) and shadow mode for accepted, unapplied changes."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from spandan import exemplars, learning, shadow
from spandan.intake import segment
from spandan.rules import Masker
from spandan.store import Store
from spandan.validation import Validator
from test_component import FixedModels

ROWS = [{'doc': 'D1', 'lang': 'hi', 'source': 'मैंने नीली गाड़ी देखी।', 'english': 'I saw a blue car.',
         'deidentified_by': 'Reviewer A'},
        {'doc': 'D2', 'lang': 'gu', 'source': 'મેં બે માણસો જોયા.', 'english': 'I saw two men.',
         'deidentified_by': 'Reviewer A'}]


class ExemplarTests(unittest.TestCase):
    def test_rows_must_be_deidentified_and_not_frozen(self):
        with self.assertRaisesRegex(ValueError, 'deidentified_by'):
            exemplars.build([{**ROWS[0], 'deidentified_by': ''}])
        with self.assertRaisesRegex(ValueError, 'frozen'):
            exemplars.build(ROWS, frozen_docs={'D2'})

    def test_similar_same_language_examples_reach_model_a_and_are_recorded(self):
        built = exemplars.build(ROWS)
        seen = {}

        class Models(FixedModels):
            def chat(self, model, role, instruction, data, schema, trace, inventory, budget):
                if role == 'Translation A':
                    seen.update(data)
                return super().chat(model, role, instruction, data, schema, trace, inventory, budget)

        source = 'मैंने लाल गाड़ी देखी।'
        passage = {'id': 'H01', 'effective_source': source, 'start': 0, 'end': len(source), 'page': None,
                   'document_hash': 'synthetic', 'language_override': 'hi'}
        result = Validator(Models(source_object='red car'), exemplar_set=built).run(passage, Masker([source]), [], 'en')
        self.assertEqual(seen['examples'], [{'source': ROWS[0]['source'], 'english': ROWS[0]['english']}])
        self.assertEqual(result['attempts'][0]['exemplars']['set'], built['digest'][:16])

    def test_without_a_set_the_request_is_unchanged(self):
        self.assertEqual(exemplars.select(None, 'anything', 'hi'), [])

    def test_ledger_apply_writes_a_digest_checked_set(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = learning.Ledger(Path(folder) / 'ledger.jsonl')
            entry = ledger.append('exemplar_set', exemplars.build(ROWS), {}, 'accept', 'test')
            target = learning.apply_entry(ledger, entry['seq'], Path(folder) / 'learned.json')
            self.assertEqual(len(exemplars.load(target)['examples']), 2)
            data = json.loads(target.read_text())
            data['examples'][0]['english'] = 'tampered'
            target.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                exemplars.load(target)


class ShadowTests(unittest.TestCase):
    def result(self):
        source = 'मैंने लाल गाड़ी देखी।'
        passage = {'id': 'H01', 'effective_source': source, 'start': 0, 'end': len(source), 'page': None,
                   'document_hash': 'synthetic', 'language_override': 'hi'}
        return Validator(FixedModels(source_object='red car')).check(passage, Masker([source]), [], 'en')

    def test_strict_candidate_threshold_would_hold_and_is_logged_without_changing_production(self):
        result = self.result()
        self.assertEqual(result['decision']['decision'], 'auto')
        candidate = {'thresholds': {'translation': {'weights': [-5, 0, 0, 0, 0, 0, 0, 0], 'threshold': 0.99}}}
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            blocks = [(1, 'x')]
            case_id = store.create('fir.txt', b'x', 'CASE-1', 'auto', 'en', blocks, segment(blocks))
            with store.connection() as conn:
                outcome = shadow.record(conn, case_id, 'H01', result, candidate)
            conn = sqlite3.connect(Path(folder) / 'complaints.sqlite3')
            summary = shadow.report(conn)
            conn.close()
        self.assertTrue(outcome['changed'])
        self.assertEqual(result['decision']['decision'], 'auto')  # production untouched
        self.assertEqual(summary['would_hold_more'], 1)

    def test_no_candidates_means_nothing_runs(self):
        self.assertIsNone(shadow.decide(self.result(), {}))
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(shadow.candidates(folder), {})


if __name__ == '__main__':
    unittest.main()
