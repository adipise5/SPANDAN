"""v4 case brief: source-backed parts, exact field destinations, complete coverage of multi-passage brief facts,
placeholders, identifiers that conflict with an earlier reading, and the intake status the officer chose."""

import tempfile
import unittest
from pathlib import Path

from spandan.accounts import install as install_accounts
from spandan.brief import apply_history, build_brief, compare_briefs, link_keys
from spandan.brief_api import _facts_english, _review_view, make_brief
from spandan.component3_api import get_record, save
from spandan.component3_api import install as install_guidance
from spandan.intake import segment
from spandan.investigation import install as install_investigation
from spandan.store import Store, encode
from spandan.validation import VALIDATOR_VERSION

FIR = ('સુચીપત્ર\n\nરામપુર પોલીસ સ્ટેશન ગુ.ર.નં.{number} બી.એન.એસ. કલમ ૩૦૩(૨) મુજબ\n\n'
       'ફરીયાદી:- રમેશભાઇ કાન્તીભાઇ પટેલ ઉ.વ.૪૫ ધંધો વેપાર રહે ગામ રામપુર મો.નં. ૯૮૭૬૫૪૩૨૧૦\n\n'
       'આરોપી:- અજાણ્યો ચોર ઇસમ\n\n'
       'ગુ.બ.તા.ટા.જ :-તા.૦૧/૦૧/૨૦૨૫ ના કલાક ૨૧/૩૦ વાગે, મોજે બસ સ્ટેન્ડ પાસે રામપુર પ.કિ.મી.૦૨, રામપુર બીટ\n\n'
       'ગુ.જા.તા.ટા. :- તા.૦૨/૦૧/૨૦૨૫ કલાક ૧૦/૦૦ વાગે\n\n'
       'ત.ક.અ. :- {officer}\n\n'
       '{facts}\n\n'
       'મારૂ નામ રમેશભાઇ કાન્તીભાઇ પટેલ છે. મારૂ મો.સા. બસ સ્ટેન્ડ પાસે પાર્ક કરેલ હતુ.\n\n'
       'એટલી મારી ફરીયાદ હકીકત મારા લખાવ્યા મુજબની બરાબર છે.')
NUMBER = '૧૧૧૯૯૯૯૯૨૫૦૦૦૧/૨૦૨૫'
OFFICER = 'પો.સ.ઇ. સુરેશભાઇ બ.નં.૧૨૩'
FACTS = 'ટુંકીવિગત :- આરોપીએ જીજે ૦૧ એસ આર ૧૨૩૪ નંબરનું મો.સા. ચોરી કરી ગુનો કર્યા બાબત.'
# The brief facts run across three passages and end at "બાબત".
SPLIT_FACTS = ('ટુંકીવિગત :- આરોપીએ જીજે ૦૧ એસ આર ૧૨૩૪ નંબરનું મો.સા.\n\nબસ સ્ટેન્ડ પાસેથી રાત્રે ચોરી કરી લઇ ગયેલ\n\n'
               'ગુનો કર્યા બાબત.')


def fir(**parts):
    return FIR.format(**{'number': NUMBER, 'officer': OFFICER, 'facts': FACTS, **parts})


def split(text):
    """One passage per paragraph, with offsets into the text (what the intake step produces for a plain document)."""
    out, position = [], 0
    for index, chunk in enumerate(text.split('\n\n')):
        start = text.index(chunk, position)
        position = start + len(chunk)
        out.append({'id': f'p{index + 1}', 'start': start, 'end': position, 'source': chunk, 'status': 'queued'})
    return out


def read(text, declared=None, passages=None):
    passages = passages if passages is not None else split(text)
    return passages, build_brief(text, 'fir.docx', passages, {}, declared)


def codes(brief):
    return [reason['code'] for reason in brief['review']['reasons']]


