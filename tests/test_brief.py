"""v2 case brief: rules read a Gujarat FIR header, with exact source quotes, and skip form lines."""

import unittest

from spandan.brief import ascii_digits, build_brief, link_keys, romanize
from spandan.intake import segment

# A fictional FIR header in the layout of Gujarat police forms (no real names or numbers).
FIR = ('સુચીપત્ર\n\nરામપુર પોલીસ સ્ટેશન ગુ.ર.નં.૧૧૧૯૯૯૯૯૨૫૦૦૦૧/૨૦૨૫ બી.એન.એસ. કલમ ૩૦૩(૨) તથા એમ.વી એક્ટ. ૧૮૫ મુજબ\n\n'
       'ફરીયાદી:- રમેશભાઇ કાન્તીભાઇ પટેલ ઉ.વ.૪૫ ધંધો વેપાર રહે ગામ રામપુર મો.નં. ૯૮૭૬૫૪૩૨૧૦\n\n'
       'આરોપી:- અજાણ્યો ચોર ઇસમ\n\n'
       'ગુ.બ.તા.ટા.જ :-તા.૦૧/૦૧/૨૦૨૫ ના કલાક ૨૧/૩૦ વાગે, મોજે બસ સ્ટેન્ડ પાસે રામપુર પ.કિ.મી.૦૨, રામપુર બીટ\n\n'
       'ગુ.જા.તા.ટા. :- તા.૦૨/૦૧/૨૦૨૫ કલાક ૧૦/૦૦ વાગે\n\n'
       'ત.ક.અ. :- પો.સ.ઇ. સુરેશભાઇ બ.નં.૧૨૩\n\n'
       'ટુંકીવિગત :- આરોપીએ જીજે ૦૧ એસ આર ૧૨૩૪ નંબરનું મો.સા. ચોરી કરી ગુનો કર્યા બાબત.\n\n'
       'મારૂ નામ રમેશભાઇ કાન્તીભાઇ પટેલ છે. ગઇ તા.૦૧/૦૧/૨૦૨૫ ના રોજ મારૂ મો.સા. બસ સ્ટેન્ડ પાસે પાર્ક કરેલ હતુ.\n\n'
       'એટલી મારી ફરીયાદ હકીકત મારા લખાવ્યા મુજબની બરાબર છે.')
KB = {'law/schedule.jsonl': [{'provision': 'BNS:303', 'offence': 'Theft', 'punishment': 'up to three years',
                              'cognizable': True, 'bailable': False, 'triable_by': 'Any Magistrate', 'id': 'SCH:BNS:303'}],
      'law/elements.jsonl': [{'provision': 'BNS:303', 'order': 1, 'element': 'Movable property was taken',
                              'evidence_hint': 'List of property', 'question_if_missing': 'What was taken?'}]}


class BriefTests(unittest.TestCase):
    def setUp(self):
        self.passages = segment([(None, FIR)])
        self.brief = build_brief(FIR, 'fir.docx', self.passages, KB)
        self.fields = self.brief['fields']

    def test_header_fields_with_quotes(self):
        self.assertEqual(self.brief['kind'], 'fir')
        self.assertEqual(self.fields['crime_number']['value'], '11199999250001/2025')
        self.assertEqual([s['label'] for s in self.brief['sections']], ['BNS 303(2)', 'MVA 185'])
        self.assertEqual(self.fields['complainant']['value']['age'], 45)
        self.assertEqual(self.fields['complainant']['value']['mobile'], '9876543210')
        self.assertTrue(self.fields['accused']['value']['unknown'])
        self.assertEqual(self.fields['occurred']['value']['dates'], ['2025-01-01'])
        self.assertEqual(self.fields['occurred']['value']['times'], ['21:30'])
        self.assertEqual(self.fields['occurred']['value']['distance_km'], 2)
        self.assertEqual(self.fields['vehicles'][0]['value'], 'GJ01SR1234')
        for key in ('crime_number', 'complainant', 'occurred', 'brief_facts'):
            field = self.fields[key]
            self.assertEqual(FIR[field['start']:field['end']].strip(), field['quote'])  # every field quotes its source

    def test_kb_lookup_and_checklist(self):
        theft = self.brief['sections'][0]
        self.assertEqual(theft['offence'], 'Theft')
        self.assertFalse(theft['bailable'])
        self.assertTrue(any('unknown accused' in step for step in self.brief['checklist']))
        # v5 wording (spandan/checklist_rules.json); the v4 list is kept beside it for comparison
        self.assertTrue(any('Breath-analyser' in step for step in self.brief['checklist']))
        self.assertTrue(any('Breath analyser' in step for step in self.brief['checklist_v4']))

    def test_header_and_closing_skip_models_but_narrative_does_not(self):
        skipped = set(self.brief['skip'])
        facts = self.brief['passages']['brief_facts']
        self.assertNotIn(facts, skipped)
        narrative = [p['id'] for p in self.passages if 'પાર્ક' in p['source']]
        self.assertTrue(narrative and not set(narrative) & skipped)
        self.assertIn(self.passages[0]['id'], skipped)
        self.assertIn(self.passages[-1]['id'], skipped)

    def test_digits_and_romanization(self):
        self.assertEqual(ascii_digits('૧૨/૦૧/૨૦૨૫'), '12/01/2025')
        self.assertEqual(romanize('રમેશભાઇ'), 'Rameshabhai')
        self.assertIn(('vehicle', 'GJ01SR1234'), link_keys(self.brief))


if __name__ == '__main__':
    unittest.main()
