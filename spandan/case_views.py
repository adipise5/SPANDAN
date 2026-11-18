"""v3 read-only case views: the whole case side by side in the original and English, and the raw documents.

Officers asked for the brief and its translation in one obvious place, and for the uploaded files themselves. Both views
only read what the pipeline already stored; nothing here calls a model.
"""

import json
from datetime import date
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from .component3_api import Input, get_record, save
from .investigation import user
from .validation import VALIDATOR_VERSION
from .rules import failed_wording

router = APIRouter(prefix='/api/cases/{case_id}')

INLINE = {'.pdf': 'application/pdf', '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
          '.txt': 'text/plain; charset=utf-8'}


def case_documents(conn, case_id):
    """The complaint first, then every statement attached to it, in upload order."""
    root = conn.execute('SELECT id FROM documents WHERE id=? AND id NOT IN (SELECT document_id FROM witness_statements)',
                        (case_id,)).fetchone()
    if root is None:
        raise HTTPException(404, 'Case not found.')
    rows = conn.execute('''
        SELECT d.id, d.filename, d.format, d.sha256, d.received_at, length(d.original) AS size, w.reporter, s.statement_date
        FROM documents d LEFT JOIN witness_statements w ON w.document_id=d.id
        LEFT JOIN statement_dates s ON s.document_id=d.id
        WHERE d.id=? OR w.case_id=? ORDER BY (d.id != ?), d.received_at
    ''', (case_id, case_id, case_id)).fetchall()
    return [dict(row) for row in rows]


def header_reading(brief, passage_id):
    """Rule English for a header line. A model's rendering of that line is not shown."""
    passages = brief.get('passages') or {}
    fields = brief.get('fields') or {}
    reading = brief.get('reading') or {}
    if passage_id and passage_id == passages.get('brief_facts'):
        return None
    if passage_id == passages.get('occurred'):
        return ' · '.join(part for part in (reading.get('when'), reading.get('where')) if part) or None

    def person_line(person):
        if not isinstance(person, dict) or not person.get('name'):
            return None
        relation = person.get('relation_of') if person.get('relation') == 'son of' else None
        bits = [person.get('rank'), person.get('name'), f'son of {relation}' if relation else None,
                person.get('address_english'), f"badge {person['badge']}" if person.get('badge') else None]
        return ' · '.join(bit for bit in bits if bit)

    lines = []
    for key in ('complainant', 'registered_by', 'investigated_by'):
        if passage_id == passages.get(key):
            line = person_line((fields.get(key) or {}).get('value'))
            if line and line not in lines:
                lines.append(line)
    if lines:
        return ' · '.join(lines)
    if passage_id == passages.get('accused'):
        accused = (fields.get('accused') or {}).get('value') or {}
        if isinstance(accused, dict) and accused.get('unknown'):
            return 'Unknown'
    return None


def english_for(status, result, source=''):
    """The English to show for a passage, and how far it can be trusted."""
    if not result:
        return None, 'waiting'
    if status == 'pass' and failed_wording(source or '', result.get('checked_english') or ''):
        status = 'clarify'
    if status == 'pass':
        trust = 'checked' if result.get('validator_version') == VALIDATOR_VERSION else 'draft'
        return result.get('checked_english'), trust
    attempt = (result.get('attempts') or [{}])[-1]
    drafts = [text for text in (attempt.get('translations') or {}).values() if text]
    if status == 'form':
        return None, 'form'
    return (drafts[0] if drafts else None), ('draft' if drafts else 'waiting')


