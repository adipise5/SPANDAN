import json
import tempfile
import time
import unittest
from datetime import date
from unittest.mock import patch

from fastapi.testclient import TestClient

from spandan.app import create_app
from spandan.component3_api import save
from test_claims import WorkflowModels


SECTION = 'BNS:304'
CHECKLIST = 'EL:BNS:304:FIXTURE'
KB_DIGEST = 'a' * 64
TEMPLATE = {
    'id': 'PR:193:FIXTURE', 'status': 'draft', 'effective_from': date(2024, 7, 1), 'effective_to': None,
    'report_template': {'jurisdiction': None, 'fields': [
        {'id': 'parties', 'kind': 'text', 'label': 'Names of the parties', 'required': False},
        {'id': 'nature_of_information', 'kind': 'text', 'label': 'Nature of the information', 'required': True},
        {'id': 'persons_acquainted', 'kind': 'text', 'label': 'Persons acquainted', 'required': False},
        {'id': 'arrest_status', 'kind': 'text', 'label': 'Arrest status', 'required': False},
        {'id': 'informant_informed_on', 'kind': 'date', 'label': 'Date informant was informed', 'required': False},
    ]},
}


class ChargesheetModels(WorkflowModels):
    def chat(self, model, role, instruction, data, schema, trace, inventory, budget):
        if role == 'Evidence extraction':
            facts = []
            for passage in data['passages']:
                text = passage['text']
                reported = text.startswith('Ritu told me')
                facts.append({'passage': passage['id'], 'quote': text, 'kind': 'event', 'value': text,
                              'role': None, 'subject': None, 'actor': 'Ritu' if reported else 'I',
                              'act': 'told' if reported else 'see', 'target': 'a black scooter',
                              'certainty': 'stated'})
            return schema.model_validate({'facts': facts})
        if role == 'Claim extraction':
            passages = []
            for item in data['passages']:
                quote = item['english']
                reported = quote.startswith('Ritu told me')
                passages.append({'id': item['id'], 'claims': [{
                    'quote': quote, 'text': quote, 'kind': 'statement' if reported else 'event',
                    'actor': 'Ritu' if reported else 'I', 'act': 'told' if reported else 'see',
                    'object': 'a black scooter', 'place': None, 'time': None, 'quantity': None,
                    'knowledge': 'Ritu' if reported else None, 'evidentiality': 'reported' if reported else 'direct',
                    'polarity': 'affirmed', 'certainty': 'unspecified',
                }]})
            return schema.model_validate({'passages': passages})
        return super().chat(model, role, instruction, data, schema, trace, inventory, budget)


class ChargesheetDraftTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.app = create_app(folder, ChargesheetModels)
        self.client = self.enterContext(TestClient(self.app))
        tables = {'procedure/procedure_rules.jsonl': [TEMPLATE], 'procedure/evidence_requirements.jsonl': []}
        self.enterContext(patch('spandan.chargesheet.release', return_value=('test', KB_DIGEST, tables)))
        result = self.client.post('/api/cases', files={'file': ('complaint.txt', b'I saw a black scooter.')})
        self.assertEqual(result.status_code, 202, result.text)
        self.case_id = result.json()['id']
        self.base = f'/api/cases/{self.case_id}'
        self.url = self.base + '/chargesheet'
        self.store = self.app.state.store
        with self.store.connection() as conn:
            self.registration = save(conn, self.case_id, 'registration', {
                'fir_number': 'LKV-0187/2026', 'registered_at': '2026-10-12T20:00:00+00:00',
                'frozen_draft': {
                    'kb_digest': KB_DIGEST, 'fields': [],
                    'sections': [{'provision': {'id': SECTION}, 'schedule': {}}],
                    'section_evidence': [{'provision': {'id': SECTION}, 'elements': [
                        {'rule': {'id': CHECKLIST, 'provision': SECTION}},
                    ]}],
                },
            })

    def graph(self, expected=1):
        url = self.base + '/graph'
        for _ in range(150):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, response.text)
            graph = response.json()
            evidence = self.client.get(self.base + '/evidence').json()
            if len(graph['claims']) == expected and not graph['pending'] and evidence['status'] != 'pending':
                return graph
            time.sleep(.03)
        self.fail('The fictional claim queue did not finish.')

    def confirm(self, graph, claim):
        response = self.client.post(self.base + '/graph/decisions', json={
            'action': 'confirm', 'target': claim['id'], 'version': graph['version'],
            'officer': 'PSI A. R. Chauhan', 'reason': 'Reviewed the fictional source.',
        })
        self.assertEqual(response.status_code, 201, response.text)

    def suggested(self):
        response = self.client.get(self.url + '/suggest')
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['fields']

    def test_fills_from_brief_cleared_claims_and_evidence(self):
        statement = self.client.post('/api/cases', files={
            'file': ('witness_ankit_shah.txt', b'Ritu told me she saw a black scooter.'),
        }, data={'parent_case': self.case_id, 'reporter': 'Ankit Shah'})
        self.assertEqual(statement.status_code, 202, statement.text)
        witness_id = statement.json()['id']
        graph = self.graph(2)
        direct = next(c for c in graph['claims'] if c['document_id'] == self.case_id)
        reported = next(c for c in graph['claims'] if c['document_id'] == witness_id)
        self.confirm(graph, reported)
        with self.store.connection() as conn:
            brief = save(conn, self.case_id, 'case_brief', {'fields': {
                'police_station': {'value': 'લેકવ્યૂ પોલીસ સ્ટેશન'},
                'complainant': {'value': {'name': 'Ritu Desai', 'age': 34}},
                'accused': {'quote': 'Jayesh Makwana was arrested.', 'value': {'people': [
                    {'name': 'Jayesh Makwana', 'age': 26, 'address': 'Maninagar'},
                ]}},
                'panch': {'value': [{'name': 'Rameshbhai Parmar'}]},
            }, 'passages': {'police_station': 'H1', 'complainant': 'H1'}})
            plan = save(conn, self.case_id, 'investigation_plan', {'steps': [{
                'id': 'search', 'applicability': 'applies', 'rule': {'legal_basis': 'BNSS:105', 'mandatory': False},
            }]})
            save(conn, self.case_id, 'investigation_step', {
                'plan_id': plan['id'], 'step_id': 'search', 'status': 'complete',
                'values': {'seizure_list_ref': 'LKV-0187/2026/SL-1'},
            })
            conn.execute('INSERT INTO investigation_evidence VALUES (?,?,?,?,?,?,?,?,?,?,?,?)', (
                'exhibit-fixture', self.case_id, plan['id'], 'search', 'seizure_panchnama.pdf', 'document',
                'b' * 64, b'Fictional seizure list', '2026-10-18T15:05:00+05:30',
                'Seizure record', 'PSI A. R. Chauhan', '2026-10-18T15:05:00+05:30',
            ))
            conn.execute('INSERT INTO evidence_custody VALUES (NULL,?,?,?,?,?,?)', (
                'exhibit-fixture', 'PSI A. R. Chauhan', 'Station malkhana', 'received',
                'Fictional custody receipt', '2026-10-18T15:05:00+05:30',
            ))
        fields = self.suggested()
        self.assertEqual(fields['fir_number']['value'], 'LKV-0187/2026')
        self.assertIn(self.registration['id'], fields['fir_number']['sources'][0])
        self.assertEqual(fields['fir_date']['value'], '2026-10-13')
        self.assertEqual(fields['sections']['value'], SECTION)
        self.assertEqual(fields['police_station']['value'], 'લેકવ્યૂ પોલીસ સ્ટેશન')
        self.assertIn(brief['id'], fields['police_station']['sources'][0])
        self.assertIn('passage H1', fields['police_station']['sources'][0])
        self.assertIn('Ritu Desai', fields['complainant']['value'])
        self.assertIn('Jayesh Makwana, age 26, Maninagar', fields['accused']['value'])
        self.assertIn('Arrested', fields['arrest_status']['value'])
        self.assertIn('Rameshbhai Parmar', fields['panch']['value'])
        self.assertIn('Ankit Shah', fields['persons_acquainted']['value'])
        self.assertIn('Witness statement ' + witness_id, fields['persons_acquainted']['sources'])
        facts = fields['nature_of_information']['value']
        self.assertIn('Ankit Shah reports information from Ritu', facts)
        self.assertIn(reported['quote'], facts)
        self.assertIn(f"Claim {reported['id']} · passage {reported['passage_id']}", facts)
        self.assertNotIn(direct['id'], facts)
        self.assertIn('LKV-0187/2026/SL-1', fields['property_seized']['value'])
        self.assertIn('seizure_panchnama.pdf', fields['property_seized']['value'])
        self.assertIn('seizure_panchnama.pdf', fields['exhibits']['value'])
        self.assertIn('Station malkhana', fields['exhibits']['value'])
        self.assertIn('custody entry 1', fields['exhibits']['sources'][0])

    def test_registered_fir_details_take_precedence_over_the_brief(self):
        self.graph()
        frozen_fields = [
            {'rule': {'id': 'FIR:FIELD:1'}, 'value': 'Lakeview Police Station'},
            {'rule': {'id': 'FIR:FIELD:7'}, 'value': 'Ritu Desai'},
            {'rule': {'id': 'FIR:FIELD:8'}, 'value': 'Accused unknown at registration'},
        ]
        with self.store.connection() as conn:
            conn.execute("UPDATE guidance_records SET body=json_set(body, '$.frozen_draft.fields', json(?)) WHERE id=?",
                         (json.dumps(frozen_fields), self.registration['id']))
            save(conn, self.case_id, 'case_brief', {
                'fields': {
                    'crime_number': {'value': 'Obsolete FIR number'},
                    'police_station': {'value': 'Old Station'},
                    'complainant': {'value': {'name': 'Old Complainant'}},
                    'accused': {'value': {'people': [{'name': 'Obsolete Accused', 'arrested': True}]}},
                },
                'sections': [{'act': 'IPC', 'section': '379', 'label': 'IPC 379'}],
            })

        fields = self.suggested()
        expected = {
            'fir_number': 'LKV-0187/2026', 'sections': SECTION, 'police_station': 'Lakeview Police Station',
            'complainant': 'Ritu Desai', 'accused': 'Accused unknown at registration',
            'parties': 'Complainant · Ritu Desai\nAccused · Accused unknown at registration',
        }
        for name, value in expected.items():
            with self.subTest(field=name):
                self.assertEqual(fields[name]['value'], value)
                self.assertEqual(fields[name]['sources'], ['Registered FIR ' + self.registration['id']])
        self.assertEqual(fields['arrest_status']['value'], '')

    def test_missing_records_leave_empty_fields_and_gaps(self):
        self.graph()
        fields = self.suggested()
        for name in ('police_station', 'complainant', 'accused', 'persons_acquainted', 'panch',
                     'property_seized', 'exhibits', 'nature_of_information', 'arrest_status', 'informant_informed_on'):
            with self.subTest(field=name):
                self.assertEqual(fields[name]['value'], '')
                self.assertEqual(fields[name]['sources'], [])
                self.assertTrue(fields[name]['gaps'])
        self.assertIsNone(self.client.get(self.url).json()['draft'])

    def make_draft(self, fields):
        graph = self.graph()
        claim, = graph['claims']
        self.confirm(graph, claim)
        with self.store.connection() as conn:
            save(conn, self.case_id, 'investigation_plan', {'steps': []})
        report = self.client.get(self.url).json()
        if fields is None:
            suggested = self.suggested()
            fields = {key: entry['value'] for key, entry in suggested.items() if entry['value']}
        response = self.client.post(self.url + '/draft', json={
            'context_version': report['context_version'], 'disposition': 'charge_sheet', 'fields': fields,
            'subjects': [{'reference': 'Person A', 'section': SECTION, 'incident_claims': [claim['id']],
                          'linkage': 'Fictional incident link.'}],
            'elements': [{'subject': 'Person A', 'section': SECTION, 'element': CHECKLIST, 'status': 'supported',
                          'supporting': [claim['id']], 'note': 'Fictional element assessment.'}],
            'conclusion': 'તપાસ <fixture>',
        })
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_suggest_preserves_saved_officer_text(self):
        draft = self.make_draft({'fir_number': 'Officer entered FIR reference', 'nature_of_information': 'Officer wording'})
        fields = self.suggested()
        self.assertEqual(fields['fir_number']['value'], 'Officer entered FIR reference')
        self.assertTrue(fields['fir_number']['saved'])
        self.assertEqual(fields['nature_of_information']['value'], 'Officer wording')
        self.assertTrue(fields['nature_of_information']['saved'])
        self.assertEqual(fields['fir_date']['value'], '2026-10-13')
        self.assertEqual(self.client.get(self.url).json()['draft'], draft)

    def test_print_shows_draft_then_approved_digest(self):
        draft = self.make_draft(None)
        url = self.url + '?print_version='
        printed = self.client.get(url + 'latest')
        self.assertEqual(printed.status_code, 200, printed.text)
        self.assertIn('text/html', printed.headers['content-type'])
        self.assertIn('>DRAFT<', printed.text)
        self.assertIn('તપાસ &lt;fixture&gt;', printed.text)
        self.assertIn(draft['id'], printed.text)
        self.assertIn('Registered FIR ' + self.registration['id'], printed.text)
        self.assertIn('Claim ' + draft['claim_sources'][0]['id'], printed.text)
        self.assertTrue(draft['field_sources']['nature_of_information']['sources'])

        approved = self.client.post(self.url + '/approve', json={'draft_id': draft['id']})
        self.assertEqual(approved.status_code, 201, approved.text)
        approval = approved.json()
        for version in ('latest', approval['id']):
            with self.subTest(version=version):
                printed = self.client.get(url + version)
                self.assertEqual(printed.status_code, 200, printed.text)
                self.assertNotIn('>DRAFT<', printed.text)
                self.assertIn('>APPROVED<', printed.text)
                self.assertIn(approval['draft_digest'], printed.text)
        exported = self.client.get(self.url + '/export/' + approval['id'])
        self.assertEqual(exported.status_code, 200, exported.text)
        self.assertEqual(exported.json()['draft_digest'], approval['draft_digest'])

    def test_print_pins_the_saved_draft_id(self):
        first = self.make_draft(None)
        with self.store.connection() as conn:
            later = save(conn, self.case_id, 'police_report', {
                **{k: v for k, v in first.items() if k not in ('id', 'created_at')},
                'input': {**first['input'], 'disposition': 'insufficient_evidence', 'conclusion': 'Later revision'},
            })
        older = self.client.get(self.url, params={'print_version': first['id']})
        newer = self.client.get(self.url, params={'print_version': later['id']})
        self.assertEqual(older.status_code, 200, older.text)
        self.assertEqual(newer.status_code, 200, newer.text)
        self.assertIn(first['id'], older.text)
        self.assertNotIn('Later revision', older.text)
        self.assertIn('<h1>Insufficient evidence report</h1>', newer.text)
        self.assertIn('Later revision', newer.text)
