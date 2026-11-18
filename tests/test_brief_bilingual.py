"""The case brief reads a Gujarat header in Gujarati and in rule English. It does not romanize a place."""

import unittest

from spandan.brief import ascii_digits, build_brief, consistency, gloss_place, what_happened, _person, _times
from spandan.rules import check_anchors, failed_wording

# The header of the fictional Ramesh FIR, including the 2024 date in the narrative.
DARSHIL = (
    'સુચીપત્ર\n\nબોપલ પોલીસ સ્ટેશન ગુ.ર.નં- ૧૧૧૯૯૯૯૯૨૫૦૦૬૬/૨૦૨૫ બી.એન.એસ.૩૦૩(૨) મુજબ\n\n'
    'ફરીયાદી– રમેશ સ/ઓ મહેશભાઇ નાનાભાઇ જાતે પટેલ ઉ.વ.૨૭ ધંધો. વેપાર '
    'રહે.પાંચ/બે સરલ એપાર્ટમેન્ટ ગોવર્ધન પાર્ટી પ્લોટ પાસે થલતેજ અમદાવાદ શહેર મો.નં-૯૮૭૬૫૪૩૨૧૦\n\n'
    'આરોપી – કોઇ અજાણ્યો ચોર ઇસમ નામઠામ ખબર નથી.\n\n'
    'ગુ.બ.તા.ટા.જ- તા.૧૪/૦૧/૨૦૨૫ ના સાંજના કલાક ૧૭/૦૦ થી તા.૧૫/૦૧/૨૦૨૫ ના કલાક ૧૦/૦૦ વાગ્યા દરમ્યાન '
    'મોજે. પર્લ એક સો સડસઠ એપાર્ટમેન્ટ ના ગેટની બહાર શીલજ કેનાલ રોડ શીલજ તા ઘાટલોડીયા જી અમદાવાદ '
    'ઉ.કી.મી –૦૬ શીલજ બીટ\n\n'
    'ગુ.જા.તા.ટા. – તા.૧૬/૦૧/૨૦૨૫ ના કલાક.૧૫/૩૦ વાગે\n\n'
    'ટુકી વિગત - તે એવી રીતે કે ઉપરોક્ત તા.ટા જગ્યાએ કોઈ અજાણ્યા ચોર ઈસમે ફરીયાદી શ્રી ની માતાનુ '
    'ગ્રે કલરનુ હોન્ડા કંપનીનુ એક્ટીવા મોડલનુ ટુ વ્હીલર જેનો આર.ટી.ઓ. રજી નં જી.જે.૦૧.એન.વાય.૧૮૮૨ નો છે. '
    'જેની આશરે કિમંત રૂપિયા ૧૦૦૦૦ / ની ચોરી કરી લઇ ગયેલ હોય જે બાબત.\n\n'
    'જેથી તા.૧૬/૦૧/૨૦૨૪ સવારના હુ મારા દાદા રહેતા હોય.\n'
)


def read(text):
    passages, position = [], 0
    for index, chunk in enumerate(text.split('\n\n')):
        start = text.index(chunk, position)
        position = start + len(chunk)
        passages.append({'id': f'H{index + 1:02d}', 'start': start, 'end': position, 'source': chunk, 'status': 'queued'})
    return build_brief(text, 'FIR-0001-2025.docx', passages, {})


