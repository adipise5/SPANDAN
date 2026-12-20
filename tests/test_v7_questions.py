"""v7.3: one batched, pre-filled question card per case; a click-confirm is still checked against the original."""
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from spandan import burden
from spandan.app import create_app
from test_claims import WorkflowModels

SOURCE = 'मैंने नीली गाड़ी देखी।'


class Stubborn(WorkflowModels):
    """Model B keeps reporting an issue, so the passage reaches the officer after the repair rounds."""
    fixed = False

    def chat(self, model, role, instruction, data, schema, trace, inventory, budget):
        if role == 'Language identification':
            return schema(language='hi', confidence=0.99)
        if role == 'Independent review':
            self.review = None if Stubborn.fixed else ('object', 'blue car became red car')
        return super().chat(model, role, instruction, data, schema, trace, inventory, budget)


def wait(client, case_id, stage=None):
    for _ in range(300):
        status = client.get(f'/api/cases/{case_id}/pipeline').json()
        if status['waiting'] and stage in (None, status['stage']):
            return status
        time.sleep(.03)
    return status


class QuestionCardTests(unittest.TestCase):
    def test_card_groups_held_passages_with_span_candidates_and_defects(self):
        Stubborn.fixed = False
        with tempfile.TemporaryDirectory() as folder, \
                TestClient(create_app(folder, lambda: Stubborn(source_object='red car'))) as client:
            case_id = client.post('/api/cases', files={'file': ('report.txt', SOURCE.encode())}).json()['id']
            wait(client, case_id)
            card = client.get(f'/api/cases/{case_id}/questions').json()
            self.assertEqual(card['total'], 1)
            item = card['groups'][0]['items'][0]
            self.assertEqual(item['span']['text'], SOURCE)
            self.assertEqual(item['answer'], 'click')
            self.assertEqual(item['suggested_action'], 'confirm')
            self.assertEqual(item['best'], 'A')
            self.assertEqual(item['repair_rounds'], 2)
            self.assertTrue(any('Independent review' in d['check'] for d in item['defects']))

            # Confirm with one click: recorded as an officer choice, then verified by the checker again.
            Stubborn.fixed = True
            answer = {'document_id': item['document_id'], 'passage_id': item['passage_id'],
                      'revision': item['revision'], 'action': 'confirm', 'version': 'A'}
            result = client.post(f'/api/cases/{case_id}/questions/answers',
                                 json={'officer': 'IO Test', 'answers': [answer]}).json()
            self.assertEqual(result['applied'], 1)
            self.assertEqual(result['results'][0]['status'], 'review')
            wait(client, case_id)
            self.assertEqual(client.get(f'/api/cases/{case_id}/questions').json()['total'], 0)

            # A stale answer is refused per item, not for the whole batch.
            again = client.post(f'/api/cases/{case_id}/questions/answers',
                                json={'officer': 'IO Test', 'answers': [answer]}).json()
            self.assertEqual(again['applied'], 0)
            self.assertFalse(again['results'][0]['ok'])

    def test_confirm_without_a_version_is_refused(self):
        Stubborn.fixed = False
        with tempfile.TemporaryDirectory() as folder, \
                TestClient(create_app(folder, lambda: Stubborn(source_object='red car'))) as client:
            case_id = client.post('/api/cases', files={'file': ('report.txt', SOURCE.encode())}).json()['id']
            wait(client, case_id)
            item = client.get(f'/api/cases/{case_id}/questions').json()['groups'][0]['items'][0]
            result = client.post(f'/api/cases/{case_id}/questions/answers', json={'officer': 'IO Test', 'answers': [
                {'document_id': item['document_id'], 'passage_id': item['passage_id'], 'revision': item['revision'],
                 'action': 'confirm'}]}).json()
            self.assertEqual(result['applied'], 0)
            self.assertIn('Choose which English', result['results'][0]['error'])

    def test_burden_counts_a_card_confirm_as_a_click(self):
        Stubborn.fixed = False
        with tempfile.TemporaryDirectory() as folder:
            with TestClient(create_app(folder, lambda: Stubborn(source_object='red car'))) as client:
                case_id = client.post('/api/cases', files={'file': ('report.txt', SOURCE.encode())}).json()['id']
                wait(client, case_id)
                item = client.get(f'/api/cases/{case_id}/questions').json()['groups'][0]['items'][0]
                client.post(f'/api/cases/{case_id}/questions/answers', json={'officer': 'IO Test', 'answers': [
                    {'document_id': item['document_id'], 'passage_id': item['passage_id'],
                     'revision': item['revision'], 'action': 'confirm', 'version': 'A'}]})
            conn = sqlite3.connect(Path(folder) / 'complaints.sqlite3')
            _, rows = burden.measure(conn)
            conn.close()
            self.assertEqual(rows[0]['touches_by_kind'].get('review:choose:card'), 1)
            self.assertEqual(rows[0]['typed'], 0)
            self.assertEqual(rows[0]['clicks'], 1)


if __name__ == '__main__':
    unittest.main()
