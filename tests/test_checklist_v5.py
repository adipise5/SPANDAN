"""v5 investigation checklist: the rule file, the legal logic, three-valued questions, and dynamic updates.

All inputs are fictional (the demo FIRs and short made-up passages)."""

import json
import tempfile
import unittest
from pathlib import Path

import regex

from spandan import checklist as K
from spandan.brief import build_brief, extract_fields
from spandan.brief_api import case_checklist, make_brief
from spandan.component3_api import get_record, save
from spandan.component3_api import install as install_guidance
from spandan.investigation import install as install_investigation
from spandan.store import Store

ROOT = Path(__file__).resolve().parents[1]
THEFT = (ROOT / 'demo' / '7_v2_brief' / 'fir_A_motorcycle_theft.txt').read_text(encoding='utf-8')
DRUNK = (ROOT / 'demo' / '7_v2_brief' / 'fir_B_drunk_driving.txt').read_text(encoding='utf-8')


def kb():
    tables = {}
    for name in ('law/schedule.jsonl', 'law/provisions.jsonl', 'law/elements.jsonl'):
        tables[name] = [json.loads(line) for line in (ROOT / 'kb' / name).read_text(encoding='utf-8').splitlines() if line]
    return tables


TABLES = kb()


def run(text, *more, answers=None, decisions=None, filename='fir.txt'):
    fields = extract_fields(text, filename)
    cited, _ = K.all_sections(fields, text)
    docs = [{'id': 'fir', 'name': filename, 'kind': 'complaint', 'text': text}]
    docs += [{'id': f's{i}', 'name': f'statement {i}', 'kind': 'statement', 'text': t} for i, t in enumerate(more)]
    return K.evaluate(docs, fields, cited, TABLES, answers=answers, decisions=decisions)


def status(result):
    return {i['id']: i['status'] for i in result['items']}


class RuleFileTests(unittest.TestCase):
    def test_every_rule_is_well_formed_and_cites_existing_provisions(self):
        rules = K.rules()
        provisions = {row['id'] for row in TABLES['law/provisions.jsonl']}
        ids = [item['id'] for item in rules['items']]
        self.assertEqual(len(ids), len(set(ids)))
        for item in rules['items']:
            self.assertIn(item['level'], K.LEVEL_WEIGHT)
            self.assertIn(item['urgency'], K.URGENCY_ORDER)
            self.assertTrue(item['when'] is True or item['when'] in K.CONDITIONS, item['id'])
            self.assertTrue(item['basis'], item['id'])
            for basis in item['basis']:
                if 'kb' in basis:
                    self.assertIn(basis['kb'], provisions, f"{item['id']} cites {basis['kb']}")
            for pattern in item['done']:
                regex.compile(pattern)


class PunishmentTests(unittest.TestCase):
    def profile(self, *labels):
        sections = [{'act': l.split()[0], 'section': regex.match(r'\d+', l.split()[1])[0], 'label': l} for l in labels]
        return K.offence_profile(sections, TABLES)

    def test_subsection_punishment_is_read_from_the_gazette_text(self):
        self.assertEqual(self.profile('BNS 303(2)')['max_years'], 5)  # three years; five on a repeat conviction
        self.assertEqual(self.profile('BNS 106(2)')['max_years'], 10)
        self.assertEqual(self.profile('BNS 118(1)')['max_years'], 3)
        self.assertGreaterEqual(self.profile('BNS 311')['max_years'], 7)  # 'not less than seven years'
        self.assertEqual(self.profile('BNS 308(5)')['max_years'], 10)  # the section-level schedule says 7
        # The description names other punishments ('a threat to cause an offence punishable with ... imprisonment for
        # life'); only the 'shall be punished with' clause counts.
        self.assertEqual(self.profile('BNS 351(3)')['max_years'], 7)
        self.assertGreater(self.profile('BNS 331(7)')['max_years'], 7)  # life

    def test_special_laws_count_as_below_seven_years(self):
        profile = self.profile('MVA 185', 'GPA 66(1)(b)')
        self.assertIsNone(profile['max_years'])
        self.assertTrue(profile['all_below_7'])