class RameshBriefTests(unittest.TestCase):
    def setUp(self):
        self.brief = read(DARSHIL)
        self.occurred = self.brief['fields']['occurred']['value']
        self.person = self.brief['fields']['complainant']['value']

    def test_place_is_gujarati_and_the_english_is_a_reading(self):
        where = self.occurred['place_english']
        self.assertIn('પર્લ', self.occurred['place'])
        for phrase in ('Pearl 167', 'outside the gate', 'Shilaj Canal Road', 'taluka Ghatlodiya'):
            self.assertIn(phrase, where)
        self.assertNotIn('Epartament', where)
        self.assertNotIn('Ek So Sadasath', where)
        self.assertNotIn('place_latin', self.occurred)
        self.assertEqual(self.occurred['when_english'], '14 Jan 2025, 5:00 pm to 15 Jan 2025, 10:00 am')

    def test_what_happened_names_the_theft(self):
        what = self.brief['reading']['what']
        self.assertIn('Theft', what)
        self.assertIn('Activa', what)
        self.assertIn('GJ 01 NY 1882', what)
        self.assertIn('unknown thief', what)

    def test_complainant_keeps_his_father(self):
        self.assertEqual(self.person['name'], 'રમેશ')
        self.assertEqual(self.person['relation'], 'son of')
        self.assertIn('મહેશભાઇ', self.person['relation_of'])
        self.assertEqual(self.person['caste'], 'પટેલ')
        self.assertIn('5/2', self.person['address_english'])
        self.assertIn('Thaltej', self.person['address_english'])

    def test_a_year_that_is_not_the_offence_year_is_flagged(self):
        self.assertTrue(any('2024' in note and '2025' in note for note in self.brief['consistency']))


class WordingCheckTests(unittest.TestCase):
    def check(self, source, english, name):
        return next(item for item in check_anchors(source, english) if item['name'] == name)

    def test_eleven_cannot_become_half_past_eight(self):
        source = 'સવારના આશરે અગ્યારેક વાગ્યાની આસપાસ ફોન આવેલ અને પાંચેક વાગે પાર્ક કરેલ'
        wrong = self.check(source, 'At around 8:30 AM he called, and at about 5 PM it was parked.', 'Clock words')
        self.assertFalse(wrong['ok'])
        right = self.check(source, 'At around 11 AM he called, and at about 5 PM it was parked.', 'Clock words')
        self.assertTrue(right['ok'])

    def test_activa_and_a_house_number_keep_their_meaning(self):
        activa = self.check('હોન્ડા એક્ટીવા', 'a Honda active model', 'Police vocabulary')
        self.assertFalse(activa['ok'])
        self.assertTrue(self.check('હોન્ડા એક્ટીવા', 'a Honda Activa', 'Police vocabulary')['ok'])
        house = self.check('રહે મ.નં એ/૯૦૩ પર્લ', 'resident at Mobile No. A/903 Pearl', 'Police vocabulary')
        self.assertFalse(house['ok'])
        self.assertTrue(self.check('રહે મ.નં એ/૯૦૩ પર્લ', 'resident at house number A/903 Pearl', 'Police vocabulary')['ok'])
        self.assertFalse(self.check('બોપલ પોલીસ સ્ટેશન', 'Bhopal Police Station', 'Police vocabulary')['ok'])
        self.assertFalse(self.check('બોપલ પોલીસ સ્ટેશન', 'Bopel Police Station', 'Police vocabulary')['ok'])
        self.assertIsNone(failed_wording('બોપલ પોલીસ સ્ટેશન', 'Bopal Police Station'))
        self.assertFalse(self.check('ગુ.બ.તા.ટા.જ', 'Gujarat, Tata, the place', 'Police vocabulary')['ok'])
        self.assertFalse(self.check('આપ સાહેબે મને વાંચી બતાવ્યું', 'you, the complainant, showed me', 'Police vocabulary')['ok'])

    def test_a_clock_without_the_word_kalak_and_a_dotted_taluka_are_read(self):
        self.assertEqual(_times('11/00વાગ્યા દરમ્યાન'), ['11:00'])
        where = gloss_place('પલાસીયો સાઇટ પી.એસ.પી લેબર કોલોની પાસે શેલા તા.સાણંદ જી.અમદાવાદ')
        self.assertIn('Palasio site', where)
        self.assertIn('labour colony', where)
        self.assertIn('taluka Sanand', where)
        self.assertIn('district Ahmedabad', where)
        self.assertEqual(what_happened('ફરીયાદીનીદિકરી ગીતા ઉ.વ.૧૬ અજાણ્યો ઇસમ અપહરણ કરી', {}),
                         'Kidnapping of ગીતા, aged 16 by an unknown person.')

    def test_half_past_eight_is_not_a_quarter_to_nine(self):
        source = 'સવારના સાડા આંઠેક વાગ્યાના અરસામાં અને બારેક વાગ્યાના અરસામાં'
        wrong = self.check(source, 'At approximately 8:45 AM and at 12:00 PM.', 'Clock words')
        self.assertFalse(wrong['ok'])
        right = self.check(source, 'At about 8:30 AM and at about 12:00.', 'Clock words')
        self.assertTrue(right['ok'])
        self.assertFalse(self.check('ગુજરાન ચલાવું છું', 'I drive Gujarat vehicles', 'Police vocabulary')['ok'])
        smashed = self.check('મારુનામમનુભાઇ રામાભાઇ ડામોર', 'Marunamanubhai Ramabhai Damor', 'Police vocabulary')
        self.assertFalse(smashed['ok'])
        self.assertIsNone(failed_wording('મારા સાહેદો મારી ફરીયાદમાં લખેલ તે છે.',
                                         'My witnesses are those named in my complaint.'))


