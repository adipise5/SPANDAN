"""Append-only, hash-chained event log of every change to the case database (Phase 2, O1).

    python -m spandan.events verify --data <data folder>    # recompute the chain; exit 1 on any break
    python -m spandan.events anchor --data <data folder>    # print the head (seq, hash) to record outside the machine
    python -m spandan.events show --data <data folder> --case <id> [--limit N]

How it works. SQLite triggers on the case tables append one row to `events` for every INSERT, UPDATE and DELETE,
inside the same transaction as the change, so no write path in the code can skip it. A row holds the table, the
operation, the document or case id, the time (milliseconds, UTC) and a sha256 of the whole changed row (content is
hashed, not copied: the log adds no case text). Each event's hash covers the previous event's hash, so editing,
reordering or deleting any event breaks every later hash. The `events` table itself refuses UPDATE and DELETE.
Application events (graph node runs, officer actions) are appended through `append()` with the same chain.

What it does not do. Someone with write access to the database file can drop the triggers and rebuild a consistent
chain. That is detected only against an anchor kept elsewhere: record `anchor` output (seq and hash) in the station
register or send it to a supervisor at the end of each day; `verify --anchor SEQ:HASH` then proves the history up to
that point is unchanged.
"""

import argparse
import hashlib
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

GENESIS = 'genesis'

# Tables whose every change is logged, and the column that names the case or document.
TRACKED = {
    'documents': 'id', 'passages': 'document_id', 'reviews': 'document_id', 'feedback': 'document_id',
    'claim_decisions': 'case_id', 'document_classifications': 'document_id', 'witness_statements': 'case_id',
    'guidance_records': 'case_id', 'evidence_runs': 'case_id', 'evidence_facts': 'case_id',
    'evidence_revisions': 'case_id', 'investigation_evidence': 'case_id', 'evidence_custody': 'evidence_id',
    'case_access': 'case_id', 'case_commands': 'case_id',
}

SCHEMA = '''
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL, tbl TEXT NOT NULL, op TEXT NOT NULL, doc TEXT, data TEXT NOT NULL,
    prev TEXT NOT NULL, hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_doc ON events(doc);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
'''


def sha256(value):
    if value is None:
        value = b''
    elif isinstance(value, str):
        value = value.encode('utf-8')
    elif not isinstance(value, (bytes, bytearray, memoryview)):
        value = str(value).encode('utf-8')
    return hashlib.sha256(bytes(value)).hexdigest()


def register(conn):
    """Make sha256() available to the triggers on this connection."""
    conn.create_function('sha256', 1, sha256, deterministic=True)


def link(prev, tbl, op, doc, at, data):
    return sha256(f'{prev}|{tbl}|{op}|{doc or ""}|{at}|{data}')


def _row_expression(conn, table, alias):
    parts = []
    for column in conn.execute(f'PRAGMA table_info({table})'):
        name, declared = column[1], (column[2] or '').upper()
        parts.append(f'hex({alias}.{name})' if 'BLOB' in declared else f'{alias}.{name}')
    return f"sha256(json_array({', '.join(parts)}))"


def _trigger_sql(conn, table, key, op):
    alias = 'OLD' if op == 'DELETE' else 'NEW'
    data = f"json_object('rowid', {alias}.rowid, 'row_sha256', {_row_expression(conn, table, alias)})"
    doc = f"ifnull({alias}.{key}, '')"
    return f'''
CREATE TRIGGER IF NOT EXISTS events_{table}_{op.lower()} AFTER {op} ON {table}
BEGIN
    INSERT INTO events (at, tbl, op, doc, data, prev, hash)
    SELECT t.at, '{table}', '{op}', {doc}, t.data, t.prev,
           sha256(t.prev || '|{table}|{op}|' || {doc} || '|' || t.at || '|' || t.data)
    FROM (SELECT strftime('%Y-%m-%dT%H:%M:%fZ', 'now') AS at, {data} AS data,
                 ifnull((SELECT hash FROM events ORDER BY seq DESC LIMIT 1), '{GENESIS}') AS prev) AS t;
END;'''


