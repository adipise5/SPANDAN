"""v7.4: romanised Gujarati/Hindi sources are translated, not carried through as English; look-alike letters are
folded before the spelling-based rules."""
import sys
import unittest
from pathlib import Path

from spandan import normalise
from spandan.rules import Masker
from spandan.validation import Validator
from test_component import FixedModels

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'bench'))
from spandan_bench.slices import HOMOGLYPHS, romanise_gujarati  # noqa: E402

GUJARATI = 'મારા ઘરમાંથી બે મોબાઇલ ચોરાઈ ગયા છે અને મેં કોઈને જોયા નથી.'
ROMANISED = romanise_gujarati(GUJARATI)


class RomanisedTests(unittest.TestCase):
    def test_romanised_gujarati_and_hindi_are_recognised(self):
        self.assertEqual(normalise.romanised_language(ROMANISED), 'gu')
        self.assertEqual(normalise.romanised_language('mera mobile ghar se chori ho gaya aur maine kisi ko nahin dekha'),
                         'hi')

    def test_english_and_indic_script_are_not_romanised(self):
        self.assertIsNone(normalise.romanised_language('Two men took my phone near the bus stand at night.'))
        self.assertIsNone(normalise.romanised_language(GUJARATI))
        self.assertIsNone(normalise.romanised_language('ghar ma'))  # too short to decide

    def test_romanised_source_is_translated_not_carried_through(self):
        seen = {}

        class Models(FixedModels):
            def chat(self, model, role, instruction, data, schema, trace, inventory, budget):
                if role == 'Translation A':
                    seen.update(data)
                return super().chat(model, role, instruction, data, schema, trace, inventory, budget)

        passage = {'id': 'H01', 'effective_source': ROMANISED, 'start': 0, 'end': len(ROMANISED), 'page': None,
                   'document_hash': 'synthetic', 'language_override': None}
        result = Validator(Models(a='Two mobiles were stolen from my house and I did not see anyone.',
                                  source_object='red car')).run(passage, Masker([ROMANISED]), [], 'en')
        self.assertEqual(result['language']['language'], 'gu')
        self.assertTrue(result['language']['romanised'])
        self.assertIn('romanised', seen['source_form'])
        self.assertNotIn('gujarati_script_hint', seen)  # off unless SPANDAN_TRANSLITERATE=1
        self.assertNotEqual(result['attempts'][0].get('translation_method'), 'English source carried through verbatim')

    def test_transliteration_round_trips_or_is_not_used(self):
        hint, ok = normalise.gujarati_from_roman('mara ghar mathi be mobile')
        self.assertTrue(ok)
        self.assertIn('ઘર', hint)
        _, ok = normalise.gujarati_from_roman('phone')  # ph and f both map to ફ: ambiguous, not used
        self.assertFalse(ok)


class HomoglyphTests(unittest.TestCase):
    def test_lookalikes_in_english_are_folded(self):
        text = 'He did not take the phone.'.translate(HOMOGLYPHS)
        folded, changed = normalise.fold_homoglyphs(text)
        self.assertEqual(folded, 'He did not take the phone.')
        self.assertGreater(changed, 0)

    def test_real_cyrillic_or_indic_text_is_left_alone(self):
        self.assertEqual(normalise.fold_homoglyphs('Он не взял телефон.')[1], 0)
        self.assertEqual(normalise.fold_homoglyphs(GUJARATI)[1], 0)

    def test_folded_english_passes_l0_and_the_fold_is_recorded(self):
        source = 'मैंने नीली गाड़ी देखी।'
        english = 'I saw a red car.'.translate(HOMOGLYPHS)
        passage = {'id': 'H01', 'effective_source': source, 'start': 0, 'end': len(source), 'page': None,
                   'document_hash': 'synthetic', 'language_override': 'hi'}
        result = Validator(FixedModels(a=english, source_object='red car')).check(passage, Masker([source]), [], 'en')
        checks = {c['name']: c for c in result['attempts'][0]['checks']}
        self.assertIn('Look-alike characters folded', checks)
        self.assertTrue(checks['Path A · English and length']['ok'])
        self.assertEqual(result['attempts'][-1]['translations']['A'], 'I saw a red car.')


if __name__ == '__main__':
    unittest.main()


class FictionalDevSliceTests(unittest.TestCase):
    """Measured numbers quoted in docs/V7.md (fictional dev set; word lists tuned on it)."""

    def test_romanised_recall_and_english_false_flags(self):
        import json
        rows = [json.loads(line) for line in (Path(__file__).resolve().parent.parent / 'bench' / 'spandan_bench' /
                                              'data' / 'fictional_dev.jsonl').read_text(encoding='utf-8').splitlines()
                if line.strip()]
        gujarati = [r for r in rows if r['lang'] == 'gu']
        found = sum(normalise.romanised_language(romanise_gujarati(r['source'])) == 'gu' for r in gujarati)
        english = [r['source'] for r in rows if r['lang'] == 'en'] + [r['english'] for r in rows]
        flagged = sum(normalise.romanised_language(t) is not None for t in english)
        self.assertEqual((found, len(gujarati)), (11, 18))
        self.assertEqual((flagged, len(english)), (0, 31))