class ManubhaiHeaderTests(unittest.TestCase):
    def test_the_recording_officer_rank_is_not_part_of_his_name(self):
        person = _person(ascii_digits('પો.સ્ટે.ઓફી.એ.એસ.આઇ સુરેશભાઇ લાલાભાઇ બ.નં-૧૨૩૪બોપલપોલીસસ્ટેશન'))
        self.assertIn('PSO', person['rank'])
        self.assertIn('ASI', person['rank'])
        self.assertEqual(person['name'], 'સુરેશભાઇ લાલાભાઇ')
        self.assertEqual(person['badge'], '1234')

    def test_a_rank_after_the_name_and_a_glued_station_come_off(self):
        person = _person('બી.પી.પટેલ પો.સબ.ઈન્સબોપલપોલીસસ્ટેશન')
        self.assertEqual(person['rank'], 'PSI')
        self.assertIn('પટેલ', person['name'])
        self.assertNotIn('પોલીસ', person['name'])
        self.assertNotIn('ઈન્સ', person['name'])

    def test_labour_and_the_address_are_read_in_english(self):
        person = _person('મનુભાઇ રામાભાઇ ડામોર  ઉવ.-૪૨ ધંધો.- મજુરી હાલ રહે-સ્કાય સીટી પી.એસ.પી કોલોની '
                         'શેલા તા.સાણંદ જી.અમદાવાદ મુળ રહે.-રામપુર ગામ નદી ફળીયુ તા.ગરબાડા જી.દાહોદ મો.નં.૯૮૭૬૫૪૩૨૧૧')
        self.assertEqual(person['occupation'], 'મજુરી')
        self.assertEqual(person['occupation_english'], 'labour')
        english = person['address_english']
        self.assertIn('Sky City', english)
        self.assertIn('PSP colony', english)
        self.assertIn('taluka Sanand', english)
        self.assertIn('district Ahmedabad', english)
        self.assertIn('originally residing', english)
        self.assertIn('village', english)
        self.assertIn('taluka Garbada', english)
        self.assertIn('district Dahod', english)
        self.assertNotIn('સ્કાય', english)

    def test_a_birth_year_is_not_called_an_offence_year(self):
        notes = consistency({'occurred': {'value': {'dates': ['2025-02-03']}}},
                            'જન્મ તા.૧૮/૧૦/૨૦૦૮ અને તા.૧૬/૦૧/૨૦૨૪')
        self.assertTrue(any('2024' in note for note in notes))
        self.assertFalse(any('2008' in note for note in notes))


if __name__ == '__main__':
    unittest.main()
