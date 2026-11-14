import hashlib
import json
import shutil
import subprocess
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from spandan.app import create_app
from spandan.component3 import load_release
from spandan.component3_api import Run, bind_incident
from spandan.kb.pipeline import build_kb
from spandan.pilot import Pilot, password_hash
from test_claims import WorkflowModels
from test_kb import KBTestCase


class PilotTests(KBTestCase):
    def test_four_workspaces_scope_cases_and_preserve_review_roles(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            kb = self.make_root(folder)
            self.write_complete_synthetic_kb(kb)
            build_kb(kb)
            accounts = root / 'accounts.json'
            password = 'only-for-this-test'
            accounts.write_text(json.dumps({'bootstrap': {'role': 'admin', 'password_hash': password_hash(password)}}))
            env = {'SPANDAN_MODE': 'pilot', 'SPANDAN_PILOT_ACCOUNTS': str(accounts),
                   'SPANDAN_KB_REVIEW_KEY': '', 'SPANDAN_KB_REVIEW_DIR': str(kb)}
            with patch.dict('os.environ', env), TestClient(create_app(root / 'data', WorkflowModels)) as client:
                self.assertEqual(client.get('/').status_code, 200)
                self.assertEqual(client.get('/api/accounts').status_code, 401)
                admin = ('bootstrap', password)
                for username, role, station in [('io', 'officer', 'alpha'), ('peer', 'officer', 'alpha'),
                                                ('outside', 'officer', 'beta'), ('reviewer', 'legal', None),
                                                ('linguist', 'translator', None)]:
                    response = client.post('/api/accounts', auth=admin, json={
                        'username': username, 'role': role, 'station': station, 'password': password,
                    })
                    self.assertEqual(response.status_code, 201, response.text)
                self.assertEqual(client.get('/api/cases', auth=admin).status_code, 403)
                io = ('io', password)
                response = client.post('/api/cases', auth=io, files={'file': ('case.txt', b'I saw a bicycle.')})
                self.assertEqual(response.status_code, 202, response.text)
                case = '/api/cases/' + response.json()['id']
                share = case + '/investigation/access'
                self.assertEqual(client.get(case, auth=('peer', password)).status_code, 404)
                self.assertEqual(client.post(share, auth=io, json={'action': 'grant', 'principal': 'outside'}).status_code, 422)
                for username in ('peer', 'reviewer', 'linguist'):
                    self.assertEqual(client.post(share, auth=io, json={'action': 'grant', 'principal': username}).status_code, 200)
                self.assertEqual(client.get(case, auth=('peer', password)).status_code, 200)
                self.assertEqual(client.get('/api/cases', auth=('outside', password)).json(), [])
                reviewer, linguist = ('reviewer', password), ('linguist', password)
                self.assertEqual(client.get(case + '/guidance', auth=reviewer).status_code, 200)
                self.assertEqual(client.post(case + '/guidance/register', auth=reviewer, json={}).status_code, 403)
                self.assertEqual(client.get(case + '/original', auth=linguist).status_code, 403)
                self.assertEqual(client.get(case + '/translation-review', auth=linguist).status_code, 200)
                self.assertEqual(client.get('/api/kb-review', auth=linguist).status_code, 403)
                quality = case + '/quality'
                self.assertEqual(client.get(quality, auth=('outside', password)).status_code, 404)
                self.assertEqual(client.get(quality, auth=linguist).status_code, 403)
                metrics = client.get(quality, auth=reviewer).json()
                self.assertEqual(metrics['checks']['intake']['total'], 1)
                for _ in range(100):
                    if not client.get(case + '/graph', auth=reviewer).json()['pending']:
                        break
                    time.sleep(.04)
                else:
                    self.fail('Complaint processing did not finish.')
                search = {'topic': 'evidence', 'detail': 'detail-absent-from-this-case'}
                answer = client.post(quality + '/question', auth=reviewer, json=search).json()
                self.assertEqual((answer['status'], answer['sources']), ('unavailable', []))
                feedback = {**search, 'fingerprint': answer['fingerprint'],
                            'outcome': 'needs_correction', 'category': 'missing_evidence'}
                result = client.post(quality + '/feedback', auth=reviewer, json=feedback)
                self.assertEqual(result.status_code, 200, result.text)
                self.assertEqual(client.post(quality + '/feedback', auth=reviewer, json=feedback).status_code, 200)
                answer = client.post(quality + '/question', auth=reviewer, json=search).json()
                self.assertEqual(answer['status'], 'needs_review')
                self.assertEqual(answer['corrections'], [{'category': 'missing_evidence', 'count': 1}])
                stale = {**feedback, 'fingerprint': '0' * 64}
                self.assertEqual(client.post(quality + '/feedback', auth=reviewer, json=stale).status_code, 409)
                entry = client.get('/api/kb-review', auth=reviewer).json()['entries'][0]
                review = {'table': 'law/provisions.jsonl', 'rule_id': entry['id'],
                          'fingerprint': entry['fingerprint'], 'outcome': 'verified', 'note': 'Checked citation.'}
                result = client.post('/api/kb-review', auth=reviewer, json=review)
                self.assertEqual(result.status_code, 201, result.text)
                self.assertEqual(result.json()['reviewer'], 'reviewer')
                self.assertEqual(client.post('/api/kb-review', auth=reviewer,
                                             json=review | {'fingerprint': '0' * 64}).status_code, 409)
                response = client.post('/api/session', json={'username': 'linguist', 'password': password})
                self.assertIn('HttpOnly', response.headers['set-cookie'])
                self.assertEqual(client.get('/api/session').json()['principal']['role'], 'translator')
                token = client.cookies.get('spandan_session')
                self.assertEqual(client.delete('/api/session').status_code, 200)
                self.assertIsNone(client.get('/api/session', headers={
                    'Cookie': 'spandan_session=' + token}).json()['principal'])
                self.assertEqual(client.patch('/api/accounts/linguist', auth=admin, json={'enabled': False}).status_code, 200)
                self.assertEqual(client.get(case + '/translation-review', auth=linguist).status_code, 401)

    @unittest.skipUnless(shutil.which('openssl'), 'OpenSSL required')
    def test_review_signature_and_table_integrity(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self.make_root(folder)
            self.write_complete_synthetic_kb(root)
            self.assertTrue(build_kb(root).ok)
            private_key, public_key = Path(folder) / 'private.pem', Path(folder) / 'public.pem'
            subprocess.run(['openssl', 'genpkey', '-algorithm', 'RSA', '-out', str(private_key)],
                           check=True, capture_output=True)
            subprocess.run(['openssl', 'pkey', '-in', str(private_key), '-pubout', '-out', str(public_key)],
                           check=True, capture_output=True)
            pilot = Pilot({}, public_key.read_bytes())
            with self.assertRaises(FileNotFoundError):
                load_release(root, pilot)
            manifest_path = root / 'RELEASE.json'
            manifest = json.loads(manifest_path.read_bytes())
            manifest.update(status='approved', reviewed_by='Synthetic reviewer')
            manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
            subprocess.run(['openssl', 'dgst', '-sha256', '-sign', str(private_key),
                            '-out', str(root / 'RELEASE.sig'), str(manifest_path)], check=True)
            self.assertEqual(load_release(root, pilot)[2]['law/provisions.jsonl'], [])
            table = root / 'law/provisions.jsonl'
            original = table.read_bytes()
            table.write_bytes(original + b'\n')
            with self.assertRaises(ValueError):
                load_release(root, pilot)
            table.write_bytes(original)
            manifest_path.write_bytes(manifest_path.read_bytes() + b'\n')
            with self.assertRaisesRegex(ValueError, 'signature'):
                load_release(root, pilot)

    def test_pilot_requires_sign_in_and_role_and_separates_data(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            accounts = root / 'accounts.json'
            accounts.write_text(json.dumps({
                user: {'role': role, 'sha256': hashlib.sha256(secret.encode()).hexdigest()}
                for user, role, secret in [('one', 'officer', 'test-only'), ('two', 'approver', 'test-approval')]
            }), encoding='utf-8')
            key = root / 'public.pem'
            key.write_bytes(b'test key placeholder')
            data = root / 'data'
            with patch.dict('os.environ', {'SPANDAN_MODE': 'pilot', 'SPANDAN_PILOT_ACCOUNTS': str(accounts),
                                           'SPANDAN_KB_REVIEW_KEY': str(key)}):
                with TestClient(create_app(data, WorkflowModels)) as client:
                    self.assertEqual(client.get('/').status_code, 401)
                    self.assertEqual(client.get('/api/cases', auth=('one', 'wrong')).status_code, 401)
                    self.assertEqual(client.get('/api/cases', auth=('one', 'test-only')).status_code, 200)
                    created = client.post('/api/cases', auth=('one', 'test-only'),
                                          files={'file': ('case.txt', b'I saw a bicycle.')})
                    self.assertEqual(created.status_code, 202)
                    case = created.json()['id']
                    self.assertEqual(client.get('/api/cases/' + case, auth=('two', 'test-approval')).status_code, 404)
                    response = client.post('/api/cases/' + case + '/guidance/approve', auth=('one', 'test-only'),
                                           json={'draft_id': '0' * 32, 'officer': 'two'})
                    self.assertEqual(response.status_code, 403)
                    response = client.post('/api/cases/' + case + '/investigation/access', auth=('one', 'test-only'),
                                           json={'action': 'grant', 'principal': 'two'})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(client.get('/api/cases/' + case, auth=('two', 'test-approval')).status_code, 200)
            with patch.dict('os.environ', {'SPANDAN_MODE': 'demo'}):
                with self.assertRaisesRegex(ValueError, 'separate data folder'):
                    with TestClient(create_app(data, WorkflowModels)):
                        pass

    def test_incident_requires_current_cleared_claims_and_matching_date(self):
        graph = {
            'claims': [{'id': 'a', 'status': 'verified', 'handoff': True, 'evidentiality': 'direct',
                        'certainty': 'certain'}, {'id': 'b', 'status': 'escalated', 'handoff': False}],
            'events': [{'id': 'event', 'claim_id': 'a', 'polarity': 'affirmed',
                        'time': {'start': '2026-10-05T09:00:00+05:30', 'end': '2026-10-05T09:00:00+05:30'}}],
        }
        body = Run(officer='spoofed', anchor_event='event', incident_claims=['a'], incident_reason='Same location.',
                   offence_date=date(2026, 10, 5))
        self.assertEqual(bind_incident(graph, body, 'signed-in')['officer'], 'signed-in')
        with self.assertRaises(HTTPException):
            bind_incident(graph, body.model_copy(update={'incident_claims': ['a', 'b']}), 'signed-in')
        with self.assertRaises(HTTPException):
            bind_incident(graph, body.model_copy(update={'offence_date': date(2026, 10, 6)}), 'signed-in')
