"""v7.1: per-step decision records and the officer-burden meter."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from spandan import burden, decision
from spandan.intake import segment
from spandan.rules import Masker
from spandan.store import Store
from spandan.validation import Validator
from test_component import FixedModels

TEXT = 'The complainant said two men took his phone. He did not see their faces.'


def held(passage, slot='statement'):
    return {'verdict': 'clarify', 'slot': slot, 'reason': 'test hold', 'question': 'What does the original say?',
            'attempts': [{'checks': [{'name': 'Independent review', 'ok': False, 'layer': 'L2'}]}],
            'decision': {'decision': 'ask'}}


class DecisionRuleTests(unittest.TestCase):
    def test_hard_failure_never_auto(self):
        self.assertEqual(decision.decide(['Protected values'], p_ok=0.999, threshold=0.9), 'ask')
        self.assertEqual(decision.decide(['Protected values'], p_ok=0.999, threshold=0.9, can_repair=True), 'repair')

    def test_uncalibrated_pass_is_auto_and_low_confidence_is_not(self):
        self.assertEqual(decision.decide([]), 'auto')
        self.assertEqual(decision.decide([], p_ok=0.8, threshold=0.9), 'ask')
        self.assertEqual(decision.decide([], p_ok=0.95, threshold=0.9), 'auto')

    def test_validator_attaches_a_record_without_changing_the_verdict(self):
        source = 'मैंने लाल गाड़ी देखी।'
        passage = {'id': 'H01', 'effective_source': source, 'start': 0, 'end': len(source), 'page': None,
                   'document_hash': 'synthetic', 'language_override': 'hi'}
        result = Validator(FixedModels(source_object='red car')).check(passage, Masker([source]), [], 'en')
        record = result['decision']
        self.assertEqual(record['step'], 'translation')
        self.assertEqual(record['verdict'], result['verdict'])
        self.assertEqual(record['decision'], {'pass': 'auto', 'clarify': 'ask'}[result['verdict']])
        self.assertIsNone(record['p_ok'])
        self.assertEqual(record['signals']['checks_failed'], len(record['hard_failures']))


class BurdenTests(unittest.TestCase):
    def make(self, folder):
        store = Store(folder)
        blocks = [(1, TEXT)]
        case_id = store.create('fir.txt', TEXT.encode(), 'CASE-1', 'auto', 'en', blocks, segment(blocks))
        passage, _ = store.claim(case_id)
        store.finish(passage, held(passage))
        store.review(case_id, passage['id'], {'revision': passage['revision'], 'officer': 'IO Test',
                                              'action': 'clarify', 'answer': 'two men', 'version': None,
                                              'corrected_source': TEXT, 'language': ''})
        store.add_feedback(case_id, passage['id'], passage['revision'] + 1, 'IO Test', 'audit_note', 'ok now')
        return store, case_id

    def test_counts_holds_touches_and_typing(self):
        with tempfile.TemporaryDirectory() as folder:
            self.make(folder)
            conn = sqlite3.connect(Path(folder) / 'complaints.sqlite3')
            summary, rows = burden.measure(conn)
            conn.close()
            self.assertEqual(summary['cases'], 1)
            row = rows[0]
            self.assertEqual(row['holds'], 1)
            self.assertEqual(row['holds_by_slot'], {'statement': 1})
            self.assertEqual(row['decisions'], {'ask': 1})
            self.assertEqual(row['touches'], 2)
            self.assertEqual(row['typed'], 2)
            self.assertEqual(row['typed_chars'], len('two men') + len(TEXT) + len('ok now'))
            self.assertTrue(row['event_log_consistent'])
            self.assertEqual(len(row['wait_minutes']), 1)

    def test_summary_has_no_case_text_names_or_ids(self):
        with tempfile.TemporaryDirectory() as folder:
            _, case_id = self.make(folder)
            conn = sqlite3.connect(Path(folder) / 'complaints.sqlite3')
            summary, _ = burden.measure(conn)
            conn.close()
            text = json.dumps(summary)
            for secret in ('phone', 'IO Test', 'two men', case_id, 'CASE-1'):
                self.assertNotIn(secret, text)

    def test_cli_is_read_only_and_compare_reports_change(self):
        with tempfile.TemporaryDirectory() as folder:
            self.make(folder)
            database = Path(folder) / 'complaints.sqlite3'
            before = database.read_bytes()
            out = Path(folder) / 'summary.json'
            burden.main(['--data', folder, '--out', str(out)])
            self.assertEqual(database.read_bytes(), before)
            summary = json.loads(out.read_text())
            fewer = json.loads(json.dumps(summary))
            fewer['per_fir']['touches']['mean'] = 1
            change = burden.compare(summary, fewer)
            self.assertEqual(change['touches']['relative'], -0.5)


if __name__ == '__main__':
    unittest.main()
