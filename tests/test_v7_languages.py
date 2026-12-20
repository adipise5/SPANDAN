"""v7.9-v7.12: all 22 scheduled languages. Registry, script detection, per-language rule words, the coverage gate,
per-language calibration and the native-speaker review entry."""
import json
import sys
import tempfile
import typing
import unittest
from pathlib import Path

from spandan import calibration, decision, extra_models, languages, learning, normalise, rules
from spandan.intake import OCR_LANGUAGES, UploadLanguage, script_spans, segment
from spandan.models import LanguageCode
from spandan.rules import Masker
from spandan.validation import LANGUAGES as ACCEPTED, Validator, _script_language
from test_component import FixedModels

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'bench'))
import learn  # noqa: E402

TAMIL = 'நான் ஒரு சிவப்பு காரைப் பார்த்தேன்.'  # I saw a red car.


def checks(source, english, language):
    return {c['name']: c for c in rules.check_anchors(source, english, language)}


class RegistryTests(unittest.TestCase):
    def test_every_scheduled_language_is_accepted_uploadable_and_translatable(self):
        self.assertEqual(len(languages.SCHEDULED), 22)
        for code in languages.SCHEDULED:
            self.assertIn(code, ACCEPTED)
            self.assertIn(code, typing.get_args(LanguageCode))
            self.assertIn(code, typing.get_args(UploadLanguage))
            self.assertIn(code, OCR_LANGUAGES)
            self.assertTrue(languages.mt_code(code), code)

    def test_script_variants_choose_the_translation_direction(self):
        self.assertEqual(languages.mt_code('sd', 'Devanagari'), 'snd_Deva')
        self.assertEqual(languages.mt_code('sd', 'Arabic'), 'snd_Arab')
        self.assertEqual(languages.mt_code('mni', languages.main_script('ꯑꯩꯅ ꯌꯦꯡꯈꯤ')), 'mni_Mtei')
        self.assertEqual(extra_models.MT_CODES['gu'], 'guj_Gujr')  # unchanged for the existing languages

    def test_a_script_owned_by_one_language_decides_it(self):
        self.assertEqual(_script_language(script_spans(TAMIL)).language, 'ta')
        self.assertEqual(_script_language(script_spans('ਮੈਂ ਲਾਲ ਕਾਰ ਦੇਖੀ।')).language, 'pa')
        self.assertEqual(_script_language(script_spans('મેં લાલ ગાડી જોઈ.')).language, 'gu')
        self.assertIsNone(_script_language(script_spans('मैंने लाल गाड़ी देखी।')))  # Hindi, Marathi, Nepali...
        self.assertIsNone(_script_language(script_spans('আমি লাল গাড়ি দেখেছি।')))  # Bengali or Assamese

    def test_other_sentence_ends_split_passages(self):
        urdu = ('میں نے کل رات بازار سے واپس آتے ہوئے سرخ رنگ کی ایک گاڑی کو تیزی سے جاتے ہوئے دیکھا تھا۔ '
                'اس گاڑی میں دو آدمی بیٹھے تھے اور انہوں نے میرا فون نہیں لیا بلکہ وہ بھاگ گئے۔')
        self.assertEqual(len(segment([(1, urdu)])), 2)


class RuleWordTests(unittest.TestCase):
    def test_a_dravidian_negative_suffix_must_reach_the_english(self):
        source = 'அவன் என் போனை எடுக்கவில்லை.'  # He did not take my phone.
        self.assertFalse(checks(source, 'He took my phone.', 'ta')['Meaning markers']['ok'])
        self.assertTrue(checks(source, 'He did not take my phone.', 'ta')['Meaning markers']['ok'])
        # Before v7.9 (no language) the negation was invisible and the dropped "not" passed.
        self.assertTrue(checks(source, 'He took my phone.', None)['Meaning markers']['ok'])

    def test_number_words_in_other_languages_must_reach_the_english(self):
        source = 'అతను రెండు ఫోన్లు తీసుకెళ్ళాడు.'  # He took two phones.
        self.assertFalse(checks(source, 'He took the phones.', 'te')['Number words kept']['ok'])
        self.assertTrue(checks(source, 'He took 2 phones.', 'te')['Number words kept']['ok'])
        self.assertTrue(checks('ਉਸਨੇ ਦੋ ਫੋਨ ਲਏ।', 'He took two phones.', 'pa')['Number words kept']['ok'])

    def test_ambiguous_words_are_left_out_where_a_wrong_match_would_hide_or_invent_a_fact(self):
        self.assertEqual(rules.word_numbers('এটা আমার ফোন নয়', 'bn'), {})  # নয় = "is not", not 9
        self.assertIn('polarity', rules.marker_anchors('এটা আমার ফোন নয়', 'bn'))
        self.assertNotIn('polarity', rules.marker_anchors('ಅವರು ಎಲ್ಲ ಹಣವನ್ನು ತೆಗೆದುಕೊಂಡರು', 'kn'))  # ಎಲ್ಲ = all

    def test_month_names_in_the_source_language_are_dates(self):
        self.assertIn(('date', '?-01-05'), rules.value_anchors('৫ জানুয়ারি তারিখে', 'bn'))

    def test_gujarati_and_hindi_are_unchanged(self):
        for source, english in (('मैंने दो गाड़ियाँ नहीं देखीं।', 'I saw two cars.'),
                                ('મેં બે ગાડી જોઈ નથી.', 'I did not see 2 cars.')):
            for code in ('hi', 'gu'):
                self.assertEqual(rules.check_anchors(source, english, code), rules.check_anchors(source, english))

    def test_romanised_other_languages_are_recognised_and_english_is_not(self):
        self.assertEqual(normalise.romanised_language('naan nethu kadaikku ponen avan en phone eduthu ponaan '
                                                      'enakku theriyaadhu illai'), 'ta')
        self.assertIsNone(normalise.romanised_language('I went to the market and two men took my phone at night.'))


