"""Fixes found by using the v6 app on the fictional demo cases. All inputs are fictional."""

import json
import unittest
from pathlib import Path

from spandan import brief as B
from spandan import checklist as K

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / 'demo' / '7_v2_brief'


def tables():
    out = {}
    for name in ('law/schedule.jsonl', 'law/provisions.jsonl', 'law/elements.jsonl'):
        out[name] = [json.loads(line) for line in (ROOT / 'kb' / name).read_text(encoding='utf-8').splitlines() if line]
    return out


LETTER = ('Subject: Complaint about the snatching of my mobile phone and injury. On 12 October 2026 two men came on a '
          'scooter on Lakeview Road. The man at the back pulled my phone and pushed me. My elbow was scraped and '
          'bleeding. I could not see the rider\'s face.')


def situation(text, answers=None):
    docs = [{'id': 'c', 'kind': 'complaint', 'text': text}]
    return K.evaluate(docs, {}, [], tables(), answers=answers)['situation']


class EnglishPhraseTests(unittest.TestCase):
    def test_words_inside_other_words_do_not_count(self):
        sit = situation(LETTER)
        self.assertIsNot(sit['group_offence']['value'], True)  # "mob" inside "mobile"
        self.assertIsNot(sit['victim_female']['value'], True)  # "rape" inside "scraped"
        self.assertTrue(sit['victim_injured']['value'])

    def test_the_words_themselves_still_count(self):
        self.assertTrue(situation('A mob of twenty people gathered on the road and threw stones.')['group_offence']['value'])


class AccusedTests(unittest.TestCase):
    def test_no_named_accused_means_an_offender_is_still_unidentified(self):
        sit = situation(LETTER, answers={'accused_named': False})
        self.assertIs(sit['accused_unknown']['value'], True)
        self.assertEqual(sit['accused_unknown']['source'], 'officer')

    def test_an_officer_answer_about_the_unknown_offender_is_kept(self):
        sit = situation(LETTER, answers={'accused_named': False, 'accused_unknown': False})
        self.assertIs(sit['accused_unknown']['value'], False)


class BriefTests(unittest.TestCase):
    def test_header_lines_fully_read_by_the_brief_skip_the_models(self):
        for name in ('fir_A_motorcycle_theft.txt', 'fir_B_drunk_driving.txt'):
            text = (DEMO / name).read_text(encoding='utf-8')
            fields = B.extract_fields(text, 'fir.txt')
            pos, left = 0, []
            for part in [p for p in text.split('\n\n') if p.strip()]:
                start = text.index(part, pos)
                pos = start + len(part)
                facts = fields.get('brief_facts') or {}
                if pos <= fields['header_end'] and not (facts and start < facts['end'] and pos > facts['start']):
                    if B.residual(part, fields, start, pos):
                        left.append(part[:20])
            self.assertEqual(left, [], name)

    def test_a_special_law_section_is_named_by_its_heading(self):
        [row] = B.resolve_sections([{'act': 'GPA', 'section': '66', 'label': 'GPA 66(1)(b)'}], tables())
        self.assertFalse(row['offence'].startswith('Section 66'))
        self.assertIn('Penalty', row['offence'])


class EvidenceTests(unittest.TestCase):
    def test_an_independent_cross_language_check_is_not_reset_by_the_second_pass(self):
        from spandan.evidence import verify_source_facts
        unit = {'id': 'H1', 'exact': False, 'source': 'આરોપી પકડાઇ ગયેલ', 'english': 'The accused was caught.'}
        passed = {'passage_id': 'H1', 'quote': 'The accused was caught', 'value': 'The accused was caught', 'problems': [],
                  'verification': {'method': 'model_b', 'independent': True, 'source_verified': True}}
        unchecked = {'passage_id': 'H1', 'quote': 'The accused was caught', 'value': 'The accused was caught',
                     'problems': [], 'verification': None}
        verify_source_facts([passed, unchecked], {'H1': unit})
        self.assertTrue(passed['verification']['source_verified'])
        self.assertFalse(unchecked['verification']['source_verified'])


class OccurrenceTests(unittest.TestCase):
    def test_a_whole_day_timeline_does_not_replace_the_forms_offence_time(self):
        from spandan.component3 import occurrence_interval
        day = {'events': [{'claim_id': 'c1', 'polarity': 'affirmed',
                           'time': {'start': '2025-01-19T00:00:00+05:30', 'end': '2025-01-19T23:59:59+05:30'}}]}
        brief = {'fields': {'occurred': {'value': {'dates': ['2025-01-18'], 'times': ['23:15']}, 'quote': 'q'}}}
        gate = {'offence_date': '2025-01-18'}
        self.assertEqual(occurrence_interval(day, {'c1'}, gate, brief)['start'], '2025-01-18 23:15')
        precise = {'events': [{'claim_id': 'c1', 'polarity': 'affirmed',
                               'time': {'start': '2025-01-18T23:10:00+05:30', 'end': '2025-01-18T23:20:00+05:30'}}]}
        self.assertEqual(occurrence_interval(precise, {'c1'}, gate, brief)['basis'], 'checked_timeline')


class CoverageTests(unittest.TestCase):
    def test_a_brief_facts_label_needs_no_statement(self):
        from types import SimpleNamespace
        from spandan.validation import _coverage
        english = 'Summary: The accused drove a motorcycle while drunk.'
        statement = SimpleNamespace(evidence='The accused drove a motorcycle while drunk', act='drove', polarity='affirmed')
        self.assertEqual(_coverage(english, SimpleNamespace(statements=[statement])), (True, []))
        bare = 'He said Summary was wrong. The accused drove a motorcycle while drunk.'
        self.assertFalse(_coverage(bare, SimpleNamespace(statements=[statement]))[0])


if __name__ == '__main__':
    unittest.main()
