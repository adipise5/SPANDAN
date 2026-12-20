"""v8.5 romanised text read in its own script for the checks; v8.6 native-speaker review kit."""
import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from spandan import languages, rules, transliterate
from spandan.validation import protective_checks

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'bench'))
import review_kit  # noqa: E402


def failed(source, english, language=None):
    checks = [*rules.check_anchors(source, english, language), *protective_checks(source, english)]
    return {c['name'] for c in checks if not c['ok']}


class TransliterationTests(unittest.TestCase):
    def test_romanised_gujarati_and_hindi_in_their_script(self):
        self.assertEqual(transliterate.to_native('men koeene aapyo n hato', 'gu')[0], 'મેં કોઈને આપ્યો ન હતો')
        self.assertEqual(transliterate.to_native('mane kahyun', 'gu')[0], 'મને કહ્યું')
        self.assertEqual(transliterate.to_native('maine use nahin dekha', 'hi')[0], 'मैंने उसे नहीं देखा')
        self.assertEqual(transliterate.to_native('naan avanai paarthen', 'ta'), (None, None))  # no rule backend

    def test_only_romanised_indic_is_read(self):
        self.assertEqual(transliterate.for_checks('I did not give the OTP to anyone.'), '')
        self.assertEqual(transliterate.for_checks('મેં કોઈને OTP આપ્યો ન હતો.'), '')
        self.assertTrue(transliterate.for_checks('aaropee paase chharee hatee.'))


class RomanisedCheckTests(unittest.TestCase):
    def test_a_romanised_negation_is_seen(self):
        source = 'men koeene OTP aapyo n hato.'
        self.assertNotIn('Meaning markers', failed(source, 'I did not give the OTP to anyone.'))
        self.assertIn('Meaning markers', failed(source, 'I gave the OTP to someone.'))

    def test_a_romanised_accused_is_not_invented(self):
        self.assertEqual(failed('aaropee paase chharee hatee.', 'The accused had a knife.'), set())
        self.assertIn('Party roles kept', failed('aaropee paase chharee hatee.', 'The complainant had a knife.'))

    def test_romanised_number_words(self):
        source = 'gharamaanthee tran sonaanee bngadeeo gum thaee chhe.'
        self.assertNotIn('No numbers added', failed(source, 'Three gold bangles are missing from the house.'))


class ReviewKitTests(unittest.TestCase):
    def reviewed_sheet(self, folder, edit=None):
        review_kit.export('ta', folder)
        rows = review_kit._read(Path(folder) / 'ta_words.csv')
        for row in rows:
            row['decision'] = 'keep'
        if edit:
            edit(rows)
        sheet = Path(folder) / 'reviewed.csv'
        with sheet.open('w', encoding='utf-8-sig', newline='') as handle:
            writer = csv.DictWriter(handle, review_kit.COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
        return sheet

    def test_export_covers_every_word_and_an_unchanged_review_keeps_the_digest(self):
        with tempfile.TemporaryDirectory() as folder:
            result = review_kit.export('ta', folder)
            self.assertEqual(len(review_kit._read(Path(folder) / 'ta_test_pairs.csv')), 50)
            self.assertIn('native speaker', (Path(folder) / 'ta_README.txt').read_text(encoding='utf-8'))
            sheet = self.reviewed_sheet(folder)
            pack, changes, problems = review_kit.reviewed_pack('ta', sheet)
            self.assertEqual((changes, problems), ([], []))
            target = Path(folder) / 'ta.json'
            target.write_text(json.dumps(pack, ensure_ascii=False), encoding='utf-8')
            self.assertEqual(languages._with_pack(languages.get('ta'), target).digest(), languages.get('ta').digest())
            self.assertEqual(result['words'], len(review_kit._read(sheet)))

    def test_a_fix_changes_the_pack_and_is_written_where_the_registry_loads_it(self):
        def fix(rows):
            rows[0].update(decision='fix', corrected_term='சைபர்')
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(languages, 'PACK_DIR', Path(folder) / 'packs'):
            report = review_kit.import_words('ta', self.reviewed_sheet(folder, fix), write=True)
            self.assertEqual(report['problems'], [])
            self.assertTrue(report['changes'][0].startswith('fix numbers'))
            saved = json.loads((Path(folder) / 'packs' / 'ta.json').read_text(encoding='utf-8'))
            self.assertIn('சைபர்', saved['numbers'])
            self.assertNotEqual(report['digest'], languages.get('ta').digest())

    def test_bad_sheets_are_refused_with_reasons(self):
        def bad(rows):
            rows[0]['decision'] = 'maybe'
            next(r for r in rows if r['field'] == 'months')['decision'] = 'remove'
        with tempfile.TemporaryDirectory() as folder:
            report = review_kit.import_words('ta', self.reviewed_sheet(folder, bad))
            self.assertIsNone(report['written'])
            self.assertTrue(any('keep, fix, remove or add' in p for p in report['problems']))
            self.assertTrue(any('all 12 or none' in p for p in report['problems']))

    def test_test_pairs_are_checked_for_script_and_feed_the_benchmark(self):
        with tempfile.TemporaryDirectory() as folder:
            sheet = Path(folder) / 'pairs.csv'
            with sheet.open('w', encoding='utf-8-sig', newline='') as handle:
                writer = csv.DictWriter(handle, review_kit.PAIR_COLUMNS)
                writer.writeheader()
                writer.writerow({'doc': 'REV-ta-01', 'id': 'P1', 'source': 'அவன் என் போனை எடுக்கவில்லை.',
                                 'correct_english': 'He did not take my phone.'})
                writer.writerow({'doc': 'REV-ta-01', 'id': 'P2', 'source': 'मैंने देखा।', 'correct_english': 'I saw.'})
            report = review_kit.import_pairs('ta', sheet, Path(folder) / 'pairs.jsonl')
            self.assertEqual(len(report['problems']), 1)
            self.assertIn('Devanagari', report['problems'][0])
            import evaluate_symbolic
            checks = dict(evaluate_symbolic.rule_checks('அவன் என் போனை எடுக்கவில்லை.', 'He took my phone.', 'ta'))
            self.assertFalse(checks['Meaning markers'])


if __name__ == '__main__':
    unittest.main()
