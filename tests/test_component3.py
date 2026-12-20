import tempfile
import time
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from spandan.app import create_app
from spandan.component3 import assess, law_gate
from spandan.impact import comparison
from spandan.kb.io import load_table, write_table
from spandan.kb.pipeline import build_kb
from test_claims import WorkflowModels
from test_kb import KBTestCase, PROVISION_ID


class ImpactComparisonTests(unittest.TestCase):
    def test_classification_and_exception_changes_are_material(self):
        before = {'provision': {'id': PROVISION_ID}, 'outcome': 'question_to_resolve',
                  'elements': [{'id': 'test', 'status': 'reported'}],
                  'schedule': {'cognizable': True, 'bailable': False},
                  'exceptions': [{'rule': {'id': 'consent'}, 'assessment': {'status': 'missing'}}]}
        after = {**before, 'schedule': {'cognizable': False, 'bailable': True}, 'exceptions': []}
        old, new = {'findings': [before]}, {'findings': [after]}
        self.assertEqual(comparison(old, old, set()), [])
        change, = comparison(old, new, set())
        self.assertEqual(change['elements'], [])
        self.assertEqual(change['schedule_changes'][0], {'field': 'cognizable', 'before': True, 'after': False})
        self.assertEqual(change['exception_changes'], [{'id': 'consent', 'before': 'missing', 'after': None}])


class GuidanceModels(WorkflowModels):
    contradict_update = False

    def entailment(self, pairs):
        scores = super().entailment(pairs)
        if self.contradict_update:
            for index, (_, hypothesis) in enumerate(pairs):
                if hypothesis == 'Movable property was taken' and index == len(pairs) - 1:
                    scores[index] = {'entailment': 0.01, 'contradiction': 0.98, 'neutral': 0.01}
        return scores

    def chat(self, model, role, instruction, data, schema, trace, inventory, budget):
        if role == 'Element proposals':
            return schema.model_validate({'items': [
                {'id': row['id'], 'status': 'reported', 'claim_ids': [data['claims'][0]['id']],
                 'reason': 'Synthetic verifier fixture.'} for row in data['items']
            ]})
        if role == 'Blind element verification':
            return schema.model_validate({'items': [
                {'id': row['id'], 'verdict': 'contradicted' if row['id'].startswith('EX:') else 'supported',
                 'claim_id': data['claims'][0]['id'], 'quote': data['claims'][0]['quote']}
                for row in data['items']
            ]})
        if role == 'Counter-argument':  # v7.6: no claim contradicts an element in these fixtures
            return schema.model_validate({'items': [
                {'id': row['id'], 'objection': 'none', 'claim_id': None, 'quote': None, 'reason': 'No objection.'}
                for row in data['items']]})
        return super().chat(model, role, instruction, data, schema, trace, inventory, budget)