class LegalLogicTests(unittest.TestCase):
    def test_theft_by_unknown_accused(self):
        result = run(THEFT)
        steps = status(result)
        for step in ('TRACE_UNKNOWN', 'STOLEN_VEHICLE', 'CCTV', 'VISIT_SCENE', 'OWNERSHIP_PROOF', 'STATEMENTS'):
            self.assertEqual(steps.get(step), 'open', step)
        self.assertNotIn('ARREST_SAFEGUARDS', steps)
        self.assertNotIn('FORENSIC_176_3', steps)  # BNS 303(2): three years
        self.assertTrue(result['situation']['vehicle_stolen']['value'])

    def test_drunk_driving_needs_a_breath_or_blood_test_not_only_a_smell_panchnama(self):
        result = run(DRUNK)
        steps = status(result)
        self.assertEqual(steps.get('BREATH_BLOOD'), 'open')
        self.assertIn('LICENCE_RC', steps)
        self.assertIn('NOTICE_35_3', steps)

    def test_named_accused_and_a_minor_offence_get_a_notice_not_an_arrest(self):
        text = THEFT.replace('આરોપી:- અજાણ્યો ચોર ઇસમ', 'આરોપી:- મહેશભાઇ રમણભાઇ ઠાકોર ઉ.વ.૩૦ રહે રામપુર')
        text = text.replace('અજાણ્યા આરોપીએ', 'આરોપીએ').replace('અજાણ્યો માણસ', 'માણસ').replace('અજાણ્યા ચોર ઇસમ', 'આરોપી')
        steps = status(run(text))
        self.assertEqual(steps.get('NOTICE_35_3'), 'open')
        self.assertNotIn('ARREST_SAFEGUARDS', steps)

    def test_sections_found_only_in_a_closing_index_are_used(self):
        text = ('ફરીયાદી:- રમેશભાઇ પટેલ\n\nઅજાણ્યા કાર ચાલકે કાર પુરઝડપે ચલાવી અકસ્માત કરી સારવાર દરમ્યાન મોત નીપજાવી કાર લઈ નાસી જઈ ગુનો કર્યા બાબત.\n\n'
                'સુચિપત્ર બી.એન.એસ.કલમ-૨૮૧, ૧૦૬(૧) તથા એમ.વી.એક્ટ ક.૧૭૭, ૧૮૪, ૧૩૪(બી) મુજબ')
        fields = extract_fields(text, 'x.txt')
        cited, origin = K.all_sections({**fields, 'sections': []}, text)
        self.assertEqual(origin, 'document')
        steps = status(K.evaluate([{'id': 'fir', 'kind': 'complaint', 'text': text}], fields, cited, TABLES))
        for step in ('INQUEST_PM', 'HIT_RUN', 'ACCIDENT_REPORT', 'VEHICLE_INSPECTION'):
            self.assertIn(step, steps)


class QuestionTests(unittest.TestCase):
    def test_an_unknown_fact_becomes_a_ranked_question_and_an_answer_settles_it(self):
        text = ('ફરીયાદી:- રમેશભાઇ પટેલ\n\nઆરોપી:- અજાણ્યો ઇસમ\n\n'
                'બી.એન.એસ. કલમ ૧૩૭(૨) મુજબ. મારી દીકરીને કાયદેસરના વાલીપણામાંથી લઇ ગયેલ છે.')
        self.assertTrue(run(text)['situation']['victim_minor']['value'])  # kidnapping from guardianship: a child
        no_age = ('ફરીયાદી:- રમેશભાઇ પટેલ\n\nઆરોપી:- અજાણ્યો ઇસમ\n\nમારી બહેન ગુમ થયેલ છે અને કોઇ ભાળ મળેલ નથી.')
        result = run(no_age)
        self.assertIsNone(result['situation']['victim_minor']['value'])
        asked = [q['feature'] for q in result['questions']]
        self.assertIn('victim_minor', asked)
        self.assertEqual(status(result)['MISSING_CHILD'], 'possible')
        answered = run(no_age, answers={'victim_minor': True})
        self.assertEqual(status(answered)['MISSING_CHILD'], 'open')
        self.assertEqual(answered['situation']['victim_minor']['source'], 'officer')
        self.assertNotIn('MISSING_CHILD', status(run(no_age, answers={'victim_minor': False})))


class DynamicTests(unittest.TestCase):
    def test_a_later_statement_marks_steps_done_and_adds_new_ones(self):
        before = status(run(THEFT))
        self.assertNotIn('INJURY_CERT', before)
        statement = ('આરોપી પકડાઇ ગયેલ છે અને તેનો અરેસ્ટ મેમો બનાવેલ છે. સાહેદને માથાના ભાગે ઇજા થયેલ છે. '
                     'બસ સ્ટેન્ડ પાસેના સી.સી.ટી.વી ફુટેજ કબ્જે કરેલ છે.')
        after = status(run(THEFT, statement))
        self.assertEqual(after['CCTV'], 'done')
        self.assertEqual(after['ARREST_SAFEGUARDS'], 'done')
        self.assertIn('INJURY_CERT', after)

    def test_negated_words_do_not_mark_a_step_done(self):
        statement = 'સી.સી.ટી.વી ફુટેજ કબ્જે કરવાના બાકી છે.'
        self.assertEqual(status(run(THEFT, statement))['CCTV'], 'open')

    def test_officer_decisions_override(self):
        steps = status(run(THEFT, decisions={'CCTV': {'status': 'not_applicable', 'note': 'No cameras on this road'}}))
        self.assertEqual(steps['CCTV'], 'officer_not_applicable')


class AppTests(unittest.TestCase):
    def test_brief_carries_the_checklist_and_the_case_view_recomputes_it(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / 'db.sqlite3')
            with store.connection() as conn:
                install_guidance(conn)
                install_investigation(conn)
            from spandan.intake import segment
            blocks = [(None, THEFT)]
            passages = segment(blocks)
            case_id = store.create('fir.txt', THEFT.encode(), 'CASE-1', 'auto', 'en', blocks, passages)
            make_brief(store, case_id, lambda: TABLES)
            with store.connection() as conn:
                brief = get_record(conn, case_id, 'case_brief')
                self.assertTrue(brief['investigation']['items'])
                self.assertIsNotNone(brief['offence_profile'])
                save(conn, case_id, 'checklist_item', {'item_id': 'CCTV', 'status': 'done',
                                                        'note': 'Footage from two shops seized', 'officer': 'IO-1'})
                result = case_checklist(conn, case_id, brief)
            self.assertEqual({i['id']: i['status'] for i in result['items']}['CCTV'], 'officer_done')


if __name__ == '__main__':
    unittest.main()
