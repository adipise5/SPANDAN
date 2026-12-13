"""Phase 1 regression tests: checks that cannot run hold the item instead of passing it, and numbers written as
words are checked by rules. Before Phase 1 each of these cases passed silently."""
import unittest

from spandan.evidence import EvidenceExtractor
from spandan.models import ModelError, NLIInputTooLong
from spandan.rules import Masker, check_anchors, number_checks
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


class NumberWordTests(unittest.TestCase):
    def ok(self, source, english):
        return {c['name']: c['ok'] for c in number_checks(source, english)}

    def test_dropped_gujarati_number_word_is_held(self):
        self.assertFalse(self.ok('મેં બે માણસો જોયા', 'I saw men')['Number words kept'])

    def test_number_word_kept_as_word_or_digit(self):
        self.assertTrue(self.ok('મેં બે માણસો જોયા', 'I saw two men')['Number words kept'])
        self.assertTrue(self.ok('मैंने दो आदमी देखे', 'I saw 2 men')['Number words kept'])
        self.assertTrue(self.ok('પાંચ હજાર રૂપિયા', 'Rs 5,000')['Number words kept'])

    def test_indefinite_one_is_not_a_quantity(self):
        self.assertEqual(self.ok('મેં એક ઇસમ જોયો', 'I saw a person'), {'Number words kept': True, 'No numbers added': True})

    def test_added_number_is_held(self):
        self.assertFalse(self.ok('ત્રણ ઇસમો', 'three persons and 4 vehicles')['No numbers added'])

    def test_clock_times_are_left_to_the_clock_rule(self):
        self.assertTrue(self.ok('સાંજે પાંચ વાગ્યે', 'at 17:00')['No numbers added'])
        self.assertTrue(self.ok('રાત્રે', 'at 9 pm')['No numbers added'])

    def test_gujarati_digits_and_dates(self):
        self.assertEqual(self.ok('ગઈ તા. ૦૫/૦૧/૨૦૨૫ ના રોજ', 'on 05/01/2025'),
                         {'Number words kept': True, 'No numbers added': True})

    def test_number_checks_are_part_of_l1(self):
        names = [c['name'] for c in check_anchors('મેં બે માણસો જોયા', 'I saw men')]
        self.assertIn('Number words kept', names)
        self.assertIn('No numbers added', names)



class RomanisedNumberTests(unittest.TestCase):
    """The four clean romanised Gujarati passages the Phase 1 number check held (fictional set, romanised slice)."""

    CLEAN = [
        ('taa. 12/03/2026 naa roj saanje saat vaagye hun bajaaramaanthee ghare aavato hato.',
         'On 12/03/2026 at seven in the evening I was coming home from the market.'),
        ('tyaare be ajaanyaa isamo motar saayakal par aavyaa ane maaro mobaail fon jhuntavee leedho.',
         'Then two unknown persons came on a motorcycle and snatched my mobile phone.'),
        ('gharamaanthee tran sonaanee bngadeeo gum thaee chhe.', 'Three gold bangles are missing from the house.'),
        ('maaraa khaataamaanthee paanch hajaar roopiyaa beejaa khaataamaan traansafar thaee gayaa.',
         'Five thousand rupees were transferred from my account to another account.'),
    ]

    def checks(self, source, english):
        from spandan.rules import number_checks
        return {c['name']: c['ok'] for c in number_checks(source, english)}

    def test_clean_romanised_passages_are_not_held(self):
        for source, english in self.CLEAN:
            with self.subTest(source=source[:30]):
                self.assertEqual(self.checks(source, english), {'Number words kept': True, 'No numbers added': True})

    def test_added_numbers_are_still_caught(self):
        source, english = self.CLEAN[1]
        self.assertFalse(self.checks(source, english.replace('two', 'five'))['No numbers added'])
        source, english = self.CLEAN[3]
        self.assertFalse(self.checks(source, english.replace('Five thousand', 'Fifty thousand'))['No numbers added'])

    def test_romanised_words_never_apply_to_indic_text_or_demand_numbers(self):
        from spandan.rules import romanised_numbers
        self.assertEqual(romanised_numbers('મારે be વાત'), {})
        # 'be' is also English: an English source never makes the English owe a number.
        self.assertTrue(self.checks('He will be there.', 'He will be there.')['Number words kept'])


if __name__ == '__main__':
    unittest.main()
