"""Phase 2: every released English sentence traces back to a character span of the uploaded document."""
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from spandan import provenance
from spandan.app import create_app
from test_claims import WorkflowModels

TEXT = b'I saw a red car near the gate. The driver ran away. I did not see his face.'


def run_case(folder):
    client = TestClient(create_app(folder, WorkflowModels))
    client.__enter__()
    case_id = client.post('/api/cases', files={'file': ('a.txt', TEXT)}).json()['id']
    for _ in range(600):
        if client.get(f'/api/cases/{case_id}/pipeline').json()['waiting']:
            break
        time.sleep(.03)
    return client, case_id


class ProvenanceTests(unittest.TestCase):
    def test_each_released_sentence_points_at_its_source_characters(self):
        with tempfile.TemporaryDirectory() as folder:
            client, case_id = run_case(folder)
            try:
                conn = sqlite3.connect(Path(folder) / 'complaints.sqlite3')
                report = provenance.case_provenance(conn, case_id, include_text=True)
                document = conn.execute('SELECT source_text FROM documents WHERE id=?', (case_id,)).fetchone()[0]
                self.assertGreater(report['summary']['english_sentences'], 0)
                self.assertEqual(report['summary']['offset_problems'], 0)
                for record in report['english']:
                    self.assertEqual(document[record['source_start']:record['source_end']], record['source'])
                    self.assertTrue(record['offsets_ok'])
                conn.close()
            finally:
                client.__exit__(None, None, None)

    def test_fir_narrative_lines_are_located_in_the_original(self):
        from spandan import component3_api, events
        with tempfile.TemporaryDirectory() as folder:
            client, case_id = run_case(folder)
            try:
                conn = sqlite3.connect(Path(folder) / 'complaints.sqlite3')
                conn.row_factory = sqlite3.Row
                events.register(conn)
                component3_api.install(conn)
                component3_api.save(conn, case_id, 'draft', {'narrative': [
                    {'text': 'A states: The driver ran away.', 'quote': 'The driver ran away.', 'document_id': case_id,
                     'passage_id': 'H02', 'claim_ids': ['c1'], 'fact_kind': 'event'},
                    {'text': 'Invented line', 'quote': 'He had a knife.', 'document_id': case_id, 'passage_id': 'H03',
                     'claim_ids': [], 'fact_kind': 'event'}], 'fields': []})
                conn.commit()
                fir = provenance.case_provenance(conn, case_id)['fir']
                self.assertTrue(fir['narrative'][0]['quote_found'])
                start, end = fir['narrative'][0]['source_start'], fir['narrative'][0]['source_end']
                self.assertEqual(TEXT.decode()[start:end], 'The driver ran away.')
                self.assertFalse(fir['narrative'][1]['quote_found'])
                conn.close()
            finally:
                client.__exit__(None, None, None)

    def test_changed_document_text_is_flagged(self):
        with tempfile.TemporaryDirectory() as folder:
            client, case_id = run_case(folder)
            try:
                conn = sqlite3.connect(Path(folder) / 'complaints.sqlite3')
                from spandan import events
                events.register(conn)
                conn.execute("UPDATE documents SET source_text=replace(source_text, 'red', 'blue') WHERE id=?", (case_id,))
                conn.commit()
                report = provenance.case_provenance(conn, case_id)
                self.assertGreater(report['summary']['offset_problems'], 0)
                conn.close()
            finally:
                client.__exit__(None, None, None)

    def test_position_alignment_and_quote_location(self):
        row = {'document_id': 'd', 'id': 'H01', 'start': 4, 'end': 26, 'effective_source': 'Ram came. Shyam left.'}
        doc = 'xx: Ram came. Shyam left.  '
        records = provenance.passage_provenance(doc, {**row, 'end': 25},
                                                {'checked_english': 'Ram came. Shyam left.'}, include_text=True)
        self.assertEqual([r['granularity'] for r in records], ['sentence', 'sentence'])
        self.assertEqual(records[1]['source'], 'Shyam left.')
        self.assertEqual(doc[records[1]['source_start']:records[1]['source_end']], 'Shyam left.')
        self.assertEqual(provenance._locate('a  b c', 'a b'), (0, 4))
        self.assertIsNone(provenance._locate('abc', 'zzz'))


if __name__ == '__main__':
    unittest.main()
