"""Phase 2 (O3): harvested corrections -> proposals -> acceptance test -> ledger -> explicit apply."""
import json
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from spandan import learning, rules
from test_phase2_provenance import run_case

BENCH = Path(__file__).resolve().parents[1] / 'bench'
sys.path.insert(0, str(BENCH))
import learn  # noqa: E402
from spandan_bench.splits import FrozenTestLeak, assign, freeze  # noqa: E402


class OverlayAndLedgerTests(unittest.TestCase):
    def test_overlay_round_trip_and_tamper(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'learned.json'
            self.assertIsNone(learning.overlay(path))
            learning.write_overlay({'markers': {'uncertainty': {'gu': ['એવું લાગે છે']}}, 'contradiction_limit': 0.85}, path)
            loaded = learning.overlay(path)
            self.assertEqual(loaded['contradiction_limit'], 0.85)
            data = json.loads(path.read_text(encoding='utf-8'))
            data['contradiction_limit'] = 0.95
            path.write_text(json.dumps(data), encoding='utf-8')
            with self.assertRaises(ValueError):
                learning.overlay(path)

    def test_extended_markers_change_anchors_only_where_added(self):
        extra = {'uncertainty': {'gu': ['એવું લાગે છે']}}
        source = 'મને કદાચ તેનું નામ સુરેશ છે એવું લાગે છે.'
        self.assertEqual(rules.marker_anchors(source), ['uncertainty'])
        with learn.markers_with(extra):
            self.assertEqual(rules.marker_anchors(source), ['uncertainty', 'uncertainty'])
        self.assertEqual(rules.marker_anchors(source), ['uncertainty'])  # restored
        merged = learning.extend_markers(rules.MARKERS, extra)
        self.assertIn('એવું લાગે છે', merged['uncertainty'][1])
        self.assertEqual(merged['polarity'], rules.MARKERS['polarity'])

    def test_ledger_chain_and_apply_refuses_rejected_entries(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = learning.Ledger(Path(folder) / 'ledger.jsonl')
            ev = {'before': {'escapes': 3, 'false_alarms': 1}, 'after': {'escapes': 2, 'false_alarms': 1}, 'n': 5}
            ledger.append('marker_terms', {'markers': {'polarity': {'gu': ['નહોતાં']}}}, ev, 'accept', 'ok')
            ledger.append('contradiction_limit', {'limit': 0.9}, ev, 'reject', 'escapes rise')
            self.assertTrue(ledger.verify()['ok'])
            overlay_path = Path(folder) / 'learned.json'
            with self.assertRaises(ValueError):
                learning.apply_entry(ledger, 2, overlay_path)
            learning.apply_entry(ledger, 1, overlay_path)
            self.assertEqual(learning.overlay(overlay_path)['markers'], {'polarity': {'gu': ['નહોતાં']}})
            lines = ledger.path.read_text(encoding='utf-8').splitlines()
            lines[0] = lines[0].replace('"accept"', '"reject"')
            ledger.path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
            self.assertEqual(ledger.verify(), {'ok': False, 'entries': 0, 'first_break': 1})
            with self.assertRaises(ValueError):
                ledger.append('marker_terms', {}, ev, 'reject', 'x')


class AcceptanceTests(unittest.TestCase):
    def test_decision_rule(self):
        base = {'escapes': 10, 'false_alarms': 2, 'escape_by_type': {'polarity': 3, 'speaker': 7}}
        cases = [({'escapes': 9, 'false_alarms': 2, 'escape_by_type': {'polarity': 2, 'speaker': 7}}, 'accept'),
                 ({'escapes': 10, 'false_alarms': 1, 'escape_by_type': {'polarity': 3, 'speaker': 7}}, 'accept'),
                 ({'escapes': 9, 'false_alarms': 2, 'escape_by_type': {'polarity': 4, 'speaker': 5}}, 'reject'),
                 ({'escapes': 11, 'false_alarms': 0, 'escape_by_type': {'polarity': 3, 'speaker': 8}}, 'reject'),
                 ({'escapes': 8, 'false_alarms': 3, 'escape_by_type': {'polarity': 1, 'speaker': 7}}, 'reject'),
                 (dict(base), 'reject')]
        for after, expected in cases:
            self.assertEqual(learn.decide(base, after)[0], expected, after)

    def test_marker_proposals_are_measured_and_logged(self):
        with tempfile.TemporaryDirectory() as folder:
            terms = Path(folder) / 'terms.json'
            terms.write_text(json.dumps([
                {'category': 'uncertainty', 'lang': 'gu', 'terms': ['એવું લાગે છે']},
                {'category': 'reported speech', 'lang': 'en', 'terms': ['saw']}], ensure_ascii=False), encoding='utf-8')
            args = type('A', (), {'pairs': str(learn.symbolic.DEFAULT_PAIRS), 'frozen': None, 'proposals': str(terms),
                                  'ledger': str(Path(folder) / 'l.jsonl'), 'seed': 13})
            # v8.1's speaker check already catches the case this term fixes; measure against the v7 rules.
            with mock.patch.object(rules, 'role_checks', lambda *a, **k: []):
                first, second = learn.run_markers(args)
            self.assertEqual(first['decision'], 'accept')
            self.assertLess(first['evaluation']['after']['escapes'], first['evaluation']['before']['escapes'])
            self.assertEqual(second['decision'], 'reject')
            self.assertNotIn('english', json.dumps([first, second]))  # counts only, no text

    def test_marker_proposals_refuse_frozen_test_documents(self):
        with tempfile.TemporaryDirectory() as folder:
            manifest = Path(folder) / 'frozen.json'
            split = {doc: 'test' for doc in ('FIC-01',)}
            freeze({**assign(['FIC-02'], 'x'), **split}, manifest, 'x')
            terms = Path(folder) / 'terms.json'
            terms.write_text('[]', encoding='utf-8')
            args = type('A', (), {'pairs': str(learn.symbolic.DEFAULT_PAIRS), 'frozen': str(manifest),
                                  'proposals': str(terms), 'ledger': str(Path(folder) / 'l.jsonl'), 'seed': 13})
            with self.assertRaises(FrozenTestLeak):
                learn.run_markers(args)

    def test_threshold_needs_labels_and_never_raises_escapes(self):
        def record(label, score):
            return {'label': label, 'l2_contradiction': score, 'doc': 'd', 'failed_checks': [learning.L2_CHECK]}
        records = ([record('clean', s) for s in (0.82, 0.84, 0.86)] + [record('caught', s) for s in (0.83, 0.95)]
                   + [record('escape', s) for s in (0.1, 0.5)])
        self.assertEqual(learn.threshold_outcome(records, 0.8), {'escapes': 2, 'false_alarms': 3, 'escape_by_type': {}})
        with tempfile.TemporaryDirectory() as folder:
            harvest = Path(folder) / 'h.jsonl'
            harvest.write_text(''.join(json.dumps(r) + '\n' for r in records), encoding='utf-8')
            args = type('A', (), {'harvest': str(harvest), 'ledger': str(Path(folder) / 'l.jsonl'), 'min_labels': 30})
            self.assertIn('insufficient', learn.run_threshold(args)['reason'])
            args.min_labels = 5
            entry = learn.run_threshold(args)
            # 0.83 is a real catch: the best limit keeps it held, so only the 0.82 false alarm is released
            self.assertEqual(entry['decision'], 'accept')
            self.assertLessEqual(entry['proposal']['limit'], 0.83)
            self.assertEqual(entry['evaluation']['after'], {'escapes': 2, 'false_alarms': 2, 'escape_by_type': {}})


class HarvestTests(unittest.TestCase):
    def test_harvest_is_features_only_by_default_and_private(self):
        with tempfile.TemporaryDirectory() as folder:
            client, case_id = run_case(folder)
            try:
                feedback = {'revision': 1, 'officer': 'Officer Rao', 'kind': 'possible_escape',
                            'detail': 'Call 9876543210: the car was blue, not red.'}
                passages = client.get(f'/api/cases/{case_id}').json()['passages']
                target = next(p for p in passages if p['status'] == 'pass')
                feedback['revision'] = target['revision']
                response = client.post(f"/api/cases/{case_id}/passages/{target['id']}/feedback", json=feedback)
                self.assertEqual(response.status_code, 201)
            finally:
                client.__exit__(None, None, None)
            conn = sqlite3.connect(Path(folder) / 'complaints.sqlite3')
            with self.assertRaises(ValueError):
                learning.harvest(conn, 'short')
            records, excluded = learning.harvest(conn, 'a-private-salt')
            self.assertEqual(excluded, 0)
            escape = next(r for r in records if r['signal'] == 'feedback')
            self.assertEqual((escape['kind'], escape['label'], escape['verdict']), ('possible_escape', 'escape', 'pass'))
            dumped = json.dumps(records)
            for secret in ('Officer Rao', '9876543210', 'blue', 'red car', case_id):
                self.assertNotIn(secret, dumped)
            with_text, _ = learning.harvest(conn, 'a-private-salt', with_text=True)
            item = next(r for r in with_text if r['signal'] == 'feedback')
            self.assertTrue(item['needs_human_deid'])
            self.assertIn('blue', item['text']['detail'])
            self.assertNotIn('9876543210', item['text']['detail'])
            self.assertEqual(learning.summary(records)['labels'], {'escape': 1})
            with self.assertRaises(ValueError):
                learning.private_path(learning.REPO / 'bench' / 'harvest.jsonl')
            conn.close()


if __name__ == '__main__':
    unittest.main()
