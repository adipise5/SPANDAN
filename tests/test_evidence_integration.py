"""Synthetic tests for the evidence API, source verification and accepted-facts adapter."""

import tempfile
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from spandan.app import create_app
from spandan.component3_api import evidence_facts
from spandan.evidence import export_kind, verify_source_facts
from spandan.intake import segment
from spandan.store import Store, encode
from spandan.validation import protective_checks
from test_claims import WorkflowModels


class EvidenceModels(WorkflowModels):
    def chat(self, model, role, instruction, data, schema, trace, inventory, budget):
        if role == 'Evidence extraction':
            passage = data['passages'][0]
            text = passage['text']
            return schema.model_validate({'facts': [{'passage': passage['id'], 'quote': text, 'kind': 'event',
                                                     'value': text, 'role': None, 'subject': None, 'actor': 'I',
                                                     'act': 'see', 'target': 'a red car', 'certainty': 'stated'}]})
        if role == 'Evidence verification':
            return schema.model_validate({'verdicts': [{'id': item['id'], 'supported': True, 'value_exact': True,
                                                        'role_correct': True, 'reason': 'ok'} for item in data['facts']]})
        return super().chat(model, role, instruction, data, schema, trace, inventory, budget)


class SourceVerificationTests(unittest.TestCase):
    def test_vehicle_mismatch_is_caught(self):
        source = 'The registration is GJ01ZZ0042.'
        bad = 'The registration is GJ01AZ0042.'
        failed = {item['name'] for item in protective_checks(source, bad) if not item['ok']}
        self.assertIn('Vehicle registrations', failed)

    def test_verify_source_facts_blocks_bad_plate(self):
        quote = 'GJ01ZZ0042'
        units = {'H01': {'id': 'H01', 'exact': False, 'source': quote}}
        facts = [{'passage_id': 'H01', 'quote': quote, 'value': 'GJ01AZ0042', 'problems': [], 'status': None,
                  'verification': {}}]
        verify_source_facts(facts, units)
        self.assertIn('source_verification_failed', facts[0]['problems'])
        self.assertFalse(facts[0]['verification']['source_verified'])


class EvidenceApiTests(unittest.TestCase):
    def test_legacy_mismatch_is_neither_checked_nor_exportable(self):
        with tempfile.TemporaryDirectory() as folder, TestClient(create_app(folder, EvidenceModels)) as client:
            source = 'The registration is GJ01ZZ0042.'
            blocks = [(None, source)]
            store = client.app.state.store
            case_id = store.create('historical.txt', source.encode(), '', 'live', 'en', blocks, segment(blocks))
            result = {'verdict': 'pass', 'validator_version': 'typed-validator-v2',
                      'checked_english': 'The registration is GJ01AZ0042.',
                      'evidence': {'source_hash': 'fixture'},
                      'attempts': [{'verdict': 'pass', 'checks': [
                          {'layer': layer, 'ok': True} for layer in ('L0', 'L1', 'L2', 'L3')]}]}
            with store.connection() as conn:
                conn.execute("UPDATE passages SET status='pass', result=? WHERE document_id=?", (encode(result), case_id))
            base = f'/api/cases/{case_id}'
            self.assertEqual(client.get(base).json()['passages'][0]['status'], 'needs_recheck')
            self.assertEqual(client.get(base + '/handoff').json()['passages'], [])
            self.assertEqual(client.get(base + '/handoff?finalize=true').status_code, 409)
            self.assertEqual(client.post(base + '/passages/H01/include').status_code, 202)
            self.assertEqual(client.get(base).json()['passages'][0]['revision'], 2)

    def test_router_and_correction_revision(self):
        with tempfile.TemporaryDirectory() as folder, TestClient(create_app(folder, EvidenceModels)) as client:
            case_id = client.post('/api/cases', files={'file': ('en.txt', b'I saw a red car.')},
                                  data={'document_status': 'complaint'}).json()['id']
            url = f'/api/cases/{case_id}/evidence'
            for _ in range(400):
                view = client.get(url).json()
                if view['facts']:
                    break
                time.sleep(.025)

            self.assertTrue(view['facts'], view['issues'])
            fact = view['facts'][0]
            reply = client.post(f'/api/cases/{case_id}/evidence/facts/{fact["id"]}/corrections', json={
                'revision': view['revision'], 'version': fact['version'], 'officer': 'tester', 'action': 'correct',
                'reason': 'Match the brief', 'value': fact['value'] + ' (checked)',
            })
            self.assertEqual(reply.status_code, 201)
            self.assertGreater(reply.json()['revision'], view['revision'])
            stale = client.post(f'/api/cases/{case_id}/evidence/facts/{fact["id"]}/corrections', json={
                'revision': view['revision'], 'version': fact['version'], 'officer': 'tester', 'action': 'confirm',
                'reason': 'Too late',
            })
            self.assertEqual(stale.status_code, 409)


class AcceptedFactsAdapterTests(unittest.TestCase):
    def test_export_kind_maps_identifiers(self):
        self.assertEqual(export_kind({'kind': 'identifier', 'attributes': {'subtype': 'vehicle_registration'}}),
                         'vehicle')

    def test_confirmed_fact_becomes_accepted(self):
        fact = {'kind': 'event', 'value': 'I saw a red car.', 'source': 'I saw a red car.',
                'document_id': 'd1', 'passage_id': 'H01', 'status': 'confirmed',
                'verification': {'source_verified': True, 'problems': []}}
        from spandan.evidence import _trusted_for_acceptance
        self.assertTrue(_trusted_for_acceptance(fact))

    def test_unverified_machine_fact_is_not_accepted(self):
        fact = {'status': 'verified', 'verification': {'source_verified': False, 'problems': ['source_verification_failed']}}
        from spandan.evidence import _trusted_for_acceptance
        self.assertFalse(_trusted_for_acceptance(fact))

    @patch('spandan.evidence.ENABLED', False)
    def test_evidence_facts_disabled_returns_none(self):
        with tempfile.TemporaryDirectory() as folder:
            with Store(folder).connection() as conn:
                self.assertIsNone(evidence_facts(conn, 'missing'))