class CoverageGateTests(unittest.TestCase):
    def test_coverage_levels(self):
        self.assertEqual(languages.coverage('gu')['status'], 'reviewed')
        self.assertEqual(languages.coverage('ta', {})['status'], 'draft')
        self.assertEqual(languages.coverage('sat', {})['status'], 'registry')
        digest = languages.get('ta').digest()
        self.assertEqual(languages.coverage('ta', {'ta': {'digest': digest, 'reviewer': 'R'}})['status'], 'reviewed')
        self.assertEqual(languages.coverage('ta', {'ta': {'digest': 'old', 'reviewer': 'R'}})['status'], 'draft')

    def test_a_draft_language_is_never_released_without_the_officer(self):
        seen = {}

        class Models(FixedModels):
            def chat(self, model, role, instruction, data, schema, trace, inventory, budget):
                seen.setdefault(role, data)
                return super().chat(model, role, instruction, data, schema, trace, inventory, budget)

        passage = {'id': 'H01', 'effective_source': TAMIL, 'start': 0, 'end': len(TAMIL), 'page': None,
                   'document_hash': 'synthetic', 'language_override': None}
        result = Validator(Models(a='I saw a red car.')).check(passage, Masker([TAMIL]), [], 'en')
        self.assertEqual(result['language']['language'], 'ta')
        self.assertEqual(result['language']['coverage']['status'], 'draft')
        self.assertEqual(seen['Translation A']['language'], 'Tamil')
        self.assertIn('காவல் நிலையம்', seen['Translation A']['police_terms'])
        self.assertEqual(result['verdict'], 'clarify')
        self.assertEqual(result['decision']['decision'], 'ask')
        self.assertIn('not reviewed', result['reason'])
        self.assertNotIn('checked_english', result)

    def test_hindi_requests_and_release_are_unchanged(self):
        seen = {}

        class Models(FixedModels):
            def chat(self, model, role, instruction, data, schema, trace, inventory, budget):
                seen.setdefault(role, data)
                return super().chat(model, role, instruction, data, schema, trace, inventory, budget)

        source = 'मैंने लाल गाड़ी देखी।'
        passage = {'id': 'H01', 'effective_source': source, 'start': 0, 'end': len(source), 'page': None,
                   'document_hash': 'synthetic', 'language_override': 'hi'}
        result = Validator(Models(source_object='red car')).check(passage, Masker([source]), [], 'en')
        self.assertEqual(result['verdict'], 'pass')
        self.assertEqual(result['decision']['decision'], 'auto')
        self.assertNotIn('police_terms', seen['Translation A'])
        self.assertNotIn('police_terms', seen['Independent review'])

    def test_a_calibration_without_labels_in_a_language_does_not_cover_it(self):
        weights = [0.0] * len(calibration.FEATURES)
        table = {'translation': {'weights': weights, 'threshold': 0.0, 'languages': {'gu': 40}}}
        self.assertTrue(calibration.covers('translation', 'gu', table))
        self.assertFalse(calibration.covers('translation', 'ta', table))
        self.assertIsNone(calibration.covers('translation', 'ta', {}))
        scoped = {**table, 'translation:ta': {'weights': [5.0] + weights[1:], 'threshold': 0.9}}
        self.assertTrue(calibration.covers('translation', 'ta', scoped))
        self.assertEqual(calibration.p_ok('translation', {}, 0, scoped, 'ta')[1], 0.9)
        record = {'verdict': 'pass', 'attempts': [{'checks': []}], 'language': {
            'language': 'ta', 'coverage': {'status': 'reviewed'}}}
        self.assertEqual(decision.translation(record, table)['decision'], 'ask')
        self.assertEqual(decision.translation(record, scoped)['decision'], 'auto')

    def test_fit_by_language_is_stored_under_its_own_key(self):
        rows = [{'step': 'translation', 'lang': 'ta', 'critical_error': False, 'signals': {}, 'doc': f'd{i}'}
                for i in range(10)]
        result = calibration.fit(rows, 'translation', language='ta')
        self.assertEqual(result['step'], 'translation:ta')
        self.assertEqual(result['languages'], {'ta': 10})


class ReviewLedgerTests(unittest.TestCase):
    def test_a_native_speaker_review_promotes_the_pack_it_names(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger_path = Path(folder) / 'ledger.jsonl'
            entry = learn.main(['review-language', '--language', 'ta', '--reviewer', 'Reviewer A',
                                '--ledger', str(ledger_path)])
            target = learning.apply_entry(learning.Ledger(ledger_path), entry['seq'], Path(folder) / 'learned.json')
            table = languages.reviews(target)
            self.assertEqual(languages.coverage('ta', table)['status'], 'reviewed')
            self.assertEqual(languages.coverage('ta', table)['reviewed_by'], 'Reviewer A')
            self.assertEqual(json.loads(target.read_text(encoding='utf-8'))['languages']['ta']['seq'], entry['seq'])
            with self.assertRaises(SystemExit):  # registry-only languages have nothing to review yet
                learn.main(['review-language', '--language', 'sat', '--reviewer', 'R', '--ledger', str(ledger_path)])


if __name__ == '__main__':
    unittest.main()
