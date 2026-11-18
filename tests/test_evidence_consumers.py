"""Synthetic tests for report and Q&A consumption of accepted evidence facts."""

import unittest
from unittest.mock import patch

from spandan.chargesheet import draft_evidence_review, scoped_accepted_facts, scoped_passages
from spandan.component3 import accepted_facts
from spandan.quality import ask_evidence, qa_accepted_facts


def registration_state(claim_ids):
    graph = {'claims': [
        {'id': 'c1', 'document_id': 'doc-main', 'passage_id': 'H1', 'handoff': True,
         'status': 'verified', 'quote': 'On the main complaint.'},
        {'id': 'c2', 'document_id': 'doc-other', 'passage_id': 'H2', 'handoff': True,
         'status': 'verified', 'quote': 'On another statement.'},
    ]}
    return {
        'graph': graph,
        'registration': {'id': 'reg-1', 'frozen_draft': {'incident': {'claim_ids': claim_ids}}},
        'updates': [],
        'evidence': [],
        'steps': [],
        'plan': None,
    }


class ScopedAcceptedFactsTests(unittest.TestCase):
    def test_incident_scope_limits_documents(self):
        state = registration_state(['c1'])
        self.assertEqual(scoped_passages(state), {('doc-main', 'H1')})
        facts = [
            {'kind': 'event', 'value': 'In scope', 'source': 'q1', 'document_id': 'doc-main',
             'passage_id': 'H1', 'status': 'accepted'},
            {'kind': 'event', 'value': 'Out of scope', 'source': 'q2', 'document_id': 'doc-other',
             'passage_id': 'H2', 'status': 'accepted'},
        ]
        with patch('spandan.chargesheet.evidence_facts', return_value=facts):
            scoped = scoped_accepted_facts(None, 'case-1', state)
        self.assertEqual([row['value'] for row in scoped], ['In scope'])

    def test_no_incident_keeps_all_accepted(self):
        state = registration_state([])
        state['registration']['frozen_draft'].pop('incident')
        facts = [
            {'kind': 'event', 'value': 'A', 'source': 'q', 'document_id': 'doc-main', 'passage_id': 'H1', 'status': 'accepted'},
            {'kind': 'event', 'value': 'B', 'source': 'q', 'document_id': 'doc-other', 'passage_id': 'H2', 'status': 'accepted'},
        ]
        with patch('spandan.chargesheet.evidence_facts', return_value=facts):
            self.assertEqual(len(scoped_accepted_facts(None, 'case-1', state)), 2)


class DraftEvidenceReviewTests(unittest.TestCase):
    @patch('spandan.chargesheet.EVIDENCE_ENABLED', True)
    def test_only_in_scope_conflicts_block_report_approval(self):
        state = registration_state(['c1'])
        view = {'facts': [
            {'id': 'f1', 'version': 1, 'kind': 'event', 'value': 'Needs check', 'status': 'needs_review',
             'document_id': 'doc-main', 'passage_id': 'H1', 'source': 'quote'},
            {'id': 'f2', 'version': 1, 'kind': 'event', 'value': 'Other doc', 'status': 'conflict',
             'document_id': 'doc-other', 'passage_id': 'H2', 'source': 'quote'},
            {'id': 'f3', 'version': 1, 'kind': 'event', 'value': 'In scope', 'status': 'conflict',
             'document_id': 'doc-main', 'passage_id': 'H1', 'source': 'quote'},
            {'id': 'f4', 'version': 1, 'kind': 'event', 'value': 'Previous reading', 'status': 'stale',
             'document_id': 'doc-main', 'passage_id': 'H1', 'source': 'quote'},
        ]}
        with patch('spandan.chargesheet.case_evidence', return_value=view):
            review = draft_evidence_review(None, 'case-1', state)
        self.assertEqual([row['id'] for row in review], ['f3'])

    @patch('spandan.chargesheet.EVIDENCE_ENABLED', False)
    def test_disabled_evidence_skips_review(self):
        self.assertEqual(draft_evidence_review(None, 'case-1', registration_state(['c1'])), [])


class QaEvidenceTests(unittest.TestCase):
    def test_ask_evidence_ranks_accepted_facts(self):
        facts = accepted_facts([
            {'kind': 'vehicle', 'value': 'GJ01ZZ0042 red scooter', 'source': 'plate on the form',
             'document_id': 'd1', 'passage_id': 'H1', 'status': 'accepted'},
            {'kind': 'event', 'value': 'Unrelated weather report', 'source': 'other',
             'document_id': 'd1', 'passage_id': 'H2', 'status': 'accepted'},
        ])
        ranked = ask_evidence({'claims': []}, 'Which vehicle registration appears?', facts=facts)
        self.assertTrue(ranked)
        self.assertIn('GJ01', ranked[0]['quote'])
        self.assertEqual(ranked[0]['id'], 'E1')

    @patch('spandan.quality.EVIDENCE_ENABLED', False)
    def test_qa_facts_none_when_module_off(self):
        self.assertIsNone(qa_accepted_facts(None, 'case-1', {'claims': [], 'version': 'v'}))
