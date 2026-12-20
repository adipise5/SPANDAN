import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .rules import digest


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _decoded(row, *fields):
    result = dict(row)
    for field in fields:
        if result[field] is not None:
            result[field] = json.loads(result[field])
    return result


class Conflict(ValueError):
    pass


# What the uploader says the document is. Nothing about registration is ever inferred from the text: a document is a
# registered FIR only when an officer said so, and a document with no declaration is 'uncertain' and unconfirmed.
DOCUMENT_STATUSES = ('complaint', 'draft_fir', 'registered_fir', 'uncertain')

# Evidence layer (spandan/evidence.py). Fact versions, revisions and run-to-fact links are append-only: triggers refuse
# any UPDATE or DELETE, so an officer correction is always a new version and the earlier one stays readable.
EVIDENCE_SCHEMA = '''
    CREATE TABLE IF NOT EXISTS document_classifications (
        document_id TEXT NOT NULL REFERENCES documents(id), revision INTEGER NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('complaint', 'draft_fir', 'registered_fir', 'uncertain')),
        confirmed INTEGER NOT NULL, officer TEXT, reason TEXT, created_at TEXT NOT NULL,
        PRIMARY KEY(document_id, revision)
    );
    CREATE TABLE IF NOT EXISTS evidence_runs (
        id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES documents(id),
        document_id TEXT NOT NULL REFERENCES documents(id), input_hash TEXT NOT NULL,
        attempt INTEGER NOT NULL, version TEXT NOT NULL, status TEXT NOT NULL, plan TEXT NOT NULL,
        models TEXT, summary TEXT, created_at TEXT NOT NULL, finished_at TEXT
    );
    CREATE INDEX IF NOT EXISTS evidence_run_document ON evidence_runs(document_id);
    CREATE INDEX IF NOT EXISTS evidence_run_case ON evidence_runs(case_id);
    CREATE TABLE IF NOT EXISTS evidence_chunks (
        run_id TEXT NOT NULL REFERENCES evidence_runs(id), idx INTEGER NOT NULL, reuse_key TEXT NOT NULL,
        status TEXT NOT NULL, result TEXT NOT NULL, created_at TEXT NOT NULL,
        PRIMARY KEY(run_id, idx)
    );
    CREATE INDEX IF NOT EXISTS evidence_chunk_reuse ON evidence_chunks(reuse_key);
    CREATE TABLE IF NOT EXISTS evidence_facts (
        fact_id TEXT NOT NULL, version INTEGER NOT NULL, case_id TEXT NOT NULL, document_id TEXT NOT NULL,
        passage_id TEXT NOT NULL, passage_revision INTEGER NOT NULL, kind TEXT NOT NULL, value TEXT NOT NULL,
        role TEXT, date TEXT, source TEXT NOT NULL, attributes TEXT NOT NULL, provenance TEXT NOT NULL,
        verification TEXT NOT NULL, status TEXT NOT NULL, origin TEXT NOT NULL, action TEXT NOT NULL,
        actor TEXT, reason TEXT, changes TEXT, run_id TEXT, created_at TEXT NOT NULL,
        PRIMARY KEY(fact_id, version)
    );
    CREATE INDEX IF NOT EXISTS evidence_fact_case ON evidence_facts(case_id);
    CREATE TABLE IF NOT EXISTS evidence_run_facts (
        run_id TEXT NOT NULL REFERENCES evidence_runs(id), fact_id TEXT NOT NULL,
        PRIMARY KEY(run_id, fact_id)
    );
    CREATE TABLE IF NOT EXISTS evidence_revisions (
        case_id TEXT NOT NULL REFERENCES documents(id), revision INTEGER NOT NULL, created_at TEXT NOT NULL,
        cause TEXT NOT NULL, actor TEXT, detail TEXT NOT NULL,
        PRIMARY KEY(case_id, revision)
    );
    CREATE TRIGGER IF NOT EXISTS evidence_facts_no_update BEFORE UPDATE ON evidence_facts
        BEGIN SELECT RAISE(ABORT, 'Evidence fact versions are immutable.'); END;
    CREATE TRIGGER IF NOT EXISTS evidence_facts_no_delete BEFORE DELETE ON evidence_facts
        BEGIN SELECT RAISE(ABORT, 'Evidence fact versions are immutable.'); END;
    CREATE TRIGGER IF NOT EXISTS evidence_run_facts_no_update BEFORE UPDATE ON evidence_run_facts
        BEGIN SELECT RAISE(ABORT, 'Evidence run links are immutable.'); END;
    CREATE TRIGGER IF NOT EXISTS evidence_run_facts_no_delete BEFORE DELETE ON evidence_run_facts
        BEGIN SELECT RAISE(ABORT, 'Evidence run links are immutable.'); END;
    CREATE TRIGGER IF NOT EXISTS evidence_revisions_no_update BEFORE UPDATE ON evidence_revisions
        BEGIN SELECT RAISE(ABORT, 'Evidence revisions are immutable.'); END;
    CREATE TRIGGER IF NOT EXISTS evidence_revisions_no_delete BEFORE DELETE ON evidence_revisions
        BEGIN SELECT RAISE(ABORT, 'Evidence revisions are immutable.'); END;
    CREATE TRIGGER IF NOT EXISTS document_classifications_no_update BEFORE UPDATE ON document_classifications
        BEGIN SELECT RAISE(ABORT, 'Document classifications are append-only.'); END;
    CREATE TRIGGER IF NOT EXISTS document_classifications_no_delete BEFORE DELETE ON document_classifications
        BEGIN SELECT RAISE(ABORT, 'Document classifications are append-only.'); END;
'''