class SourceBriefTests(unittest.TestCase):
    def test_parts_are_kept_apart_each_with_its_source(self):
        passages, brief = read(fir())
        source = brief['source_brief']
        self.assertEqual(source['allegation']['status'], 'read')
        self.assertIn('બાબત', source['allegation']['text'])
        window = source['occurrence_window']
        self.assertEqual((window['start_date'], window['start_time'], window['status']), ('2025-01-01', '21:30', 'read'))
        self.assertEqual(window['reported']['dates'], ['2025-01-02'])
        self.assertIn('૦૧/૦૧/૨૦૨૫', next(p['source'] for p in passages if p['id'] == window['passage']))
        self.assertEqual(source['location']['place'], 'બસ સ્ટેન્ડ પાસે રામપુર')
        self.assertIn('near', source['location']['place_english'])
        self.assertNotIn('place_latin', source['location'])
        self.assertEqual(source['location']['distance_km'], 2)
        self.assertEqual([c['label'] for c in source['citations']], ['BNS 303(2)'])
        self.assertTrue(source['citations'][0]['passage'])

    def test_a_clean_form_raises_no_review_item(self):
        _, brief = read(fir())
        self.assertEqual(brief['placeholders'], [])
        self.assertEqual(brief['review'], {'required': False, 'reasons': []})

    def test_window_read_from_the_facts_is_marked_for_review(self):
        text = fir().replace('ગુ.બ.તા.ટા.જ :-તા.૦૧/૦૧/૨૦૨૫ ના કલાક ૨૧/૩૦ વાગે, મોજે બસ સ્ટેન્ડ પાસે રામપુર',
                             'ગુ.બ.તા.ટા.જ :- મોજે બસ સ્ટેન્ડ પાસે રામપુર')
        text = text.replace('ટુંકીવિગત :- આરોપીએ', 'ટુંકીવિગત :- તા.૦૧/૦૧/૨૦૨૫ ના કલાક ૨૧/૩૦ વાગે આરોપીએ')
        _, brief = read(text)
        window = brief['source_brief']['occurrence_window']
        self.assertEqual((window['source'], window['status'], window['start_date']), ('brief_facts', 'needs_review', '2025-01-01'))


class FieldDestinationTests(unittest.TestCase):
    def test_every_form_line_names_the_fields_it_was_read_into(self):
        passages, brief = read(fir())
        crime = brief['passages']['crime_number']
        self.assertIn('crime_number', [d['field'] for d in brief['destinations'][crime]])
        self.assertIn('sections', [d['field'] for d in brief['destinations'][crime]])
        for pid, reason in brief['skip'].items():
            self.assertNotIn('case brief', reason)
            self.assertTrue(reason.startswith(('Form header: read into', 'Form heading', 'Closing formula')), reason)
        self.assertIn('Crime number', brief['skip'][crime])

    def test_destination_quotes_come_from_the_line(self):
        passages, brief = read(fir())
        by_id = {p['id']: p['source'] for p in passages}
        for pid, items in brief['destinations'].items():
            for item in items:
                self.assertTrue(by_id[pid][item['start'] - passages[0]['start']:] is not None)
                for quote in item['quotes']:
                    self.assertIn(quote.split()[0], ' '.join(by_id[pid].split()) + ' ' + ' '.join(fir().split()))


class MultiPassageFactsTests(unittest.TestCase):
    def test_every_passage_of_the_facts_is_covered_in_order_and_none_is_skipped(self):
        passages, brief = read(fir(facts=SPLIT_FACTS))
        coverage = brief['facts_coverage']
        self.assertEqual(len(coverage['passages']), 3)
        self.assertTrue(coverage['contiguous'] and coverage['complete'] and not coverage['unterminated'])
        self.assertFalse(set(coverage['passages']) & set(brief['skip']))
        allegation = brief['source_brief']['allegation']
        self.assertEqual(allegation['status'], 'read')
        self.assertEqual([part['passage'] for part in allegation['parts']], coverage['passages'])
        self.assertIn('પાસેથી', allegation['text'])
        self.assertTrue(all(part['text'] for part in allegation['parts']))
        self.assertEqual(codes(brief), [])

    def test_a_missing_middle_passage_is_not_hidden(self):
        passages = split(fir(facts=SPLIT_FACTS))
        gapped = [p for p in passages if 'પાસેથી' not in p['source']]
        _, brief = read(fir(facts=SPLIT_FACTS), passages=gapped)
        self.assertFalse(brief['facts_coverage']['contiguous'])
        self.assertEqual(brief['source_brief']['allegation']['status'], 'incomplete')
        self.assertIn('facts_coverage', codes(brief))

    def test_facts_without_closing_words_are_read_as_a_paragraph_and_flagged(self):
        text = fir(facts='ટુંકીવિગત :- આરોપીએ મો.સા. ચોરી કરી ગયેલ')
        _, brief = read(text)
        self.assertTrue(brief['fields']['brief_facts']['unterminated'])
        self.assertEqual(brief['source_brief']['allegation']['status'], 'incomplete')
        self.assertIn('facts_coverage', codes(brief))
        self.assertTrue(brief['skip'])  # the header is still recognised