def install(conn):
    """Create the log and a trigger for each tracked table that exists. Returns the tracked tables still missing."""
    conn.executescript(SCHEMA)
    existing = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    triggers = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    for table, key in TRACKED.items():
        if table not in existing:
            continue
        for op in ('INSERT', 'UPDATE', 'DELETE'):
            if f'events_{table}_{op.lower()}' not in triggers:
                conn.executescript(_trigger_sql(conn, table, key, op))
    return sorted(set(TRACKED) - existing)


def append(conn, kind, doc, data):
    """An application event (graph node run, officer action), chained like the trigger rows."""
    at = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'
    body = json.dumps(data, sort_keys=True, ensure_ascii=False, default=str)
    row = conn.execute('SELECT hash FROM events ORDER BY seq DESC LIMIT 1').fetchone()
    prev = row[0] if row else GENESIS
    conn.execute('INSERT INTO events (at, tbl, op, doc, data, prev, hash) VALUES (?, ?, ?, ?, ?, ?, ?)',
                 (at, 'app', kind, doc or '', body, prev, link(prev, 'app', kind, doc or '', at, body)))


def verify(conn, anchor=None):
    """Recompute the chain. Returns {ok, events, head, first_break, missing_triggers, anchor_ok}."""
    prev, count, head, broken = GENESIS, 0, None, None
    for seq, at, tbl, op, doc, data, stored_prev, stored in conn.execute(
            'SELECT seq, at, tbl, op, doc, data, prev, hash FROM events ORDER BY seq'):
        count += 1
        if stored_prev != prev or link(stored_prev, tbl, op, doc, at, data) != stored:
            broken = broken or seq
        prev, head = stored, (seq, stored)
    existing = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    triggers = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    missing = sorted(f'events_{t}_{op}' for t in TRACKED if t in existing for op in ('insert', 'update', 'delete')
                     if f'events_{t}_{op}' not in triggers)
    missing += [t for t in ('events_no_update', 'events_no_delete') if t not in triggers]
    anchor_ok = None
    if anchor:
        seq, value = anchor.split(':', 1)
        row = conn.execute('SELECT hash FROM events WHERE seq=?', (int(seq),)).fetchone()
        anchor_ok = bool(row) and row[0] == value
    ok = broken is None and not missing and anchor_ok is not False
    return {'ok': ok, 'events': count, 'head': head, 'first_break': broken, 'missing_triggers': missing,
            'anchor_ok': anchor_ok}


def _connect(folder):
    conn = sqlite3.connect(Path(folder) / 'complaints.sqlite3')
    register(conn)
    return conn


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('command', choices=['verify', 'anchor', 'show'])
    parser.add_argument('--data', default='data')
    parser.add_argument('--anchor', help='SEQ:HASH recorded earlier with the anchor command')
    parser.add_argument('--case')
    parser.add_argument('--limit', type=int, default=50)
    args = parser.parse_args(argv)
    conn = _connect(args.data)
    if args.command == 'verify':
        result = verify(conn, args.anchor)
        print(json.dumps(result, indent=1))
        sys.exit(0 if result['ok'] else 1)
    if args.command == 'anchor':
        row = conn.execute('SELECT seq, hash, at FROM events ORDER BY seq DESC LIMIT 1').fetchone()
        print(f'{row[0]}:{row[1]}  ({row[2]})' if row else 'no events yet')
        return
    rows = conn.execute('SELECT seq, at, tbl, op, data FROM events WHERE doc=? ORDER BY seq DESC LIMIT ?',
                        (args.case, args.limit)).fetchall()
    for seq, at, tbl, op, data in reversed(rows):
        print(seq, at, tbl, op, data)


if __name__ == '__main__':
    main()