@router.get('/translation')
def translation(request: Request, case_id: str):
    """Every passage of every document in the case: original, English and the English's status."""
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN')
        documents = case_documents(conn, case_id)
        # v4: the continuous reader names the exact brief fields each line was read into (the brief only describes
        # the complaint itself, so statements carry none).
        brief = get_record(conn, case_id, 'case_brief') or {}
        destinations, mixed = brief.get('destinations') or {}, brief.get('mixed') or {}
        facts = set((brief.get('facts_coverage') or {}).get('passages') or [])
        out = []
        for doc in documents:
            passages = []
            own = doc['id'] == case_id
            for row in conn.execute('SELECT id, page, source, effective_source, status, result FROM passages '
                                    'WHERE document_id=? ORDER BY ordinal', (doc['id'],)):
                result = json.loads(row['result']) if row['result'] else None
                reading = header_reading(brief, row['id']) if own else None
                if reading:
                    english, trust, shown, wording = reading, 'form', 'form', None
                else:
                    wording = failed_wording(row['source'] or '', (result or {}).get('checked_english') or '') if row['status'] == 'pass' else None
                    english, trust = english_for(row['status'], result, row['source'])
                    shown = 'clarify' if wording else row['status']
                passages.append({'id': row['id'], 'page': row['page'], 'source': row['source'],
                                 'effective_source': row['effective_source'], 'status': shown,
                                 'english': english, 'english_status': trust,
                                 'language': ((result or {}).get('language') or {}).get('language'),
                                 'reason': wording or ((result or {}).get('reason') if (wording or row['status'] in ('clarify', 'unresolved', 'form')) else None),
                                 'destinations': destinations.get(row['id'], []) if own else [],
                                 'mixed': mixed.get(row['id']) if own else None,
                                 'brief_facts': own and row['id'] in facts})
            out.append({**{k: doc[k] for k in ('id', 'filename', 'reporter', 'received_at')}, 'passages': passages})
    return {'documents': out}


@router.get('/documents')
def documents(request: Request, case_id: str):
    """The uploaded files of the case: complaint, statements and investigation evidence, with their fingerprints."""
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN')
        docs = case_documents(conn, case_id)
        for doc in docs:
            doc['text'] = conn.execute('SELECT source_text FROM documents WHERE id=?', (doc['id'],)).fetchone()[0]
            doc['inline'] = Path(doc['filename']).suffix.lower() in INLINE
            doc['role'] = 'Complaint' if doc['id'] == case_id else 'Statement'
        evidence = [dict(row) for row in conn.execute('''
            SELECT id, filename, kind, sha256, acquired_at, source, uploaded_by, uploaded_at, length(original) AS size
            FROM investigation_evidence WHERE case_id=? ORDER BY uploaded_at''', (case_id,))]
    return {'documents': docs, 'evidence': evidence}


class StatementDate(Input):
    statement_date: date | None
    previous_date: date | None


@router.post('/documents/{document_id}/statement-date')
def update_statement_date(request: Request, case_id: str, document_id: str, body: StatementDate):
    with request.app.state.store.connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        doc = next((item for item in case_documents(conn, case_id) if item['id'] == document_id), None)
        if doc is None:
            raise HTTPException(404, 'Document not found in this case.')
        expected = body.previous_date.isoformat() if body.previous_date else None
        value = body.statement_date.isoformat() if body.statement_date else None
        if doc['statement_date'] != expected:
            raise HTTPException(409, 'The statement date changed. Reload the document before editing.')
        if expected == value:
            return {'statement_date': value}
        if value:
            conn.execute('INSERT INTO statement_dates VALUES (?, ?) ON CONFLICT(document_id) '
                         'DO UPDATE SET statement_date=excluded.statement_date', (document_id, value))
        else:
            conn.execute('DELETE FROM statement_dates WHERE document_id=?', (document_id,))
        save(conn, case_id, 'statement_date_change', {'document_id': document_id, 'previous_date': expected,
             'statement_date': value, 'officer': user(request)})
    return {'statement_date': value}


@router.get('/documents/{document_id}/file')
def document_file(request: Request, case_id: str, document_id: str):
    """One uploaded file, shown in the browser where it can be (PDF, image, text) and downloaded otherwise."""
    with request.app.state.store.connection() as conn:
        if document_id not in {doc['id'] for doc in case_documents(conn, case_id)}:
            raise HTTPException(404, 'Document not found in this case.')
        row = conn.execute('SELECT filename, original FROM documents WHERE id=?', (document_id,)).fetchone()
    media = INLINE.get(Path(row['filename']).suffix.lower())
    disposition = 'inline' if media else 'attachment'
    return Response(row['original'], media_type=media or 'application/octet-stream',
                    headers={'Content-Disposition': f"{disposition}; filename*=UTF-8''{quote(row['filename'])}",
                             'X-Content-Type-Options': 'nosniff'})