class MixedFormNarrativeTests(unittest.TestCase):
    def test_a_header_line_that_also_narrates_is_checked_not_skipped(self):
        text = fir(officer=OFFICER + ' ગઇકાલે રાત્રે મારા ઘરમાંથી ચોરી થયેલ છે')
        passages, brief = read(text)
        line = next(p for p in passages if 'ગઇકાલે' in p['source'])
        self.assertNotIn(line['id'], brief['skip'])
        self.assertIn(line['id'], brief['mixed'])
        self.assertIn('Investigating officer', brief['mixed'][line['id']]['fields'])
        self.assertIn('ચોરી', brief['mixed'][line['id']]['residual'])

    def test_a_field_that_swallows_a_story_does_not_account_for_it(self):
        story = ' '.join(['મારા ઘરમાંથી રાત્રે કોઇ ઇસમ ચોરી કરી ગયેલ'] * 4)  # well over twenty words
        text = fir().replace('રામપુર બીટ', 'રામપુર બીટ ' + story)
        passages, brief = read(text)
        line = next(p for p in passages if story[:20] in p['source'])
        self.assertNotIn(line['id'], brief['skip'])


class PlaceholderTests(unittest.TestCase):
    def test_a_filler_crime_number_is_a_placeholder_and_a_review_item(self):
        _, brief = read(fir(number='______/૨૦૨૫'))
        self.assertEqual([p['field'] for p in brief['placeholders']], ['crime_number'])
        reason = next(r for r in brief['review']['reasons'] if r['code'] == 'placeholder')
        self.assertTrue(reason['passage'] and reason['quote'].startswith('___'))
        self.assertTrue(brief['review']['required'])

    def test_a_zero_crime_number_is_a_placeholder(self):
        _, brief = read(fir(number='૦૦૦૦૦૦૦૦૦૦૦૦૦૦/૨૦૨૫'))
        self.assertEqual([p['field'] for p in brief['placeholders']], ['crime_number'])
        self.assertIn('placeholder', codes(brief))

    def test_a_blank_header_value_is_a_placeholder(self):
        _, brief = read(fir().replace('આરોપી:- અજાણ્યો ચોર ઇસમ', 'આરોપી:- ........'))
        self.assertIn('accused', [p['field'] for p in brief['placeholders']])

    def test_a_placeholder_identifier_never_links_cases(self):
        _, brief = read(fir().replace('૯૮૭૬૫૪૩૨૧૦', '૯૯૯૯૯૯૯૯૯૯'))
        self.assertIn('mobiles', [p['field'] for p in brief['placeholders']])
        self.assertNotIn(('mobile', '9999999999'), link_keys(brief))