class Component3Tests(KBTestCase):
    def test_scope_and_hearsay_gate(self):
        events = [{'polarity': 'affirmed', 'time': {'start': '2024-06-30T23:59:00+05:30',
                                                   'end': '2024-07-01T00:01:00+05:30'}}]
        self.assertEqual(law_gate(events)['status'], 'question')
        self.assertEqual(law_gate(events, date(2024, 7, 1))['status'], 'question')
        self.assertEqual(law_gate([], date(2024, 6, 30))['status'], 'outside_scope')
        result = assess([{'id': 'EL:TEST', 'element': 'An act occurred', 'must_be': 'reported',
                          'may_be_inferred': False}],
                        {'one': {'id': 'one', 'quote': 'I heard the act occurred', 'kind': 'statement',
                                 'polarity': 'affirmed', 'evidentiality': 'reported', 'certainty': 'unspecified'}},
                        GuidanceModels(), [])
        self.assertEqual(result['EL:TEST']['status'], 'missing')

    def test_phase2_handoff_draft_approval_and_freeze(self):
        with tempfile.TemporaryDirectory() as folder:
            kb = self.make_root(folder)
            self.write_complete_synthetic_kb(kb)
            for path in ('fir/fir_fields.jsonl', 'fir/drafting_rules.jsonl'):
                row = load_table(kb, path)[0].model_dump(mode='json')
                row.update(status='approved', approved_by='Synthetic expert', approved_at='2026-11-01T00:00:00Z')
                write_table(kb, path, [row])
            path = 'procedure/procedure_rules.jsonl'
            general = load_table(kb, path)[0].model_dump(mode='json')
            general['investigation'] = {'instructions': 'Record the fictional test observation.',
                                        'fields': [{'id': 'observed_at', 'label': 'Observed date',
                                                    'kind': 'date', 'required': True}],
                                        'attachment_kinds': ['document'], 'due_days_after_registration': 2}
            specific = {**general, 'id': 'PR:TEST:SPECIFIC', 'step': 'Review fictional follow-up',
                        'applies_to': [PROVISION_ID],
                        'investigation': {'instructions': 'Review the fictional follow-up.',
                                          'prerequisites': [general['id']]}}
            template = {**general, 'id': 'PR:TEST:REPORT', 'step': 'Prepare fictional report', 'investigation': None,
                        'status': 'approved', 'approved_by': 'Synthetic expert', 'approved_at': '2026-11-01T00:00:00Z',
                        'report_template': {'fields': [{'id': 'report_ref', 'label': 'Report reference', 'required': True}]}}
            write_table(kb, path, [general, specific, template])
            report = build_kb(kb)
            self.assertTrue(report.ok, report.to_json())
            models = GuidanceModels()
            with TestClient(create_app(Path(folder) / 'data', lambda: models, kb)) as client:
                created = client.post('/api/cases', files={'file': ('report.txt', b'I saw a red car.')})
                base = '/api/cases/' + created.json()['id']
                guidance = base + '/guidance'
                self.assertEqual(client.get(base + '/overview').status_code, 200)
                for _ in range(100):
                    graph = client.get(base + '/graph').json()
                    facts = client.get(base + '/evidence').json()['facts']
                    if graph['claims'] and facts:
                        break
                    time.sleep(.04)
                claim = graph['claims'][0]
                review = client.post(base + '/graph/decisions', json={
                    'action': 'confirm', 'target': claim['id'], 'version': graph['version'],
                    'officer': 'Tester', 'reason': 'Verified original wording.',
                })
                self.assertEqual(review.status_code, 201, review.text)
                response = client.post(base + '/quality/question', json={'topic': 'evidence', 'detail': 'red car'})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()['sources'][0]['quote'], claim['quote'])
                run = client.post(guidance + '/analyze', json={
                    'officer': 'Tester', 'offence_date': '2026-10-05', 'exact_sections': [PROVISION_ID],
                })
                self.assertEqual(run.status_code, 201, run.text)
                finding = run.json()['findings'][0]
                self.assertEqual(finding['outcome'], 'possible')
                self.assertEqual(finding['elements'][0]['claim_ids'], [claim['id']])
                legal = client.post(base + '/quality/question', json={'topic': 'legal'}).json()
                self.assertIn(PROVISION_ID, legal['lines'][0])
                self.assertTrue(legal['sources'])
                self.assertEqual(client.get(guidance + '/export').status_code, 409)
                response = client.post(guidance + '/draft', json={
                    'run_id': run.json()['id'], 'officer': 'Tester',
                    'accepted': [PROVISION_ID], 'fields': {'FIR:F01': 'Officer-entered fixture'},
                })
                self.assertEqual(response.status_code, 201, response.text)
                draft = response.json()['draft']
                self.assertEqual(draft['narrative'][0]['quote'], 'I saw a red car.')
                approval = {'officer': 'Tester', 'draft_id': draft['id']}
                registration = {**approval, 'fir_number': 'TEST-1', 'registered_at': '2026-11-13T09:30:00+05:30'}
                self.assertEqual(client.post(guidance + '/register', json=registration).status_code, 409)
                self.assertEqual(client.post(guidance + '/approve', json=approval).status_code, 201)
                # A new review makes the previous approval stale, even on the same graph.
                replacement = client.post(guidance + '/draft', json={
                    'run_id': run.json()['id'], 'officer': 'Tester',
                    'accepted': [PROVISION_ID], 'fields': {'FIR:F01': 'Revised officer entry'},
                }).json()['draft']
                self.assertEqual(client.get(guidance + '/export').status_code, 409)
                self.assertEqual(client.post(guidance + '/register', json=registration).status_code, 409)
                draft = replacement
                approval['draft_id'] = draft['id']
                registration['draft_id'] = draft['id']
                self.assertEqual(client.post(guidance + '/approve', json=approval).status_code, 201)
                self.assertEqual(client.post(guidance + '/register', json=registration).status_code, 201)
                frozen = client.get(guidance + '/export').json()
                self.assertEqual(frozen['frozen_draft']['id'], draft['id'])
                self.assertEqual(client.get(base + '/overview').json()['next_work'], 'start_plan')
                investigation = base + '/investigation'
                response = client.post(investigation + '/plan', json={})
                self.assertEqual(response.status_code, 201, response.text)
                plan = response.json()
                first, second = plan['steps']
                self.assertEqual((first['category'], second['category']), ('general', 'case-specific'))
                self.assertEqual(client.get(base + '/overview').json()['next_work'], 'work_investigation')
                self.assertEqual(first['due'][:10], '2026-11-15')
                step_url = f"{investigation}/plans/{plan['id']}/steps/"
                self.assertEqual(client.post(step_url + second['id'], json={
                    'status': 'complete', 'proof_confirmed': True,
                }).status_code, 409)
                completion = {'status': 'complete', 'proof_confirmed': True,
                              'values': {'observed_at': '2026-10-05'}}
                self.assertEqual(client.post(step_url + first['id'], json=completion).status_code, 422)
                artifact = b'Fictional evidence'
                upload = client.post(step_url + first['id'] + '/evidence', files={'file': ('evidence.txt', artifact)},
                                     data={'kind': 'document', 'source': 'Synthetic fixture',
                                           'acquired_at': '2026-10-05T11:00:00+05:30'})
                self.assertEqual(upload.status_code, 201, upload.text)
                attachment_impact = investigation + '/updates/' + upload.json()['update_id'] + '/impact'
                check = {'relationship': 'attachment_only', 'reason': 'Attached for step completion.'}
                recorded = client.post(attachment_impact, json=check)
                self.assertEqual(recorded.status_code, 201, recorded.text)
                self.assertEqual(recorded.json()['status'], 'no_legal_change')
                self.assertEqual(client.post(attachment_impact, json=check).json()['id'], recorded.json()['id'])
                evidence = investigation + '/evidence/' + upload.json()['id']
                self.assertEqual(client.get(evidence).content, artifact)
                item = client.get(investigation).json()['evidence'][0]
                transfer = {'holder': 'reviewer', 'expected_custody_id': item['custody'][0]['id'],
                            'note': 'Synthetic transfer'}
                self.assertEqual(client.post(evidence + '/custody', json=transfer).status_code, 201)
                self.assertEqual(client.post(evidence + '/custody', json=transfer).status_code, 409)
                self.assertEqual(client.post(step_url + first['id'], json=completion).status_code, 201)
                self.assertEqual(client.post(step_url + second['id'], json={
                    'status': 'complete', 'proof_confirmed': True,
                }).status_code, 201)
                self.assertEqual(client.get(base + '/overview').json()['next_work'], 'prepare_report')
                report_url = base + '/chargesheet'
                context = client.get(report_url).json()
                self.assertEqual(context['rules']['template']['id'], template['id'])
                report_body = {'context_version': context['context_version'], 'disposition': 'charge_sheet',
                               'subjects': [{'reference': 'Person A', 'section': PROVISION_ID,
                                             'incident_claims': [claim['id']], 'linkage': 'Synthetic incident link.'}],
                               'elements': [{'subject': 'Person A', 'section': PROVISION_ID, 'element': 'EL:BNS:TEST:1',
                                             'status': 'supported', 'supporting': [claim['id']],
                                             'note': 'Synthetic officer assessment.'}],
                               'annexures': [upload.json()['id']], 'conclusion': 'Synthetic conclusion.'}
                incomplete = client.post(report_url + '/draft', json=report_body)
                self.assertEqual(incomplete.status_code, 201, incomplete.text)
                self.assertTrue(incomplete.json()['readiness']['package'])
                self.assertEqual(client.post(report_url + '/approve', json={'draft_id': incomplete.json()['id']}).status_code, 409)
                report_body.update(previous_id=incomplete.json()['id'], fields={'report_ref': 'TEST-REPORT'})
                complete = client.post(report_url + '/draft', json=report_body)
                self.assertEqual(complete.status_code, 201, complete.text)
                supervision = base + '/supervision'
                draft_id = complete.json()['id']
                submitted = client.post(supervision + '/submit', json={
                    'draft_id': draft_id, 'note': 'Please review the fictional report.',
                })
                self.assertEqual(submitted.status_code, 201, submitted.text)
                self.assertEqual(client.post(report_url + '/approve', json={'draft_id': draft_id}).status_code, 409)
                returned = client.post(supervision + '/decision', json={
                    'draft_id': draft_id, 'review_id': submitted.json()['id'],
                    'outcome': 'return_for_correction', 'note': 'Clarify the officer conclusion.',
                })
                self.assertEqual(returned.status_code, 201, returned.text)
                self.assertEqual(client.post(report_url + '/approve', json={'draft_id': draft_id}).status_code, 409)
                report_body.update(previous_id=draft_id, conclusion='Revised synthetic conclusion.')
                complete = client.post(report_url + '/draft', json=report_body)
                self.assertEqual(complete.status_code, 201, complete.text)
                draft_id = complete.json()['id']
                self.assertIsNone(client.get(supervision).json()['review'])
                submitted = client.post(supervision + '/submit', json={'draft_id': draft_id, 'note': 'Revised.'})
                recommended = client.post(supervision + '/decision', json={
                    'draft_id': draft_id, 'review_id': submitted.json()['id'],
                    'outcome': 'recommend_approval', 'note': 'Reviewed the revised version.',
                })
                self.assertEqual(recommended.status_code, 201, recommended.text)
                approved = client.post(report_url + '/approve', json={'draft_id': draft_id})
                quality = client.get(base + '/quality')
                self.assertEqual(quality.status_code, 200, quality.text)
                self.assertEqual(quality.json()['checks']['report']['status'], 'approved')
                self.assertEqual(approved.status_code, 201, approved.text)
                self.assertEqual(approved.json()['supervisory_review']['id'], recommended.json()['id'])
                court = supervision + '/court-events'
                filing = {'approval_id': approved.json()['id'], 'kind': 'filing_recorded',
                          'occurred_at': datetime.now(timezone.utc).isoformat(),
                          'reference': 'DEMO-FILING-1', 'note': 'Fictional external filing.'}
                filed = client.post(court, json=filing)
                self.assertEqual(filed.status_code, 201, filed.text)
                self.assertEqual(client.post(court, json=filing).status_code, 409)
                self.assertEqual(client.get(report_url).json()['context_version'], complete.json()['context_version'])
                follow_up = {**filing, 'kind': 'further_investigation', 'filing_id': filed.json()['id'],
                             'reference': 'DEMO-ORDER-1'}
                self.assertEqual(client.post(court, json=follow_up).status_code, 422)
                follow_up['authority_reference'] = 'Synthetic authorization reference'
                self.assertEqual(client.post(court, json=follow_up).status_code, 201)
                self.assertNotEqual(client.get(report_url).json()['context_version'], complete.json()['context_version'])
                export_url = report_url + '/export/' + approved.json()['id']
                exported = client.get(export_url)
                self.assertEqual(exported.status_code, 200, exported.text)
                self.assertEqual(exported.json()['report']['annexure_index'][0]['sha256'], upload.json()['sha256'])
                statement = client.post(investigation + '/statements', files={
                    'file': ('witness.txt', b'I saw a red car.'),
                }, data={'reporter': 'Witness A', 'note': 'New statement about the incident.',
                         'source_language': 'en', 'plan_id': plan['id'], 'step_id': first['id'],
                         'evidence_id': upload.json()['id']})
                self.assertEqual(statement.status_code, 202, statement.text)
                document_id = statement.json()['document_id']
                for _ in range(100):
                    graph = client.get(base + '/graph').json()
                    witness = next((c for c in graph['claims'] if c['document_id'] == document_id), None)
                    evidence = client.get(base + '/evidence').json()
                    if witness and any(fact['document_id'] == document_id for fact in evidence['facts']):
                        graph = client.get(base + '/graph').json()
                        break
                    time.sleep(.04)
                self.assertIsNotNone(witness)
                update = next(u for u in client.get(investigation + '/updates').json() if u['kind'] == 'statement')
                impact_url = investigation + '/updates/' + update['id'] + '/impact'
                check = {'relationship': 'same_incident', 'reason': 'Officer linked the statement to the incident.'}
                self.assertEqual(client.post(impact_url, json=check).status_code, 409)
                confirmed = client.post(base + '/graph/decisions', json={
                    'action': 'confirm', 'target': witness['id'], 'version': graph['version'],
                    'officer': 'Tester', 'reason': 'Reviewed the fictional statement.',
                })
                self.assertEqual(confirmed.status_code, 201, confirmed.text)
                models.contradict_update = True
                changed = client.post(impact_url, json=check)
                self.assertEqual(changed.status_code, 201, changed.text)
                self.assertEqual(changed.json()['action'], 'section_alteration_review')
                self.assertEqual(changed.json()['section_changes'][0]['after'], 'withheld')
                self.assertEqual(client.get(investigation).json()['history'][second['id']][-1]['status'], 'complete')
                self.assertEqual(client.get(export_url).json(), exported.json())
                self.assertEqual(client.post(report_url + '/approve', json={'draft_id': complete.json()['id']}).status_code, 409)
                response = client.post(base + '/passages/H01/feedback', json={
                    'officer': 'Tester', 'revision': 1, 'kind': 'possible_escape', 'detail': 'Recheck.',
                })
                self.assertEqual(response.status_code, 201, response.text)
                self.assertEqual(client.post(guidance + '/approve', json=approval).status_code, 409)
                self.assertEqual(client.get(guidance + '/export').json(), frozen)
