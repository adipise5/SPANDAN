"""Phase 2: a case can be replayed from its records; differences from today's code are reported."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from spandan import events, replay
from test_claims import WorkflowModels
from test_phase2_provenance import run_case


class ReplayTests(unittest.TestCase):
    def test_unchanged_record_replays_identically_with_and_without_models(self):
        with tempfile.TemporaryDirectory() as folder:
            client, case_id = run_case(folder)
            try:
                conn = sqlite3.connect(Path(folder) / 'complaints.sqlite3')
                report = replay.replay_case(conn, case_id)
                self.assertEqual(report['summary']['passages'], 3)
                self.assertEqual(report['summary']['rule_differences'], 0)
                self.assertEqual(report['summary']['version_changes'], [])
                with_models = replay.replay_case(conn, case_id, WorkflowModels())
                self.assertEqual(with_models['summary']['verdict_changes'], 0)
                self.assertEqual(with_models['summary']['english_changes'], 0)
                conn.close()
            finally:
                client.__exit__(None, None, None)

    def test_altered_record_is_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            client, case_id = run_case(folder)
            try:
                conn = sqlite3.connect(Path(folder) / 'complaints.sqlite3')
                events.register(conn)
                row = conn.execute("SELECT id, result FROM passages WHERE document_id=? AND id='H03'", (case_id,)).fetchone()
                result = json.loads(row[1])
                # Someone edits the stored English after the checks ran: the negation is gone.
                result['attempts'][0]['translations']['A'] = 'I saw his face.'
                result['rules_version'] = 'typed-anchors-v2'
                conn.execute("UPDATE passages SET result=? WHERE document_id=? AND id='H03'", (json.dumps(result), case_id))
                conn.commit()
                report = replay.replay_case(conn, case_id)
                self.assertGreaterEqual(report['summary']['rule_differences'], 1)
                self.assertIn('rules_version', report['summary']['version_changes'])
                h03 = next(p for p in report['passages'] if p['passage_id'] == 'H03')
                self.assertIn('Meaning markers', [d['check'] for d in h03['rules'][0]['differences']])
                # and the edit itself is in the event log
                self.assertGreater(conn.execute("SELECT count(*) FROM events WHERE tbl='passages' AND op='UPDATE'").fetchone()[0], 0)
                conn.close()
            finally:
                client.__exit__(None, None, None)


if __name__ == '__main__':
    unittest.main()
