"""Phase 2: every change to the case database lands in an append-only, hash-chained event log."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from spandan import events
from spandan.intake import segment
from spandan.store import Store

TEXT = 'The complainant said two men took his phone. He did not see their faces.'


def make_case(folder):
    store = Store(folder)
    blocks = [(1, TEXT)]
    case_id = store.create('fir.txt', TEXT.encode(), 'CASE-1', 'auto', 'en', blocks, segment(blocks))
    return store, case_id


class EventLogTests(unittest.TestCase):
    def test_writes_are_logged_and_the_chain_verifies(self):
        with tempfile.TemporaryDirectory() as folder:
            store, case_id = make_case(folder)
            with store.connection() as conn:
                conn.execute("UPDATE passages SET status='clarify' WHERE document_id=?", (case_id,))
                rows = conn.execute('SELECT tbl, op, doc FROM events ORDER BY seq').fetchall()
                result = events.verify(conn)
            kinds = {(r['tbl'], r['op']) for r in rows}
            self.assertIn(('app', 'log_started'), kinds)
            self.assertIn(('documents', 'INSERT'), kinds)
            self.assertIn(('passages', 'INSERT'), kinds)
            self.assertIn(('passages', 'UPDATE'), kinds)
            self.assertTrue(result['ok'], result)
            self.assertTrue(all(r['doc'] in (case_id, '') for r in rows))

    def test_log_holds_hashes_not_case_text(self):
        with tempfile.TemporaryDirectory() as folder:
            store, _ = make_case(folder)
            with store.connection() as conn:
                dump = ' '.join(r['data'] for r in conn.execute('SELECT data FROM events'))
            self.assertNotIn('phone', dump)
            self.assertNotIn('complainant', dump)

    def test_events_cannot_be_edited_or_deleted(self):
        with tempfile.TemporaryDirectory() as folder:
            store, _ = make_case(folder)
            with self.assertRaises(sqlite3.IntegrityError):
                with store.connection() as conn:
                    conn.execute("UPDATE events SET data='{}' WHERE seq=2")
            with self.assertRaises(sqlite3.IntegrityError):
                with store.connection() as conn:
                    conn.execute('DELETE FROM events WHERE seq=2')

    def test_tampering_around_the_triggers_is_detected(self):
        with tempfile.TemporaryDirectory() as folder:
            store, _ = make_case(folder)
            with store.connection() as conn:
                anchor = conn.execute('SELECT seq, hash FROM events ORDER BY seq DESC LIMIT 1').fetchone()
                anchor = f'{anchor[0]}:{anchor[1]}'
                self.assertTrue(events.verify(conn, anchor)['ok'])
            db = sqlite3.connect(Path(folder) / 'complaints.sqlite3')
            db.execute('DROP TRIGGER events_no_update')
            db.execute("UPDATE events SET data='{\"rowid\": 9}' WHERE seq=2")
            db.commit()
            events.register(db)
            result = events.verify(db, anchor)
            self.assertFalse(result['ok'])
            self.assertEqual(result['first_break'], 2)
            self.assertIn('events_no_update', result['missing_triggers'])
            db.close()

    def test_app_events_join_the_same_chain(self):
        with tempfile.TemporaryDirectory() as folder:
            store, case_id = make_case(folder)
            with store.connection() as conn:
                events.append(conn, 'graph', case_id, {'node': 'brief', 'seq': 1})
                self.assertTrue(events.verify(conn)['ok'])

    def test_tables_created_later_get_triggers(self):
        from spandan import component3_api
        with tempfile.TemporaryDirectory() as folder:
            store, case_id = make_case(folder)
            with store.connection() as conn:
                component3_api.install(conn)
            with store.connection() as conn:
                names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
                self.assertIn('events_guidance_records_insert', names)
                component3_api.save(conn, case_id, 'note', {'x': 1})
                self.assertEqual(conn.execute("SELECT count(*) FROM events WHERE tbl='guidance_records'").fetchone()[0], 1)
                self.assertTrue(events.verify(conn)['ok'])



class PipelineEventTests(unittest.TestCase):
    def test_graph_node_runs_are_in_the_log_beyond_the_60_entry_view(self):
        import time
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        import spandan.pipeline as pipeline
        from spandan.app import create_app
        from test_claims import WorkflowModels
        long = ' '.join(f'I saw car number {n} near the gate.' for n in range(1, 13)).encode()
        with patch.object(pipeline, 'TRANSLATE_BATCH', 1), tempfile.TemporaryDirectory() as folder, \
                TestClient(create_app(folder, WorkflowModels)) as client:
            case_id = client.post('/api/cases', files={'file': ('long.txt', long)}).json()['id']
            for _ in range(600):
                status = client.get(f'/api/cases/{case_id}/pipeline').json()
                if status['waiting']:
                    break
                time.sleep(.03)
            conn = sqlite3.connect(Path(folder) / 'complaints.sqlite3')
            events.register(conn)
            graph = conn.execute("SELECT data FROM events WHERE tbl='app' AND op='graph' AND doc=?", (case_id,)).fetchall()
            nodes = [__import__('json').loads(d)['node'] for (d,) in graph]
            self.assertIn('brief', nodes)
            self.assertGreater(nodes.count('translate'), 1)
            self.assertEqual(len(nodes), len([e for e in status['log']]) if len(status['log']) < 60 else len(nodes))
            self.assertTrue(events.verify(conn)['ok'])
            conn.close()


if __name__ == '__main__':
    unittest.main()
