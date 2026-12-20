"""v7.6: counter-argument check on possible sections, the FIR draft verifier, and automatic section analysis."""
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from spandan.app import create_app
from spandan.component3 import counter_check, verify_draft
from spandan.component3_api import AUTO_OFFICER, auto_analysis_request
from spandan.kb.io import load_table, write_table
from spandan.kb.pipeline import build_kb
from spandan.models import ModelError, Response  # noqa: F401
from test_component3 import GuidanceModels
from test_kb import KBTestCase

CLAIMS = {'c1': {'id': 'c1', 'quote': 'He snatched my phone.', 'polarity': 'affirmed'},
          'c2': {'id': 'c2', 'quote': 'He did not take anything, my phone was still with me.', 'polarity': 'affirmed'}}


def finding():
    return {'provision': {'id': 'P1', 'title': 'Snatching'}, 'outcome': 'possible', 'reason': 'ok', 'questions': [],
            'elements': [{'rule': {'id': 'E1', 'element': 'Movable property was taken'}, 'status': 'reported'}]}


class Scripted:
    a, b = 'first', 'second'

    def __init__(self, objection, contradiction=0.95, fail=False):
        self.objection, self.contradiction, self.fail = objection, contradiction, fail

    def inventory(self):
        return {self.a: 'x', self.b: 'y'}

    def chat(self, model, role, instruction, data, schema, trace, inventory, budget):
        if self.fail:
            raise ModelError('down')
        return schema.model_validate({'items': [self.objection]})

    def entailment(self, pairs):
        return [{'entailment': 0.01, 'contradiction': self.contradiction, 'neutral': 0.04} for _ in pairs]


class CounterArgumentTests(unittest.TestCase):
    objection = {'id': 'E1', 'objection': 'contradicted', 'claim_id': 'c2', 'quote': 'He did not take anything',
                 'reason': 'denial'}

    def run_check(self, models):
        findings = [finding()]
        summary = counter_check(findings, CLAIMS, models, [])
        return findings[0], summary

    def test_verified_objection_turns_the_section_into_a_question(self):
        f, summary = self.run_check(Scripted(self.objection))
        self.assertEqual(f['outcome'], 'question_to_resolve')
        self.assertEqual(summary['objections'], 1)
        self.assertIn('He did not take anything', f['reason'])

    def test_quote_not_in_the_claim_is_not_counted(self):
        f, summary = self.run_check(Scripted({**self.objection, 'quote': 'He never came'}))
        self.assertEqual(f['outcome'], 'possible')
        self.assertEqual(summary['unverified'], 1)

    def test_weak_nli_is_not_counted(self):
        f, _ = self.run_check(Scripted(self.objection, contradiction=0.3))
        self.assertEqual(f['outcome'], 'possible')

    def test_model_failure_is_recorded_and_changes_nothing(self):
        f, _ = self.run_check(Scripted(self.objection, fail=True))
        self.assertEqual(f['outcome'], 'possible')
        self.assertEqual(f['counter']['status'], 'unavailable')


class DraftVerifierTests(unittest.TestCase):
    graph = {'claims': [{'id': 'c1', 'quote': 'Two men took my phone at 9 pm.', 'reporter': 'Complainant'}]}

    def test_supported_narrative_passes(self):
        value = {'narrative': [{'text': 'Complainant states: “Two men took my phone at 9 pm.”',
                                'quote': 'Two men took my phone at 9 pm.', 'claim_ids': ['c1']}],
                 'fields': [{'rule': {'id': 'F1'}, 'basis': 'officer', 'value': 'typed', 'claim_ids': []}]}
        result = verify_draft(value, self.graph)
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['officer_supplied'], ['F1'])

    def test_unsupported_quote_or_number_fails(self):
        value = {'narrative': [
            {'text': 'Complainant states: “Three men took my phone.”', 'quote': 'Three men took my phone.',
             'claim_ids': ['c1']},
            {'text': 'Complainant states: “Two men took my phone at 9 pm.” 5000', 'quote': 'Two men took my phone',
             'claim_ids': ['c1']}], 'fields': []}
        result = verify_draft(value, self.graph)
        self.assertFalse(result['ok'])
        self.assertEqual([u['row'] for u in result['unsupported']], [0, 1])
        self.assertEqual(result['unsupported'][1]['numbers'], ['5000'])


class AutoAnalysisTests(KBTestCase):
    def test_no_request_in_pilot_mode_or_without_a_kb(self):
        self.assertIsNone(auto_analysis_request(SimpleNamespace(pilot=object(), kb_dir='x'), 'case'))
        self.assertIsNone(auto_analysis_request(SimpleNamespace(pilot=None, kb_dir=None), 'case'))

    def test_section_analysis_starts_by_itself_once_accounts_are_settled(self):
        with tempfile.TemporaryDirectory() as folder:
            kb = self.make_root(folder)
            self.write_complete_synthetic_kb(kb)
            for path in ('fir/fir_fields.jsonl', 'fir/drafting_rules.jsonl'):
                row = load_table(kb, path)[0].model_dump(mode='json')
                row.update(status='approved', approved_by='Synthetic expert', approved_at='2026-11-01T00:00:00Z')
                write_table(kb, path, [row])
            self.assertTrue(build_kb(kb).ok)
            with TestClient(create_app(Path(folder) / 'data', lambda: GuidanceModels(), kb)) as client:
                base = '/api/cases/' + client.post('/api/cases', files={'file': ('r.txt', b'I saw a red car.')}).json()['id']
                for _ in range(150):
                    graph = client.get(base + '/graph').json()
                    if graph['claims'] and client.get(base + '/evidence').json()['facts']:
                        break
                    time.sleep(.04)
                claim = graph['claims'][0]
                client.post(base + '/graph/decisions', json={'action': 'confirm', 'target': claim['id'],
                            'version': graph['version'], 'officer': 'Tester', 'reason': 'Checked.'})
                for _ in range(200):
                    guidance = client.get(base + '/guidance').json()
                    if guidance.get('analysis'):
                        break
                    time.sleep(.05)
                self.assertEqual(guidance['analysis']['officer'], AUTO_OFFICER)
                self.assertIn('counter_arguments', guidance['analysis'])
                # Without a confirmed offence date the law gate asks the officer; nothing is decided for them.
                self.assertEqual(guidance['analysis']['law_gate']['status'], 'question')


if __name__ == '__main__':
    unittest.main()
