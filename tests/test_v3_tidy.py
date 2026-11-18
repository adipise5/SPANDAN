import unittest
from unittest.mock import patch

from spandan.rules import check_anchors
from spandan.validation import Validator, _tidy, passed_all_layers
from test_component import FixedModels


SOURCE = 'બગીચામાં આશરે ૧૦ પક્ષીઓ હતાં.'


class ApproximationTests(unittest.TestCase):
    def test_english_variants_preserve_the_gujarati_approximation(self):
        for english in (
            'The approximate count was 10 birds in the garden.',
            'There were approx. 10 birds in the garden.',
            'There were nearly 10 birds in the garden.',
        ):
            with self.subTest(english=english):
                checks = {check['name']: check for check in check_anchors(SOURCE, english)}
                markers = checks['Meaning markers']
                self.assertEqual(markers['expected'], ['approximation'])
                self.assertTrue(markers['ok'], markers)


class TidyTests(unittest.TestCase):
    def test_strips_json_tails(self):
        english = 'I saw a paper boat.'
        for tail in ('”}”,', '"}]'):
            with self.subTest(tail=tail):
                self.assertEqual(_tidy(english + tail), english)

    def test_preserves_normal_closing_quotes(self):
        for english in ('He said, “I saw it.”', 'He said, "I saw it."'):
            with self.subTest(english=english):
                self.assertEqual(_tidy(english), english)

    def test_preserves_none_and_empty_string(self):
        self.assertIsNone(_tidy(None))
        self.assertEqual(_tidy(''), '')


class OfficerChoiceTests(unittest.TestCase):
    def setUp(self):
        self.models = FixedModels()
        self.validator = Validator(self.models)
        checker = patch.object(self.validator, '_check', wraps=self.validator._check)
        self.addCleanup(checker.stop)
        self.checker = checker.start()

    def review_choice(self, english, source=SOURCE, vault=None):
        self.models.translations['Translation B'] = english
        attempt = {
            'translation_method': 'officer_choice',
            'translations': {'A': english},
            'checks': [],
            'calls': [],
            'frames': {},
        }
        record = {
            'verdict': 'review',
            'evidence': {'passage': 'H01'},
            'language': {'language': 'gu'},
            'masked_source': source,
            'attempts': [attempt],
            'machine_ms': 0,
            'vault': vault or {},
            'glossary': {},
        }
        self.validator.review([record])
        checks = {check['name']: check for check in attempt['checks']}
        return record, checks

    def test_officer_choice_passes_all_layers(self):
        record, checks = self.review_choice('I saw a toy car marked ⟦VEHICLE1⟧.',
                                            'મેં ⟦VEHICLE1⟧ લખેલી રમકડાની ગાડી જોઈ.',
                                            {'⟦VEHICLE1⟧': 'ZZ00ZZ0000'})

        self.assertTrue(passed_all_layers(record))
        self.assertEqual({name for name, check in checks.items() if check['layer'] == 'L0'}, {
            'Officer choice · Passage ID and output', 'Officer choice · English and length',
            'Officer choice · Translated, not transliterated', 'Officer choice · Protected values',
        })
        self.assertEqual(record['checked_english'], 'I saw a toy car marked ZZ00ZZ0000.')

    def test_officer_choice_holds_a_missing_protected_value(self):
        record, checks = self.review_choice('I saw a toy car.',
                                            'મેં ⟦VEHICLE1⟧ લખેલી રમકડાની ગાડી જોઈ.',
                                            {'⟦VEHICLE1⟧': 'ZZ00ZZ0000'})

        protected = checks['Officer choice · Protected values']
        self.assertEqual(protected['layer'], 'L0')
        self.assertFalse(protected['ok'])
        self.assertEqual(protected['expected'], {'⟦VEHICLE1⟧': 1})
        self.assertEqual(protected['observed'], {})
        self.checker.assert_not_called()
        self.assertEqual(record['verdict'], 'clarify')
        self.assertEqual(record['slot'], 'quantity')
        self.assertFalse(passed_all_layers(record))

    def test_officer_confirms_a_failed_meaning_marker_check(self):
        english = 'There were 10 birds in the garden.'
        record, checks = self.review_choice(english)

        markers = checks['Officer choice · Meaning markers']
        self.assertEqual(markers['layer'], 'L1')
        self.assertEqual(markers['expected'], ['approximation'])
        self.assertEqual(markers['observed'], [])
        self.assertIs(markers['ok'], True)
        self.assertIs(markers['officer_confirmed'], True)
        self.checker.assert_called_once()
        self.assertEqual(record['verdict'], 'pass')
        self.assertEqual(record['checked_english'], english)

    def test_officer_choice_still_holds_a_changed_number(self):
        record, checks = self.review_choice('There were 11 birds in the garden.')

        values = checks['Officer choice · Values and roles']
        self.assertIs(values['ok'], False)
        self.assertNotIn('officer_confirmed', values)
        self.assertEqual(values['missing'], ['10'])
        self.checker.assert_not_called()
        self.assertEqual(record['verdict'], 'clarify')
        self.assertEqual(record['slot'], 'quantity')


if __name__ == '__main__':
    unittest.main()
