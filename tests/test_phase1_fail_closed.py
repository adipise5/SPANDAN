"""Phase 1 regression tests: checks that cannot run hold the item instead of passing it, and numbers written as
words are checked by rules. Before Phase 1 each of these cases passed silently."""
import unittest

from spandan.evidence import EvidenceExtractor
from spandan.models import ModelError, NLIInputTooLong
from spandan.rules import Masker
from spandan.validation import Validator, cross_translation_check
from test_component import FixedModels

AGREE = {'entailment': 0.9, 'contradiction': 0.01, 'neutral': 0.09}
CLASH = {'entailment': 0.01, 'contradiction': 0.97, 'neutral': 0.02}


class NLI:
    """Scripted NLI: raises for whole passages longer than `limit` characters, or always when `down`."""

    def __init__(self, limit=10_000, down=False, scores=None):
        self.limit, self.down, self.scores, self.calls = limit, down, scores, []

    def entailment(self, pairs):
        self.calls.append(pairs)
        if self.down:
            raise ModelError('NLI files missing')
        if any(len(a) + len(b) > self.limit for a, b in pairs):
            raise NLIInputTooLong('too long')
        return [self.scores(a, b) if self.scores else AGREE for a, b in pairs]


class CrossTranslationFailsClosedTests(unittest.TestCase):
    def test_unavailable_nli_holds_for_service(self):
        outcome = cross_translation_check(NLI(down=True), 'I saw a car.', 'I saw a car.')
        self.assertFalse(outcome['ok'])
        self.assertEqual(outcome['slot'], 'service')

    def test_agreeing_versions_pass_whole(self):
        outcome = cross_translation_check(NLI(), 'I saw a car.', 'I saw the car.')
        self.assertTrue(outcome['ok'])
        self.assertEqual(outcome['method'], 'whole passage')

    def test_too_long_is_compared_sentence_by_sentence(self):
        first, second = 'I saw a car. It was red. He ran.', 'I saw a car. It was red. He fled.'
        outcome = cross_translation_check(NLI(limit=40), first, second)
        self.assertTrue(outcome['ok'])
        self.assertEqual(outcome['method'], 'sentence by sentence')

    def test_sentence_level_contradiction_holds(self):
        clash = lambda a, b: CLASH if 'not' in a + b else AGREE
        outcome = cross_translation_check(NLI(limit=40, scores=clash),
                                          'I saw a car. It was red. He ran.', 'I saw a car. It was not red. He ran.')
        self.assertFalse(outcome['ok'])
        self.assertEqual(outcome['slot'], 'statement')

    def test_too_long_and_unaligned_holds_for_length(self):
        outcome = cross_translation_check(NLI(limit=20), 'I saw a car. It was red.', 'I saw a red car.')
        self.assertFalse(outcome['ok'])
        self.assertEqual(outcome['slot'], 'length')

    def test_one_direction_contradiction_still_passes(self):
        # Unchanged semantics: held only when each version contradicts the other.
        calls = iter([CLASH, AGREE])
        models = NLI(scores=lambda a, b: next(calls))
        self.assertTrue(cross_translation_check(models, 'Bopal station.', 'Bhopal station.')['ok'])


class ValidatorFailsClosedTests(unittest.TestCase):
    def run_passage(self, models, source='मैंने लाल गाड़ी देखी।'):
        passage = {'id': 'H01', 'effective_source': source, 'start': 0, 'end': len(source),
                   'page': None, 'document_hash': 'synthetic', 'language_override': 'hi'}
        return Validator(models).check(passage, Masker([source]), [], 'en')

    def test_validator_holds_when_nli_is_unavailable(self):
        class Down(FixedModels):
            def entailment(self, pairs):
                raise ModelError('NLI files missing')

        result = self.run_passage(Down(source_object='red car'))
        self.assertEqual(result['verdict'], 'clarify')
        self.assertEqual(result['slot'], 'service')
        check = [c for c in result['attempts'][-1]['checks'] if c['name'] == 'Cross-translation consistency'][0]
        self.assertFalse(check['ok'])
        self.assertNotIn('checked_english', result)


class EvidenceNLIFailsClosedTests(unittest.TestCase):
    def facts(self):
        def fact(kind, **masked):
            return {'kind': kind, 'role': masked.pop('role', None), '_masked': masked}
        return [fact('person', quote='Ramesh took my bag.', value='Ramesh', role='accused'),
                fact('event', quote='Ramesh took my bag.', actor='Ramesh', act='took', target='my bag'),
                fact('date', quote='on 12 March', value='12 March')]

    def test_unavailable_nli_marks_each_paired_fact(self):
        scores = EvidenceExtractor(NLI(down=True))._contradictions(self.facts())
        self.assertEqual(scores, {0: {'unavailable': 'nli_unavailable'}, 1: {'unavailable': 'nli_unavailable'}})

    def test_only_the_long_pair_is_unchecked(self):
        facts = self.facts()
        facts[1]['_masked']['quote'] = 'x' * 200
        scores = EvidenceExtractor(NLI(limit=100))._contradictions(facts)
        self.assertEqual(scores[0], AGREE)
        self.assertEqual(scores[1], {'unavailable': 'too_long'})


if __name__ == '__main__':
    unittest.main()
