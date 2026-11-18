import json
import unittest
from pathlib import Path

from spandan.brief import build_brief, registration_numbers
from spandan.intake import segment
from spandan.evidence import verify_source_facts
from spandan.validation import protective_checks


FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures' / 'officer_review'


class OfficerReviewAcceptance(unittest.TestCase):
    def test_alternate_form_labels_preserve_both_boundaries_and_receipt(self):
        fixture = FIXTURES / 'case_draft_gu.txt'
        source = fixture.read_text(encoding='utf-8')
        key = json.loads((FIXTURES / 'expected.json').read_text(encoding='utf-8'))[fixture.name]
        brief = build_brief(source, fixture.name, segment([(None, source)]), {}, 'draft_fir')
        summary = brief['source_brief']
        window = summary['occurrence_window']
        self.assertEqual(f"{window['start_date']}T{window['start_time']}", key['occurrence_start_local'])
        self.assertEqual(f"{window['end_date']}T{window['end_time']}", key['occurrence_end_local'])
        receipt = window['reported']
        self.assertEqual(f"{receipt['dates'][0]}T{receipt['times'][0]}", key['police_received_local'])
        self.assertTrue(summary['location']['place'] and summary['location']['passage'])

    def test_a_changed_plate_and_invented_name_each_require_review(self):
        source = (FIXTURES / 'case_draft_gu.txt').read_text(encoding='utf-8')
        answer = json.loads((FIXTURES / 'expected.json').read_text(encoding='utf-8'))
        self.assertEqual(registration_numbers(source), {answer['case_draft_gu.txt']['vehicle']})
        bad = "The suspect filed a complaint against [Complainant’s Name]'s mother about scooter GJ01AZ0042."
        failed = {item['name'] for item in protective_checks(source, bad) if not item['ok']}
        self.assertTrue({'Vehicle registrations', 'Placeholder integrity'} <= failed)

    def test_evidence_source_gate_rejects_historical_h07_plate(self):
        fixture = (FIXTURES / 'case_draft_gu.txt').read_text(encoding='utf-8')
        answer = json.loads((FIXTURES / 'expected.json').read_text(encoding='utf-8'))
        plate = answer['case_draft_gu.txt']['vehicle']
        self.assertIn(plate, registration_numbers(fixture))
        original_plate = 'જી.જે.૦૧.ઝેડ.ઝેડ.૦૦૪૨'
        facts = [{'passage_id': 'H07', 'quote': original_plate, 'value': 'GJ01AZ0042', 'problems': [], 'status': None,
                  'verification': {}}]
        units = {'H07': {'id': 'H07', 'exact': False, 'source': fixture}}
        verify_source_facts(facts, units)
        self.assertIn('source_verification_failed', facts[0]['problems'])