def classification(conn, doc_id):
    """The latest declared status of a document. A document nobody classified is 'uncertain' and unconfirmed."""
    row = conn.execute('SELECT * FROM document_classifications WHERE document_id=? ORDER BY revision DESC LIMIT 1',
                       (doc_id,)).fetchone()
    if row is None:
        return {'status': 'uncertain', 'confirmed': False, 'revision': 0, 'officer': None, 'at': None}
    return {'status': row['status'], 'confirmed': bool(row['confirmed']), 'revision': row['revision'],
            'officer': row['officer'], 'at': row['created_at']}


def transcription_result(reason):
    return encode({'verdict': 'clarify', 'slot': 'transcription', 'attempts': [],
                   'reason': reason, 'question': 'Compare the text with the original before continuing.'})


# Phase 1: the database records its schema version (PRAGMA user_version). 0 is any database from before Phase 1; the
# migrations below bring it to SCHEMA_VERSION. A database written by a newer SPANDAN is refused instead of being
# silently half-read by an older one.
SCHEMA_VERSION = 2  # 2 (Phase 2): hash-chained event log, spandan/events.py


from . import events  # noqa: E402


class SchemaTooNew(RuntimeError):
    """The case database was written by a newer SPANDAN than this one."""


class Store:
    def __init__(self, folder):
        self.folder = Path(folder).resolve()
        self.folder.mkdir(parents=True, exist_ok=True)
        self.database = self.folder / 'complaints.sqlite3'
        with self.connection() as conn:
            conn.executescript('''
                PRAGMA journal_mode = WAL;
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY, case_ref TEXT NOT NULL, filename TEXT NOT NULL,
                    format TEXT NOT NULL, original BLOB NOT NULL, sha256 TEXT NOT NULL,
                    received_at TEXT NOT NULL, source_text TEXT NOT NULL,
                    mode TEXT NOT NULL, officer_language TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS case_stations (
                    case_id TEXT PRIMARY KEY REFERENCES documents(id), station TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS statement_dates (
                    document_id TEXT PRIMARY KEY REFERENCES documents(id), statement_date TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS passages (
                    document_id TEXT NOT NULL REFERENCES documents(id), id TEXT NOT NULL,
                    ordinal INTEGER NOT NULL, page INTEGER, start INTEGER NOT NULL, end INTEGER NOT NULL,
                    source TEXT NOT NULL, effective_source TEXT NOT NULL, language_override TEXT,
                    revision INTEGER NOT NULL DEFAULT 1, status TEXT NOT NULL DEFAULT 'queued',
                    result TEXT, PRIMARY KEY(document_id, id)
                );
                CREATE INDEX IF NOT EXISTS passage_queue ON passages(status);
                CREATE TABLE IF NOT EXISTS runs (
                    document_id TEXT NOT NULL, passage_id TEXT NOT NULL, revision INTEGER NOT NULL,
                    created_at TEXT NOT NULL, input TEXT NOT NULL, result TEXT NOT NULL,
                    PRIMARY KEY(document_id, passage_id, revision),
                    FOREIGN KEY(document_id, passage_id) REFERENCES passages(document_id, id)
                );
                CREATE TABLE IF NOT EXISTS reviews (
                    document_id TEXT NOT NULL, passage_id TEXT NOT NULL, revision INTEGER NOT NULL,
                    created_at TEXT NOT NULL, officer TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL,
                    PRIMARY KEY(document_id, passage_id, revision),
                    FOREIGN KEY(document_id, passage_id) REFERENCES passages(document_id, id)
                );
                CREATE TABLE IF NOT EXISTS feedback (
                    id TEXT PRIMARY KEY, document_id TEXT NOT NULL, passage_id TEXT NOT NULL,
                    revision INTEGER NOT NULL, created_at TEXT NOT NULL, officer TEXT NOT NULL,
                    kind TEXT NOT NULL, detail TEXT NOT NULL,
                    FOREIGN KEY(document_id, passage_id) REFERENCES passages(document_id, id)
                );
                CREATE TABLE IF NOT EXISTS witness_statements (
                    document_id TEXT PRIMARY KEY REFERENCES documents(id),
                    case_id TEXT NOT NULL REFERENCES documents(id), reporter TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS witness_case ON witness_statements(case_id);
                CREATE TABLE IF NOT EXISTS claim_runs (
                    document_id TEXT NOT NULL, passage_id TEXT NOT NULL, revision INTEGER NOT NULL,
                    created_at TEXT NOT NULL, result TEXT NOT NULL,
                    PRIMARY KEY(document_id, passage_id, revision),
                    FOREIGN KEY(document_id, passage_id) REFERENCES passages(document_id, id)
                );
                CREATE TABLE IF NOT EXISTS claim_run_archive (
                    document_id TEXT NOT NULL, passage_id TEXT NOT NULL, revision INTEGER NOT NULL,
                    created_at TEXT NOT NULL, result TEXT NOT NULL, decision_id TEXT NOT NULL,
                    FOREIGN KEY(document_id, passage_id) REFERENCES passages(document_id, id)
                );
                CREATE TABLE IF NOT EXISTS claim_decisions (
                    id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES documents(id),
                    target TEXT NOT NULL, created_at TEXT NOT NULL, detail TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS claim_decision_case ON claim_decisions(case_id);
            ''')
            version = conn.execute('PRAGMA user_version').fetchone()[0]
            if version > SCHEMA_VERSION:
                raise SchemaTooNew(f'{self.database} has schema version {version}; this SPANDAN reads up to '
                                   f'{SCHEMA_VERSION}. Use the newer version, or a new data folder.')
            # Migration to 1 (v2-era databases lack the OCR flag); idempotent, so it is safe on any version-0 file.
            if 'ocr' not in {row['name'] for row in conn.execute('PRAGMA table_info(passages)')}:
                conn.execute('ALTER TABLE passages ADD COLUMN ocr INTEGER NOT NULL DEFAULT 0')
            conn.executescript(EVIDENCE_SCHEMA)
            # Migration to 2: the append-only event log and its triggers (tables other modules create later get their
            # triggers on the next connection, see connection()).
            self._untracked = events.install(conn)
            if version < 2:
                events.append(conn, 'log_started', None, {
                    'schema_from': version, 'rows_before_log': {
                        t: conn.execute(f'SELECT count(*) FROM {t}').fetchone()[0] for t in events.TRACKED
                        if t not in self._untracked}})
            if version < SCHEMA_VERSION:
                conn.execute(f'PRAGMA user_version = {SCHEMA_VERSION}')

    @contextmanager
    def connection(self):
        conn = sqlite3.connect(self.database, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA foreign_keys = ON')
        events.register(conn)
        if getattr(self, '_untracked', None):
            # A tracked table created by another module since the last check gets its triggers now.
            existing = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if existing & set(self._untracked):
                self._untracked = events.install(conn)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def recover(self):
        with self.connection() as conn:
            conn.execute("UPDATE passages SET status = 'queued' WHERE status = 'running'")

    def create(self, filename, data, case_ref, mode, officer_language, blocks, passages, parent=None, reporter=None,
               source_language=None, owner=None, on_create=None, *, statement_date=None, defer_ocr=False,
               document_status=None):
        if document_status is not None and document_status not in DOCUMENT_STATUSES:
            raise ValueError('Unknown document status.')
        doc_id = uuid4().hex
        with self.connection() as conn:
            conn.execute('INSERT INTO documents VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                         (doc_id, case_ref, filename, Path(filename).suffix.lstrip('.').lower(), data,
                          digest(data), now(), '\n\n'.join(block for _, block in blocks), mode, officer_language))
            # An upload that names no status is 'uncertain' and unconfirmed; the text is never used to guess.
            conn.execute('INSERT INTO document_classifications VALUES (?, 1, ?, ?, ?, NULL, ?)',
                         (doc_id, document_status or 'uncertain', document_status is not None, owner, now()))
            if statement_date:
                conn.execute('INSERT INTO statement_dates VALUES (?, ?)', (doc_id, statement_date.isoformat()))
            if parent:
                conn.execute('INSERT INTO witness_statements VALUES (?, ?, ?)', (doc_id, parent, reporter))
            elif owner:
                conn.execute('INSERT INTO case_access VALUES (?, ?, ?)', (doc_id, owner, 'owner'))
            conn.executemany('''
                INSERT INTO passages
                (document_id, id, ordinal, page, start, end, source, effective_source, language_override,
                 ocr, status, result)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', [(doc_id, p['id'], index, p['page'], p['start'], p['end'], p['source'], p['normalized'],
                   source_language, bool(p.get('ocr')),
                   ('ocr_pending' if defer_ocr else 'clarify') if p.get('ocr') else 'queued',
                   transcription_result('The source is a scan or photo and needs transcription review.')
                   if p.get('ocr') and not defer_ocr else None)
                  for index, p in enumerate(passages, 1)])
            if on_create:
                on_create(conn, doc_id)
        return doc_id

    def process_ocr_page(self, case_id):
        from .intake import MAX_TEXT, ocr_page, segment

        with self.connection() as conn:
            job = conn.execute('''
                SELECT p.*, d.filename, d.original FROM passages p JOIN documents d ON d.id=p.document_id
                WHERE p.status='ocr_pending' AND (d.id=? OR d.id IN (
                    SELECT document_id FROM witness_statements WHERE case_id=?))
                ORDER BY d.rowid, p.ordinal LIMIT 1
            ''', (case_id, case_id)).fetchone()
        if not job:
            return False
        try:
            text = ocr_page(job['filename'], job['original'], job['page'], job['language_override'] or '')
        except (ValueError, OSError):
            text = ''
        if len(text) > MAX_TEXT:
            text = ''
        parts = segment([(job['page'], text or '')], scanned_pages={job['page']})
        with self.connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute('SELECT ordinal, revision, status FROM passages WHERE document_id=? AND id=?',
                               (job['document_id'], job['id'])).fetchone()
            if not row or row['status'] != 'ocr_pending' or row['revision'] != job['revision']:
                return True
            ids = [p['id'] for p in conn.execute('SELECT id FROM passages WHERE document_id=?', (job['document_id'],))]
            start_id = max(int(key[1:]) for key in ids)
            remaining = 250 - len(ids)
            if len(parts) - 1 > remaining:
                parts = segment([(job['page'], '')], scanned_pages={job['page']})
            reason = ('Compare the OCR draft with the original page.' if parts[0]['source'] else
                      'No reliable OCR draft is available. Transcribe the original page.')
            result = transcription_result(reason)
            first, *rest = parts
            conn.execute("UPDATE passages SET source=?, effective_source=?, status='clarify', result=? "
                         'WHERE document_id=? AND id=?',
                         (first['source'], first['normalized'], result, job['document_id'], job['id']))
            if rest:
                conn.execute('UPDATE passages SET ordinal=ordinal+? WHERE document_id=? AND ordinal>?',
                             (len(rest), job['document_id'], row['ordinal']))
                conn.executemany('''
                    INSERT INTO passages (document_id, id, ordinal, page, start, end, source, effective_source,
                                          language_override, ocr, status, result)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'clarify', ?)
                ''', [(job['document_id'], f'H{start_id + i:02d}', row['ordinal'] + i, job['page'],
                       job['start'], job['end'], part['source'], part['normalized'], job['language_override'], result)
                      for i, part in enumerate(rest, 1)])
        return True

    def claim(self, case_id):
        """Take the next queued passage of a case (complaint or witness statement) for verification."""
        with self.connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute('''
                SELECT p.*, d.sha256 AS document_hash, d.officer_language
                FROM passages p JOIN documents d ON d.id = p.document_id
                WHERE p.status = 'queued' AND (p.document_id = ? OR p.document_id IN (
                    SELECT document_id FROM witness_statements WHERE case_id = ?))
                ORDER BY p.rowid LIMIT 1
            ''', (case_id, case_id)).fetchone()
            if row is None:
                return None
            conn.execute("UPDATE passages SET status='running' WHERE document_id=? AND id=?",
                         (row['document_id'], row['id']))
            peers = conn.execute('''
                SELECT id, ordinal, effective_source FROM passages WHERE document_id=?
                AND (ocr=0 OR result IS NULL OR json_extract(result, '$.slot') IS NOT 'transcription')
                ORDER BY ordinal
            ''', (row['document_id'],)).fetchall()
            return dict(row), [dict(peer) for peer in peers]

    def claim_review(self, case_id, limit=40):
        """Take translated passages (status 'review') for the checker. They are marked running, so a crash puts
        them back in the queue and they are translated again rather than lost."""
        with self.connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            rows = conn.execute('''
                SELECT p.*, d.sha256 AS document_hash, d.officer_language
                FROM passages p JOIN documents d ON d.id = p.document_id
                WHERE p.status = 'review' AND (p.document_id = ? OR p.document_id IN (
                    SELECT document_id FROM witness_statements WHERE case_id = ?))
                ORDER BY p.rowid LIMIT ?
            ''', (case_id, case_id, limit)).fetchall()
            for row in rows:
                conn.execute("UPDATE passages SET status='running' WHERE document_id=? AND id=? AND revision=?",
                             (row['document_id'], row['id'], row['revision']))
        return [(dict(row), json.loads(row['result'])) for row in rows]

    def release(self, passage):
        """Return a claimed passage to the queue without a result."""
        with self.connection() as conn:
            conn.execute("UPDATE passages SET status='queued' WHERE document_id=? AND id=? AND revision=? AND status='running'",
                         (passage['document_id'], passage['id'], passage['revision']))

    def finish(self, passage, result):
        key = (passage['document_id'], passage['id'], passage['revision'])
        with self.connection() as conn:
            updated = conn.execute('''
                UPDATE passages SET status=?, result=?
                WHERE document_id=? AND id=? AND revision=? AND status='running'
            ''', (result['verdict'], encode(result), *key)).rowcount
            if updated:
                # A passage is saved after translation and again after checking; the checked result replaces it.
                conn.execute('INSERT OR REPLACE INTO runs VALUES (?, ?, ?, ?, ?, ?)',
                             (*key, now(), passage['effective_source'], encode(result)))

    def requeue_for_repair(self, passage, result):
        """v7.2: the checker sent this passage back to the writer. It is queued again with its repair state (the
        typed defects) in `result`; the translate node picks it up before anything reaches the officer."""
        key = (passage['document_id'], passage['id'], passage['revision'])
        with self.connection() as conn:
            updated = conn.execute('''
                UPDATE passages SET status='queued', result=?
                WHERE document_id=? AND id=? AND revision=? AND status='running'
            ''', (encode(result), *key)).rowcount
            if updated:
                conn.execute('INSERT OR REPLACE INTO runs VALUES (?, ?, ?, ?, ?, ?)',
                             (*key, now(), passage['effective_source'], encode(result)))

    def list(self, principal=None, *, station_scoped=False, station=None):
        with self.connection() as conn:
            rows = conn.execute('''
                SELECT d.id, d.case_ref, d.filename, d.format, d.received_at, d.mode,
                    COUNT(*) AS total, SUM(p.status='pass') AS passed,
                    SUM(p.status IN ('queued','running','review','ocr_pending')) AS pending,
                    SUM(p.status IN ('clarify','unresolved')) AS review, SUM(p.status='form') AS form
                FROM documents d
                LEFT JOIN witness_statements own ON own.document_id=d.id
                JOIN passages p ON p.document_id=d.id OR p.document_id IN (
                    SELECT document_id FROM witness_statements WHERE case_id=d.id
                )
                WHERE own.document_id IS NULL AND (? IS NULL OR d.id IN (
                    SELECT case_id FROM case_access WHERE principal=?
                ))
                AND (NOT ? OR (SELECT station FROM case_stations WHERE case_id=d.id) IS ?)
                GROUP BY d.id ORDER BY d.rowid DESC
            ''', (principal, principal, station_scoped, station)).fetchall()
            cases = [dict(row) for row in rows]
            try:  # v2: a one-line brief for each case (crime number, sections, offence date)
                briefs = {row['case_id']: json.loads(row['body']) for row in conn.execute('''
                    SELECT case_id, body FROM guidance_records WHERE kind='case_brief' AND rowid IN (
                        SELECT MAX(rowid) FROM guidance_records WHERE kind='case_brief' GROUP BY case_id)''')}
            except sqlite3.OperationalError:
                briefs = {}
            kinds = {'fir': 'FIR', 'chargesheet': 'Chargesheet', 'complaint': 'Complaint', 'statement': 'Statement'}
            for case in cases:
                if brief := briefs.get(case['id']):
                    fields = brief['fields']
                    occurred = ((fields.get('occurred') or {}).get('value') or {}).get('dates') or []
                    person = (fields.get('complainant') or {}).get('value') or {}
                    station = fields.get('police_station') or {}
                    # Only a schedule's short offence name ("Theft"); a statute heading is too long and too broad here.
                    offence = next((s.get('offence') for s in brief.get('sections') or []
                                    if s.get('offence') and 'punishment' in s), None)
                    case['brief'] = {'title': (fields.get('crime_number') or {}).get('value'),
                                     'kind_label': kinds.get(brief['kind'], brief['kind']),
                                     'sections': [s['label'] for s in brief['sections']][:6],
                                     'occurred': 'Offence ' + occurred[0] if occurred else None,
                                     'who': (person.get('name_latin') or person.get('name')) if isinstance(person, dict) else None,
                                     'station': station.get('latin') or (station.get('value') if isinstance(station.get('value'), str) else None),
                                     'offence': offence}
            return cases

    def document(self, doc_id):
        with self.connection() as conn:
            conn.execute('BEGIN')
            document = conn.execute('''
                SELECT d.id, d.case_ref, d.filename, d.format, d.sha256, d.received_at, d.mode,
                    d.officer_language, w.case_id AS parent_case
                FROM documents d LEFT JOIN witness_statements w ON w.document_id=d.id WHERE d.id=?
            ''', (doc_id,)).fetchone()
            if document is None:
                return None
            passages = conn.execute('SELECT * FROM passages WHERE document_id=? ORDER BY ordinal', (doc_id,))
            return {**document, 'output_language': 'en', 'document_status': classification(conn, doc_id),
                    'passages': [_decoded(p, 'result') for p in passages]}

    def classify(self, doc_id, status, officer, expected_revision, reason=None):
        """Record an officer's declaration of what a document is, as a new revision of its classification."""
        if status not in DOCUMENT_STATUSES:
            raise ValueError('Unknown document status.')
        with self.connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            if conn.execute('SELECT 1 FROM documents WHERE id=?', (doc_id,)).fetchone() is None:
                return None
            current = classification(conn, doc_id)
            if current['revision'] != expected_revision:
                raise Conflict('The document status changed. Reload it before recording a new one.')
            revision = current['revision'] + 1
            conn.execute('INSERT INTO document_classifications VALUES (?, ?, ?, 1, ?, ?, ?)',
                         (doc_id, revision, status, officer, reason, now()))
            return {'status': status, 'confirmed': True, 'revision': revision, 'officer': officer}

    def original(self, doc_id):
        with self.connection() as conn:
            return conn.execute('SELECT filename, original FROM documents WHERE id=?', (doc_id,)).fetchone()

    def review(self, doc_id, passage_id, review):
        with self.connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute('''
                SELECT p.*, d.mode FROM passages p JOIN documents d ON d.id=p.document_id
                WHERE p.document_id=? AND p.id=?
            ''', (doc_id, passage_id)).fetchone()
            if row is None:
                return None
            if row['status'] not in ('clarify', 'unresolved') or row['revision'] != review['revision']:
                raise Conflict('The passage changed. Reload it before recording a review.')
            result = json.loads(row['result'])
            if result['slot'] == 'transcription' and review['action'] == 'clarify' and not review['corrected_source']:
                raise Conflict('Enter the checked transcription before continuing.')
            if review['action'] == 'retry' and result['slot'] != 'service':
                raise Conflict('Only a local inference failure can be retried without a clarification.')
            chosen = None
            if review['action'] == 'choose':
                # v3: the officer's choice is a candidate English, not a new source. The original text stays the
                # source and the checker verifies the chosen English against it (rule checks, independent review,
                # a fresh second translation and the NLI contradiction check).
                last = (result.get('attempts') or [{}])[-1]
                chosen = (last.get('translations') or {}).get(review.get('version') or '')
                if not chosen:
                    raise Conflict('That English version is no longer available. Reload the passage.')
            revision = row['revision'] + 1
            reviewed = now()
            detail = {**review, 'question': result['question'], 'mode': row['mode']}
            conn.execute('INSERT INTO reviews VALUES (?, ?, ?, ?, ?, ?, ?)',
                         (doc_id, passage_id, revision, reviewed, review['officer'], review['action'], encode(detail)))
            status = 'unresolved' if review['action'] == 'unresolved' else 'review' if chosen else 'queued'
            effective = review['corrected_source'] or row['effective_source']
            language = review['language'] or row['language_override']
            stored = row['result'] if status == 'unresolved' else None
            if chosen:
                last = result['attempts'][-1]
                result['attempts'].append({'number': last.get('number', 0) + 1, 'checks': [], 'calls': [],
                                           'translations': {'A': chosen}, 'frames': {},
                                           'translation_method': 'officer_choice', 'chosen_version': review['version'],
                                           'verdict': 'review', 'reason': 'Waiting for the independent check.'})
                result.update(verdict='review', slot='statement', question=None,
                              reason='The officer chose an English version; the checker is verifying it.')
                stored = encode(result)
            conn.execute('''
                UPDATE passages SET status=?, revision=?, effective_source=?, language_override=?, result=?
                WHERE document_id=? AND id=?
            ''', (status, revision, effective, language, stored, doc_id, passage_id))
            return {'status': status, 'revision': revision}

    def history(self, doc_id, passage_id):
        key = (doc_id, passage_id)
        with self.connection() as conn:
            conn.execute('BEGIN')
            row = conn.execute('SELECT 1 FROM passages WHERE document_id=? AND id=?', key).fetchone()
            if row is None:
                return None
            runs = conn.execute('SELECT * FROM runs WHERE document_id=? AND passage_id=? ORDER BY revision', key)
            reviews = conn.execute('SELECT * FROM reviews WHERE document_id=? AND passage_id=? ORDER BY revision', key)
            feedback = conn.execute('SELECT * FROM feedback WHERE document_id=? AND passage_id=? ORDER BY rowid', key)
            return {'runs': [_decoded(r, 'result') for r in runs], 'reviews': [_decoded(r, 'detail') for r in reviews],
                    'feedback': [dict(f) for f in feedback]}

    def add_feedback(self, doc_id, passage_id, revision, officer, kind, detail):
        with self.connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute('SELECT revision FROM passages WHERE document_id=? AND id=?',
                               (doc_id, passage_id)).fetchone()
            if row is None:
                return None
            if row['revision'] != revision:
                raise Conflict('The passage changed. Reload it before recording feedback.')
            key = uuid4().hex
            conn.execute('INSERT INTO feedback VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                         (key, doc_id, passage_id, revision, now(), officer, kind, detail))
            if kind in ('possible_escape', 'readback_conflict', 'downstream_conflict'):
                current = conn.execute('SELECT status, result FROM passages WHERE document_id=? AND id=?',
                                       (doc_id, passage_id)).fetchone()
                if current['status'] == 'pass':
                    held = json.loads(current['result'])
                    held.update(verdict='clarify', slot='statement',
                                reason='An officer recorded a possible accuracy problem.',
                                question='What does the original complaint say about the flagged detail?')
                    held.pop('checked_english', None)
                    conn.execute("UPDATE passages SET status='clarify', result=? WHERE document_id=? AND id=?",
                                 (encode(held), doc_id, passage_id))
            return key
