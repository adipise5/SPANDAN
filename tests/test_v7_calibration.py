"""v7.5: calibrated p_ok, Learn-then-Test thresholds through the ledger, and the second reader."""
import json
import random
import tempfile
import unittest
from pathlib import Path

from spandan import calibration, decision, learning, reader


def labels(n_docs=40, per_doc=10, error_rate=0.002, seed=3):
    rng = random.Random(seed)
    rows = []
    for d in range(n_docs):
        for i in range(per_doc):
            risky = rng.random() < 0.2
            error = rng.random() < (0.3 if risky else error_rate)
            rows.append({'doc': f'D{d}', 'step': 'translation', 'critical_error': error, 'passed_rules': True,
                         'signals': {'checks_failed': 0, 'attempts': 2 if risky else 1,
                                     'nli_contradiction': 0.6 if risky else 0.02}})
    return rows


class LearnThenTestTests(unittest.TestCase):
    def test_binomial_tail_matches_a_hand_value(self):
        self.assertAlmostEqual(calibration.binomial_cdf(0, 10, 0.5), 1 / 1024, places=9)
        self.assertAlmostEqual(calibration.binomial_cdf(10, 10, 0.5), 1.0)

    def test_too_few_labels_certify_nothing(self):
        result = calibration.fit(labels(n_docs=2, per_doc=5), 'translation')
        self.assertIsNone(result['threshold'])

    def test_threshold_is_certified_and_separates_risky_outputs(self):
        result = calibration.fit(labels(), 'translation', alpha=0.08, steps=1)
        self.assertIsNotNone(result['threshold'])
        safe = calibration.predict(result['weights'], calibration.features({'attempts': 1, 'nli_contradiction': 0.02}))
        risky = calibration.predict(result['weights'], calibration.features({'attempts': 2, 'nli_contradiction': 0.6}))
        self.assertGreater(safe, risky)
        self.assertGreaterEqual(round(safe, 4), result['threshold'])  # the app rounds p_ok to 4 places
        self.assertTrue(all(t['certified'] for t in result['tested'][:-1]))

    def test_errors_everywhere_certify_nothing(self):
        rows = labels(error_rate=0.3)
        self.assertIsNone(calibration.fit(rows, 'translation', alpha=0.02)['threshold'])

    def test_clustered_errors_raise_the_design_effect(self):
        clustered = {'a': [1, 1, 1, 1], 'b': [0, 0, 0, 0], 'c': [0, 0, 0, 0], 'd': [1, 1, 1, 1]}
        spread = {'a': [1, 0, 1, 0], 'b': [0, 1, 0, 1], 'c': [1, 0, 0, 1], 'd': [0, 1, 1, 0]}
        self.assertGreater(calibration.design_effect(clustered), calibration.design_effect(spread))

    def test_ledger_apply_writes_the_threshold_table_and_decisions_use_it(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = learning.Ledger(Path(folder) / 'ledger.jsonl')
            result = calibration.fit(labels(), 'translation', alpha=0.08, steps=1)
            entry = ledger.append('step_threshold', result, {}, 'accept', 'test')
            target = learning.apply_entry(ledger, entry['seq'], Path(folder) / 'learned.json')
            table = calibration.load(target)
            record = {'verdict': 'pass', 'attempts': [{'checks': [
                {'name': 'Cross-translation consistency', 'ok': True, 'layer': 'L2',
                 'scores': [{'contradiction': 0.6}, {'contradiction': 0.6}]}]}, {'checks': []}]}
            record['attempts'] = [record['attempts'][0], {'checks': record['attempts'][0]['checks']}]
            out = decision.translation(record, table)
            self.assertIsNotNone(out['p_ok'])
            self.assertEqual(out['decision'], 'ask' if out['p_ok'] < out['threshold'] else 'auto')


class SecondReaderTests(unittest.TestCase):
    documents = [{'id': 'd', 'name': 'FIR', 'kind': 'complaint',
                  'text': 'The accused was caught by the police at the spot. He ran away later.'}]

    def ask_with(self, answer):
        def ask(instruction, data, schema=None):
            return {'answer': answer, 'sentence': 1, 'english': 'x', 'reason': 'x'}
        return ask

    def test_disagreement_is_never_trusted(self):
        trust = {'accused_caught': {'yes': 'auto'}}
        out = reader.read_facts(self.documents, self.ask_with('yes'), only=['accused_caught'], trust=trust,
                                second_ask=self.ask_with('no'), style='question')
        self.assertFalse(out['accused_caught']['agree'])
        self.assertEqual(out['accused_caught']['trust'], 'suggest')

    def test_agreement_uses_agreement_trust_when_calibrated(self):
        trust = {'accused_caught': {'yes': 'suggest', 'yes_agree': 'auto'}}
        out = reader.read_facts(self.documents, self.ask_with('yes'), only=['accused_caught'], trust=trust,
                                second_ask=self.ask_with('yes'), style='question')
        self.assertTrue(out['accused_caught']['agree'])
        self.assertEqual(out['accused_caught']['trust'], 'auto')

    def test_without_a_second_reader_nothing_changes(self):
        trust = {'accused_caught': {'yes': 'auto'}}
        out = reader.read_facts(self.documents, self.ask_with('yes'), only=['accused_caught'], trust=trust,
                                style='question')
        self.assertNotIn('agree', out['accused_caught'])
        self.assertEqual(out['accused_caught']['trust'], 'auto')


if __name__ == '__main__':
    unittest.main()
