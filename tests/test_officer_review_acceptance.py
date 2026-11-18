import json
import unittest
from pathlib import Path

from spandan.brief import registration_numbers
from spandan.validation import protective_checks


FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures' / 'officer_review'


class OfficerReviewAcceptance(unittest.TestCase):
    def test_a_changed_plate_and_invented_name_each_require_review(self):
        source = (FIXTURES / 'case_draft_gu.txt').read_text(encoding='utf-8')
        answer = json.loads((FIXTURES / 'expected.json').read_text(encoding='utf-8'))
        self.assertEqual(registration_numbers(source), {answer['case_draft_gu.txt']['vehicle']})
        bad = "The suspect filed a complaint against [Complainant’s Name]'s mother about scooter GJ01AZ0042."
        failed = {item['name'] for item in protective_checks(source, bad) if not item['ok']}
        self.assertTrue({'Vehicle registrations', 'Placeholder integrity'} <= failed)
