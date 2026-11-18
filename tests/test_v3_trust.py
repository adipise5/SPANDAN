"""v3 increment A: header text the brief does not hold reaches the models, linked cases respect access and point at
their source lines, and the officer's relevance decision is recorded."""

import tempfile
import unittest
from pathlib import Path

from spandan.accounts import install as install_accounts
from spandan.brief import build_brief, residual
from spandan.brief_api import linked_cases, make_brief
from spandan.case_views import english_for
from spandan.component3_api import install as install_guidance
from spandan.intake import segment
from spandan.investigation import install as install_investigation
from spandan.store import Store

HEADER = ('સુચીપત્ર\n\nરામપુર પોલીસ સ્ટેશન ગુ.ર.નં.૧૧૧૯૯૯૯૯૨૫૦૦૦૧/૨૦૨૫ બી.એન.એસ. કલમ ૩૦૩(૨) મુજબ\n\n'
          'ફરીયાદી:- રમેશભાઇ કાન્તીભાઇ પટેલ ઉ.વ.૪૫ ધંધો વેપાર રહે ગામ રામપુર મો.નં. ૯૮૭૬૫૪૩૨૧૦\n\n'
          '{inserted}'
          'આરોપી:- અજાણ્યો ચોર ઇસમ\n\n'
          'ગુ.બ.તા.ટા.જ :-તા.૦૧/૦૧/૨૦૨૫ ના કલાક ૨૧/૩૦ વાગે, મોજે બસ સ્ટેન્ડ પાસે રામપુર પ.કિ.મી.૦૨, રામપુર બીટ\n\n'
          'ગુ.જા.તા.ટા. :- તા.૦૨/૦૧/૨૦૨૫ કલાક ૧૦/૦૦ વાગે\n\n'
          'ત.ક.અ. :- પો.સ.ઇ. સુરેશભાઇ બ.નં.૧૨૩\n\n'
          'ટુંકીવિગત :- આરોપીએ જીજે ૦૧ એસ આર ૧૨૩૪ નંબરનું મો.સા. ચોરી કરી ગુનો કર્યા બાબત.\n\n'
          'મારૂ નામ રમેશભાઇ કાન્તીભાઇ પટેલ છે. મારૂ મો.સા. બસ સ્ટેન્ડ પાસે પાર્ક કરેલ હતુ.\n\n'
          'એટલી મારી ફરીયાદ હકીકત મારા લખાવ્યા મુજબની બરાબર છે.')
# A witness observation typed between two header rows: no field holds it.
WITNESS = 'સાક્ષી મહેશભાઇએ બે માણસોને મો.સા. લઇને ભાગતા જોયેલ હતા.\n\n'


class HeaderResidualTests(unittest.TestCase):
    def brief(self, text):
        passages = segment([(None, text)])
        return passages, build_brief(text, 'fir.docx', passages, {})

    def test_witness_line_inside_the_header_goes_to_the_models(self):
        passages, brief = self.brief(HEADER.format(inserted=WITNESS))
        witness = next(p for p in passages if 'જોયેલ' in p['source'])
        self.assertNotIn(witness['id'], brief['skip'])
        self.assertIn('જોયેલ', residual(witness['source'], brief['fields']))

    def test_plain_header_lines_still_skip_the_models(self):
        passages, brief = self.brief(HEADER.format(inserted=''))
        first = passages[0]['id']
        complainant = next(p['id'] for p in passages if 'ફરીયાદી' in p['source'])
        self.assertIn(first, brief['skip'])
        self.assertIn(complainant, brief['skip'])

    def test_spelled_out_investigating_officer_label(self):
        text = HEADER.format(inserted='').replace('ત.ક.અ. :-', 'તપાસ કરનાર-')
        _, brief = self.brief(text)
        self.assertTrue(brief['fields'].get('investigated_by'))

    def test_vehicle_points_at_its_passage(self):
        passages, brief = self.brief(HEADER.format(inserted=''))
        vehicle = brief['fields']['vehicles'][0]
        self.assertEqual(vehicle['value'], 'GJ01SR1234')
        holder = next(p for p in passages if p['id'] == vehicle['passage'])
        self.assertIn('૧૨૩૪', holder['source'])


class LinkedCaseTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.folder.name) / 'data')
        with self.store.connection() as conn:
            install_guidance(conn)
            install_investigation(conn)
            install_accounts(conn)
        self.ids = []
        for name in ('a.txt', 'b.txt', 'c.txt'):
            text = HEADER.format(inserted='')
            blocks = [(None, text)]
            case = self.store.create(name, text.encode(), '', 'live', 'en', blocks, segment(blocks))
            make_brief(self.store, case)
            self.ids.append(case)
        with self.store.connection() as conn:
            for case in self.ids[:2]:  # the viewer may open A and B, not C
                conn.execute('INSERT INTO case_access VALUES (?, ?, ?)', (case, 'viewer', 'member'))

    def tearDown(self):
        self.folder.cleanup()

    def links(self, principal):
        from spandan.component3_api import get_record
        with self.store.connection() as conn:
            return linked_cases(conn, self.ids[0], get_record(conn, self.ids[0], 'case_brief'), principal)

    def test_unrestricted_workspace_sees_every_match_with_both_source_lines(self):
        found = self.links(None)
        self.assertEqual({link['case_id'] for link in found}, set(self.ids[1:]))
        vehicle = next(s for s in found[0]['shared'] if s['kind'] == 'vehicle')
        self.assertTrue(vehicle['here'] and vehicle['there'])
        self.assertEqual(vehicle['match'], 'exact normalised identifier')

    def test_restricted_case_is_neither_listed_nor_described(self):
        found = self.links({'id': 'viewer', 'role': 'approver', 'station': None})
        self.assertEqual([link['case_id'] for link in found], [self.ids[1]])


class EnglishStatusTests(unittest.TestCase):
    def test_only_passed_passages_count_as_checked(self):
        from spandan.validation import VALIDATOR_VERSION
        self.assertEqual(english_for('pass', {'checked_english': 'He ran.', 'validator_version': VALIDATOR_VERSION}),
                         ('He ran.', 'checked'))
        self.assertEqual(english_for('pass', {'checked_english': 'He ran.'}), ('He ran.', 'draft'))
        self.assertEqual(english_for('clarify', {'attempts': [{'translations': {'A': 'Draft.'}}]}), ('Draft.', 'draft'))
        self.assertEqual(english_for('queued', None), (None, 'waiting'))
        self.assertEqual(english_for('form', {'reason': 'Form header'}), (None, 'form'))