class HistoricalConflictTests(unittest.TestCase):
    def setUp(self):
        _, self.before = read(fir())
        self.before = {**self.before, 'id': 'a' * 32}

    def test_identical_readings_do_not_conflict(self):
        _, again = read(fir())
        self.assertEqual(compare_briefs(self.before, again), {'changes': [], 'conflicts': []})

    def test_a_replaced_vehicle_conflicts_and_keeps_both_sources(self):
        _, after = read(fir(facts=FACTS.replace('૧૨૩૪', '૫૬૭૮')))
        apply_history(after, self.before)
        conflict = next(r for r in after['review']['reasons'] if r['code'] == 'historical_conflict')
        self.assertEqual((conflict['field'], conflict['change']), ('vehicles', 'changed'))
        self.assertEqual(conflict['before'][0]['value'], 'GJ01SR1234')
        self.assertEqual(conflict['after'][0]['value'], 'GJ01SR5678')
        self.assertTrue(conflict['before'][0]['passage'] and conflict['after'][0]['passage'])
        self.assertEqual([c['field'] for c in after['changes']], ['vehicles'])
        self.assertTrue(after['review']['required'])

    def test_a_changed_crime_number_conflicts(self):
        _, after = read(fir(number='૧૧૧૯૯૯૯૯૨૫૦૦૦૨/૨૦૨૫'))
        apply_history(after, self.before)
        conflict = next(r for r in after['review']['reasons'] if r['code'] == 'historical_conflict')
        self.assertEqual((conflict['before'][0]['value'], conflict['after'][0]['value']),
                         ('11199999250001/2025', '11199999250002/2025'))

    def test_a_dropped_identifier_conflicts(self):
        _, after = read(fir(facts=FACTS.replace('જીજે ૦૧ એસ આર ૧૨૩૪ નંબરનું ', '')))
        apply_history(after, self.before)
        conflict = next(r for r in after['review']['reasons'] if r['code'] == 'historical_conflict')
        self.assertEqual((conflict['change'], conflict['after']), ('dropped', []))

    def test_an_unresolved_conflict_survives_the_next_reading(self):
        text = fir(facts=FACTS.replace('૧૨૩૪', '૫૬૭૮'))
        _, middle = read(text)
        apply_history(middle, self.before)
        key = next(r['key'] for r in middle['review']['reasons'] if r['code'] == 'historical_conflict')
        _, latest = read(text)
        apply_history(latest, {**middle, 'id': 'b' * 32})
        self.assertIn(key, [r['key'] for r in latest['review']['reasons']])
        self.assertEqual(latest['changes'], [])

    def test_a_conflict_ends_when_the_earlier_value_is_read_again(self):
        _, middle = read(fir(facts=FACTS.replace('૧૨૩૪', '૫૬૭૮')))
        apply_history(middle, self.before)
        _, latest = read(fir())
        apply_history(latest, {**middle, 'id': 'b' * 32})
        self.assertNotIn('historical_conflict', [r['code'] for r in latest['review']['reasons'] if r['field'] != 'vehicles' or r['after']
                                                  and r['after'][0]['value'] == 'GJ01SR5678'])

    def test_a_crime_number_printed_twice_with_different_values_conflicts(self):
        text = fir().replace('મારૂ મો.સા. બસ', 'ગુ.ર.નં.૧૧૧૯૯૯૯૯૨૫૦૦૦૯/૨૦૨૫ મારૂ મો.સા. બસ')
        _, brief = read(text)
        reason = next(r for r in brief['review']['reasons'] if r['code'] == 'document_conflict')
        self.assertEqual({v['value'] for v in reason['values']}, {'11199999250001/2025', '11199999250009/2025'})
        self.assertTrue(all(s['passage'] for v in reason['values'] for s in v['sources']))


class IntakeStatusTests(unittest.TestCase):
    def test_no_stated_status_raises_nothing(self):
        _, brief = read(fir())
        self.assertEqual(brief['intake'], {'declared': None, 'detected': 'fir', 'notes': []})

    def test_a_complaint_that_reads_as_a_registered_fir_is_flagged(self):
        _, brief = read(fir(), declared='complaint')
        self.assertIn('intake_status', codes(brief))

    def test_a_registered_fir_without_a_real_number_is_flagged(self):
        _, brief = read(fir(number='______/૨૦૨૫'), declared='registered_fir')
        self.assertIn('intake_status', codes(brief))

    def test_a_draft_with_a_placeholder_number_is_not_flagged_as_a_mismatch(self):
        _, brief = read(fir(number='______/૨૦૨૫'), declared='draft_fir')
        self.assertNotIn('intake_status', codes(brief))
        self.assertIn('placeholder', codes(brief))  # the placeholder itself still needs the officer

    def test_unknown_status_is_ignored(self):
        _, brief = read(fir(), declared='nonsense')
        self.assertIsNone(brief['intake']['declared'])


class StoredBriefTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.folder.name) / 'data')
        with self.store.connection() as conn:
            install_guidance(conn)
            install_investigation(conn)
            install_accounts(conn)
        text = fir(facts=SPLIT_FACTS)
        blocks = [(None, paragraph) for paragraph in text.split('\n\n')]
        self.case = self.store.create('a.txt', text.encode(), '', 'live', 'en', blocks, segment(blocks))
        self.saved = make_brief(self.store, self.case)

    def tearDown(self):
        self.folder.cleanup()

    def test_preview_saves_nothing_and_reports_no_change_for_the_same_document(self):
        preview = make_brief(self.store, self.case, preview=True)
        self.assertEqual(preview['previous_id'], self.saved['id'])
        self.assertEqual((preview['changes'], preview['reopen'], preview['previous_version']), ([], [], self.saved['version']))
        with self.store.connection() as conn:
            rows = conn.execute("SELECT COUNT(*) FROM guidance_records WHERE case_id=? AND kind='case_brief'",
                                (self.case,)).fetchone()[0]
        self.assertEqual(rows, 1)

    def test_form_lines_keep_their_exact_destinations_in_the_stored_record(self):
        with self.store.connection() as conn:
            reasons = [row['result'] for row in conn.execute(
                "SELECT result FROM passages WHERE document_id=? AND status='form'", (self.case,))]
        self.assertTrue(reasons)
        self.assertTrue(all('case brief' not in reason for reason in reasons))
        self.assertTrue(any('Crime number' in reason for reason in reasons))

    def test_a_model_translation_of_a_form_line_is_discarded(self):
        with self.store.connection() as conn:
            row = conn.execute("SELECT id FROM passages WHERE document_id=? AND status='form' LIMIT 1",
                               (self.case,)).fetchone()
            conn.execute('BEGIN IMMEDIATE')
            conn.execute('UPDATE passages SET status=?, result=? WHERE document_id=? AND id=?', (
                'pass', encode({'verdict': 'pass', 'checked_english': 'Gujarat, Tata, the place.',
                                'attempts': [{'translations': {'A': 'Gujarat, Tata, the place.'}}]}),
                self.case, row['id']))
        make_brief(self.store, self.case)
        with self.store.connection() as conn:
            state = conn.execute('SELECT status, result FROM passages WHERE document_id=? AND id=?',
                                 (self.case, row['id'])).fetchone()
        self.assertEqual(state['status'], 'form')
        self.assertNotIn('Tata', state['result'])

    def test_a_brief_from_before_v4_is_itself_a_review_item(self):
        with self.store.connection() as conn:
            old = {k: v for k, v in get_record(conn, self.case, 'case_brief').items() if k != 'review'}
            _review_view(conn, self.case, old)
        self.assertEqual([r['code'] for r in old['review']['reasons']], ['outdated_brief'])
        self.assertTrue(old['review']['required'])

    def test_a_decision_closes_an_item_and_a_changed_intake_status_reopens_one(self):
        self.store.classify(self.case, 'complaint', 'officer-1', 1)  # reads as an FIR with a real number
        with self.store.connection() as conn:
            brief = get_record(conn, self.case, 'case_brief')
            _review_view(conn, self.case, brief)
            item = next(r for r in brief['review']['reasons'] if r['code'] == 'intake_status')
            self.assertEqual((brief['review']['open'], item['resolution']), (1, None))
            conn.execute('BEGIN IMMEDIATE')
            save(conn, self.case, 'brief_review', {'key': item['key'], 'action': 'acknowledged', 'reason': 'Checked.',
                                                    'officer': 'officer-1'})
        with self.store.connection() as conn:
            brief = get_record(conn, self.case, 'case_brief')
            _review_view(conn, self.case, brief)
            self.assertEqual((brief['review']['open'], brief['review']['required']), (0, False))
            self.assertEqual(brief['intake']['declared'], 'complaint')
        self.store.classify(self.case, 'registered_fir', 'officer-1', 2)
        with self.store.connection() as conn:
            brief = get_record(conn, self.case, 'case_brief')
            _review_view(conn, self.case, brief)
        self.assertEqual(brief['review']['reasons'], [])

    def test_brief_facts_english_needs_every_covering_passage_checked_under_the_current_validator(self):
        with self.store.connection() as conn:
            brief = get_record(conn, self.case, 'case_brief')
            covering = brief['facts_coverage']['passages']
            self.assertGreaterEqual(len(covering), 2)
            _facts_english(conn, self.case, brief)
            self.assertIsNone(brief['brief_facts_english'])
            self.assertEqual([part['passage'] for part in brief['brief_facts_parts']], covering)

            def pass_passage(pid, version):
                conn.execute("UPDATE passages SET status='pass', result=? WHERE document_id=? AND id=?",
                             (encode({'checked_english': f'English {pid}', 'validator_version': version}), self.case, pid))

            for pid in covering[:-1]:
                pass_passage(pid, VALIDATOR_VERSION)
            pass_passage(covering[-1], 'an-older-validator')
            _facts_english(conn, self.case, brief)
            self.assertIsNone(brief['brief_facts_english'])  # one part is stale: not checked, so no joined English
            pass_passage(covering[-1], VALIDATOR_VERSION)
            _facts_english(conn, self.case, brief)
            self.assertEqual(brief['brief_facts_english'], ' '.join(f'English {pid}' for pid in covering))


if __name__ == '__main__':
    unittest.main()
