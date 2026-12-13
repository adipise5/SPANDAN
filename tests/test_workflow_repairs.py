"""Regression tests for saved cases, durable commands and asynchronous intake."""

import sqlite3
import tempfile
import time
import unittest
from io import BytesIO
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, NumberObject

from spandan import events
from spandan.app import create_app
from spandan.brief import build_brief
from spandan.claim_time import normalize_time
from spandan.component3_api import get_record, save
from spandan.intake import segment
from spandan.rules import digest
from spandan.store import encode, now
from test_chargesheet_draft import CHECKLIST, KB_DIGEST, SECTION, TEMPLATE
from test_claims import WorkflowModels
from test_v3_trust import HEADER


class WorkflowRepairTests(unittest.TestCase):
    def setUp(self):
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        self.app = create_app(self.folder, WorkflowModels)
        self.client = self.enterContext(TestClient(self.app))
        self.base = self.upload('case.txt', b'I saw a red car.')

    def upload(self, name, data):
        response = self.client.post('/api/cases', files={'file': (name, data)})
        self.assertEqual(response.status_code, 202, response.text)
        return '/api/cases/' + response.json()['id']

    def wait_for(self, path, condition):
        for _ in range(160):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, response.text)
            record = response.json()
            if condition(record):
                return record
            time.sleep(.03)
        self.fail(f'Timed out waiting for {path}')

    def test_checklist_recovery_is_bound_to_frozen_analysis(self):
        case_id = self.base.rsplit('/', 1)[1]
        tables = {'procedure/procedure_rules.jsonl': [TEMPLATE], 'procedure/evidence_requirements.jsonl': []}
        finding = {'provision': {'id': SECTION}, 'elements': [{'rule': {'id': CHECKLIST, 'provision': SECTION}}]}
        self.enterContext(patch('spandan.chargesheet.release', return_value=('test', KB_DIGEST, tables)))
        with self.app.state.store.connection() as conn:
            old = save(conn, case_id, 'analysis', {'kb_digest': KB_DIGEST, 'findings': [finding]})
            save(conn, case_id, 'analysis', {'kb_digest': KB_DIGEST, 'findings': []})
            registration = save(conn, case_id, 'registration', {
                'fir_number': 'Fictional-1', 'registered_at': '2026-10-12T20:00:00+00:00',
                'frozen_draft': {'run_id': old['id'], 'kb_digest': KB_DIGEST, 'fields': [],
                                 'sections': [{'provision': {'id': SECTION}, 'schedule': {}}]},
            })
        url = self.base + '/chargesheet'
        data = self.wait_for(url, lambda d: SECTION in d['recoverable_checklists'])
        self.assertEqual(data['rules']['matrix'][SECTION], [])
        response = self.client.post(url + '/checklist', json={'context_version': data['context_version']})
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()['analysis_id'], old['id'])
        data = self.client.get(url).json()
        self.assertEqual(data['rules']['matrix'][SECTION], [finding['elements'][0]['rule']])
        self.assertEqual(self.client.post(url + '/checklist', json={
            'context_version': data['context_version']}).status_code, 409)
        with self.app.state.store.connection() as conn:
            self.assertEqual(digest(get_record(conn, case_id, 'registration')), digest(registration))

    def test_queued_command_returns_same_result_for_retries(self):
        graph = self.wait_for(self.base + '/graph', lambda x: x['claims'] and not x['pending'])
        claim = graph['claims'][0]
        response = self.client.post(self.base + '/graph/decisions', json={
            'action': 'confirm', 'target': claim['id'], 'version': graph['version'],
            'officer': 'Test reviewer', 'reason': 'Compared the original passage.',
        })
        self.assertEqual(response.status_code, 201, response.text)
        self.wait_for(self.base + '/pipeline', lambda x: x['stage'] == 'review_fir' and x['waiting'])
        key = uuid4().hex
        url = self.base + '/guidance/analyze'
        body = {'officer': 'Test reviewer', 'offence_date': '2026-10-12'}
        headers = {'Idempotency-Key': key}
        with patch('spandan.component3_api.kb_release', return_value=('test', KB_DIGEST, {})), \
                patch('spandan.component3_api.analyze', return_value={'findings': []}) as analyze:
            response = self.client.post(url, headers=headers, json=body)
            self.assertEqual(response.status_code, 202, response.text)
            status_path = response.json()['status_url']
            result = self.wait_for(status_path, lambda data: data['status'] != 'pending')
            self.assertEqual(result['status'], 'complete', result)
            self.assertEqual(self.client.post(url, headers=headers, json=body).status_code, 202)
            self.assertEqual(self.client.get(status_path).json(), result)
            self.assertEqual(self.client.post(url, headers=headers, json={**body, 'offence_date': '2026-10-13'}).status_code, 409)
            analyze.assert_called_once()

    def test_pending_command_resumes_from_a_restored_case_database(self):
        graph = self.wait_for(self.base + '/graph', lambda x: x['claims'] and not x['pending'])
        response = self.client.post(self.base + '/graph/decisions', json={
            'action': 'confirm', 'target': graph['claims'][0]['id'], 'version': graph['version'],
            'officer': 'Test reviewer', 'reason': 'Confirmed the passage before backing up the case.',
        })
        self.assertEqual(response.status_code, 201, response.text)
        self.wait_for(self.base + '/pipeline', lambda x: x['stage'] == 'review_fir' and x['waiting'])
        version = self.client.get(self.base + '/graph').json()['version']
        case_id = self.base.rsplit('/', 1)[1]
        command_id = uuid4().hex
        command = {'id': command_id, 'action': 'analyze', 'target': case_id, 'officer': 'Test reviewer',
                   'body': {'officer': 'Test reviewer', 'offence_date': '2026-10-12'}}
        with tempfile.TemporaryDirectory() as restored, \
                patch('spandan.component3_api.kb_release', return_value=('test', KB_DIGEST, {})), \
                patch('spandan.component3_api.analyze', return_value={'findings': []}) as analyze:
            with self.app.state.store.connection() as source, \
                    closing(sqlite3.connect(Path(restored) / 'complaints.sqlite3')) as backup:
                source.backup(backup)
                # Phase 2: the event-log triggers need SPANDAN's sha256 function, so a direct write to a restored
                # database must register it (a plain sqlite3 shell write is refused: see spandan/events.py).
                events.register(backup)
                with backup:
                    backup.execute('INSERT INTO case_commands VALUES (?, ?, NULL, ?, ?, ?, ?, NULL)',
                                   (command_id, case_id, 'analyze', encode(command), version, now()))
            for _ in range(2):
                with TestClient(create_app(restored, WorkflowModels)) as client:
                    for _ in range(160):
                        record = client.get(self.base + '/commands/' + command_id).json()
                        if record['status'] != 'pending':
                            break
                        time.sleep(.03)
                    self.assertEqual(record['status'], 'complete', record)
            analyze.assert_called_once()

    def test_background_ocr_stays_unverified(self):
        with patch('spandan.intake.ocr_page', return_value='I heard the sound.') as ocr:
            base = self.upload('photo.png', b'\x89PNG\r\n\x1a\n' + b'fixture')
            view = self.wait_for(base, lambda doc: doc['passages'][0]['status'] == 'clarify')
            self.assertEqual(view['passages'][0]['effective_source'], 'I heard the sound.')
            self.assertEqual(view['passages'][0]['result']['slot'], 'transcription')
            ocr.assert_called_once()

    def test_sparse_pdf_text_does_not_hide_an_image_page(self):
        writer = PdfWriter()
        page = writer.add_blank_page(width=200, height=200)
        image = DecodedStreamObject()
        image.set_data(b'\x00')
        image.update({NameObject(key): value for key, value in {
            '/Type': NameObject('/XObject'), '/Subtype': NameObject('/Image'),
            '/Width': NumberObject(1), '/Height': NumberObject(1), '/BitsPerComponent': NumberObject(8),
            '/ColorSpace': NameObject('/DeviceGray'),
        }.items()})
        page[NameObject('/Resources')] = DictionaryObject({
            NameObject('/XObject'): DictionaryObject({NameObject('/Im'): image}),
            NameObject('/Font'): DictionaryObject({NameObject('/F1'): DictionaryObject({
                NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'),
                NameObject('/BaseFont'): NameObject('/Helvetica'),
            })}),
        })
        contents = DecodedStreamObject()
        contents.set_data(b'BT /F1 12 Tf 10 10 Td (Page one) Tj ET q 100 0 0 100 20 40 cm /Im Do Q')
        page[NameObject('/Contents')] = contents
        buffer = BytesIO()
        writer.write(buffer)
        with patch('spandan.intake.ocr_page', return_value='The scanned statement.') as ocr:
            base = self.upload('mixed.pdf', buffer.getvalue())
            view = self.wait_for(base, lambda doc: doc['passages'][0]['status'] == 'clarify')
            self.assertEqual(view['passages'][0]['effective_source'], 'The scanned statement.')
            self.assertEqual(view['passages'][0]['page'], 1)
            ocr.assert_called_once()

    def test_statement_date_is_scoped_and_versioned(self):
        doc = self.base.rsplit('/', 1)[1]
        url = self.base + '/documents/' + doc + '/statement-date'
        before = self.wait_for(self.base + '/graph', lambda x: not x['pending'])
        payload = {'statement_date': '2026-11-10', 'previous_date': None}
        self.assertEqual(self.client.post(url, json=payload).status_code, 200)
        self.assertEqual(self.client.post(url, json=payload).status_code, 409)
        after = self.client.get(self.base + '/graph').json()
        self.assertNotEqual(before['version'], after['version'])
        self.assertEqual(after['statements'][0]['statement_date'], '2026-11-10')
        self.assertIsNone(normalize_time('yesterday')['start'])
        self.assertEqual(normalize_time('yesterday', '2026-11-10')['start'][:10], '2026-11-09')

    def test_uncovered_header_and_text_after_closing_are_checked(self):
        source = HEADER.format(inserted='લાલ થેલી.\n\n૮૦૬૪\n\n') + ' સાક્ષી હાજર.'
        passages = segment([(None, source)])
        brief = build_brief(source, 'fir.docx', passages, {})
        for p in passages:
            if any(phrase in p['source'] for phrase in ('લાલ થેલી', '૮૦૬૪', 'સાક્ષી હાજર')):
                self.assertNotIn(p['id'], brief['skip'])