class OfficerAddedClaimTests(unittest.TestCase):
    """v3: an intake statement the models did not cover can become a checked claim on the officer's word, quoting
    the statement exactly, so a missed sentence no longer blocks the impact check for good."""

    def setUp(self):
        from spandan.evaluate_claims import DEFAULT_CORPUS, fixture_graph, fixture_inputs, load_corpus
        from test_claims import make_gold_runs
        case = next(c for c in load_corpus(DEFAULT_CORPUS) if c['family'] == 'negation')
        documents = fixture_inputs(case)
        runs = make_gold_runs(case, documents)
        self.gold = runs[0]['claims'][0]
        runs[0] = {**runs[0], 'claims': [], 'escalations': [{'id': 'missing-frame-0', 'name': 'Frame coverage',
                                                               'detail': 'An intake statement has no verified claim.',
                                                               'frame_index': 0}]}
        self.graph = fixture_graph(case, documents, runs)
        self.issue = next(i for i in self.graph['issues'] if i['name'] == 'Frame coverage')

    def decision(self, **detail):
        return {'id': 'audit-add', 'target': self.issue['id'], 'action': 'add', 'officer': 'Test',
                'reason': 'The models missed this sentence.', **detail}

    def test_added_claim_quotes_the_statement_and_clears_the_issue(self):
        from spandan.claim_graph import build, validate_decision
        decision = self.decision(value=self.gold['act'], also={'actor': self.gold['actor'] or '',
                                                               'polarity': self.gold['polarity']})
        validate_decision(self.graph, self.issue['id'], decision)
        revised = build({**self.graph, 'decisions': [decision]})
        added = [c for c in revised['claims'] if c.get('added_for') == self.issue['id']]
        self.assertEqual(len(added), 1)
        self.assertEqual(added[0]['status'], 'officer_confirmed')
        self.assertEqual(added[0]['quote'], self.issue['frame_evidence'])
        self.assertTrue(added[0]['handoff'])
        self.assertFalse(any(i['id'] == self.issue['id'] for i in revised['issues']))

    def test_withdrawn_addition_brings_the_issue_back(self):
        from spandan.claim_graph import _id, build, validate_decision
        add = self.decision(value=self.gold['act'], also={'actor': self.gold['actor'] or '', 'polarity': self.gold['polarity']},
                            recorded_at='2026-01-01T00:00:00')
        graph = build({**self.graph, 'decisions': [add]})
        added = next(c for c in graph['claims'] if c.get('added_for'))
        with self.assertRaisesRegex(ValueError, 'withdraw'):
            validate_decision(graph, added['id'], {'action': 'correct', 'field': 'act', 'value': 'x'})
        withdraw = {'id': 'w', 'target': _id('officer_added', self.issue['id']), 'action': 'unresolved', 'officer': 'T',
                    'reason': 'Added by mistake.', 'recorded_at': '2026-01-02T00:00:00'}
        validate_decision(graph, added['id'], dict(withdraw))
        again = build({**self.graph, 'decisions': [add, withdraw]})
        self.assertFalse(any(c.get('added_for') for c in again['claims']))
        self.assertTrue(any(i['id'] == self.issue['id'] for i in again['issues']))

    def test_stored_addition_refused_today_never_breaks_the_graph(self):
        from spandan.claim_graph import build
        graph = build({**self.graph, 'decisions': [self.decision(value='murdered')]})
        issue = next(i for i in graph['issues'] if i['id'] == self.issue['id'])
        self.assertIn('words from the quote', issue['added_error'])

    def test_act_must_use_the_quote_words(self):
        from spandan.claim_graph import validate_decision
        with self.assertRaisesRegex(ValueError, 'words from the quote'):
            validate_decision(self.graph, self.issue['id'], self.decision(value='murdered'))

    def test_detail_not_in_the_words_is_refused(self):
        from spandan.claim_graph import validate_decision
        with self.assertRaisesRegex(ValueError, 'Not in the quote'):
            validate_decision(self.graph, self.issue['id'], self.decision(value='took', also={'actor': 'Somebody Else'}))


class ChosenTranslationTests(unittest.TestCase):
    """v3: picking one of the two model translations keeps the original as the source and sends the chosen English
    to the checker; it no longer replaces the source with English (which skipped the check against the original)."""

    def test_choice_is_rechecked_against_the_unchanged_original(self):
        import json
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / 'data')
            text = 'હું તેને ફરી જોઉં તો ઓળખી શકું છું.'
            blocks = [(None, text)]
            case = store.create('w.txt', text.encode(), '', 'live', 'en', blocks, segment(blocks))
            result = {'verdict': 'clarify', 'slot': 'statement', 'question': 'q', 'reason': 'held',
                      'attempts': [{'number': 1, 'checks': [], 'calls': [], 'frames': {},
                                    'translations': {'A': "I won't recognize him.", 'B': 'I can recognize him again.'}}]}
            with store.connection() as conn:
                conn.execute("UPDATE passages SET status='clarify', result=? WHERE document_id=?", (json.dumps(result), case))
                passage = conn.execute('SELECT id, revision FROM passages WHERE document_id=?', (case,)).fetchone()
            update = store.review(case, passage['id'], {'revision': passage['revision'], 'officer': 'T', 'action': 'choose',
                                                         'version': 'B', 'answer': 'Version 2 matches.',
                                                         'corrected_source': '', 'language': ''})
            self.assertEqual(update['status'], 'review')
            with store.connection() as conn:
                row = conn.execute('SELECT effective_source, result FROM passages WHERE document_id=?', (case,)).fetchone()
            self.assertEqual(row['effective_source'], text)
            attempt = json.loads(row['result'])['attempts'][-1]
            self.assertEqual(attempt['translations'], {'A': 'I can recognize him again.'})
            self.assertEqual(attempt['translation_method'], 'officer_choice')
            self.assertIsInstance(attempt['frames'], dict)  # the checker writes frames by label


if __name__ == '__main__':
    unittest.main()
