"""Phase 1: the case database carries a schema version; a newer database is refused."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from spandan.store import SCHEMA_VERSION, SchemaTooNew, Store


class SchemaVersionTests(unittest.TestCase):
    def test_new_and_old_databases_are_stamped(self):
        with tempfile.TemporaryDirectory() as folder:
            Store(folder)
            with sqlite3.connect(Path(folder) / 'complaints.sqlite3') as conn:
                self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], SCHEMA_VERSION)
            Store(folder)  # reopening is a no-op

    def test_a_database_from_a_newer_version_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            Store(folder)
            with sqlite3.connect(Path(folder) / 'complaints.sqlite3') as conn:
                conn.execute(f'PRAGMA user_version = {SCHEMA_VERSION + 1}')
            with self.assertRaises(SchemaTooNew):
                Store(folder)


if __name__ == '__main__':
    unittest.main()
