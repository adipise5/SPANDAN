"""v7.7: the optional source-to-English NLI check and the dedicated translation model candidate."""
import tempfile
import unittest
from pathlib import Path

from spandan import extra_models
from spandan.models import ModelError
from spandan.rules import Masker
from spandan.validation import Validator
from test_component import FixedModels

SOURCE = 'मैंने लाल गाड़ी देखी।'


class XNLI:
    def __init__(self, contradiction=0.01, fail=False):
        self.contradiction, self.fail = contradiction, fail

    def entailment(self, pairs):
        if self.fail:
            raise ModelError('down')
        return [{'entailment': 0.9, 'neutral': 0.09, 'contradiction': self.contradiction} for _ in pairs]


class MT:
    def translate(self, text, language):
        return 'I saw a red vehicle.'


def run(models):
    passage = {'id': 'H01', 'effective_source': SOURCE, 'start': 0, 'end': len(SOURCE), 'page': None,
               'document_hash': 'synthetic', 'language_override': 'hi'}
    return Validator(models).check(passage, Masker([SOURCE]), [], 'en')


def with_extras(xnli=None, mt=None):
    models = FixedModels(source_object='red car')
    models.xnli, models.mt = xnli, mt
    return models


class SourceEnglishNLITests(unittest.TestCase):
    def test_absent_model_adds_no_check(self):
        result = run(with_extras())
        self.assertNotIn('Source-English NLI', {c['name'] for c in result['attempts'][-1]['checks']})

    def test_agreeing_source_and_english_pass(self):
        result = run(with_extras(XNLI()))
        self.assertEqual(result['verdict'], 'pass')
        self.assertIn('xnli_contradiction', result['decision']['signals'])

    def test_contradiction_holds_after_repair_rounds(self):
        result = run(with_extras(XNLI(contradiction=0.95)))
        self.assertEqual(result['verdict'], 'clarify')
        self.assertIn('Source-English NLI', result['reason'])
        self.assertEqual(result['repair']['rounds'], 2)

    def test_unavailable_model_fails_closed(self):
        result = run(with_extras(XNLI(fail=True)))
        self.assertEqual(result['verdict'], 'clarify')
        self.assertEqual(result['slot'], 'service')


class DedicatedMTTests(unittest.TestCase):
    def test_candidate_is_recorded_as_a_signal_and_never_decides(self):
        result = run(with_extras(mt=MT()))
        self.assertEqual(result['verdict'], 'pass')
        self.assertEqual(result['attempts'][-1]['mt']['english'], 'I saw a red vehicle.')
        self.assertIn('mt_contradiction', result['decision']['signals'])

    def test_models_are_off_when_not_installed(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertFalse(extra_models.CrossLingualNLI(Path(folder)).available)
            self.assertFalse(extra_models.IndicMT(Path(folder)).available)
            with self.assertRaises(ModelError):
                extra_models.CrossLingualNLI(Path(folder)).entailment([('a', 'b')])


if __name__ == '__main__':
    unittest.main()
